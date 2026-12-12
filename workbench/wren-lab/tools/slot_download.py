"""Hash-verified downloads for Wren PC (V15, #14).

Downloads a file from a URL into the workbench directory and
records + verifies its real sha256 — the same shape as NS PC's
slot_download: a sidecar file next to the download holds the
hash, and verify() re-hashes the file and compares. A download
whose hash does not match is reported, never used.

Gated on the network switch + master by the caller (the CLI
and GUI check before calling). Stdlib urllib only — no curl,
no wget. Never raises: a failed download is a plain-words
error, not a crash.
"""

import hashlib
import json
import os
import shutil
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
WORKBENCH_DIR = BASE / "workbench" / "downloads"


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sidecar_path(dest):
    return Path(str(dest) + ".sha256.json")


def _content_length(resp):
    """The advertised download size in bytes, or None when the
    server does not say (chunked replies, test doubles)."""
    try:
        headers = getattr(resp, "headers", None)
        if headers is not None:
            value = headers.get("Content-Length")
            if value is not None:
                return int(value)
    except Exception:
        pass
    try:
        value = resp.getheader("Content-Length")
        if value is not None:
            return int(value)
    except Exception:
        pass
    return None


def download(url, dest_name=None, dest_dir=None, expected_sha256=None,
             timeout=120, urlopen=None):
    """Download a URL into the workbench downloads directory.
    Returns {"ok", "path", "sha256", "bytes", "error"}. The sha256
    sidecar is written next to the file. The download streams to
    a temp file (never held whole in RAM) and moves into place
    only after the hash checks out. When expected_sha256 is
    given and the real hash differs, ok is False and the file is
    renamed to ``*.bad`` — never left at the good name, never
    silently trusted."""
    dest_dir = Path(dest_dir) if dest_dir else WORKBENCH_DIR
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "path": None, "sha256": None,
                "bytes": 0, "error": "I could not make the downloads folder (%s)." % e}
    name = dest_name or url.rstrip("/").split("/")[-1] or "download"
    name = "".join(c for c in name if c.isalnum() or c in "._-") or "download"
    dest = dest_dir / name
    tmp = dest.with_name(dest.name + ".part")
    opener = urlopen or urllib.request.urlopen
    try:
        with opener(url, timeout=timeout) as resp:
            total = _content_length(resp)
            if total is not None:
                try:
                    free = shutil.disk_usage(dest_dir).free
                except OSError:
                    free = None
                if free is not None and total + (1024 * 1024) > free:
                    return {"ok": False, "path": None, "sha256": None,
                            "bytes": 0,
                            "error": ("the download needs about %d MB "
                                      "but there is not that much free "
                                      "space in the downloads folder."
                                      % (total // (1024 * 1024)))}
            written = 0
            read_error = None
            try:
                with open(tmp, "wb") as fh:
                    while True:
                        try:
                            chunk = resp.read(1024 * 1024)
                        except Exception as e:
                            # The download itself failed (not the
                            # save): remember it and stop, after
                            # the file is closed below.
                            read_error = e
                            break
                        if not chunk:
                            break
                        fh.write(chunk)
                        written += len(chunk)
            except OSError as e:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                return {"ok": False, "path": None, "sha256": None,
                        "bytes": 0,
                        "error": "I could not save the download (%s)." % e}
            if read_error is not None:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                return {"ok": False, "path": None, "sha256": None,
                        "bytes": 0,
                        "error": "the download failed (%s)." % read_error}
    except Exception as e:
        return {"ok": False, "path": None, "sha256": None,
                "bytes": 0, "error": "the download failed (%s)." % e}
    try:
        digest = _sha256_file(tmp)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        return {"ok": False, "path": None, "sha256": None,
                "bytes": 0,
                "error": "I could not read the download back to check it (%s)." % e}
    if expected_sha256 and digest.lower() != expected_sha256.lower():
        bad = dest.with_name(dest.name + ".bad")
        try:
            os.replace(tmp, bad)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            bad = None
        return {"ok": False, "path": str(bad) if bad else None,
                "sha256": digest, "bytes": written,
                "error": ("the download's real sha256 does not match "
                          "the expected one — I will not use it.")}
    try:
        os.replace(tmp, dest)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        return {"ok": False, "path": None, "sha256": None,
                "bytes": 0,
                "error": "I could not save the download (%s)." % e}
    try:
        _sidecar_path(dest).write_text(
            json.dumps({"url": url, "sha256": digest,
                        "bytes": written}, indent=2),
            encoding="utf-8")
    except OSError:
        pass
    return {"ok": True, "path": str(dest), "sha256": digest,
            "bytes": written, "error": ""}


def read_sidecar(dest):
    """The recorded hash for a downloaded file, or None."""
    try:
        data = json.loads(_sidecar_path(dest).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def verify(dest, expected_sha256=None):
    """Re-hash a downloaded file and compare with the sidecar
    (or the expected hash, when given). Returns
    {"ok", "sha256", "error"}. A missing file or a mismatch is
    a plain failure, never a silent pass."""
    dest = Path(dest)
    if not dest.is_file():
        return {"ok": False, "sha256": None,
                "error": "%s is not there to verify." % dest}
    try:
        real = _sha256_file(dest)
    except OSError as e:
        return {"ok": False, "sha256": None,
                "error": "I could not read %s to check it (%s)." % (dest, e)}
    expected = expected_sha256
    if expected is None:
        sidecar = read_sidecar(dest)
        expected = (sidecar or {}).get("sha256")
    if expected is None:
        return {"ok": False, "sha256": real,
                "error": "no recorded hash for %s — nothing to check against." % dest}
    if real.lower() != str(expected).lower():
        return {"ok": False, "sha256": real,
                "error": "the file changed since it was downloaded — the hash does not match."}
    return {"ok": True, "sha256": real, "error": ""}
