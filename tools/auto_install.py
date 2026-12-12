"""Automatic brain install for Wren (next version after V18).

Two pieces, both in plain words, never raising:
- The runner: installed during install, AFTER the owner
  picks it in the installer (install.py step 6 — the choice
  IS the ask, nothing downloads without the pick). llama:
  Windows winget first, then the llama.cpp release ZIP;
  Linux/Mac: the existing tools/install_runner.sh. GPT4All:
  pip-install gpt4all 2.8.2 (the version Neuro Sentin PC's
  3-strategy fix was proven against), the wheel itself
  downloaded and checked against its official SHA-256 first
  (V33, GPT4ALL_WHEELS) — a download whose hash does not
  match is refused, never installed unchecked. The runner lands in
  bin/ (llama) or in the venv (GPT4All), where Wren's own
  lookup already finds it — so the "No llama-server found"
  error cannot happen on a fresh install that picked llama.
  The graphics-card runner (GPU support, Nov 14) is a
  separate step (install.py step 6b, ask-first, only when a
  usable card is detected): the CUDA/Vulkan release package
  into bin/gpu/, recorded in self/gpu.json; macOS needs no
  separate package (Metal is already in the macOS build).
- The starter model (Qwen 4B, 2.71 GB): downloaded in the
  background after the owner says yes (see
  tools/fetch_model.py), resumable, size-checked. Wren works
  right away; the brain switches on when the file lands.

A failure anywhere here is a plain message and the install
carries on — the manual paths in INSTALL-README.md still work.
Nothing here is a gate: a failed auto-install never blocks
Wren itself.
"""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from tools.fetch_model import (
    DOWNLOAD_TIMEOUT,
    MODEL_BYTES,
    MODEL_NAME,
    MODEL_SHA256,
    MODEL_URL,
    download_model,
    is_downloading,
    open_with_timeout,
    read_status,
)
from tools.reranker import (
    RERANKER_FILENAME,
    RERANKER_REPO,
    RERANKER_SHA256,
    RERANKER_SOURCE_FILE,
)
from tools.vector_search import (
    EMBEDDER_FILENAME,
    EMBEDDER_REPO,
    EMBEDDER_SHA256,
)

GITHUB_RELEASES = ("https://api.github.com/repos/ggml-org/llama.cpp/"
                   "releases?per_page=10")
# The releases page itself, for the hand path and for the
# fallback below.
GITHUB_RELEASES_PAGE = ("https://github.com/ggml-org/llama.cpp/"
                        "releases")
# The current nightly tag, published by the v1.0.0 release as a
# 7-byte text file: versioned releases no longer carry binaries
# (v1.0.0, Nov 13 2026, ships only nightly-tag.txt), so the
# /releases/latest redirect is useless for downloads — it names
# a release with no binary assets. The nightly tag file lives
# on github.com (not api.github.com), so it still works when
# the API list cannot be reached.
NIGHTLY_TAG_URL = ("https://github.com/ggml-org/llama.cpp/releases/"
                   "download/v1.0.0/nightly-tag.txt")
# The Windows runner is PINNED to one known-good nightly
# (V32): the "latest nightly" used to float, and a bad
# nightly could ship a runner that refuses every model (the
# Feb 2026 b8146/b8147 regression did exactly that — every
# model over ~2 GB failing on Windows). b12359 is verified
# here (Nov 17 2026): its ZIP was downloaded and listed
# (llama-server.exe + llama.exe + the ggml/llama DLLs), and
# its binary loads the real 1B/3B/8B. To move the pin,
# download the new tag's ZIP, run the same check (list it,
# load a real model with it), then change this constant and
# say so in the README. The GPU packages pin to the same tag
# (see _pick_gpu_package).
PINNED_WINDOWS_NIGHTLY_TAG = "b12359"
CPU_ZIP_PREFIX = "llama-"


def cpu_arch(machine=None):
    """The release-package architecture for this machine:
    "x64" (AMD64/x86_64), "arm64" (arm64/aarch64), or None
    when the machine has no release package (32-bit, or an
    arch llama.cpp does not ship). ``machine`` is a test hook
    (a platform.machine() string). Never raises."""
    try:
        low = (machine if machine is not None
               else platform.machine() or "").lower()
        if low in ("amd64", "x86_64"):
            return "x64"
        if low in ("arm64", "aarch64"):
            return "arm64"
        return None
    except Exception:
        return None


def _github_releases(open_url):
    """The llama.cpp releases list from the API, or None when
    it cannot be listed (no internet, old TLS, the API down).
    Never raises."""
    req = urllib.request.Request(
        GITHUB_RELEASES,
        headers={"Accept": "application/vnd.github+json",
                 "User-Agent": "Wren-installer"})
    try:
        with open_with_timeout(open_url, req) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _nightly_tag(open_url):
    """The current nightly tag (e.g. "b12448") from the
    nightly-tag.txt file v1.0.0 publishes, or None when it
    cannot be read. The tag must look like a nightly
    (b + digits) — anything else is not a build that carries
    binaries, so it is refused rather than trusted. Never
    raises."""
    try:
        req = urllib.request.Request(
            NIGHTLY_TAG_URL,
            headers={"User-Agent": "Wren-installer"})
        with open_with_timeout(open_url, req) as resp:
            tag = resp.read().decode("utf-8", "replace").strip()
        import re as _re
        if _re.fullmatch(r"b\d+", tag or ""):
            return tag
        return None
    except Exception:
        return None


def _verify_sha256(data, expected, label):
    """(ok, failure message): the downloaded bytes hash to the
    sha256 the release API published, or the check is skipped
    when no digest was published (the hand-built fallback URLs
    carry none — the size check is the verification there).
    Never raises."""
    if not expected:
        return True, ""
    try:
        import hashlib
        got = hashlib.sha256(data).hexdigest()
        if got == expected.lower():
            return True, ""
        return False, ("The %s finished but its checksum does not "
                       "match the release (%s) — the download may "
                       "be corrupt or tampered with, so it was not "
                       "installed. Run the installer again."
                       % (label, got[:12]))
    except Exception as e:
        # A hash that could not be computed is not a passed
        # check: the file stays uninstalled instead of landing
        # unverified.
        return False, ("The %s could not be checked (%s) — it was "
                       "not installed. Run the installer again."
                       % (label, e))


def _direct_asset_url(tag, name):
    """The direct download URL for one release asset, built
    from the tag — the fallback when the API list is down.
    Never raises."""
    try:
        return ("https://github.com/ggml-org/llama.cpp/releases/"
                "download/%s/%s" % (tag, name))
    except Exception:
        return None


# Binaries the release ZIP may carry. Current builds ship one
# `llama.exe` (run as `llama serve`); older builds ship the
# standalone `llama-server.exe`. Wren's lookup finds both.
ZIP_BINARIES = ("llama-server.exe", "llama.exe")
WINGET_CMD = ["winget", "install", "llama.cpp", "--silent",
              "--accept-source-agreements",
              "--accept-package-agreements"]

# Headroom kept free on the disk after a download lands, so a
# download never fills the disk to the last byte.
DISK_MARGIN_BYTES = 100 * 1024 * 1024


def disk_free_bytes(path):
    """Free bytes on the disk holding ``path``, or None when it
    cannot be measured. Never raises — and None never blocks an
    install (a failed measurement must not stop Wren)."""
    try:
        return shutil.disk_usage(str(path)).free
    except Exception:
        return None


def enough_disk(path, needed_bytes, margin_bytes=DISK_MARGIN_BYTES):
    """True when the disk holding ``path`` has room for
    ``needed_bytes`` plus headroom, or when free space cannot be
    measured (unknown is not a reason to stop the install)."""
    free = disk_free_bytes(path)
    if free is None:
        return True
    return free >= needed_bytes + margin_bytes


def _cpu_lacks_avx512() -> bool:
    """Mirror of tools/runner.py: True on Linux CPUs without AVX-512,
    where the optimized llama-server SIGILLs and the generic build
    must be preferred. Env override WREN_CPU_LACKS_AVX512=0/1."""
    override = os.environ.get("WREN_CPU_LACKS_AVX512", "").strip().lower()
    if override in ("1", "true", "yes"):
        return True
    if override in ("0", "false", "no"):
        return False
    try:
        if os.name != "nt" and sys.platform.startswith("linux"):
            flags = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
            return "avx512f" not in flags
    except Exception:
        pass
    return False


def runner_candidates(base, is_windows=None):
    """Where Wren's own lookup looks, in order — env var, bin/,
    then PATH. Mirrors tools/runner.py find_server: on Windows
    the .exe names come first (a Linux binary in a Windows
    tree must never be picked ahead of the real Windows one),
    elsewhere the bare names come first. ``is_windows`` is
    injectable for tests (defaults to os.name == "nt"); do not
    monkeypatch os.name instead — pathlib dispatches on it and
    breaks."""
    if is_windows is None:
        is_windows = os.name == "nt"
    out = []
    env = os.environ.get("HELPER_LLAMA_SERVER")
    if env:
        out.append(env)
    bin_dir = Path(base) / "bin"
    if is_windows:
        names = ("llama-server.exe", "llama.exe",
                 "llama-server", "llama")
    elif _cpu_lacks_avx512():
        names = ("llama-server-generic", "llama-server", "llama-server.exe",
                 "llama", "llama.exe")
    else:
        names = ("llama-server", "llama-server.exe",
                 "llama", "llama.exe")
    for name in names:
        out.append(str(bin_dir / name))
    out.append("llama-server")
    out.append("llama")
    return out


def find_runner(base, is_windows=None):
    """The runner Wren would use, or None. Same order as
    tools/runner.py find_server. ``is_windows`` is injectable
    for tests (see runner_candidates)."""
    from tools import runner as _runner
    for c in runner_candidates(base, is_windows=is_windows):
        if "/" in c or "\\" in c:
            if _runner.is_runnable_file(c, is_windows=is_windows):
                return c
        else:
            found = shutil.which(c)
            if found:
                return found
    return None


def _find_on_path(names):
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _winget_packages_dir():
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    return Path(local) / "Microsoft" / "WinGet" / "Packages"


def _find_winget_binary():
    """A llama binary installed by winget: PATH first, then the
    WinGet packages folder. Returns a path or None."""
    found = _find_on_path(("llama-server.exe", "llama.exe",
                           "llama-server", "llama"))
    if found:
        return found
    pkgs = _winget_packages_dir()
    if pkgs is not None and pkgs.is_dir():
        try:
            for entry in pkgs.iterdir():
                if "llama" not in entry.name.lower():
                    continue
                for name in ZIP_BINARIES:
                    cand = entry / name
                    if cand.is_file():
                        return str(cand)
                    for sub in entry.rglob(name):
                        return str(sub)
        except Exception:
            pass
    return None


def _sha256_file(path):
    """The SHA-256 of a file on disk, or None when it cannot be
    read. Never raises."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None


def _fetch_text_short(open_url, url, timeout=10):
    """One small GET, or None when it cannot be fetched. Never
    raises. The short timeout is deliberate: this is a
    best-effort lookup, and a dead network must not stall the
    install (the verification below does not depend on it)."""
    try:
        req = urllib.request.Request(
            url, headers={"Accept": "application/vnd.github+json",
                          "User-Agent": "Wren-installer"})
        try:
            resp = open_url(req, timeout=timeout)
        except TypeError:
            resp = open_url(req)
        with resp:
            return resp.read().decode("utf-8", "replace")
    except Exception:
        return None


def _winget_published_hash(open_url):
    """The winget package's published installer hash
    (InstallerSha256 from its manifest in microsoft/winget-pkgs),
    or None when it cannot be read.

    This is the hash winget itself checked before installing:
    winget refuses an installer whose hash does not match its
    manifest, so a successful winget install already means the
    downloaded package matched what the manifest published.
    It is the hash of the INSTALLER package, not of the binary
    inside it, so Wren records it but never claims the binary
    matches it — the binary is verified separately, below, by
    its own size, SHA-256 and --version run. Never raises.
    Only called when the caller supplied an opener (tests pass
    a fake one; a live call needs network), so a unit test
    never touches the network."""
    import re as _re
    # The winget package is ggml.llamacpp (PackageName
    # "llama.cpp", which is what `winget install llama.cpp`
    # matches on) — its manifests live under
    # manifests/g/ggml/llamacpp/<version>/.
    roots = ("g/ggml/llamacpp",)
    for root in roots:
        listing = _fetch_text_short(
            open_url,
            "https://api.github.com/repos/microsoft/winget-pkgs/"
            "contents/manifests/%s" % root)
        if listing is None:
            # Dead network (or a timeout): stop, do not burn
            # more time on the other root.
            return None
        try:
            entries = json.loads(listing)
        except Exception:
            return None
        versions = sorted(
            e.get("name", "") for e in entries
            if isinstance(e, dict) and e.get("type") == "dir"
            and _re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+-]*",
                              e.get("name", "") or ""))
        if not versions:
            continue
        version = versions[-1]
        files = _fetch_text_short(
            open_url,
            "https://api.github.com/repos/microsoft/winget-pkgs/"
            "contents/manifests/%s/%s" % (root, version))
        if files is None:
            return None
        try:
            entries = json.loads(files)
        except Exception:
            return None
        installer = None
        for e in entries:
            if not isinstance(e, dict):
                continue
            name = (e.get("name") or "").lower()
            if name.endswith(".installer.yaml"):
                installer = e.get("download_url")
                break
        if not installer:
            continue
        text = _fetch_text_short(open_url, installer)
        if text is None:
            return None
        m = _re.search(r"InstallerSha256:\s*([0-9a-fA-F]{64})", text)
        if m:
            return m.group(1).lower()
        return None
    return None


def _verify_winget_binary(dest, run=None):
    """Verify the winget-installed binary Wren itself, after it
    was copied into bin/: it must be there, non-empty, with a
    SHA-256 Wren measured (recorded, so a later change to the
    file is detectable), and it must answer --version. Returns
    (ok, reason, detail) — reason is "" when ok, detail is
    {"size_bytes", "sha256"}. Never raises."""
    detail = {"size_bytes": 0, "sha256": None}
    try:
        size = Path(dest).stat().st_size
    except Exception:
        return False, "the copied runner is not there", detail
    detail["size_bytes"] = size
    if size <= 0:
        return False, "the copied runner is empty (0 bytes)", detail
    digest = _sha256_file(dest)
    if not digest:
        return False, "the copied runner could not be read", detail
    detail["sha256"] = digest
    ok, reason = _smoke_test_runner(dest, run=run)
    if not ok:
        return False, reason, detail
    return True, "", detail


def _install_runner_winget(base, run=None, opener=None):
    """Windows path 1: winget, then copy the binary into bin/ so
    Wren finds it even if PATH is not set in its process — and
    copy the library files (.dll) beside it (V32): the binary
    cannot start without the DLLs that sit next to it in the
    winget package. Returns (ok, message, info) — info is
    {"verified", "tag", "source", "dlls", "size_bytes",
    "sha256", "verification", "winget_installer_sha256"} for a
    success, {} for a failure.

    Verification (V33): winget's own manifest check is not
    taken on trust any more. Wren verifies the copied binary
    itself — non-empty, SHA-256 measured and recorded, and a
    real --version run — and the record says exactly that.
    When an opener is supplied, the winget package's published
    installer hash is also fetched from its manifest and
    recorded (it is the hash of the installer package, not of
    the binary, so it is recorded, never claimed as a match).
    "verified" stays "winget" (the source), so older records
    and tests keep reading it; what was actually checked lives
    in "verification", in plain words."""
    run = run or subprocess.run
    if shutil.which("winget") is None:
        return False, ("winget is not on this computer (it ships "
                       "with Windows 11 and recent Windows 10)."), {}
    try:
        r = run(WINGET_CMD, capture_output=True, timeout=900)
    except FileNotFoundError:
        return False, "winget could not be started.", {}
    except Exception as e:
        return False, ("winget did not finish (%s)."
                       % e.__class__.__name__), {}
    if getattr(r, "returncode", 1) != 0:
        return False, ("winget did not install llama.cpp "
                       "(exit %s)." % getattr(r, "returncode", "?")), {}
    found = _find_winget_binary()
    if not found:
        return False, ("winget finished but the llama binary could "
                       "not be found afterwards."), {}
    bin_dir = Path(base) / "bin"
    dlls = 0
    try:
        bin_dir.mkdir(parents=True, exist_ok=True)
        dest = bin_dir / Path(found).name
        if Path(found).resolve() != dest.resolve():
            shutil.copy2(found, dest)
        # The DLLs beside the winget binary (V32): ggml.dll,
        # llama.dll, libomp.dll and friends. Matched by
        # basename only, into bin/ beside the binary.
        for dll in Path(found).parent.glob("*.dll"):
            try:
                if dll.resolve() != (bin_dir / dll.name).resolve():
                    shutil.copy2(dll, bin_dir / dll.name)
                dlls += 1
            except Exception:
                pass
    except Exception as e:
        return False, ("winget installed llama.cpp but the binary "
                       "could not be copied into bin/ (%s)."
                       % e.__class__.__name__), {}
    # V33: verify the copied binary ourselves — size, SHA-256,
    # and a real --version run — instead of trusting winget's
    # word for it. A binary that will not run here is a plain
    # failure (the installer then falls through to the release
    # ZIP), never a silent half-install.
    ok_v, reason_v, vdetail = _verify_winget_binary(dest, run=run)
    if not ok_v:
        return False, ("winget installed llama.cpp but the copied "
                       "runner %s. Wren still works — run the "
                       "installer again and pick GPT4All, or get a "
                       "runner by hand (see INSTALL-README.md, "
                       "'The runner')." % reason_v), {}
    published = None
    if opener is not None:
        published = _winget_published_hash(opener)
    verification = (
        "winget installed it, then Wren checked the copied binary "
        "itself: %d bytes, SHA-256 %s…, and it answered --version."
        % (vdetail["size_bytes"], (vdetail["sha256"] or "")[:12]))
    if published:
        verification += (" The winget package's published installer "
                         "hash is %s… (the hash of the installer "
                         "package, recorded, not claimed as a "
                         "binary match)." % published[:12])
    else:
        verification += (" The winget package's published installer "
                         "hash was not fetched (no network fetch "
                         "was asked for, or it could not be read) — "
                         "the checks above are what Wren verified.")
    if find_runner(base):
        info = {"verified": "winget", "tag": None,
                "source": "winget", "dlls": dlls,
                "size_bytes": vdetail["size_bytes"],
                "sha256": vdetail["sha256"],
                "verification": verification,
                "winget_installer_sha256": published}
        return True, ("Runner installed (llama.cpp, from winget): "
                      "%s." % dest), info
    return False, ("winget installed llama.cpp but Wren still "
                   "cannot find the runner."), {}


def _pick_cpu_zip(releases, arch="x64"):
    """The PINNED release with a Windows CPU ZIP asset for this
    machine's architecture — PINNED_WINDOWS_NIGHTLY_TAG (V32).
    Returns (download_url, size, sha256, tag) or None. The
    release marked latest does not always carry Windows
    packages, so walk the list. The ARM64 package
    (llama-b…-bin-win-cpu-arm64.zip, verified in the live
    release list, Nov 2026) is picked the same way as the
    x64 one — the arch is part of the name. The sha256 comes
    from the asset's API `digest` field when the API carried
    one, else None (the size check is the verification
    then). None means the pinned release is not in the list
    (the list is only the newest releases) — the caller then
    builds the pinned tag's URL by hand, so a newer,
    unverified nightly is never installed in its place."""
    suffix = "-bin-win-cpu-%s.zip" % arch
    for rel in releases or []:
        if rel.get("tag_name") != PINNED_WINDOWS_NIGHTLY_TAG:
            continue
        for asset in rel.get("assets", []) or []:
            name = asset.get("name", "")
            if (name.startswith(CPU_ZIP_PREFIX)
                    and name.endswith(suffix)):
                digest = asset.get("digest") or ""
                if isinstance(digest, str) and digest.startswith("sha256:"):
                    digest = digest.split(":", 1)[1].strip() or None
                else:
                    digest = None
                return (asset.get("browser_download_url"),
                        asset.get("size"), digest,
                        rel.get("tag_name") or "")
    return None


def _cpu_zip_hand_path():
    """The hand path for a CPU runner that did not install
    automatically — the same words everywhere, so every
    failure ends with what to do."""
    return ("Get one by hand: winget install llama.cpp, or a "
            "release ZIP from %s — put llama.exe (or "
            "llama-server.exe) in bin/." % GITHUB_RELEASES_PAGE)


def _install_runner_zip(base, opener=None, arch=None):
    """Windows path 2: the llama.cpp release ZIP (CPU build) from
    GitHub, extracted into bin/. The server binary AND its
    library files (.dll) are written out of the ZIP (V32):
    without the DLLs beside it the binary cannot start at all
    — the release ZIP ships ggml-base.dll, ggml.dll, the
    ggml-cpu-*.dll set, libomp.dll, llama.dll and friends, and
    the old code threw them all away. The ZIP is the fallback
    when winget is missing (old Windows 7/8/10) — and when the
    API list cannot be reached, or no longer carries the pinned
    nightly, the pinned tag's URL is built by hand instead of
    failing or installing a newer, unverified nightly.
    Returns (ok, message, info) — info is {"verified", "tag",
    "source", "dlls"} for a success, {} for a failure.
    ``arch`` is a test hook ("x64"/"arm64"); None detects it."""
    open_url = opener or urllib.request.urlopen
    arch = arch if arch is not None else cpu_arch()
    if arch is None:
        try:
            from tools import gen_slots
            if gen_slots.is_32bit_machine():
                return False, ("This is a 32-bit computer (or this "
                               "Python is 32-bit) — the runners Wren "
                               "installs are built for 64-bit "
                               "computers, so no runner can be "
                               "installed here. Wren itself still "
                               "works; it just cannot run a brain "
                               "model. If this computer is 64-bit, "
                               "install 64-bit Python 3.12 and run me "
                               "again; if the computer itself is "
                               "32-bit, no runner can run on it."), {}
        except Exception:
            pass
        return False, ("This computer's processor has no llama.cpp "
                       "release package — Wren runs on the CPU, and "
                       "the brain cannot run here. %s"
                       % _cpu_zip_hand_path()), {}
    releases = _github_releases(open_url)
    picked = None
    if releases is not None:
        picked = _pick_cpu_zip(releases, arch)
    if picked is None:
        # The API list could not be reached at all, or it no
        # longer carries the pinned nightly (the list is only
        # the newest releases). Either way, the pinned tag's
        # direct URL is the one to use — never a newer,
        # unverified nightly. The download then carries no
        # size or digest, so it counts as unverified (see
        # _finish_runner_install).
        picked = (_direct_asset_url(
            PINNED_WINDOWS_NIGHTLY_TAG,
            "llama-%s-bin-win-cpu-%s.zip"
            % (PINNED_WINDOWS_NIGHTLY_TAG, arch)),
            None, None, PINNED_WINDOWS_NIGHTLY_TAG)
    if not picked or not picked[0]:
        return False, ("Could not build the runner download URL. "
                       "Check the internet connection, then run "
                       "the installer again. %s"
                       % _cpu_zip_hand_path()), {}
    url, size, digest, tag = picked
    try:
        with open_with_timeout(open_url, url) as resp:
            data = resp.read()
    except Exception as e:
        return False, ("Could not download the llama.cpp package "
                       "(%s). Check the internet connection, then "
                       "run the installer again. %s"
                       % (e, _cpu_zip_hand_path())), {}
    if size and len(data) != size:
        return False, ("The llama.cpp package finished but is the "
                       "wrong size (%d bytes, expected %d) — it was "
                       "not installed. Run the installer again; if "
                       "it keeps happening, %s"
                       % (len(data), size,
                          _cpu_zip_hand_path().lower())), {}
    ok_hash, hash_err = _verify_sha256(data, digest, "llama.cpp package")
    if not ok_hash:
        return False, hash_err + " " + _cpu_zip_hand_path(), {}
    import io
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        return False, ("The llama.cpp package is not a readable "
                       "ZIP file — it was not installed. Run the "
                       "installer again; if it keeps happening, %s"
                       % _cpu_zip_hand_path().lower()), {}
    wanted = None
    for name in ZIP_BINARIES:  # llama-server.exe first, then llama.exe
        for member in zf.namelist():
            base_name = member.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            if base_name == name:
                wanted = member
                break
        if wanted:
            break
    if not wanted:
        return False, ("The llama.cpp package has no llama-server "
                       "or llama binary in it — it was not installed. "
                       "Run the installer again; if it keeps "
                       "happening, %s" % _cpu_zip_hand_path().lower()), {}
    bin_dir = Path(base) / "bin"
    try:
        bin_dir.mkdir(parents=True, exist_ok=True)
        dest = bin_dir / Path(wanted).name
        dest.write_bytes(zf.read(wanted))
        if os.name != "nt":
            os.chmod(dest, 0o755)
    except Exception as e:
        return False, ("Could not write the runner into bin/ (%s). "
                       "Check the disk is not full and the path is "
                       "not too long — or move Wren to a shorter "
                       "path and run the installer again."
                       % e.__class__.__name__), {}
    # The library files beside the binary (V32): without them
    # the binary cannot start. Matched by basename only, like
    # the binary — no path in the ZIP can escape bin/. A ZIP
    # with no .dll at all is allowed (a statically linked
    # build), and the count is recorded either way.
    dlls = 0
    try:
        for member in zf.namelist():
            base_name = member.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            if not base_name.lower().endswith(".dll"):
                continue
            (bin_dir / base_name).write_bytes(zf.read(member))
            dlls += 1
    except Exception:
        pass
    if find_runner(base):
        info = {"verified": bool(size and digest), "tag": tag,
                "source": "release-zip", "dlls": dlls}
        return True, ("Runner installed (llama.cpp, from the "
                      "release package): %s." % dest), info
    return False, ("The runner was written but Wren still cannot "
                   "find it. Run the installer again; if it keeps "
                   "happening, %s" % _cpu_zip_hand_path().lower()), {}


def _install_runner_source(base, run=None):
    """Linux/Mac path: the existing build script, run after the
    owner picked llama. Needs cmake and git; the script says so
    plainly when they are missing."""
    run = run or subprocess.run
    script = Path(base) / "tools" / "install_runner.sh"
    if not script.is_file():
        return False, ("tools/install_runner.sh is missing from "
                       "this copy — the runner cannot be built.")
    try:
        r = run(["bash", str(script)], cwd=str(base),
                capture_output=True, timeout=3600)
    except FileNotFoundError:
        return False, "bash could not be started."
    except Exception as e:
        return False, ("The runner build did not finish (%s)."
                       % e.__class__.__name__)
    if getattr(r, "returncode", 1) == 0 and find_runner(base):
        return True, ("Runner built: bin/llama-server.")
    out = ""
    try:
        out = (getattr(r, "stderr", b"") or b"").decode(
            "utf-8", "replace").strip().splitlines()
        out = out[-1] if out else ""
    except Exception:
        out = ""
    if "glibc" in out.lower() or "libstdc++" in out.lower():
        return False, ("The runner build did not work (%s) — this "
                       "looks like an old system library (glibc): "
                       "the runner needs newer libraries than this "
                       "machine has. Try GPT4All instead (run the "
                       "installer again and pick GPT4All), or build "
                       "the runner on a newer machine and copy "
                       "bin/llama-server over. Wren still works, it "
                       "just cannot run the brain until a runner "
                       "exists." % out)
    return False, ("The runner build did not work%s — Wren still "
                   "works, it just cannot run the brain until a "
                   "runner exists. Get one by hand: see "
                   "INSTALL-README.md, 'The runner'."
                   % (" (%s)" % out if out else ""))


def _smoke_test_runner(path, run=None):
    """Run the installed runner once with --version, right after
    install: a binary that cannot run here (old system
    libraries, a CPU without the instructions it needs) fails
    here, plainly, instead of failing later when the brain is
    first used. Returns (ok, reason) — reason is "" when ok.
    ``run`` is injectable for tests. Never raises."""
    run = run or subprocess.run
    try:
        r = run([str(path), "--version"], capture_output=True,
                timeout=60)
    except FileNotFoundError:
        return False, "the runner could not be started"
    except Exception as e:
        return False, ("the runner did not answer (%s)"
                       % e.__class__.__name__)
    if getattr(r, "returncode", 1) == 0:
        return True, ""
    tail = ""
    try:
        err = (getattr(r, "stderr", b"") or b"").decode(
            "utf-8", "replace").strip().splitlines()
        tail = err[-1] if err else ""
    except Exception:
        tail = ""
    if any(n in tail.lower() for n in (
            "libssl", "libgomp", "libcrypto",
            "cannot open shared object",
            "error while loading shared libraries")):
        # Linux: a shared library the runner was built against
        # is not on this computer — the raw tail names the
        # library but not the fix, and reinstalling the runner
        # downloads the same binary, still without it. This
        # branch comes first so a missing libstdc++ reads as
        # missing, not as "too old".
        return False, ("it will not run on this computer — a "
                       "system library it needs is missing (%s). "
                       "On Debian/Ubuntu install them with: sudo "
                       "apt install libgomp1 libssl3 — then try "
                       "again." % tail)
    if "glibc" in tail.lower() or "libstdc++" in tail.lower():
        return False, ("it will not run on this computer — the "
                       "system libraries are too old for it "
                       "(%s)" % tail)
    if "illegal instruction" in tail.lower():
        return False, ("it will not run on this computer — this "
                       "CPU does not have the instructions it "
                       "needs (%s)" % tail)
    return False, ("it will not run on this computer"
                   + (" (%s)" % tail if tail else ""))


def _starter_model_path(base):
    """The starter 1B model, when it is on disk and whole — the
    file the real load test uses. A damaged 1B is not a load
    test (it would fail for the file's sake, not the runner's),
    so it counts as no model. Returns a path or None. Never
    raises."""
    try:
        cand = Path(base) / "models" / MODEL_NAME
        if not cand.is_file():
            return None
        from tools import runner as _runner
        if _runner.check_model_file(cand) is not None:
            return None
        return str(cand)
    except Exception:
        return None


def _runner_version(path, run=None):
    """The runner's --version output (first line), or "" when it
    cannot be read. Never raises. llama-server prints its
    version to STDERR, not stdout (V33) — stdout is read first
    and stderr is the fallback."""
    run = run or subprocess.run
    try:
        r = run([str(path), "--version"], capture_output=True,
                timeout=60)
        text = (getattr(r, "stdout", b"") or b"").decode(
            "utf-8", "replace")
        if not text.strip():
            text = (getattr(r, "stderr", b"") or b"").decode(
                "utf-8", "replace")
        out = text.strip().splitlines()
        return out[0].strip() if out else ""
    except Exception:
        return ""


def _smoke_load_runner(path, model_path, run=None, device="cpu",
                       start_server_fn=None, stop_server_fn=None):
    """The real load test (V32): start the runner with the
    starter model at a small context and wait for it to answer
    /health, then stop it. --version only proves the binary
    starts; this proves it can actually load a model — the
    difference that matters, because the tester's binary
    started and then refused the model. Returns (ok, reason) —
    reason is "" when ok. ``start_server_fn`` /
    ``stop_server_fn`` are test hooks (defaults: the real
    tools.runner start/stop). Never raises."""
    try:
        from tools import runner as _runner
        start = start_server_fn or _runner.start_server
        stop = stop_server_fn or _runner.stop_server
        server = {"path": str(path),
                  "mode": _runner.server_mode_for_path(str(path)),
                  "kind": "gpu" if device == "gpu" else "cpu"}
        handle = start(str(model_path), 512, server=server,
                       device=device)
        if not handle.get("ok"):
            return False, (handle.get("error")
                           or "it could not start the starter model")
        try:
            if handle.get("server") != str(path):
                # A different runner took the model (the Vulkan
                # spare, or the CPU binary on a GPU failure): this
                # binary itself was NOT proven by the run.
                return False, ("it started, but a different runner "
                               "took the model (%s) — this binary "
                               "itself was not proven"
                               % handle.get("server"))
            if device == "gpu" and handle.get("device") != "gpu":
                # The GPU binary did not take the model: the
                # start fell back to the CPU, so the graphics
                # card runner itself is NOT proven by this run.
                return False, ("it started, but the model ended up "
                               "running on the CPU instead of the "
                               "graphics card (%s)"
                               % (handle.get("device_note")
                                  or "the graphics-card runner did "
                                  "not take the model"))
            return True, ""
        finally:
            try:
                stop(handle)
            except Exception:
                pass
    except Exception as e:
        return False, ("it could not be load-tested (%s)"
                       % e.__class__.__name__)


def _recorded_runner_build(base, path):
    """The recorded build for an already-installed runner
    (verified, tag, source), or (None, None, None) when there
    is no record for this exact binary. Never raises."""
    try:
        from tools import runner_choice as _rc
        rec = _rc.read_record(base)
        if rec and rec.get("runner_path") == str(path):
            return (rec.get("runner_verified"),
                    rec.get("runner_tag"),
                    rec.get("runner_source"))
    except Exception:
        pass
    return None, None, None


def install_runner(base, run=None, opener=None, is_windows=None):
    """Install the llama runner (called only after the owner
    picked it in the installer — the asking lives in
    install.py, step 6).

    Returns (ok, message) in plain words, never raises. A False
    result never stops the install — Wren still works, and the
    message says what to do by hand. ``is_windows`` is injectable
    for tests (defaults to os.name == "nt"); do not monkeypatch
    os.name instead — pathlib dispatches on it and breaks. The
    installed binary is smoke-tested (--version) before the
    install counts as done: a binary that cannot run here is a
    plain failure with the GPT4All remedy, never a silent
    half-install.
    """
    try:
        found = find_runner(base)
    except Exception:
        found = None
    if found:
        # "Already there" is not trusted any more (V32): a
        # runner carried over from an older version could be
        # the very binary that refuses models. Re-validate it
        # the same way a fresh install is validated — and when
        # it fails, fall through to a fresh install instead of
        # returning True on a broken runner.
        verified, tag, source = _recorded_runner_build(base, found)
        ok, msg = _finish_runner_install(
            base, "Runner already there: %s." % found, run,
            verified=verified, tag=tag, source=source)
        if ok:
            return True, msg
    win = os.name == "nt" if is_windows is None else is_windows
    if win:
        ok, msg, info = _install_runner_winget(base, run=run,
                                               opener=opener)
        if ok:
            return _finish_runner_install(
                base, msg, run, verified=info.get("verified"),
                tag=info.get("tag"), source=info.get("source"))
        winget_msg = msg
        ok, msg, info = _install_runner_zip(base, opener=opener)
        if ok:
            return _finish_runner_install(
                base, msg, run, verified=info.get("verified"),
                tag=info.get("tag"), source=info.get("source"))
        return False, ("The runner did not install automatically. "
                       "%s %s Get one by hand: winget install "
                       "llama.cpp, or a release ZIP from "
                       "https://github.com/ggml-org/llama.cpp/"
                       "releases — put llama.exe (or "
                       "llama-server.exe) in bin/."
                       % (winget_msg, msg))
    ok, msg = _install_runner_source(base, run=run)
    if ok:
        return _finish_runner_install(
            base, msg, run, verified=True, tag="v0.8.0",
            source="built-from-source")
    return False, ("The runner did not install automatically. %s"
                   % msg)


def _finish_runner_install(base, msg, run=None, verified=None,
                           tag=None, source=None):
    """The smoke test after a runner install — or after finding
    one already there (V32). The binary must prove it can
    actually LOAD a model, not just start: when the starter
    model is on disk and whole, the real load test runs (start
    the server with it, wait for /health, stop it). Otherwise
    the --version test runs — except for a download that was
    never verified (no size or digest from the release API):
    with no model to test it with, that install does NOT count,
    and the message says to get the starter model first or
    install by hand. The build is recorded in self/runner.json
    (version, tag, verified, real load) so a later run knows
    what it is looking at. Returns (True, msg) when it runs,
    (False, plain message) when it does not — with the GPT4All
    remedy, because a runner that cannot run here is exactly
    what GPT4All is for. Never raises."""
    found = find_runner(base)
    if not found:
        return False, ("The runner was installed but Wren still "
                       "cannot find it. Run the installer again; if "
                       "it keeps happening, %s"
                       % _cpu_zip_hand_path().lower())
    model = _starter_model_path(base)
    real_load = False
    if model:
        ok, reason = _smoke_load_runner(found, model, run=run)
        if not ok:
            return False, ("The llama runner was installed but %s. "
                           "Run the installer again and pick GPT4All "
                           "instead — or get a runner by hand: see "
                           "INSTALL-README.md, 'The runner'."
                           % reason)
        real_load = True
    else:
        if verified is False:
            return False, ("The llama runner was downloaded but its "
                           "download was never verified (no size or "
                           "checksum from the release), and there is "
                           "no model here to test it with — so it "
                           "does not count as installed. Download "
                           "the starter model first (it is the 4B "
                           "model, about 2.71 GB), then run the "
                           "installer again — or get a runner by "
                           "hand: see INSTALL-README.md, 'The "
                           "runner'.")
        ok, reason = _smoke_test_runner(found, run=run)
        if not ok:
            return False, ("The llama runner was installed but %s. "
                           "This usually means the system libraries "
                           "are too old for it (an old Linux), or the "
                           "CPU does not have the instructions it "
                           "needs. Run the installer again and pick "
                           "GPT4All instead — or get a runner by "
                           "hand: see INSTALL-README.md, 'The "
                           "runner'." % reason)
    try:
        from tools import runner_choice as _rc
        _rc.record_runner_build(
            base, found,
            version=_runner_version(found, run=run), tag=tag,
            verified=verified, real_load=real_load, source=source)
    except Exception:
        pass
    if real_load:
        return True, (msg + " It was tested by loading the starter "
                      "model, and it worked.")
    return True, msg


def find_gpu_runner(base):
    """The graphics-card runner binary (bin/gpu/), or None.
    Same order as tools/gpu.find_gpu_server. Never raises."""
    try:
        from tools import gpu as _gpu
        found = _gpu.find_gpu_server(base)
        return found.get("path") if found else None
    except Exception:
        return None


def find_gpu_spare(base):
    """The Vulkan backup runner binary (bin/gpu-vulkan/), or
    None. Same order as tools/gpu.find_gpu_server with
    backend="vulkan". Never raises."""
    try:
        from tools import gpu as _gpu
        found = _gpu.find_gpu_server(base, backend="vulkan")
        return found.get("path") if found else None
    except Exception:
        return None


def install_gpu_spare(base, is_windows=None, opener=None,
                      releases=None, arch=None, run=None):
    """Install the Vulkan backup runner into bin/gpu-vulkan/
    (called only after the owner picked it — the asking lives
    in install.py, step 6b, or the `gpu install` command, and
    only for a CUDA primary: the spare is what a future card
    the CUDA build cannot load falls back to, before the CPU
    — tools/runner.py tries it when the CUDA binary cannot
    start). Windows: the Vulkan release ZIP from GitHub
    (about 40 MB). Linux: the matching release tarball.
    macOS: no separate package — Metal is the path there, so
    there is no spare to install. The binary lands in
    bin/gpu-vulkan/ (never bin/gpu/), so the picked runner is
    untouched. The installed binary is smoke-tested
    (--version) before the install counts as done. Returns
    (ok, message) in plain words, never raises. ``releases`` /
    ``opener`` / ``arch`` are test hooks; ``run`` is a test
    hook for the smoke test."""
    try:
        from tools import gpu as _gpu
        if find_gpu_spare(base):
            # "Already there" is not trusted any more (V32):
            # re-validate it, and install fresh when it fails.
            ok, msg = _finish_gpu_install(
                base, "Vulkan backup runner already there: %s."
                % find_gpu_spare(base), run, device="gpu",
                find_fn=find_gpu_spare,
                still=("Wren runs on the CUDA runner, and falls "
                       "back to the CPU if a future card cannot "
                       "use it — run the installer again, or run: "
                       "gpu install."))
            if ok:
                return True, msg
        win = os.name == "nt" if is_windows is None else is_windows
        if sys.platform == "darwin":
            return False, ("This Mac's graphics card already runs "
                           "on Metal — there is no Vulkan backup "
                           "runner to install.")
        if not _gpu.needs_gpu_package("vulkan", is_mac=False):
            return False, ("No Vulkan backup runner is needed on "
                           "this machine.")
        arch, arch_err = _check_gpu_arch(arch)
        if arch_err:
            return False, arch_err
        open_url = opener or urllib.request.urlopen
        picked, pick_err = _pick_gpu_package(
            open_url, "vulkan", win, arch, releases, "gpu-vulkan")
        if pick_err:
            return False, pick_err
        url, size, name, digest, _cudart = picked
        if not enough_disk(base, size or 0):
            return False, ("Not enough free disk space for the "
                           "Vulkan backup runner (about 40 MB) — "
                           "it is skipped. Wren runs on the CUDA "
                           "runner, and falls back to the CPU if a "
                           "future card cannot use it.")
        data, dl_err = _download_gpu_package(
            open_url, url, size, "Vulkan backup package", "gpu-vulkan",
            "vulkan", expected_sha256=digest)
        if dl_err:
            return False, dl_err
        ok, msg = _extract_gpu_package(data, win, base,
                                       dest_dir="gpu-vulkan")
        if not ok:
            return False, msg
        spare = find_gpu_spare(base)
        if not spare:
            return False, ("The Vulkan backup runner was installed "
                           "but Wren still cannot find it. Run the "
                           "installer again, or run: gpu install.")
        ok, msg = _finish_gpu_install(
            base, ("Vulkan backup runner installed: %s. If a "
                   "future card cannot use the CUDA runner, Wren "
                   "tries this one next, before the CPU." % spare),
            run, device="gpu", verified=bool(size and digest),
            find_fn=find_gpu_spare,
            still=("Wren runs on the CUDA runner, and falls back "
                   "to the CPU if a future card cannot use it — "
                   "run the installer again, or run: gpu install."))
        if not ok:
            return False, msg
        return True, msg
    except Exception as e:
        return False, ("The Vulkan backup runner could not be "
                       "installed (%s). Wren runs on the CPU, and "
                       "the CUDA runner is untouched — run the "
                       "installer again, or run: gpu install."
                       % e.__class__.__name__)


def _pick_gpu_zip(releases, backend, is_windows, arch="x64"):
    """The graphics-card package for this machine, from the
    releases list: (url, size, name, digest, cudart), where
    ``cudart`` is the CUDA runtime companion (url, size,
    name, digest) or None — see tools/gpu.gpu_release_asset.
    Returns None when no release carries the package."""
    try:
        from tools import gpu as _gpu
        return _gpu.gpu_release_asset(releases, backend, is_windows,
                                      arch)
    except Exception:
        return None


def _gpu_hand_path(backend, dest_dir):
    """The hand path for a graphics-card runner that did not
    install automatically — the same words everywhere, so every
    failure ends with what to do."""
    return ("Get it by hand: a %s release package from %s — put "
            "llama-server.exe (Windows) or llama-server (Linux) "
            "in bin/%s/." % (backend, GITHUB_RELEASES_PAGE, dest_dir))


def _gpu_fallback_asset_names(tag, backend, is_windows, arch):
    """The release-asset names to try by hand when the API list
    is down: (server_name, cudart_name_or_None). The names are
    the stable ones from the live release list (Nov 2026):
    the plain server package carries the binary, the cudart
    companion carries the runtime DLLs/.so files — the two
    are DIFFERENT files, and the cudart one alone installs
    nothing that can run. Windows cudart has no build number
    in its name; Linux cudart carries the tag. A name that no
    longer exists just fails the download plainly — the ZIP /
    tarball check refuses a wrong file, so a stale name can
    never install the wrong thing."""
    if backend == "cuda":
        if is_windows:
            return ("llama-%s-bin-win-cuda-12.4-%s.zip" % (tag, arch),
                    "cudart-llama-bin-win-cuda-12.4-%s.zip" % arch)
        return ("llama-%s-bin-ubuntu-cuda-12.8-%s.tar.gz" % (tag, arch),
                "cudart-llama-%s-bin-ubuntu-cuda-12.8-%s.tar.gz"
                % (tag, arch))
    if is_windows:
        return "llama-%s-bin-win-vulkan-%s.zip" % (tag, arch), None
    return "llama-%s-bin-ubuntu-vulkan-%s.tar.gz" % (tag, arch), None


def _gpu_fallback_asset_name(tag, backend, is_windows, arch):
    """The server package name to try by hand (see
    _gpu_fallback_asset_names for the companion). Kept for
    callers that only need the server name."""
    return _gpu_fallback_asset_names(tag, backend, is_windows, arch)[0]


def _pick_gpu_package(open_url, backend, is_windows, arch,
                      releases, dest_dir):
    """(url, size, name, digest, cudart) for the graphics-card
    package, or (None, failure message). ``cudart`` is the CUDA
    runtime companion (url, size, name, digest) or None. The
    API list first; when it cannot be reached, the current
    nightly tag (from v1.0.0's nightly-tag.txt, on github.com)
    builds the URLs by hand, so one down endpoint
    (api.github.com) is not a single point of failure. Never
    raises."""
    if releases is None:
        releases = _github_releases(open_url)
    if releases is not None:
        picked = _pick_gpu_zip(releases, backend, is_windows, arch)
        if picked and picked[0]:
            return picked, None
        return None, ("No llama.cpp release with a %s package for "
                      "this machine was found. %s"
                      % (backend, _gpu_hand_path(backend, dest_dir)))
    # The API list could not be reached: build the URLs by hand
    # from the PINNED tag (V32) — never the live nightly tag, so
    # a newer, unverified nightly is never installed in its
    # place. The download then carries no size or digest.
    name, cudart_name = _gpu_fallback_asset_names(
        PINNED_WINDOWS_NIGHTLY_TAG, backend, is_windows, arch)
    cudart = None
    if cudart_name:
        cudart = (_direct_asset_url(PINNED_WINDOWS_NIGHTLY_TAG,
                                    cudart_name), None,
                  cudart_name, None)
    return (_direct_asset_url(PINNED_WINDOWS_NIGHTLY_TAG, name),
            None, name, None, cudart), None


def _check_gpu_arch(arch=None):
    """The release-package arch for a graphics-card install, or
    (None, failure message) when there is none (32-bit, or an
    arch llama.cpp does not ship). ``arch`` is a test hook.
    Never raises."""
    arch = arch if arch is not None else cpu_arch()
    if arch is not None:
        return arch, None
    try:
        from tools import gen_slots
        if gen_slots.is_32bit_machine():
            return None, ("This is a 32-bit computer (or this "
                          "Python is 32-bit) — the graphics-card "
                          "runner is 64-bit only, so it cannot be "
                          "installed here. Wren runs on the CPU.")
    except Exception:
        pass
    return None, ("This computer's processor has no llama.cpp "
                  "release package — Wren runs on the CPU, and the "
                  "graphics card cannot be used. %s"
                  % _gpu_hand_path("cuda", "gpu"))


def _download_gpu_package(open_url, url, size, label, dest_dir,
                          backend, expected_sha256=None):
    """Download one graphics-card package. Returns (data, None)
    or (None, failure message) in plain words, with the hand
    path. The bytes are size-checked, and hash-checked when
    the release API published a digest. Never raises."""
    try:
        with open_with_timeout(open_url, url) as resp:
            data = resp.read()
    except Exception as e:
        return None, ("Could not download the %s (%s). Check the "
                      "internet connection, then run the installer "
                      "again. %s"
                      % (label, e, _gpu_hand_path(backend, dest_dir)))
    if size and len(data) != size:
        return None, ("The %s finished but is the wrong size (%d "
                      "bytes, expected %d) — it was not installed. "
                      "Run the installer again; if it keeps "
                      "happening, %s"
                      % (label, len(data), size,
                         _gpu_hand_path(backend, dest_dir).lower()))
    ok_hash, hash_err = _verify_sha256(data, expected_sha256, label)
    if not ok_hash:
        return None, (hash_err + " "
                      + _gpu_hand_path(backend, dest_dir).lower())
    return data, None


def _extract_gpu_libraries(companion_data, is_windows, bin_dir):
    """Write the shared libraries out of a CUDA runtime
    companion package into ``bin_dir`` (the same folder the
    server binary went into). Only library files, by basename
    — *.dll on Windows, *.so* on Linux — so no path in the
    package can escape, and nothing executable is ever taken
    from the companion. Returns how many libraries were
    written. Raises on a package that cannot be read (the
    caller turns that into a plain failure)."""
    import io
    count = 0
    if is_windows:
        zf = zipfile.ZipFile(io.BytesIO(companion_data))
        for member in zf.namelist():
            base_name = member.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            if not base_name.lower().endswith(".dll"):
                continue
            (Path(bin_dir) / base_name).write_bytes(zf.read(member))
            count += 1
    else:
        import tarfile
        tf = tarfile.open(fileobj=io.BytesIO(companion_data), mode="r:*")
        for member in tf.getmembers():
            if not member.isfile():
                continue
            base_name = member.name.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            low = base_name.lower()
            if not (low.endswith(".so") or ".so." in low):
                continue
            f = tf.extractfile(member)
            if f is None:
                continue
            dest = Path(bin_dir) / base_name
            dest.write_bytes(f.read())
            os.chmod(dest, 0o755)
            count += 1
    return count


def _extract_gpu_package(data, is_windows, base, opener=None,
                         dest_dir="gpu", companion_data=None):
    """Write only the server binary out of a downloaded
    graphics-card package into bin/<dest_dir>/ (bin/gpu/ for
    the picked runner, bin/gpu-vulkan/ for the Vulkan spare).
    Windows is a ZIP (same binary names as the CPU ZIP);
    Linux is a tarball. Only the binary is ever written —
    nothing else the package carries is trusted, and members
    are matched by basename only, so no path in the package
    can escape bin/<dest_dir>/.

    ``companion_data`` is the CUDA runtime companion
    (the `cudart-` package): it holds only shared libraries,
    so only *.dll (Windows) / *.so* (Linux) members are
    written out of it, by basename, into the same folder —
    the server binary cannot start without them on a machine
    with only the NVIDIA driver. A companion with no library
    in it is a failure, not a silent skip: the release layout
    changed, and installing a binary that cannot start would
    be worse than saying so. Returns (ok, message).
    Never raises."""
    import io
    bin_dir = Path(base) / "bin" / dest_dir
    try:
        if is_windows:
            zf = zipfile.ZipFile(io.BytesIO(data))
            wanted = None
            for name in ZIP_BINARIES:
                for member in zf.namelist():
                    base_name = member.replace(
                        "\\", "/").rstrip("/").rsplit("/", 1)[-1]
                    if base_name == name:
                        wanted = member
                        break
                if wanted:
                    break
            if not wanted:
                return False, ("The graphics-card package has no "
                               "llama-server or llama binary in it "
                               "— it was not installed. Run the "
                               "installer again; if it keeps "
                               "happening, %s"
                               % _gpu_hand_path("vulkan", dest_dir)
                               .lower())
            payload = zf.read(wanted)
            dest_name = Path(wanted).name
        else:
            import tarfile
            tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
            wanted = None
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base_name = member.name.replace(
                    "\\", "/").rstrip("/").rsplit("/", 1)[-1]
                if base_name in ("llama-server", "llama"):
                    wanted = member
                    break
            if not wanted:
                return False, ("The graphics-card package has no "
                               "llama-server binary in it — it was "
                               "not installed. Run the installer "
                               "again; if it keeps happening, %s"
                               % _gpu_hand_path("vulkan", dest_dir)
                               .lower())
            f = tf.extractfile(wanted)
            if f is None:
                return False, ("The graphics-card package could "
                               "not be read — it was not installed. "
                               "Run the installer again; if it keeps "
                               "happening, %s"
                               % _gpu_hand_path("vulkan", dest_dir)
                               .lower())
            payload = f.read()
            dest_name = "llama-server"
        bin_dir.mkdir(parents=True, exist_ok=True)
        dest = bin_dir / dest_name
        dest.write_bytes(payload)
        if os.name != "nt":
            os.chmod(dest, 0o755)
        # The library files the package itself carries (V32):
        # the server package ships the ggml/llama DLLs (or .so
        # files) beside the binary, and the old code threw them
        # away — the binary could not start without them.
        # Matched by basename only, like the binary. A package
        # with no libraries in it is allowed here (a static
        # build); the companion, when given, is still required
        # to carry libraries (see below).
        pkg_libs = 0
        try:
            if is_windows:
                for member in zf.namelist():
                    base_name = member.replace(
                        "\\", "/").rstrip("/").rsplit("/", 1)[-1]
                    if not base_name.lower().endswith(".dll"):
                        continue
                    (bin_dir / base_name).write_bytes(zf.read(member))
                    pkg_libs += 1
            else:
                for member in tf.getmembers():
                    if not member.isfile():
                        continue
                    base_name = member.name.replace(
                        "\\", "/").rstrip("/").rsplit("/", 1)[-1]
                    low = base_name.lower()
                    if not (low.endswith(".so") or ".so." in low):
                        continue
                    f = tf.extractfile(member)
                    if f is None:
                        continue
                    dest_lib = bin_dir / base_name
                    dest_lib.write_bytes(f.read())
                    os.chmod(dest_lib, 0o755)
                    pkg_libs += 1
        except Exception:
            pass
        libs = 0
        if companion_data is not None:
            libs = _extract_gpu_libraries(
                companion_data, is_windows, bin_dir)
            if libs == 0:
                return False, ("The CUDA runtime package has no "
                               "libraries in it — it was not "
                               "installed, and neither was the "
                               "runner. Run the installer again; if "
                               "it keeps happening, %s"
                               % _gpu_hand_path("cuda", dest_dir)
                               .lower())
        from tools import runner as _runner
        if _runner.is_runnable_file(dest):
            total = pkg_libs + libs
            if libs:
                return True, ("Graphics-card runner installed: %s "
                              "(plus %d library files, %d of them "
                              "CUDA runtime libraries)."
                              % (dest, total, libs))
            if total:
                return True, ("Graphics-card runner installed: %s "
                              "(plus %d library files)."
                              % (dest, total))
            return True, ("Graphics-card runner installed: %s."
                          % dest)
        return False, ("The runner was written but Wren still "
                       "cannot find it. Run the installer again; if "
                       "it keeps happening, %s"
                       % _gpu_hand_path("vulkan", "gpu").lower())
    except Exception as e:
        return False, ("The graphics-card package could not be "
                       "installed (%s). Check the disk is not full "
                       "and the path is not too long — or move Wren "
                       "to a shorter path and run the installer "
                       "again." % e.__class__.__name__)


def _finish_gpu_install(base, msg, run=None, device="gpu",
                        verified=None, find_fn=None, still=None):
    """The smoke test after a graphics-card runner install — or
    after finding one already there (V32). Same rule as the CPU
    runner: when the starter model is on disk and whole, the
    real load test runs, on the graphics card (``device`` is
    "gpu" for the main runner, and for the Vulkan spare too —
    the Vulkan binary takes the model with -ngl 999 the same
    way); otherwise the --version test runs — except for a
    download that was never verified, which does not count
    without a model to test it with. ``still`` is the plain
    sentence for what still works when the runner fails (the
    CPU for the main runner, the CUDA runner for the Vulkan
    spare). Returns (True, msg) when it runs, (False, plain
    message) when it does not — the CPU path still works, and
    the choice is NOT recorded as installed, so the brain never
    tries a binary that cannot start. Never raises."""
    find = find_fn or find_gpu_runner
    still = still or ("Wren still runs on the CPU, exactly as "
                      "before — run the installer again, or run: "
                      "gpu install.")
    found = find(base)
    if not found:
        return False, ("The graphics-card runner was installed but "
                       "Wren still cannot find it. Run the installer "
                       "again; if it keeps happening, %s"
                       % _gpu_hand_path("cuda", "gpu").lower())
    model = _starter_model_path(base)
    if model:
        ok, reason = _smoke_load_runner(found, model, run=run,
                                        device=device)
        if not ok:
            return False, ("The graphics-card runner was installed "
                           "but %s. %s" % (reason, still))
        return True, (msg + " It was tested by loading the starter "
                      "model on the graphics card, and it worked.")
    if verified is False:
        return False, ("The graphics-card runner was downloaded but "
                       "its download was never verified (no size or "
                       "checksum from the release), and there is no "
                       "model here to test it with — so it does not "
                       "count as installed. Download the starter "
                       "model first, then run the installer again — "
                       "or run: gpu install.")
    ok, reason = _smoke_test_runner(found, run=run)
    if ok:
        return True, msg
    return False, ("The graphics-card runner was installed but %s. "
                   "%s" % (reason, still))


def install_gpu_runner(base, backend=None, is_windows=None,
                       opener=None, releases=None, arch=None,
                       run=None):
    """Install the graphics-card llama-server build (called
    only after the owner picked it — the asking lives in
    install.py, step 6b, or the `gpu install` command).

    Windows: the CUDA or Vulkan release ZIP from GitHub
    (CUDA is TWO files — the server ZIP plus the cudart
    runtime companion, about 710 MB together; Vulkan ~40 MB).
    Linux: the matching release tarballs. macOS: no separate
    package — the macOS build already uses Metal, so there is
    nothing to download; the choice is recorded and the install
    counts as done. The binary lands in bin/gpu/ (never bin/),
    so the CPU binary is untouched, and the choice is written
    to self/gpu.json. The installed binary is smoke-tested
    (--version) before the install counts as done. Returns
    (ok, message) in plain words, never raises. ``releases``
    is a test hook (a releases list in the GitHub API shape);
    ``opener`` is a test hook for the download; ``arch`` is a
    test hook ("x64"/"arm64"); ``run`` is a test hook for the
    smoke test.
    """
    try:
        from tools import gpu as _gpu
        if find_gpu_runner(base):
            # "Already there" is not trusted any more (V32):
            # re-validate it, and install fresh when it fails.
            ok, msg = _finish_gpu_install(
                base, "Graphics-card runner already there: %s."
                % find_gpu_runner(base), run, device="gpu")
            if ok:
                return True, msg
        win = os.name == "nt" if is_windows is None else is_windows
        is_mac = (sys.platform == "darwin")
        if backend is None:
            info = _gpu.detect_gpu()
            backend = info.get("backend")
        if not backend:
            return False, ("No usable graphics card was found on "
                           "this machine, so there is no "
                           "graphics-card runner to install. Wren "
                           "runs on the CPU, exactly as before.")
        if is_mac or backend == "metal":
            ok, err = _gpu.write_choice(
                base, True, "metal",
                how="macOS build already uses Metal")
            if ok:
                return True, ("This Mac's graphics card is already "
                              "used by the regular runner (Metal) — "
                              "nothing extra to download.")
            return False, err
        if not _gpu.needs_gpu_package(backend, is_mac=False):
            return False, ("That graphics card (%s) needs no "
                           "separate runner package." % backend)
        arch, arch_err = _check_gpu_arch(arch)
        if arch_err:
            return False, arch_err
        open_url = opener or urllib.request.urlopen
        picked, pick_err = _pick_gpu_package(
            open_url, backend, win, arch, releases, "gpu")
        if pick_err:
            return False, pick_err
        url, size, name, digest, cudart = picked
        if size is None or (cudart is not None and cudart[1] is None):
            # The release list could not be reached, so the
            # download carries no size: there is no way to check
            # there is room for it, and an unknown multi-hundred
            # MB download must not start blind. The old code
            # counted an unknown size as 0, so the disk check
            # always passed.
            return False, ("The graphics-card runner could not be "
                           "installed — its download size is unknown "
                           "(the release list could not be reached), "
                           "so there is no way to check there is room "
                           "for it. Wren runs on the CPU — try again "
                           "later, or run: gpu install.")
        need = size + (cudart[1] if cudart else 0)
        if not enough_disk(base, need):
            return False, ("Not enough free disk space for the "
                           "graphics-card runner (about %d MB) — "
                           "Wren runs on the CPU. Free some space "
                           "and run the installer again, or run: "
                           "gpu install."
                           % (need // (1024 * 1024)))
        data, dl_err = _download_gpu_package(
            open_url, url, size, "graphics-card package", "gpu",
            backend, expected_sha256=digest)
        if dl_err:
            return False, dl_err
        companion_data = None
        if cudart:
            c_url, c_size, c_name, c_digest = cudart
            companion_data, dl_err = _download_gpu_package(
                open_url, c_url, c_size, "CUDA runtime package",
                "gpu", backend, expected_sha256=c_digest)
            if dl_err:
                return False, dl_err
        ok, msg = _extract_gpu_package(
            data, win, base, companion_data=companion_data)
        if not ok:
            return False, msg
        ok, msg = _finish_gpu_install(
            base, msg, run=run, device="gpu",
            verified=bool(size and digest))
        if not ok:
            return False, msg
        _gpu.write_choice(base, True, backend,
                          how="installed by the installer")
        return True, msg
    except Exception as e:
        return False, ("The graphics-card runner could not be "
                       "installed (%s). Wren runs on the CPU — run "
                       "the installer again, or run: gpu install."
                       % e.__class__.__name__)


def find_gpt4all(python=None, run=None):
    """True when the GPT4All package imports under ``python``
    (the venv python the installer uses, else this one).
    ``run`` is injectable for tests. Never raises."""
    py = python or sys.executable
    run = run or subprocess.run
    try:
        r = run([str(py), "-c", "import gpt4all"],
                capture_output=True, timeout=120)
    except Exception:
        return False
    return getattr(r, "returncode", 1) == 0


GPT4ALL_PACKAGE = "gpt4all==2.8.2"

# The official GPT4All 2.8.2 wheels, pinned by SHA-256 (V33).
# Verified 2026-11-17 from the PyPI JSON API
# (https://pypi.org/pypi/gpt4all/2.8.2/json) — the hashes below
# are the ones PyPI published, not guesses. The wheel is
# py3-none (the same file installs on Python 3.12 and 3.13),
# so one entry per platform is enough: (filename, download
# URL, size in bytes, sha256). Only the dependencies (requests,
# tqdm) still come from the index; the gpt4all wheel itself is
# downloaded, size- and hash-checked, and only then installed.
GPT4ALL_WHEELS = {
    "win_amd64": (
        "gpt4all-2.8.2-py3-none-win_amd64.whl",
        "https://files.pythonhosted.org/packages/04/92/"
        "dd9dd077f0fc61218e4116a7154958eff36f06893506ad3290802218b1c9/"
        "gpt4all-2.8.2-py3-none-win_amd64.whl",
        119593619,
        "a164674943df732808266e5bf63332fadef95eac802c201b47c7b378e5bd9f45"),
    "manylinux_x86_64": (
        "gpt4all-2.8.2-py3-none-manylinux1_x86_64.whl",
        "https://files.pythonhosted.org/packages/93/60/"
        "ef1efd83c5757a69e8ed842b8a12b091e94a9bb2ceacc8b6e1c2e6487a77/"
        "gpt4all-2.8.2-py3-none-manylinux1_x86_64.whl",
        121614072,
        "c61e977afa72475c076211fd9b59a88334fc0062615be8c2f7716363a21fbafa"),
    "macos": (
        "gpt4all-2.8.2-py3-none-macosx_10_15_universal2.whl",
        "https://files.pythonhosted.org/packages/19/92/"
        "bad46a9bc5b993727045d09ce35e2dcc3939be02f47acfc99b2be0d33b33/"
        "gpt4all-2.8.2-py3-none-macosx_10_15_universal2.whl",
        6622150,
        "41d6de60fe1f9c9a29bcbb585c5eb39083893cf00db0b836de1f2d88e2fbbb17"),
}


def _gpt4all_pinned_wheel(wheel_spec=None):
    """(filename, url, size, sha256) for this machine, or None
    when no pinned wheel exists for it (ARM Linux, 32-bit, or
    anything else PyPI ships no wheel for). ``wheel_spec`` is
    a test hook (a full 4-tuple, used as-is). Never raises."""
    if wheel_spec is not None:
        return wheel_spec
    try:
        if sys.platform == "win32":
            return GPT4ALL_WHEELS["win_amd64"]
        if sys.platform == "darwin":
            return GPT4ALL_WHEELS["macos"]
        machine = (platform.machine() or "").lower()
        if machine in ("amd64", "x86_64"):
            return GPT4ALL_WHEELS["manylinux_x86_64"]
        return None
    except Exception:
        return None


def _fetch_verified_wheel(open_url, spec, dest_dir):
    """Download one pinned wheel and check it: the size must
    match, and the SHA-256 must match the pinned hash.
    Returns (path, error) — path is the verified wheel file,
    error is None when ok, "download" when it could not be
    fetched (no network — the caller falls back to a plain
    pip install and says so), or "mismatch" when the size or
    hash does not match (the file is refused and deleted, and
    the caller must NOT fall back to an unchecked install of
    the same package). Never raises."""
    filename, url, size, sha256 = spec
    dest = Path(dest_dir) / filename
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "Wren-installer"})
        resp = open_with_timeout(open_url, req)
    except Exception:
        return None, "download"
    h = hashlib.sha256()
    done = 0
    try:
        with open(dest, "wb") as f:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
    except Exception:
        try:
            dest.unlink()
        except Exception:
            pass
        return None, "download"
    finally:
        try:
            resp.close()
        except Exception:
            pass
    if done != size or h.hexdigest().lower() != sha256.lower():
        try:
            dest.unlink()
        except Exception:
            pass
        return None, "mismatch"
    return str(dest), None


def _smoke_load_gpt4all(py, model_path, run=None):
    """Load the starter model through GPT4All once, in a
    subprocess (V32): a native crash is observable, not fatal —
    it fails this test instead of taking Wren down later. The
    model answers one short prompt. Returns (ok, reason) —
    reason is "" when ok. ``run`` is a test hook. Never
    raises."""
    run = run or subprocess.run
    try:
        script = (
            "import sys; "
            "from gpt4all import GPT4All; "
            "m = GPT4All(%s); "
            "t = m.generate('Say hi.', max_tokens=8); "
            "print('GPT4ALL_SMOKE_OK' if (t or '').strip() "
            "else 'GPT4ALL_SMOKE_EMPTY')"
            % json.dumps(str(model_path)))
        r = run([str(py), "-c", script], capture_output=True,
                timeout=600)
        out = (getattr(r, "stdout", b"") or b"").decode(
            "utf-8", "replace")
        if getattr(r, "returncode", 1) == 0 and "GPT4ALL_SMOKE_OK" in out:
            return True, ""
        tail = ""
        try:
            err = (getattr(r, "stderr", b"") or b"").decode(
                "utf-8", "replace").strip().splitlines()
            tail = err[-1] if err else ""
        except Exception:
            tail = ""
        return False, ("it could not load the starter model"
                       + (" (%s)" % tail if tail else ""))
    except Exception as e:
        return False, ("the load test did not finish (%s)"
                       % e.__class__.__name__)


def install_gpt4all(base, python=None, run=None, opener=None,
                    wheel_spec=None):
    """Install the GPT4All runner (called only after the owner
    picked it in the installer — the asking lives in
    install.py, step 6).

    pip-installs gpt4all 2.8.2 into the venv python — the
    version Neuro Sentin PC's 3-strategy fix was proven
    against — then verifies it imports. The wheel itself is
    pinned by SHA-256 (V33, GPT4ALL_WHEELS): it is downloaded,
    size- and hash-checked, and only then installed from the
    local file. A download whose hash does not match is
    refused outright — never installed unchecked. When the
    official wheel cannot be fetched at all (no network) or
    there is no pinned wheel for this machine, pip installs
    from the index as before, and the message says plainly
    that no checksum check happened. Returns (ok, message)
    in plain words, never raises. A False result never stops
    the install — Wren still works, and the message says what
    to do by hand. ``python`` / ``run`` / ``opener`` /
    ``wheel_spec`` are injectable for tests."""
    py = python or sys.executable
    run = run or subprocess.run
    try:
        from tools import gen_slots
        if gen_slots.is_32bit_machine():
            return False, ("This is a 32-bit computer (or this "
                           "Python is 32-bit) — GPT4All only ships "
                           "64-bit packages, so it cannot be "
                           "installed here. Wren itself still works; "
                           "it just cannot run a brain model. If this "
                           "computer is 64-bit, install 64-bit "
                           "Python 3.12 and run me again; if the "
                           "computer itself is 32-bit, no runner can "
                           "run on it.")
    except Exception:
        pass
    if find_gpt4all(python=py, run=run):
        # "Already installed" is not trusted any more (V32):
        # when the starter model is here, prove GPT4All can
        # actually load it — a native library that cannot load
        # a model is a plain failure, not a silent install.
        model = _starter_model_path(base)
        if model:
            ok, reason = _smoke_load_gpt4all(py, model, run=run)
            if not ok:
                return False, ("GPT4All is installed but %s. Wren "
                               "still works — the llama runner is "
                               "the alternative (run the installer "
                               "again and pick llama), or reinstall "
                               "GPT4All by hand with: %s -m pip "
                               "install %s"
                               % (reason, py, GPT4ALL_PACKAGE))
            return True, ("GPT4All is already installed, and it "
                          "was tested by loading the starter model.")
        return True, "GPT4All is already installed."
    # The install command: the hash-checked wheel file when it
    # can be fetched and verified, else the plain package name
    # (and the message then says no checksum check happened).
    install_cmd = [str(py), "-m", "pip", "install", GPT4ALL_PACKAGE]
    hash_checked = False
    wheel_fetch_error = ""
    tmpdir = None
    spec = _gpt4all_pinned_wheel(wheel_spec)
    if spec is not None:
        if not enough_disk(base, spec[2]):
            return False, ("Not enough free disk space to install "
                           "GPT4All (the download is about %d MB) — "
                           "it is skipped. Wren still works — free "
                           "some space and run the installer again, "
                           "or get it by hand with: %s -m pip "
                           "install %s"
                           % (spec[2] // (1024 * 1024), py,
                              GPT4ALL_PACKAGE))
        try:
            tmpdir = tempfile.mkdtemp(prefix="wren-gpt4all-")
            open_url = opener or urllib.request.urlopen
            wheel_path, dl_err = _fetch_verified_wheel(
                open_url, spec, tmpdir)
            if dl_err == "mismatch":
                # The refused wheel is deleted by the fetch, but
                # this return skips the pip-run finally below —
                # the temp dir itself must go here, or one empty
                # temp dir is left behind per mismatch.
                if tmpdir:
                    try:
                        shutil.rmtree(tmpdir, ignore_errors=True)
                    except Exception:
                        pass
                    tmpdir = None
                return False, ("The GPT4All download did not match "
                               "its official checksum, so it was not "
                               "installed — the file may be damaged "
                               "or tampered with. Wren still works — "
                               "get it by hand with: %s -m pip "
                               "install %s"
                               % (py, GPT4ALL_PACKAGE))
            if wheel_path is not None:
                install_cmd = [str(py), "-m", "pip", "install",
                               wheel_path]
                hash_checked = True
            # dl_err == "download": no network to fetch the wheel
            # with — fall through to the plain pip install below,
            # and the message says no checksum check happened.
            # The temp dir stays until pip has run (below): the
            # wheel file is pip's input, so it must not be
            # deleted first.
        except Exception as e:
            # A fetch that raised unexpectedly (not the "download"
            # kind the fetch returns) must not vanish: the
            # install falls back to plain pip, and the final
            # message names the failure instead of only saying
            # no checksum check happened.
            wheel_fetch_error = ("the wheel download failed (%s)"
                                 % e.__class__.__name__)
    try:
        r = run(install_cmd, capture_output=True, timeout=1800)
    except FileNotFoundError:
        return False, ("pip could not be started, so GPT4All was "
                       "not installed. Wren still works — get it "
                       "by hand with: %s -m pip install %s"
                       % (py, GPT4ALL_PACKAGE))
    except Exception as e:
        return False, ("pip did not finish installing GPT4All "
                       "(%s). Wren still works — get it by hand "
                       "with: %s -m pip install %s"
                       % (e.__class__.__name__, py, GPT4ALL_PACKAGE))
    finally:
        # pip has finished with the wheel file (or never needed
        # it): the temp dir can go now.
        if tmpdir:
            try:
                shutil.rmtree(tmpdir, ignore_errors=True)
            except Exception:
                pass
    if getattr(r, "returncode", 1) != 0:
        return False, ("pip could not install GPT4All (exit %s). "
                       "Wren still works — get it by hand with: "
                       "%s -m pip install %s"
                       % (getattr(r, "returncode", "?"), py,
                          GPT4ALL_PACKAGE))
    if hash_checked:
        unchecked_note = ""
    elif wheel_fetch_error:
        unchecked_note = (" (installed without a checksum check — "
                          "%s, so if it behaves oddly, reinstall "
                          "it by hand)" % wheel_fetch_error)
    else:
        unchecked_note = (" (installed without a checksum check — the "
                          "official wheel could not be fetched to "
                          "check it against, so if it behaves oddly, "
                          "reinstall it by hand)")
    if find_gpt4all(python=py, run=run):
        model = _starter_model_path(base)
        if model:
            ok, reason = _smoke_load_gpt4all(py, model, run=run)
            if not ok:
                return False, ("GPT4All was installed but %s. Wren "
                               "still works — the llama runner is "
                               "the alternative (run the installer "
                               "again and pick llama), or reinstall "
                               "GPT4All by hand with: %s -m pip "
                               "install %s"
                               % (reason, py, GPT4ALL_PACKAGE))
            return True, ("GPT4All installed (gpt4all 2.8.2), and "
                          "it was tested by loading the starter "
                          "model.%s"
                          % (" The wheel was checked against its "
                             "official checksum before installing."
                             if hash_checked else unchecked_note))
        return True, ("GPT4All installed (gpt4all 2.8.2).%s"
                      % (" The wheel was checked against its "
                         "official checksum before installing."
                         if hash_checked else unchecked_note))
    return False, ("pip finished but GPT4All still cannot be "
                   "imported. Wren still works — get it by hand "
                   "with: %s -m pip install %s"
                   % (py, GPT4ALL_PACKAGE))


def _small_models(models=None):
    """The two MiniLM models, with the identity the tree already
    pins: filenames, repos and hashes from tools/vector_search.py
    and tools/reranker.py (verified downloads, MODEL_GUIDE.md
    §12–§13). ``models`` is injectable for tests."""
    if models is not None:
        return models
    return [
        {
            "key": "embedder",
            "label": "Embedder",
            "name": EMBEDDER_FILENAME,
            "url": ("https://huggingface.co/%s/resolve/main/%s"
                    % (EMBEDDER_REPO, EMBEDDER_FILENAME)),
            "bytes": 20999104,  # MODEL_GUIDE.md §12, verified 2026-11-08
            "sha256": EMBEDDER_SHA256,
            "status_file": ".download-status-embedder.json",
        },
        {
            "key": "reranker",
            "label": "Reranker",
            "name": RERANKER_FILENAME,
            "url": ("https://huggingface.co/%s/resolve/main/%s"
                    % (RERANKER_REPO, RERANKER_SOURCE_FILE)),
            "bytes": 25281216,  # MODEL_GUIDE.md §13, verified 2026-11-11
            "sha256": RERANKER_SHA256,
            "status_file": ".download-status-reranker.json",
        },
    ]


def install_small_models(base, opener=None, models=None):
    """Download the two small MiniLM models DURING install
    (blocking — they are ~21 MB + ~25 MB, quick even on slow
    internet). They are what make memory search work properly:
    the embedder finds memories, the reranker puts the best ones
    first. Without them retrieval falls back to fused order and
    says so plainly.

    Returns [(name, ok, message), ...] in plain words, never
    raises. One file failing never stops the other, and never
    stops the install — the manual paths in INSTALL-README.md
    still work."""
    results = []
    for spec in _small_models(models):
        try:
            ok, msg = download_model(
                base, opener=opener,
                expected_bytes=spec["bytes"],
                url=spec["url"], name=spec["name"],
                expected_sha256=spec["sha256"],
                status_file=spec["status_file"],
                label=spec["label"], background=False)
        except Exception as e:
            ok, msg = False, ("The %s could not be downloaded (%s). "
                              "Run the installer again — or download "
                              "it by hand from %s into models/ (see "
                              "MODEL_GUIDE.md)."
                              % (spec["label"].lower(),
                                 e.__class__.__name__, spec["url"]))
        results.append((spec["name"], ok, msg))
    return results


def _spawn_detached(cmd, cwd):
    """Start a process that keeps running after the installer
    exits. Returns True, never raises."""
    try:
        if os.name == "nt":
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL,
                             creationflags=flags, close_fds=True)
        else:
            subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
        return True
    except Exception:
        return False


def start_model_download(base, spawn=None):
    """Start the starter-model download in the background.

    Returns (state, message): state is "already", "downloading",
    "started" or "failed". Never raises, never blocks."""
    base = Path(base)
    final = base / "models" / MODEL_NAME
    damaged = False
    try:
        if final.exists():
            # Size alone is not enough (V32): a damaged file
            # with the right size used to count as "already
            # there" and then fail in the server. The hash
            # decides — a mismatch means the file is fetched
            # again below, not trusted.
            from tools.fetch_model import _verify_file
            ok, _why = _verify_file(final, MODEL_BYTES, MODEL_SHA256)
            if ok:
                return ("already",
                        "Starter model already there: models/%s."
                        % MODEL_NAME)
            damaged = True
    except Exception:
        pass
    if is_downloading(base):
        st = read_status(base)
        done = st.get("bytes", 0)
        return ("downloading",
                "The starter model is already downloading in the "
                "background (%d MB of %d MB so far) — nothing else "
                "started." % (done // (1024 * 1024),
                              MODEL_BYTES // (1024 * 1024)))
    script = base / "tools" / "fetch_model.py"
    cmd = [sys.executable, str(script)]
    go = spawn or _spawn_detached
    try:
        ok = go(cmd, base)
    except Exception:
        ok = False
    if ok:
        if damaged:
            return ("started",
                    "The starter model file on disk was damaged (it "
                    "does not match the official file), so it is "
                    "being downloaded again in the background — "
                    "Wren works now (it remembers, and its tools "
                    "and rule replies work), and the brain switches "
                    "on when the download finishes.")
        return ("started",
                "The starter model (2.71 GB) is downloading in the "
                "background — Wren works now (it remembers, and its "
                "tools and rule replies work), and the brain switches "
                "on when the download finishes. If the download is "
                "interrupted it resumes where it stopped.")
    return ("failed",
            "The starter-model download could not be started in "
            "the background. Wren is still installed and fine — get "
            "the model by hand (see INSTALL-README.md) or run: "
            "python tools/fetch_model.py")


def model_download_status(base):
    """The background download status, as a plain dict."""
    return read_status(base)


__all__ = [
    "MODEL_URL", "MODEL_NAME", "MODEL_BYTES", "MODEL_SHA256",
    "find_runner", "find_gpu_runner", "find_gpu_spare", "find_gpt4all",
    "install_runner", "install_gpu_runner", "install_gpu_spare",
    "install_gpt4all",
    "install_small_models",
    "start_model_download", "model_download_status",
    "download_model", "is_downloading",
]
