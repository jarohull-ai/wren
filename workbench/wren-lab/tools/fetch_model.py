"""Background download of Wren's starter model (Qwen 4B).

Started detached by install.py so the install finishes fast and
Wren works right away; the brain switches on when the file lands.
Also runnable by hand: ``python tools/fetch_model.py``.

Behaviour, all in plain words, never raises:
- Resumable: an existing models/<name>.part is continued with an
  HTTP Range request; a server that ignores Range restarts clean.
- Size-checked: the finished file must be exactly the expected
  size (2,707,514,688 bytes for the real starter model); anything
  else is refused and the .part is kept for another try. A
  half-file is NEVER presented as a model — the final name
  appears only on an exact-size match.
- Hash-checked (V32): the finished file must also match the
  official SHA-256 (MODEL_SHA256). A file with the right size
  and the wrong hash is a damaged download — it is refused and
  fetched again, never presented as a model.
- Status: models/.download-status.json carries the state
  (downloading / complete / failed), bytes so far, and a plain
  message, so Wren and the installer can say what's happening.
- Lock: models/.downloading holds the downloader's PID; a second
  start while it is live says so plainly and starts nothing.
  A stale lock (dead PID) is removed.
"""

import hashlib
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path

MODEL_URL = ("https://huggingface.co/mradermacher/"
             "Huihui-Qwen3.5-4B-abliterated-GGUF/resolve/main/"
             "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf")
MODEL_NAME = "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf"
MODEL_BYTES = 2707514688  # ~2.71 GB (2.52 GiB), verified 2026-12-08
# The official SHA-256 of the 4B file (V40.10, verified Dec 8 2026
# against the on-disk copy, which hashes to exactly this value).
# A file with the right size and the wrong hash is a damaged
# download — it is refused and fetched again, never presented as
# a model. The 3B/8B/coder/vision hashes live in tools/runner.py
# KNOWN_MODEL_SHA256.
MODEL_SHA256 = ("423f10b6ec2d99c3378143d7cd3b80eb4887b3ed9210310"
                "3ac59173b404f4f7c")

CHUNK = 1024 * 1024  # 1 MB reads; status rewritten every 10 MB

# One socket operation (connect, or one read) may stall for this
# long on a slow line, then it fails plainly instead of hanging
# forever — an old or slow connection must end with a message
# and a hand path, never a hung installer.
DOWNLOAD_TIMEOUT = 60


def open_with_timeout(opener, req):
    """Call a URL opener with the download timeout. The real
    urlopen takes ``timeout``; an opener that only takes the
    request (the test fakes) gets the plain call. Never raises
    on its own — the caller's except turns any failure into a
    plain message."""
    try:
        return opener(req, timeout=DOWNLOAD_TIMEOUT)
    except TypeError:
        return opener(req)


def _models_dir(base):
    return Path(base) / "models"


def _status_path(base, status_file=".download-status.json"):
    return _models_dir(base) / status_file


def _lock_path(base):
    return _models_dir(base) / ".downloading"


def write_status(base, state, done=0, total=MODEL_BYTES, message="",
                 status_file=".download-status.json",
                 file_name=None):
    """Write the download status file, atomically (temp file +
    rename) so a crash mid-write cannot corrupt it — a corrupt
    status used to read back as "never started". Never raises.
    Each file gets its own status file (the starter keeps the
    default) so one download never clobbers another's status."""
    try:
        from tools import safe_io

        _models_dir(base).mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write_json(_status_path(base, status_file), {
            "state": state,
            "bytes": done,
            "total": total,
            "file": file_name or MODEL_NAME,
            "message": message,
        })
    except Exception:
        pass


def read_status(base, status_file=".download-status.json"):
    """Read the download status file. {} when there is none."""
    try:
        return json.loads(_status_path(base, status_file).read_text())
    except Exception:
        return {}


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def acquire_lock(base):
    """Claim the download lock. Returns the lock path, or None when
    another downloader is already live. A stale lock is removed."""
    lock = _lock_path(base)
    try:
        _models_dir(base).mkdir(parents=True, exist_ok=True)
    except Exception:
        return None
    if lock.exists():
        try:
            pid = int(lock.read_text().strip())
        except Exception:
            pid = None
        if pid and _pid_alive(pid):
            return None
        try:
            lock.unlink()
        except Exception:
            return None
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return lock
    except FileExistsError:
        return None
    except Exception:
        return None


def release_lock(lock):
    try:
        if lock is not None:
            Path(lock).unlink()
    except Exception:
        pass


def is_downloading(base):
    """True when a downloader holds a live lock."""
    lock = _lock_path(base)
    if not lock.exists():
        return False
    try:
        pid = int(lock.read_text().strip())
    except Exception:
        return False
    return bool(pid) and _pid_alive(pid)


def _verify_file(path, expected_bytes, expected_sha256=None):
    """Size check, then hash check when a hash is expected.
    Returns (ok, reason). Never raises."""
    try:
        size = Path(path).stat().st_size
    except Exception as e:
        return False, ("could not read the file (%s)"
                       % e.__class__.__name__)
    if size != expected_bytes:
        return False, ("wrong size (%d bytes, expected %d)"
                       % (size, expected_bytes))
    if expected_sha256:
        try:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
        except Exception as e:
            return False, ("could not read the file (%s)"
                           % e.__class__.__name__)
        if h.hexdigest().lower() != expected_sha256.lower():
            return False, "sha256 does not match the expected one"
    return True, ""


# Headroom kept free on the disk after a download lands, so a
# download never fills the disk to the last byte (same 100 MB
# margin tools/auto_install.py keeps).
DISK_MARGIN_BYTES = 100 * 1024 * 1024


def disk_free_bytes(path):
    """Free bytes on the disk holding ``path``, or None when it
    cannot be measured. Never raises — and None never blocks a
    download (a failed measurement must not stop Wren)."""
    try:
        return shutil.disk_usage(str(path)).free
    except Exception:
        return None


def _mb(n):
    """Bytes as whole MB, for plain messages."""
    try:
        return int(n) // (1024 * 1024)
    except Exception:
        return 0


def _disk_refusal(label, needed_bytes, free_bytes):
    """The plain refusal when the disk cannot hold a download:
    what is needed vs what is free, and what to do. Never
    raises."""
    try:
        return ("Not enough free disk space to download the %s — "
                "it needs %d MB and this disk has only %d MB free "
                "(%d MB is kept free as headroom, so the disk "
                "never fills to the last byte). Free some space "
                "and run me again — or download it by hand: see "
                "MODEL_GUIDE.md."
                % (label.lower(), _mb(needed_bytes), _mb(free_bytes),
                   _mb(DISK_MARGIN_BYTES)))
    except Exception:
        return ("Not enough free disk space to download the %s — "
                "free some space and run me again."
                % label.lower())


def download_model(base, opener=None, expected_bytes=MODEL_BYTES,
                   progress=None, url=None, name=None,
                   expected_sha256=None,
                   status_file=".download-status.json",
                   label="Starter model", background=True):
    """Download one model file, resumable and size-checked (and
    hash-checked when expected_sha256 is given).

    The disk is checked first (V33): a download that cannot fit
    is refused plainly — with the numbers, needed vs free —
    instead of failing halfway with a full disk. A disk whose
    free space cannot be measured is not blocked (unknown is
    not a reason to stop the install).

    Returns (ok, message) in plain words, never raises. ``opener``
    is injectable for tests (defaults to urllib.request.urlopen);
    ``expected_bytes`` is injectable so tests can use a small
    fake file. ``progress`` is an optional callback(done, total).
    ``url``/``name`` default to the starter model; the two small
    MiniLM models pass their own. ``status_file`` keeps each
    file's status separate (the starter keeps the default).
    ``background`` says whether the download runs detached after
    install (the starter) or right now, during install (the
    small models) — it only changes the wording.
    """
    base = Path(base)
    url = url or MODEL_URL
    name = name or MODEL_NAME
    doing = ("Downloading the %s in the background."
             % label.lower() if background
             else "Downloading %s." % label)
    models = _models_dir(base)
    try:
        models.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return False, ("Could not make the models folder (%s). Check "
                       "the disk is not full and the folder is "
                       "writable — or make a models/ folder by hand "
                       "next to main.py."
                       % e.__class__.__name__)
    part = models / (name + ".part")
    final = models / name
    if final.exists():
        ok, _why = _verify_file(final, expected_bytes, expected_sha256)
        if ok:
            write_status(base, "complete", expected_bytes,
                         expected_bytes, "%s already there." % label,
                         status_file, file_name=name)
            return True, "%s already there." % label
    start = 0
    try:
        if part.exists():
            start = part.stat().st_size
    except Exception:
        start = 0
    if start == expected_bytes and start > 0:
        # Interrupted right at the end: check the part before
        # trusting it — a whole-size part with the wrong hash is
        # corrupt, so drop it and fetch the file fresh.
        ok, _why = _verify_file(part, expected_bytes, expected_sha256)
        if ok:
            try:
                # os.replace, not rename: on Windows a rename
                # over the invalid final file raises, so a
                # re-download could never land.
                os.replace(part, final)
                write_status(base, "complete", expected_bytes,
                             expected_bytes,
                             "%s finished downloading." % label,
                             status_file, file_name=name)
                return True, "%s finished downloading." % label
            except Exception as e:
                write_status(base, "failed", start, expected_bytes,
                             "Could not finish the download (%s). "
                             "Free some disk space and run me again — "
                             "or put the file in models/ by hand (see "
                             "MODEL_GUIDE.md)."
                             % e.__class__.__name__, status_file, file_name=name)
                return False, ("Could not finish the download (%s). "
                               "Free some disk space and run me again — "
                               "or put the file in models/ by hand (see "
                               "MODEL_GUIDE.md)."
                               % e.__class__.__name__)
        try:
            part.unlink()
        except Exception:
            pass
        start = 0
    # Disk-space check (V33): what is still to fetch must fit,
    # plus headroom — a resume only needs the rest of the file.
    # This is the guard for the TitaNet download and the
    # dependency-check auto-repair downloads, which all come
    # through here. Refused plainly, with the numbers, before
    # anything is downloaded.
    still_needed = expected_bytes - start
    if still_needed > 0:
        free = disk_free_bytes(models)
        if (free is not None
                and free < still_needed + DISK_MARGIN_BYTES):
            msg = _disk_refusal(
                label, still_needed + DISK_MARGIN_BYTES, free)
            write_status(base, "failed", start, expected_bytes,
                         msg, status_file, file_name=name)
            return False, msg
    req = urllib.request.Request(url)
    if start:
        req.add_header("Range", "bytes=%d-" % start)
    open_url = opener or urllib.request.urlopen
    try:
        resp = open_with_timeout(open_url, req)
    except Exception as e:
        write_status(base, "failed", start, expected_bytes,
                     "The download did not start (%s). Check the "
                     "internet connection, then run me again — or "
                     "download it by hand: %s into models/ (see "
                     "MODEL_GUIDE.md)." % (e, url),
                     status_file, file_name=name)
        return False, ("The download did not start (%s). Check the "
                       "internet connection, then run me again — or "
                       "download it by hand: %s into models/ (see "
                       "MODEL_GUIDE.md)." % (e, url))
    status = getattr(resp, "status", 200)
    if status == 206 and start:
        mode, done = "ab", start
    else:
        # The server ignored Range (or this is a fresh download):
        # start clean so the file is never a mix of two streams.
        mode, done = "wb", 0
    write_status(base, "downloading", done, expected_bytes, doing,
                 status_file, file_name=name)
    try:
        with open(part, mode) as dst:
            since_note = done
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                dst.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, expected_bytes)
                if done - since_note >= 10 * CHUNK:
                    write_status(base, "downloading", done,
                                 expected_bytes, doing, status_file, file_name=name)
                    since_note = done
    except Exception as e:
        write_status(base, "failed", done, expected_bytes,
                     "The download stopped (%s) — it resumes where "
                     "it stopped when run again, or download it by "
                     "hand: %s into models/ (see MODEL_GUIDE.md)."
                     % (e, url), status_file, file_name=name)
        return False, ("The download stopped (%s) — it resumes where "
                       "it stopped when run again, or download it by "
                       "hand: %s into models/ (see MODEL_GUIDE.md)."
                       % (e, url))
    ok, why = _verify_file(part, expected_bytes, expected_sha256)
    if not ok:
        write_status(base, "failed", done, expected_bytes,
                     "The download finished but %s. The half-file is "
                     "kept as models/%s.part — run me again to retry, "
                     "or download it by hand: %s into models/ (see "
                     "MODEL_GUIDE.md)."
                     % (why, name, url), status_file, file_name=name)
        return False, ("The download finished but %s. The half-file "
                       "is kept — run me again to retry, or download "
                       "it by hand: %s into models/ (see "
                       "MODEL_GUIDE.md)." % (why, url))
    try:
        # os.replace, not rename: on Windows a rename over
        # the invalid final file raises, so a re-download
        # could never land.
        os.replace(part, final)
    except Exception as e:
        write_status(base, "failed", done, expected_bytes,
                     "Could not finish the download (%s). Free some "
                     "disk space and run me again — or put the file "
                     "in models/ by hand (see MODEL_GUIDE.md)."
                     % e.__class__.__name__, status_file, file_name=name)
        return False, ("Could not finish the download (%s). Free some "
                       "disk space and run me again — or put the file "
                       "in models/ by hand (see MODEL_GUIDE.md)."
                       % e.__class__.__name__)
    write_status(base, "complete", done, expected_bytes,
                 "%s finished downloading." % label, status_file, file_name=name)
    return True, "%s finished downloading." % label


def status_words(base):
    """The download status in plain words."""
    st = read_status(base)
    if not st:
        return "No starter-model download has run yet."
    state = st.get("state", "")
    done = st.get("bytes", 0)
    total = st.get("total", MODEL_BYTES) or MODEL_BYTES
    if state == "complete":
        return "The starter model is downloaded and ready."
    if state == "downloading":
        return ("The starter model is still downloading in the "
                "background: %d MB of %d MB so far. Wren works now "
                "— it just cannot think out loud yet."
                % (done // (1024 * 1024), total // (1024 * 1024)))
    if state == "failed":
        return ("The starter-model download stopped: %s Wren still "
                "works — run the installer again (or "
                "python tools/fetch_model.py) to resume it."
                % (st.get("message", "no reason given.")))
    return "No starter-model download has run yet."


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    base = Path(__file__).resolve().parent.parent
    if "--base" in argv:
        i = argv.index("--base")
        if i + 1 < len(argv):
            base = Path(argv[i + 1])
    if "--status" in argv:
        print(status_words(base))
        return 0
    lock = acquire_lock(base)
    if lock is None:
        st = read_status(base)
        done = st.get("bytes", 0)
        print("The starter model is already downloading in the "
              "background (%d MB so far) — nothing else started."
              % (done // (1024 * 1024)))
        return 0
    try:
        ok, msg = download_model(base, expected_sha256=MODEL_SHA256)
        print(msg)
        return 0 if ok else 1
    finally:
        release_lock(lock)


if __name__ == "__main__":
    sys.exit(main())
