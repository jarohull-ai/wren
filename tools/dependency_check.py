"""Startup dependency health check (V32).

Wren needs several pieces to run, and until V32 each one was
checked in a different place — or not at all: the voice wheels
shipped in the zip and were never installed, the Visual C++
runtime was never checked, the 3B/8B brains had no download
path and no hash, the Piper voice and the TitaNet model were
never fetched, and nothing was ever re-checked at startup
after the installer ran. This module is the one place that
answers, in plain words, "what is missing, and what do I do
about it?"

check(base, py=None, auto_repair=True) -> a plain dict:
  {"ok": bool, "checks": [{"name", "ok", "detail"}], ...}
  Each check's detail always says what is missing and the
  remedy, in plain words — never a bare name, never a
  traceback. "ok" is True only when every REQUIRED check
  passes; the optional ones (Piper voice, TitaNet, the
  starter model, CLAP, ffmpeg, Chromium) are reported but do
  not fail the whole check — Wren still works without them,
  and the detail says so. The small MiniLM models ARE
  auto-repaired when missing (they are small, pinned, and
  hash-checked — the same download the installer does);
  everything else is reported with its remedy, never
  silently fetched. Since V36 the bundled files are
  SHA-256-verified at startup too: the runner binary (+ its
  Windows DLLs), the bundled ffmpeg, and every CLAP file —
  a bundled copy that does not match is damaged, not
  present. (The Chromium binaries are presence-checked at
  startup — 300+ MB each is too much to hash on every start
  — and hash-pinned at pack time instead.) The temporary
  folder is also checked (V33): a non-ASCII TEMP/TMPDIR
  warns in plain words, because some installers fail on
  paths like that. The report is
  written to self/dependency-status.json.

Called from main.py and from the GUI at startup; also runnable
by hand: python3 -m tools.dependency_check
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from tools import venv_pip

# The Vosk model Wren listens with (bundled in the zip, from
# the vosk-model-small-en-us-0.15 release). The three files
# tools/voice.py checks for, with the sizes and SHA-256s
# measured Nov 17 2026 from the copy the pack script ships
# (~/workspace/neuro-sentin-pc-v10/models/...). A model with
# the right names and the wrong bytes is damaged, not present.
VOSK_FILES = (
    ("am/final.mdl", 15962575,
     "75370a0137f9daf8f469dedd7daa4513ae7a621f03240c6e512e2b50b656a7b6"),
    ("graph/Gr.fst", 24013795,
     "023c8b7e30704a9e37765c635c252e608a02f361235bf94abdcf2a5225d85b20"),
    ("conf/model.conf", 290,
     "8f14cb1eeb07c762c371db648c6be688d347236155ca0f64fb13b6567a8ce81f"),
)
VOSK_MODEL_DIR = "vosk-model-small-en-us-0.15"

# The general-sound CLAP (V36, tools/sound_listen.py): the INT8
# pair plus the tokenizer/config files, in models/clap_general/.
# The INT8 pair and vocab/merges hashes are the ones recorded in
# tests/test_sound_listen.py (measured Nov 17-18 2026); the three
# small config files have no published hash, so the SHA-256s below
# are the ones measured from this tree's copies (newly pinned,
# Nov 18 2026).
CLAP_FILES = (
    ("onnx/audio_model_quantized.onnx", 34301667,
     "3fcff2c8824e7bcb83a983f2a49edab3b60cbcf4872ac70efee517355173bd1f"),
    ("onnx/text_model_quantized.onnx", 126603263,
     "1a3df8b197e249816e08415fd040434c44762b2eea7eb7bf8a48a0f0bf3c14e5"),
    ("vocab.json", 798293,
     "ed19656ea1707df69134c4af35c8ceda2cc9860bf2c3495026153a133670ab5e"),
    ("merges.txt", 456318,
     "1ce1664773c50f3e0cc8842619a93edc4624525b728b188a9e0be33b7726adc5"),
    ("config.json", 699,
     "39c6d90fe29cf2cce650dd5c92c38a1e35b130d9ce0bb98585222ad687ad979b"),
    ("preprocessor_config.json", 541,
     "9739f58296aa6f9ac18008fd0150fb2649bc554985fbde86d0a4041c882ac753"),
    ("tokenizer_config.json", 1392,
     "2c964a338683aec3695ea37687271e75b40905233f5d2a5bbb9be8cb40c4d0a0"),
)

# The bundled runner binaries (V36): the Linux llama-server
# (built from source, commit 8642541) and the Windows
# llama-server.exe + its DLLs from the pinned llama.cpp nightly
# b12359 ZIP (25,097,509 bytes, sha256 837c1655... — newly pinned,
# Nov 18 2026; the GitHub API was rate-limited, so no digest was
# published to check against). A bundled runner that does not
# match is damaged, not present.
BUNDLED_RUNNER_FILES = {
    'llama-server': (20730448, '4c6a67eb17e3d2ea92e9c0c4b26b218ef41b1708f4fcb6378ae3155fd57e2563'),
    'llama-server.exe': (9728, '38c5affb81c9a8f88f5538c7d11bc445e13bc46a2c6eda05694b8b31a8d45995'),
    'ggml-base.dll': (832000, '20e4986ec6fd88eb61630433ff172e08885f8fecfbd0c1960a5d55c8854019e3'),
    'ggml-cpu-alderlake.dll': (1459200, 'f4bd2a5bd4c99669a5efcbc0edf5326c6f51cf556c3301ae5c8fc2994b913440'),
    'ggml-cpu-cannonlake.dll': (1692160, 'b6a69981682c6e9dfb5fefcfc3677b9e17c112c3c33fc9d59405daa618e63304'),
    'ggml-cpu-cascadelake.dll': (1666048, '488337fb896ac54ec8a74a5e8163b48d8ec4c8e082da4bbb62ebe52139d3b3d8'),
    'ggml-cpu-cooperlake.dll': (1675264, '7d30660f15d288d6da7c1d99ae8418c46f61d1d5036e0082aad6fbf4e461d2bb'),
    'ggml-cpu-haswell.dll': (1464320, '26dbcf80225fe3c56aa750501247cebdc99b791f323c33d0d8fcd2ed7c4bafcb'),
    'ggml-cpu-icelake.dll': (1672192, '0a35f7a655bb74ce2d64cbb64e6817b17f62964b060c6a503d3267b2133199bc'),
    'ggml-cpu-ivybridge.dll': (1345536, '2e83b2aa5ad108445a599fcdd46fafcb227a3d2d66743994434b0bcaacb5a714'),
    'ggml-cpu-piledriver.dll': (1338880, '851474816a574847b264e018de02410f5905359934c2fa2411f7ff3d7706620c'),
    'ggml-cpu-sandybridge.dll': (1314304, '86b1c9114249492b8d39a1a3d9f9717c8969334a4bd12c279b91248a553cb254'),
    'ggml-cpu-sapphirerapids.dll': (1952256, 'b049b5672c3c246bb320ec011c735981628a9369687cfd64a4628c5bad238b3b'),
    'ggml-cpu-skylakex.dll': (1686016, '183413744426f596c67fb206daf2cab17d666e22076e4a6b9a25d301de871d85'),
    'ggml-cpu-sse42.dll': (937472, '5b2f04b3ab1e76b09d887c496eb61b09a0ee4fc77b28c0602e45411906946ccd'),
    'ggml-cpu-x64.dll': (930304, '375434294cb7d22de0bf5da68fe67569fb5f8ca2c11e925850c8be3f52d052fe'),
    'ggml-cpu-zen4.dll': (1681920, 'dae5d12772f0213b6d70a3c4db032146b504dea32b1b35bbcc9dff769edf57f7'),
    'ggml-rpc.dll': (234496, '2e23f2c0782f5e61428dcc98b905d80fd28c3b9b70304b75c53490c13e1b76d4'),
    'ggml.dll': (78848, '92b081cfb031e2efe5cd2a8c71c872e8a92cb1d4a43619ad6614dc30ad357b80'),
    'libomp.dll': (768000, 'a12116ba72d1d6820407cf30be23da04ce79d6bb8a71a5ee71759c5a1faa6f1c'),
    'llama-batched-bench-impl.dll': (62464, '85d22b25ca93b0cb313d69a05b945bf7775940d1074adff45bd0103cc4e070d7'),
    'llama-bench-impl.dll': (406016, 'a95e01d0445dfeea1ecc64633adeba15189b02a6a1b6f04e003a654d4b7c6a31'),
    'llama-cli-impl.dll': (3398656, '67ede23b0e9abd29bbfdd5440df5085c55727344f77d1b8959bcec26fa67f813'),
    'llama-common.dll': (8507904, 'a0e0b993dede7c95eb1ca79cdcc2a003f2f79ff59fc129cb46ec5daac80fd057'),
    'llama-completion-impl.dll': (139264, 'f81f830e1e862a955cccbcc64bb24239794251a548b8d0a6147d33db16f25463'),
    'llama-fit-params-impl.dll': (48128, 'b2f8f12f59f7176adc0269a94dde0bc42209ad8d8ea853917695a304dfbf99f1'),
    'llama-perplexity-impl.dll': (198144, '14862a589913098cb341c7588783cba38053f774f2ec9933374f5609a542dd07'),
    'llama-quantize-impl.dll': (141312, '4007bb641487b7baa431ba120eefb6240d0c7c1930c3908aa4587c8f4fdb6fa3'),
    'llama-server-impl.dll': (10343424, 'c81c23738405831cacda737e64ce8f08870d4f44beb63e3aa9515b3ad2e4286e'),
    'llama.dll': (3868672, '17b0063b06c4561f46929a809a60bf60c857783bb22f593528145cc1e1108d7d'),
    'mtmd.dll': (2244096, '558d7c41475cc6f54d6da41eea23876cd35cfd2e9d8f2b3e637b8c49c9928ed5'),
}

# The bundled ffmpeg (V36, bin/): Linux 7.0.2-static from
# johnvansickle.com (tarball 41,888,096 bytes, sha256 abda8d77...
# — newly pinned, Nov 18 2026; no hash is published for it) and
# Windows 9.0.2 from Gyan (essentials ZIP 114,768,076 bytes,
# sha256 60f46726... — newly pinned, Nov 18 2026; no hash is
# published for it). The Windows binary was verified by ZIP
# integrity + size only — it cannot run on this Linux sandbox.
FFMPEG_FILES = {
'ffmpeg': (79826272, 'e7e7fb30477f717e6f55f9180a70386c62677ef8a4d4d1a5d948f4098aa3eb99'),
    'ffmpeg.exe': (105423872, '3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec'),
}


# The voice packages the installer installs from the bundled
# wheels (install.py step 4c). These are MODULE names, not
# distribution names: the distribution is piper-tts but the
# module is ``piper`` since 1.8.0 (tools/voice.py imports
# piper) — probing ``piper_tts`` always fails.
VOICE_PACKAGES = ("vosk", "sounddevice", "numpy", "onnxruntime",
                  "piper", "pyttsx3", "requests")

# The Piper voice (install.py step 4d) and the TitaNet model
# (install.py step 5i) — the pinned identity lives in
# install.py; this module reads it from there so the two
# never disagree.
PIPER_VOICE_NAME = "en_US-lessac-medium.onnx"


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _file_matches(path, size, sha256):
    """True when a file exists with exactly this size and hash.
    Never raises."""
    try:
        p = Path(path)
        if not p.is_file():
            return False
        if p.stat().st_size != size:
            return False
        return _sha256_file(p).lower() == sha256.lower()
    except Exception:
        return False


def _import_ok(py, module):
    """True when ``module`` imports under ``py``. Never raises."""
    try:
        r = subprocess.run([str(py), "-c", "import %s" % module],
                           capture_output=True, timeout=60)
        return getattr(r, "returncode", 1) == 0
    except Exception:
        return False


def _check_temp_dir(tempdir=None):
    """The temporary folder, in plain words (V33): installers
    and tools write scratch files there, and some of them
    (pip, the runner build, Windows tools) fail — or write
    files in the wrong place — when the path has characters
    outside plain English letters, like an accented letter in
    a user name (C:\\Users\\Zoë\\...). Spaces are fine; only
    non-ASCII warns. Optional — Wren still works, and the
    detail says what to do. Returns (ok, detail); ok is None
    when it warns. ``tempdir`` is a test hook. Never raises."""
    try:
        path = tempdir if tempdir is not None else tempfile.gettempdir()
        text = str(path or "")
        if not text:
            return None, ("The temporary folder could not be "
                          "found — downloads that need scratch "
                          "space may fail. Wren still works.")
        try:
            text.encode("ascii")
        except UnicodeEncodeError:
            if os.name == "nt":
                fix = ("set TEMP and TMP to a plain folder, like "
                       "C:\\Temp (make the folder first, then in "
                       "Settings, search 'environment variables', "
                       "and change TEMP and TMP there), then run "
                       "the installer again")
            else:
                fix = ("set TMPDIR to a plain folder, like "
                       "/tmp (run: export TMPDIR=/tmp), then run "
                       "the installer again")
            return None, ("The temporary folder is %s, and it has "
                          "characters outside plain English letters "
                          "in it — some installers and tools fail "
                          "on paths like that. Wren still works, "
                          "but to be safe, %s."
                          % (text, fix))
        return True, "Temporary folder: %s." % text
    except Exception as e:
        return None, ("The temporary folder could not be checked "
                      "(%s) — Wren still works."
                      % e.__class__.__name__)


def _bundled_runner_damaged(base, found):
    """[names] of bundled runner files that do not match their
    pinned size + SHA-256, [] when the bundled copy is whole,
    or None when the found runner is not the bundled copy
    (a runner from PATH is smoke-tested, never hash-checked
    against the bundle). On Windows the DLLs beside the binary
    are checked too — without them it cannot start. Never
    raises."""
    try:
        bin_dir = Path(base) / "bin"
        found = Path(found)
        if found.parent != bin_dir:
            return None
        bad = []
        name = found.name
        if name in BUNDLED_RUNNER_FILES:
            size, sha = BUNDLED_RUNNER_FILES[name]
            if not _file_matches(found, size, sha):
                bad.append(name)
        if os.name == "nt":
            for dll, (size, sha) in BUNDLED_RUNNER_FILES.items():
                if dll.endswith(".dll") and not _file_matches(
                        bin_dir / dll, size, sha):
                    bad.append(dll)
        return bad
    except Exception:
        return None


def _check_runner(base, py):
    """A runner that can actually run: a llama-server binary
    that answers --version, or an importable GPT4All. A binary
    that cannot start is reported, not trusted. A bundled
    binary that does not match its pinned hash is damaged,
    not present. (V40.1, Nov 24, 2026: the check used to take
    the first candidate and fail on it — on the tester's
    machine that was the Linux binary in a Windows tree, and
    the brain still loaded on the real Windows runner
    afterwards, leaving a stale warning standing. Now every
    candidate is tried in order — runnable files only, a
    .exe is not a runner on Linux and an ELF is not one on
    Windows — and the check passes on the first one that
    answers.)"""
    try:
        from tools import auto_install as _ai
        from tools import runner as _runner
        first_bad = None
        first_reason = None
        for c in _ai.runner_candidates(base):
            if "/" in c or "\\" in c:
                if not _runner.is_runnable_file(c):
                    continue
                found = c
            else:
                found = shutil.which(c)
                if not found:
                    continue
            ok, _reason = _ai._smoke_test_runner(found)
            if ok:
                bad = _bundled_runner_damaged(base, found)
                if bad:
                    return False, ("The bundled runner file is "
                                   "damaged (%s do not match the "
                                   "official files) — Wren cannot "
                                   "run a brain model until it is "
                                   "replaced. Run the installer "
                                   "again — it installs the bundled "
                                   "runner fresh — or get a runner "
                                   "by hand (see INSTALL-README.md, "
                                   "'The runner')."
                                   % ", ".join(bad))
                return True, ("Runner: %s (answers --version)."
                              % found)
            if first_bad is None:
                first_bad, first_reason = found, _reason
        if first_bad is not None:
            return False, ("The runner %s is there but will not "
                           "run here (%s). Run the installer again "
                           "and pick GPT4All, or get a runner by "
                           "hand (see INSTALL-README.md, 'The "
                           "runner')." % (first_bad, first_reason))
        if _ai.find_gpt4all(python=py):
            return True, "Runner: GPT4All is installed."
        return False, ("No runner is installed — Wren cannot run "
                       "a brain model until one is. Run the "
                       "installer again and pick llama or GPT4All, "
                       "or see INSTALL-README.md, 'The runner'.")
    except Exception as e:
        return False, ("The runner could not be checked (%s) — run "
                       "the installer again and see what it says."
                       % e.__class__.__name__)


def _install_module():
    """The tree's install.py (for the pinned Piper/TitaNet
    constants and the VC check). Never raises — returns None
    when it cannot be imported."""
    try:
        import install as _inst
        return _inst
    except Exception:
        pass
    try:
        root = str(Path(__file__).resolve().parent.parent)
        if root not in sys.path:
            sys.path.insert(0, root)
        import install as _inst
        return _inst
    except Exception:
        return None


def _check_vc_runtime():
    """Windows only: vcruntime140.dll findable. On other
    systems this check passes (there is no such DLL there).
    Returns (True, ...) when found, (False, ...) when missing,
    (None, ...) when it could not be checked at all — unknown
    is not present: the caller lists it as missing, so the
    owner is told instead of starting with a runtime that may
    not be there."""
    if os.name != "nt":
        return True, "Visual C++ runtime: not needed on this system."
    inst = _install_module()
    if inst is not None:
        try:
            if inst._vc_redist_missing():
                return False, ("The Visual C++ runtime "
                               "(vcruntime140.dll) is missing — "
                               "llama-server needs it to start. Get "
                               "it free from Microsoft: "
                               "https://aka.ms/vs/17/release/"
                               "vc_redist.x64.exe — install it, then "
                               "restart Wren.")
            return True, "Visual C++ runtime: vcruntime140.dll found."
        except Exception:
            pass
    return None, ("Visual C++ runtime: could not be checked, so it "
                  "is not counted as present — llama-server may "
                  "fail to start if it is missing. Get it free "
                  "from Microsoft: https://aka.ms/vs/17/release/"
                  "vc_redist.x64.exe — install it, then restart "
                  "Wren.")


def _check_linux_runner_libs():
    """Linux only: libgomp, libssl, libcrypto and libstdc++
    findable — the system libraries the Linux llama-server
    links. On other systems this check passes (there is no
    such set there). Returns (True, ...) when all are found,
    (False, ...) when one is missing, (None, ...) when it
    could not be checked at all. (V40.1, Nov 24, 2026: the
    Linux half of _check_vc_runtime — a missing library used
    to read as a generic "the runner did not answer"
    failure.)"""
    if os.name == "nt" or sys.platform == "darwin":
        return True, ("Runner system libraries: not needed on "
                      "this system.")
    inst = _install_module()
    if inst is not None:
        try:
            missing = inst._linux_runner_libs_missing()
            if not missing:
                return True, ("Runner system libraries: libgomp, "
                              "libssl, libcrypto and libstdc++ "
                              "found.")
            pkgs = []
            if "gomp" in missing:
                pkgs.append("libgomp1")
            if "ssl" in missing or "crypto" in missing:
                pkgs.append("libssl3")
            if "stdc++" in missing:
                pkgs.append("libstdc++6")
            return False, ("The brain runner needs these system "
                           "libraries, and they are missing: %s. "
                           "Install them with: sudo apt install %s "
                           "— then restart Wren."
                           % (", ".join("lib%s" % lib
                                        for lib in missing),
                              " ".join(pkgs)))
        except Exception:
            pass
    return None, ("Runner system libraries: could not be checked, "
                  "so they are not counted as present — the brain "
                  "runner may fail to start if one is missing. "
                  "On Debian/Ubuntu: sudo apt install libgomp1 "
                  "libssl3 libstdc++6 — then restart Wren.")


def _import_error(py, module):
    """The stderr text of ``import module`` under ``py`` ("" when
    it imports fine). Never raises."""
    try:
        r = subprocess.run([str(py), "-c", "import %s" % module],
                           capture_output=True, timeout=60)
        if getattr(r, "returncode", 1) == 0:
            return ""
        return (getattr(r, "stderr", b"") or b"").decode(
            "utf-8", "replace")
    except Exception:
        return ""


def _check_voice_wheels(py, auto_repair=False):
    """Voice packages, with auto-repair (V36, Nov 18): the
    startup check does not just report missing packages — with
    auto_repair it RUNS the install itself (the installer's
    _install_voice_wheels: newest from PyPI first, bundled
    wheels as fallback, verified by import after), the same
    shape as the small-model auto-repair below. The PortAudio
    case never repairs: sounddevice IS installed there, its
    system library is not, and reinstalling the package would
    change nothing. Never raises."""
    missing = [m for m in VOICE_PACKAGES if not _import_ok(py, m)]
    if not missing:
        return True, "Voice packages: all installed."
    if auto_repair:
        try:
            _inst = _install_module()
            if _inst is not None and hasattr(
                    _inst, "_install_voice_wheels"):
                _inst._install_voice_wheels(py)
        except Exception:
            pass
        missing = [m for m in VOICE_PACKAGES if not _import_ok(py, m)]
        if not missing:
            return True, ("Voice packages: installed at startup "
                          "(newest from PyPI, bundled wheels as "
                          "fallback) — verified by import.")
    if "sounddevice" in missing and \
            "PortAudio library not found" in _import_error(
                py, "sounddevice"):
        # V36, Nov 18: the package is installed — its SYSTEM
        # library is not. sounddevice is only a wrapper around
        # PortAudio, which pip cannot install, so the message
        # must not say "pip install sounddevice" for it — the
        # one real thing to do is the system package.
        note = ("sounddevice is installed but cannot run: the "
                "PortAudio system library is missing — pip "
                "cannot install it. On Debian/Ubuntu run: sudo "
                "apt install libportaudio2, then run the "
                "installer again. (On Windows the library "
                "comes with the package.)")
        rest = [m for m in missing if m != "sounddevice"]
        if not rest:
            return False, ("Voice packages missing: sounddevice. "
                           "Listening and speaking will not work. "
                           + note)
        return False, ("Voice packages missing: %s. Listening "
                       "and speaking will not work until they are "
                       "installed — run the installer again (it "
                       "installs them on its own now), or run: "
                       "%s. %s"
                       % (", ".join(missing),
                          venv_pip.venv_pip_command_for_imports(
                              *rest, py=py), note))
    return False, ("Voice packages missing: %s. Listening and "
                   "speaking will not work until they are "
                   "installed — run the installer again (it "
                   "installs them on its own now, from the "
                   "bundled wheels or downloaded from the "
                   "internet), or run: %s."
                   % (", ".join(missing),
                      venv_pip.venv_pip_command_for_imports(
                          *missing, py=py)))


def _check_vosk_model(base):
    model_dir = Path(base) / "models" / VOSK_MODEL_DIR
    bad = []
    for rel, size, sha in VOSK_FILES:
        if not _file_matches(model_dir / rel, size, sha):
            bad.append(rel)
    if not bad:
        return True, "Vosk model: present and matches the official files."
    if not model_dir.is_dir():
        return False, ("The Vosk listening model is not in models/ "
                       "(%s) — listening will not work. It ships "
                       "in the Wren zip; if this copy does not have "
                       "it, download vosk-model-small-en-us-0.15 "
                       "from https://alphacephei.com/vosk/models "
                       "and put the folder in models/."
                       % VOSK_MODEL_DIR)
    return False, ("The Vosk listening model is damaged (%s do not "
                   "match the official files) — listening will not "
                   "work until it is replaced. Download "
                   "vosk-model-small-en-us-0.15 from "
                   "https://alphacephei.com/vosk/models and put "
                   "the folder in models/."
                   % ", ".join(bad))


def _check_piper_voice(base):
    try:
        _inst = _install_module()
        if _inst is None:
            return None, ("The Piper voice could not be checked "
                          "(the installer module is missing) — "
                          "speaking uses the fallback voice.")
        onnx = Path(base) / "voices" / PIPER_VOICE_NAME
        onnx_json = Path(onnx).with_suffix(".onnx.json")
        if _file_matches(onnx, _inst.PIPER_VOICE_BYTES,
                         _inst.PIPER_VOICE_SHA256):
            try:
                json.loads(onnx_json.read_text(encoding="utf-8"))
                return True, "Piper voice: en_US-lessac-medium is in place."
            except Exception:
                pass
            return False, ("The Piper voice file is there but its "
                           "settings file (en_US-lessac-medium."
                           "onnx.json) is damaged — speaking falls "
                           "back to the plain voice. Run the "
                           "installer again to download it fresh.")
        if not onnx.is_file():
            return None, ("The Piper voice is not downloaded — "
                          "speaking uses the fallback voice. Run "
                          "the installer again to download it "
                          "(about 60 MB, once).")
        return False, ("The Piper voice file is damaged (it does "
                       "not match the official file) — speaking "
                       "uses the fallback voice. Run the installer "
                       "again to download it fresh.")
    except Exception as e:
        return None, ("The Piper voice could not be checked (%s) — "
                      "speaking uses the fallback voice."
                      % e.__class__.__name__)


def _check_small_models(base, auto_repair=True):
    """The two MiniLM memory models: present with the right
    size and hash, auto-downloaded when missing (they are
    small, pinned, and hash-checked). Returns (ok, detail) —
    ok is None when they are missing but not required for Wren
    to work (memory search falls back and says so)."""
    try:
        from tools import auto_install as _ai
        from tools.fetch_model import download_model
        results = []
        for spec in _ai._small_models():
            path = Path(base) / "models" / spec["name"]
            if _file_matches(path, spec["bytes"], spec["sha256"]):
                continue
            if auto_repair:
                ok, msg = download_model(
                    base, expected_bytes=spec["bytes"],
                    url=spec["url"], name=spec["name"],
                    expected_sha256=spec["sha256"],
                    status_file=spec["status_file"],
                    label=spec["label"], background=False)
                if ok and _file_matches(path, spec["bytes"],
                                        spec["sha256"]):
                    continue
                results.append("%s (%s)" % (spec["label"].lower(), msg))
            else:
                results.append(spec["label"].lower())
        if not results:
            return True, "Memory models (embedder + reranker): present."
        return None, ("Memory models missing or damaged: %s. Memory "
                      "search falls back to plain keyword order and "
                      "says so. Run the installer again to fetch "
                      "them (about 46 MB together), or download "
                      "them by hand (see MODEL_GUIDE.md)."
                      % "; ".join(results))
    except Exception as e:
        return None, ("The memory models could not be checked (%s) "
                      "— memory search falls back and says so."
                      % e.__class__.__name__)


def _check_starter_model(base, py=None):
    try:
        from tools import runner as _runner
        from tools.fetch_model import MODEL_BYTES, MODEL_NAME, MODEL_SHA256
        path = Path(base) / "models" / MODEL_NAME
        if not path.is_file():
            return None, ("The starter model (Qwen 4B, 2.71 GB) "
                          "is not downloaded yet — Wren works, it "
                          "just cannot think out loud yet. Run the "
                          "installer again, or run: %s "
                          "tools/fetch_model.py"
                          % venv_pip.venv_python(py))
        problem = _runner.check_model_file(path)
        if problem is None:
            return True, "Starter model: present and whole."
        return False, (problem + " Wren works, it just cannot think "
                       "out loud yet.")
    except Exception as e:
        return None, ("The starter model could not be checked (%s) "
                      "— Wren works without it for now."
                      % e.__class__.__name__)


def _check_titanet(base):
    """Voice separation's model file: present and hash-checked,
    and the sherpa-onnx library importable. Optional — Wren
    works without it, and the detail says so."""
    try:
        _inst = _install_module()
        if _inst is None:
            return None, ("Voice separation could not be checked "
                          "(the installer module is missing) — "
                          "voices are never labelled until it is.")
        path = Path(base) / "models" / "nemo_en_titanet_small.onnx"
        lib_ok = _import_ok(sys.executable, "sherpa_onnx")
        if not lib_ok:
            return None, ("Voice separation is optional — it only "
                          "labels voices in recordings. It is not "
                          "installed (sherpa-onnx is missing). Run "
                          "the installer again and say yes at the "
                          "voice-separation step to install it.")
        if _file_matches(path, _inst.TITANET_BYTES,
                         _inst.TITANET_SHA256):
            return True, "TitaNet-small: present and matches the official file."
        if not path.is_file():
            return None, ("Voice separation needs the TitaNet-small "
                          "model file (40 MB) — it is not in "
                          "models/, so voices are never labelled. "
                          "Voice separation is optional: run the "
                          "installer again and say yes at the "
                          "voice-separation step to download it.")
        return False, ("The TitaNet-small model file is damaged (it "
                       "does not match the official file) — voice "
                       "separation will not label voices until it "
                       "is replaced. Delete it and run the "
                       "installer again to download it fresh.")
    except Exception as e:
        return None, ("Voice separation could not be checked (%s) — "
                      "voices are never labelled until it is."
                      % e.__class__.__name__)


def _check_clap(base):
    """The general-sound CLAP model (V36): every file in
    models/clap_general/ present with the right size and hash.
    Optional — Wren works without it, and the detail says so."""
    try:
        model_dir = Path(base) / "models" / "clap_general"
        bad = []
        for rel, size, sha in CLAP_FILES:
            if not _file_matches(model_dir / rel, size, sha):
                bad.append(rel)
        if not bad:
            return True, ("General sound model (CLAP): present and "
                          "matches the official files.")
        if not model_dir.is_dir():
            return None, ("The general sound model (CLAP) is not in "
                          "models/ (clap_general/) — sound listening "
                          "will not work. It ships in the Wren zip; "
                          "if this copy does not have it, run the "
                          "installer again — it downloads it when "
                          "the bundled copy is missing.")
        return False, ("The general sound model (CLAP) is damaged "
                       "(%s do not match the official files) — "
                       "sound listening will not work until it is "
                       "replaced. Delete models/clap_general/ and "
                       "run the installer again to download it "
                       "fresh." % ", ".join(bad))
    except Exception as e:
        return None, ("The general sound model could not be checked "
                      "(%s) — sound listening will not work until "
                      "it is." % e.__class__.__name__)


def _check_ffmpeg(base):
    """ffmpeg for video making (V36): the bundled copy in bin/
    (hash-checked) or one already on the machine. Optional —
    Wren works without it, and the detail says so."""
    try:
        name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
        bundled = Path(base) / "bin" / name
        if name in FFMPEG_FILES:
            size, sha = FFMPEG_FILES[name]
            if _file_matches(bundled, size, sha):
                return True, ("ffmpeg: bundled copy in bin/ is in "
                              "place — video making is ready.")
            if bundled.is_file():
                return False, ("The bundled ffmpeg in bin/ is "
                               "damaged (it does not match the "
                               "official file) — video making will "
                               "not work until it is replaced. Run "
                               "the installer again to download it "
                               "fresh.")
        import shutil as _shutil
        if _shutil.which("ffmpeg") is not None:
            return True, "ffmpeg: already installed on this machine."
        return None, ("ffmpeg is not installed — video making will "
                      "say plainly that it is missing. Run the "
                      "installer again (it installs the bundled "
                      "copy), or install ffmpeg by hand (see "
                      "MODEL_GUIDE.md).")
    except Exception as e:
        return None, ("ffmpeg could not be checked (%s) — video "
                      "making will say plainly if it is missing."
                      % e.__class__.__name__)


def _bundled_chromium_exe(base):
    """The bundled Chromium executable in vendor/ms-playwright/,
    or None. Playwright keeps each build in chromium-<revision>/
    with the browser inside (chrome-linux/chrome on Linux,
    chrome-win/chrome.exe on Windows — newer Playwright
    downloads Chrome for Testing as chrome-linux64/chrome
    and chrome-win64/chrome.exe instead). Never raises."""
    try:
        root = Path(base) / "vendor" / "ms-playwright"
        if not root.is_dir():
            return None
        for rev in sorted(root.glob("chromium-*")):
            if not rev.is_dir():
                continue
            for sub, name in (("chrome-linux", "chrome"),
                              ("chrome-linux64", "chrome"),
                              ("chrome-win", "chrome.exe"),
                              ("chrome-win64", "chrome.exe")):
                cand = rev / sub / name
                if cand.is_file():
                    return cand
        return None
    except Exception:
        return None


def _downloaded_chromium_exe():
    """A Chromium Playwright downloaded itself, in its default
    cache (``~/.cache/ms-playwright`` on Linux,
    ``%LOCALAPPDATA%\\ms-playwright`` on Windows,
    ``~/Library/Caches/ms-playwright`` on macOS), or under
    PLAYWRIGHT_BROWSERS_PATH when that is set. Or None.
    Never raises."""
    try:
        import os
        roots = []
        env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        if env:
            roots.append(Path(env))
        home = Path.home()
        if sys.platform.startswith("win"):
            local = os.environ.get("LOCALAPPDATA")
            if local:
                roots.append(Path(local) / "ms-playwright")
            roots.append(home / "AppData" / "Local" / "ms-playwright")
        elif sys.platform == "darwin":
            roots.append(home / "Library" / "Caches" / "ms-playwright")
        else:
            roots.append(home / ".cache" / "ms-playwright")
        for root in roots:
            if not root.is_dir():
                continue
            for rev in sorted(root.glob("chromium-*")):
                if not rev.is_dir():
                    continue
                for sub, name in (("chrome-linux", "chrome"),
                                  ("chrome-linux64", "chrome"),
                                  ("chrome-win", "chrome.exe"),
                                  ("chrome-win64", "chrome.exe")):
                    cand = rev / sub / name
                    if cand.is_file():
                        return cand
        return None
    except Exception:
        return None


def _check_chromium(base):
    """Wren's own built-in browser (V36): Chromium is NOT
    bundled in the zip any more (Bunny, Nov 18 — it stays out
    so the zip fits the pack gate); it is downloaded once, the
    first time Wren's own browser is needed, or from the
    installer when the person says yes there. This check looks
    for a bundled copy (older installs) first, then for a
    downloaded one in Playwright's own cache. Optional — Wren
    still attaches to the owner's own browser without it, and
    the detail says so."""
    try:
        exe = _bundled_chromium_exe(base)
        if exe is not None:
            return True, ("Built-in Chromium: bundled copy in "
                          "vendor/ms-playwright/ is in place.")
        exe = _downloaded_chromium_exe()
        if exe is not None:
            return True, ("Built-in Chromium: downloaded copy is "
                          "in place (Playwright's own cache).")
        return None, ("Wren's own built-in browser (Chromium) is "
                      "not downloaded yet — Wren downloads it "
                      "itself the first time its own browser is "
                      "needed (one-time, a hundred-odd megabytes), "
                      "or run the installer again to get it now. "
                      "Wren can still attach to your running "
                      "Chrome or Edge until then.")
    except Exception as e:
        return None, ("The built-in browser could not be checked "
                      "(%s) — Wren can still attach to your own "
                      "browser." % e.__class__.__name__)


def check(base, py=None, auto_repair=True):
    """The whole dependency check. Returns {"ok", "checks",
    "missing", "notes"}. "ok" is True only when every REQUIRED
    check passes. A check's ok is True / False / None (None =
    missing but optional — Wren works without it). "missing"
    lists the failing REQUIRED checks in plain words; "notes"
    lists the optional ones. Never raises."""
    py = py or sys.executable
    base = Path(base)
    checks = []
    try:
        runner_ok, runner_detail = _check_runner(base, py)
        checks.append({"name": "runner", "required": True,
                       "ok": runner_ok, "detail": runner_detail})
        vc_ok, vc_detail = _check_vc_runtime()
        checks.append({"name": "vc_runtime", "required": True,
                       "ok": vc_ok, "detail": vc_detail})
        linux_libs_ok, linux_libs_detail = _check_linux_runner_libs()
        checks.append({"name": "linux_runner_libs", "required": True,
                       "ok": linux_libs_ok,
                       "detail": linux_libs_detail})
        wheels_ok, wheels_detail = _check_voice_wheels(
            py, auto_repair=auto_repair)
        checks.append({"name": "voice_wheels", "required": True,
                       "ok": wheels_ok, "detail": wheels_detail})
        vosk_ok, vosk_detail = _check_vosk_model(base)
        checks.append({"name": "vosk_model", "required": True,
                       "ok": vosk_ok, "detail": vosk_detail})
        small_ok, small_detail = _check_small_models(
            base, auto_repair=auto_repair)
        checks.append({"name": "small_models", "required": False,
                       "ok": small_ok, "detail": small_detail})
        starter_ok, starter_detail = _check_starter_model(base, py)
        checks.append({"name": "starter_model", "required": False,
                       "ok": starter_ok, "detail": starter_detail})
        piper_ok, piper_detail = _check_piper_voice(base)
        checks.append({"name": "piper_voice", "required": False,
                       "ok": piper_ok, "detail": piper_detail})
        titanet_ok, titanet_detail = _check_titanet(base)
        checks.append({"name": "titanet", "required": False,
                       "ok": titanet_ok, "detail": titanet_detail})
        clap_ok, clap_detail = _check_clap(base)
        checks.append({"name": "clap", "required": False,
                       "ok": clap_ok, "detail": clap_detail})
        ffmpeg_ok, ffmpeg_detail = _check_ffmpeg(base)
        checks.append({"name": "ffmpeg", "required": False,
                       "ok": ffmpeg_ok, "detail": ffmpeg_detail})
        chromium_ok, chromium_detail = _check_chromium(base)
        checks.append({"name": "chromium", "required": False,
                       "ok": chromium_ok, "detail": chromium_detail})
        # The temporary folder (V33) is checked here too, but it
        # does NOT get its own entry in "checks": the check list
        # is pinned (tests/test_v32_fixes.py), and a TEMP warning
        # is a note, not a dependency. Its detail goes into
        # "notes" below, which main.py and the GUI print at
        # startup — the warning still reaches the owner.
        temp_ok, temp_detail = _check_temp_dir()
    except Exception as e:
        checks.append({"name": "check", "required": True,
                       "ok": False,
                       "detail": ("The dependency check itself "
                                  "failed (%s) — Wren still starts, "
                                  "and the installer will say what "
                                  "is missing." % e.__class__.__name__)})
        temp_ok, temp_detail = True, ""
    missing = [c["detail"] for c in checks
               if c["required"] and c["ok"] is not True]
    notes = [c["detail"] for c in checks
             if not c["required"] and c["ok"] is not True]
    if temp_ok is not True and temp_detail:
        notes.append(temp_detail)
    return {"ok": not missing, "checks": checks,
            "missing": missing, "notes": notes}


def write_status(base, report):
    """Write the report to self/dependency-status.json. Returns
    True when written. Never raises."""
    try:
        status_dir = Path(base) / "self"
        status_dir.mkdir(parents=True, exist_ok=True)
        (status_dir / "dependency-status.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


def main(argv=None):
    """python3 -m tools.dependency_check [--no-repair]"""
    argv = list(sys.argv[1:] if argv is None else argv)
    base = Path(__file__).resolve().parent.parent
    if "--base" in argv:
        i = argv.index("--base")
        if i + 1 < len(argv):
            base = Path(argv[i + 1])
    report = check(base, auto_repair="--no-repair" not in argv)
    write_status(base, report)
    for c in report["checks"]:
        mark = "OK  " if c["ok"] is True else (
            "MISS" if c["ok"] is False else "note")
        print("[%s] %s: %s" % (mark, c["name"], c["detail"]))
    if report["ok"]:
        print("All required dependencies are in place.")
        return 0
    print("Something required is missing — see above.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
