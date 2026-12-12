"""Tests for the V36 bundling (install.py bundled-first steps,
tools/dependency_check.py bundled checks, the Pillow/avatar
work, and the pack manifest).

Everything is mocked or read from the real tree — a fake wheel,
a fake pip run, fake Chromium dirs — no network, no real
downloads. The real-tree tests (Piper, CLAP, ffmpeg, Chromium,
small models) read the bundled copies that ship in the zip and
prove the installer finds them first.

Bunny (Nov 17): "package basically everything we can in it from
the start". Bunny (Nov 17): no language model is bundled, ever —
people download their own models. Bunny (Nov 17): the avatar
always works — Pillow installs on its own for every Python, and
the end of the install proves the avatar can load.
"""

import hashlib
import importlib.util
import inspect
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import install as installmod
from tools import auto_install as automod
from tools import dependency_check as depmod

PACK_SCRIPT = BASE.parent / "package_wren_v36.py"


def _dev_tree():
    """The dev tree — the source of truth for the full-folder
    build. The pack suite runs in STAGING, which is the
    Chromium-out zip shape by design (Bunny, Nov 18 ~17:33),
    so BASE is the wrong place to look for the tree Chromium
    copy: staging has none, the dev tree has it. In dev runs
    this is BASE itself; if the dev tree is ever absent, fall
    back to BASE rather than failing the lookup."""
    dev = Path(__file__).resolve().parent.parent.parent / "wren-v8-build"
    return dev if dev.is_dir() else BASE


# The two .gguf files that ship: helpers, not brains. The embedder
# and the reranker for memory search — the only .gguf in the zip.
HELPER_GGUFS = {
    "models/all-MiniLM-L6-v2-Q4_K_M.gguf",
    "models/ms-marco-MiniLM-L6-v2-Q8_0.gguf",
}


def _ok_run(*args, **kwargs):
    return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


def _load_pack_script():
    spec = importlib.util.spec_from_file_location(
        "package_wren_v36", str(PACK_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ----------------------------------------------------------------
# _file_matches
# ----------------------------------------------------------------

def test_file_matches_true_false_and_missing(tmp_path):
    p = tmp_path / "f.bin"
    p.write_bytes(b"abc")
    sha = hashlib.sha256(b"abc").hexdigest()
    assert installmod._file_matches(p, 3, sha) is True
    assert installmod._file_matches(p, 4, sha) is False
    assert installmod._file_matches(p, 3, "0" * 64) is False
    assert installmod._file_matches(tmp_path / "nope", 3, sha) is False
    assert installmod._file_matches(tmp_path, 3, sha) is False


# ----------------------------------------------------------------
# Pillow: wheels for every Python, PyPI fallback, no asking
# ----------------------------------------------------------------

def test_pillow_wheels_dir_mapping(tmp_path):
    # 3.12/3.13/3.14/3.15 each have a bundled folder; a newer
    # Python has none (PyPI is the path for it).
    folder = "win" if os.name == "nt" else "linux"
    assert installmod._pillow_wheels_dir(tmp_path, version=(3, 12)) \
        == tmp_path / "wheels" / folder
    assert installmod._pillow_wheels_dir(tmp_path, version=(3, 13)) \
        == tmp_path / "wheels" / ("cp313-" + folder)
    assert installmod._pillow_wheels_dir(tmp_path, version=(3, 14)) \
        == tmp_path / "wheels" / ("cp314-" + folder)
    assert installmod._pillow_wheels_dir(tmp_path, version=(3, 15)) \
        == tmp_path / "wheels" / ("cp315-" + folder)
    assert installmod._pillow_wheels_dir(tmp_path, version=(3, 16)) is None


def test_ensure_pillow_has_no_ask():
    # The avatar is a core feature: _ensure_pillow never asks.
    params = inspect.signature(installmod._ensure_pillow).parameters
    assert "ask_fn" not in params


def test_pillow_bundled_wheel_failure_falls_back_to_pypi(
        tmp_path, capsys):
    # Newest first (V36, Nov 18): PyPI is tried first; when it
    # cannot be reached, the bundled wheel installs offline on
    # its own and says so. (The old order — bundled first, PyPI
    # as the fallback — is superseded by Bunny's refined rule.)
    folder = "linux" if os.name != "nt" else "win"
    (tmp_path / "wheels" / folder).mkdir(parents=True)
    (tmp_path / "wheels" / folder /
     "pillow-12.2.0-cp312-cp312-manylinux_2_17_x86_64.whl").write_bytes(
         b"fake wheel")
    calls = []
    results = [
        SimpleNamespace(returncode=1, stdout=b"", stderr=b""),
        SimpleNamespace(returncode=1, stderr=b"ERROR: fake failure"),
        SimpleNamespace(returncode=0, stdout=b"", stderr=b""),
        SimpleNamespace(returncode=0, stdout=b"12.2.0\n", stderr=b""),
    ]

    def run(*args, **kwargs):
        calls.append(args[0])
        return results.pop(0)

    ok = installmod._ensure_pillow("python3", run=run, base=tmp_path)
    assert ok is True
    pip_calls = [c for c in calls if "install" in c]
    assert len(pip_calls) == 2
    assert "--no-index" not in pip_calls[0]
    assert "--no-index" in pip_calls[1]
    assert "Pillow" in pip_calls[0]
    out = capsys.readouterr().out
    assert "could not be downloaded from PyPI" in out
    assert "Pillow installed from the bundled wheel" in out


def test_pillow_both_fail_says_why_and_what_to_do(tmp_path, capsys):
    # When nothing works, the message says WHY and WHAT TO DO —
    # never a silent absence.
    folder = "linux" if os.name != "nt" else "win"
    (tmp_path / "wheels" / folder).mkdir(parents=True)
    (tmp_path / "wheels" / folder /
     "pillow-12.2.0-cp312-cp312-manylinux_2_17_x86_64.whl").write_bytes(
         b"fake wheel")
    fail = SimpleNamespace(returncode=1, stderr=b"ERROR: no network")
    ok = installmod._ensure_pillow(
        "python3", run=lambda *a, **k: fail, base=tmp_path)
    assert ok is False
    out = capsys.readouterr().out
    assert "Pillow did not install" in out
    assert "no network" in out
    assert "Run the installer again" in out
    # V36 (Nov 18): the by-hand remedy is the VENV command,
    # never bare "pip install Pillow".
    assert "-m pip install Pillow" in out


def test_install_pyaudiowpatch_already_installed(tmp_path, capsys):
    # V40.1 (Nov 24, 2026): the system-sound library step —
    # PyPI first, bundled wheel fallback, import-checked.
    # The import probe already passes, so nothing is installed.
    ok = installmod._install_pyaudiowpatch(
        "python",
        run=lambda *a, **k: SimpleNamespace(
            returncode=0, stdout=b"", stderr=b""),
        base=tmp_path, is_windows=True)
    assert ok is True
    assert "already installed" in capsys.readouterr().out


def test_install_pyaudiowpatch_pypi_then_bundled(tmp_path, capsys):
    # V40.1: PyPI is tried first; when it cannot be reached,
    # the bundled wheel installs offline on its own and says so.
    (tmp_path / "wheels" / "win").mkdir(parents=True)
    (tmp_path / "wheels" / "win" /
     "pyaudiowpatch-0.2.12.9-cp312-cp312-win_amd64.whl").write_bytes(
         b"fake wheel")
    results = [
        SimpleNamespace(returncode=1, stdout=b"", stderr=b""),
        SimpleNamespace(returncode=1, stderr=b"ERROR: fake failure"),
        SimpleNamespace(returncode=1, stdout=b"", stderr=b""),
        SimpleNamespace(returncode=0, stdout=b"", stderr=b""),
        SimpleNamespace(returncode=0, stdout=b"", stderr=b""),
    ]
    calls = []

    def run(*args, **kwargs):
        calls.append(args[0])
        return results.pop(0)

    ok = installmod._install_pyaudiowpatch(
        "python", run=run, base=tmp_path, is_windows=True)
    assert ok is True
    pip_calls = [c for c in calls if "install" in c]
    assert len(pip_calls) == 2
    assert "--no-index" not in pip_calls[0]
    assert "--no-index" in pip_calls[1]
    assert "pyaudiowpatch" in pip_calls[0]
    out = capsys.readouterr().out
    assert "bundled wheel" in out


def test_install_pyaudiowpatch_no_wheel_says_so_plainly(
        tmp_path, capsys):
    # V40.1: on Python 3.14/3.15 PyAudioWPatch has no wheel at
    # all — the step says so plainly instead of failing
    # silently, and system-sound listening just stays off.
    fail = SimpleNamespace(returncode=1, stdout=b"", stderr=b"")
    ok = installmod._install_pyaudiowpatch(
        "python", run=lambda *a, **k: fail, base=tmp_path,
        is_windows=True, version=(3, 14))
    assert ok is False
    out = capsys.readouterr().out
    assert "has no wheel" in out
    assert "3.14" in out
    assert "pyaudiowpatch" in out


def test_install_pyaudiowpatch_skipped_off_windows(tmp_path, capsys):
    # Windows only: on Linux/Mac there is nothing to install
    # and the step says nothing.
    ok = installmod._install_pyaudiowpatch(
        "python",
        run=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("no run expected off Windows")),
        base=tmp_path, is_windows=False)
    assert ok is True
    assert capsys.readouterr().out == ""


# ----------------------------------------------------------------
# _verify_avatar: the avatar can actually load, not just import PIL
# ----------------------------------------------------------------

def test_verify_avatar_success(tmp_path, capsys):
    calls = []

    def run(*args, **kwargs):
        calls.append(args[0])
        return SimpleNamespace(returncode=0,
                               stdout=b"AVATAR_OK (300, 300)\n",
                               stderr=b"")

    ok = installmod._verify_avatar("python3", base=tmp_path, run=run)
    assert ok is True
    assert len(calls) == 1
    script = calls[0][calls[0].index("-c") + 1]
    assert "PuppetRenderer" in script
    assert "render()" in script
    out = capsys.readouterr().out
    assert "the avatar loads" in out


def test_verify_avatar_pillow_missing_says_why(tmp_path, capsys):
    run = lambda *a, **k: SimpleNamespace(
        returncode=1, stdout=b"",
        stderr=b"ModuleNotFoundError: No module named 'PIL'\n")
    ok = installmod._verify_avatar("python3", base=tmp_path, run=run)
    assert ok is False
    out = capsys.readouterr().out
    assert "Pillow is not installed" in out
    assert "the avatar will stay off" in out
    assert "Run the installer again" in out
    # V36 (Nov 18): the by-hand remedy is the VENV command,
    # never bare "pip install Pillow".
    assert "-m pip install Pillow" in out


def test_verify_avatar_piece_missing_says_why(tmp_path, capsys):
    run = lambda *a, **k: SimpleNamespace(
        returncode=1, stdout=b"",
        stderr=b"FileNotFoundError: avatar piece missing: eyes.png\n")
    ok = installmod._verify_avatar("python3", base=tmp_path, run=run)
    assert ok is False
    out = capsys.readouterr().out
    assert "an avatar art file is missing" in out


def test_verify_avatar_check_failure_never_raises(tmp_path, capsys):
    def run(*args, **kwargs):
        raise OSError("boom")

    ok = installmod._verify_avatar("python3", base=tmp_path, run=run)
    assert ok is False
    out = capsys.readouterr().out
    assert "could not be checked" in out


def test_verify_avatar_is_called_at_the_end_of_install():
    # Step 7 in main(): the check runs at the end of the install,
    # not just when something asks for it.
    src = (BASE / "install.py").read_text(encoding="utf-8")
    assert "_verify_avatar(py, BASE)" in src
    assert "_ensure_pillow(py)" in src


# ----------------------------------------------------------------
# Bundled-first: small models, Piper, CLAP, ffmpeg, GPT4All.
# Chromium is NOT in the V36 zip (Bunny, Nov 18 ~17:33: the zip
# goes out without it; the full unzipped folder on Drive has it).
# The download-on-first-need path in tools/browser.py is how the
# zip gets Chromium; _bundled_chromium_exe finds the tree copy
# (which ships in the folder).
# ----------------------------------------------------------------

def test_small_models_bundled_present_never_downloads(capsys):
    # The real tree: both small models are there and match, so no
    # "missing or damaged" line and no download.
    installmod._install_small_models(BASE)
    out = capsys.readouterr().out
    assert "bundled in the zip" in out
    assert "missing or damaged" not in out


def test_small_models_missing_says_so_plainly(tmp_path, monkeypatch,
                                              capsys):
    monkeypatch.setattr(automod, "install_small_models",
                        lambda base: [])
    installmod._install_small_models(tmp_path)
    out = capsys.readouterr().out
    assert "missing or damaged" in out


class _FakePiperResp:
    """urlopen stand-in for the Piper tests: returns wrong
    bytes, so the size+SHA check refuses the download. read()
    takes a size, like a real response — the installer streams
    in 1 MB chunks, never read() with no argument."""

    def __init__(self):
        self._data = b"not the voice"
        self._pos = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        if self._pos >= len(self._data):
            return b""
        end = len(self._data) if n is None or n < 0 else min(
            len(self._data), self._pos + n)
        chunk = self._data[self._pos:end]
        self._pos = end
        return chunk


def test_piper_bundled_present(capsys):
    assert installmod._install_piper_voice(BASE) is True
    assert "already there, bundled in voices/" in capsys.readouterr().out


def test_piper_damaged_downloads_automatically_no_question(
        tmp_path, monkeypatch, capsys):
    # V36 (Nov 18): the Piper voice downloads AUTOMATICALLY —
    # no question. A damaged bundled copy is replaced with a
    # fresh download; here the download is faked with wrong
    # bytes, so the size+SHA check refuses it plainly.
    (tmp_path / "voices").mkdir()
    (tmp_path / "voices" / "en_US-lessac-medium.onnx").write_bytes(
        b"not the voice")
    (tmp_path / "voices" /
     "en_US-lessac-medium.onnx.json").write_text("{}")
    monkeypatch.setattr(
        installmod, "ask",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("the Piper install asked a question")))
    monkeypatch.setattr(
        installmod.urllib.request, "urlopen",
        lambda *a, **k: _FakePiperResp())
    ok = installmod._install_piper_voice(tmp_path)
    assert ok is False
    out = capsys.readouterr().out
    assert "damaged" in out
    assert "downloading it now" in out
    assert "does not match the official file" in out


def test_piper_missing_downloads_automatically_no_question(
        tmp_path, monkeypatch, capsys):
    # Same, for a missing bundled copy: no question, a fresh
    # download is attempted, and a mismatching download is
    # refused plainly.
    monkeypatch.setattr(
        installmod, "ask",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("the Piper install asked a question")))
    monkeypatch.setattr(
        installmod.urllib.request, "urlopen",
        lambda *a, **k: _FakePiperResp())
    ok = installmod._install_piper_voice(tmp_path)
    assert ok is False
    out = capsys.readouterr().out
    assert "missing from voices/" in out
    assert "downloading it now" in out
    assert "does not match the official file" in out


def test_clap_bundled_present(capsys):
    assert installmod._install_clap(BASE) is True
    assert "already there, bundled in models/clap_general/" \
        in capsys.readouterr().out


def test_clap_missing_says_so(tmp_path, capsys):
    ok = installmod._install_clap(tmp_path, ask_fn=lambda q: False)
    assert ok is False
    assert "missing from models/clap_general/" in capsys.readouterr().out


def test_clap_damaged_names_the_file(tmp_path, capsys):
    d = tmp_path / "models" / "clap_general"
    d.mkdir(parents=True)
    (d / "config.json").write_bytes(b"wrong")
    ok = installmod._install_clap(tmp_path, ask_fn=lambda q: False)
    assert ok is False
    out = capsys.readouterr().out
    assert "damaged" in out
    assert "config.json" in out


def test_ffmpeg_bundled_present(capsys):
    assert installmod._install_ffmpeg(BASE) is True
    assert "bundled in bin/" in capsys.readouterr().out


def test_ffmpeg_missing_says_so(tmp_path, capsys):
    ok = installmod._install_ffmpeg(
        tmp_path, ask_fn=lambda q: False, which=lambda _: None)
    assert ok is False
    assert "not installed" in capsys.readouterr().out


def test_gpt4all_bundled_wheel_installs(tmp_path, monkeypatch, capsys):
    wheel = tmp_path / "vendor" / "gpt4all" / "fake.whl"
    wheel.parent.mkdir(parents=True)
    wheel.write_bytes(b"fake wheel")
    sha = hashlib.sha256(b"fake wheel").hexdigest()
    spec = ("fake.whl", "https://example.invalid/fake.whl", 10, sha)
    monkeypatch.setattr(installmod, "_bundled_gpt4all_wheel",
                        lambda base: (wheel, spec))
    calls = []
    ok = installmod._install_bundled_gpt4all(
        tmp_path, "python3",
        run=lambda *a, **k: calls.append(a[0]) or _ok_run())
    assert ok is True
    assert str(wheel) in calls[0]
    assert "bundled wheel" in capsys.readouterr().out


def test_gpt4all_damaged_wheel_falls_back(tmp_path, monkeypatch, capsys):
    wheel = tmp_path / "vendor" / "gpt4all" / "fake.whl"
    wheel.parent.mkdir(parents=True)
    wheel.write_bytes(b"fake wheel")
    spec = ("fake.whl", "https://example.invalid/fake.whl", 10,
            "0" * 64)
    monkeypatch.setattr(installmod, "_bundled_gpt4all_wheel",
                        lambda base: (wheel, spec))
    ok = installmod._install_bundled_gpt4all(
        tmp_path, "python3", run=lambda *a, **k: _ok_run())
    assert ok is False
    assert "damaged" in capsys.readouterr().out


def test_chromium_bundled_present():
    # The bundled copy is in the dev tree (it ships in the full
    # unzipped folder on Drive, not in the V36 zip — Bunny,
    # Nov 18 ~17:33). _bundled_chromium_exe finds the tree copy.
    # _dev_tree(), not BASE: the pack suite runs in staging,
    # which is Chromium-out by design and has no copy.
    exe = installmod._bundled_chromium_exe(_dev_tree())
    assert exe is not None
    assert exe.name in ("chrome", "chrome.exe")
    assert exe.is_file()


def test_chromium_headless_shell_alone_is_not_a_browser(tmp_path):
    # The headless shell is not a browser Playwright can open as
    # Chromium: a tree with only it must not count as bundled.
    d = (tmp_path / "vendor" / "ms-playwright"
         / "chromium_headless_shell-1254" / "chrome-linux")
    d.mkdir(parents=True)
    (d / "chrome-headless-shell").write_bytes(b"fake")
    assert installmod._bundled_chromium_exe(tmp_path) is None


def test_chromium_missing(tmp_path):
    assert installmod._bundled_chromium_exe(tmp_path) is None


def test_chromium_new_layout_linux64_found(tmp_path):
    # Newer Playwright downloads Chrome for Testing as
    # chromium-<rev>/chrome-linux64/chrome (v1255), not
    # chrome-linux/chrome (v1254, the pinned 1.65.0 layout).
    # The detector must see the new layout too, or a successful
    # download would be reported as missing.
    for mod in (installmod, depmod):
        exe = (tmp_path / "vendor" / "ms-playwright" / "chromium-1255"
               / "chrome-linux64" / "chrome")
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"fake")
        assert mod._bundled_chromium_exe(tmp_path) == exe
        exe.unlink()


def test_chromium_new_layout_win64_found(tmp_path):
    # Same, Windows side: chrome-win64/chrome.exe.
    exe = (tmp_path / "vendor" / "ms-playwright" / "chromium-1255"
           / "chrome-win64" / "chrome.exe")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"fake")
    assert installmod._bundled_chromium_exe(tmp_path) == exe


def test_launchers_point_at_bundled_helpers():
    texts = installmod._launcher_texts()
    assert set(texts) == {"run-wren.bat", "run-wren.sh",
                          "run-wren-gui.bat", "run-wren-gui.sh"}
    for name, text in texts.items():
        assert "PLAYWRIGHT_BROWSERS_PATH" in text, name
        assert "ms-playwright" in text, name
        assert "bin" in text, name
    # V36: the Chromium path is set ONLY when a bundled copy is
    # still there (older installs) — an unconditional set would
    # point Playwright at the empty vendor dir on a fresh V36
    # install and break the downloaded Chromium.
    assert 'if exist "%~dp0vendor\\ms-playwright" set ' in \
        texts["run-wren.bat"]
    assert 'if exist "%~dp0vendor\\ms-playwright" set ' in \
        texts["run-wren-gui.bat"]
    assert 'if [ -d "$DIR/vendor/ms-playwright" ]; then' in \
        texts["run-wren.sh"]
    assert 'if [ -d "$DIR/vendor/ms-playwright" ]; then' in \
        texts["run-wren-gui.sh"]
    assert 'PATH=%~dp0bin;%PATH%' in texts["run-wren.bat"]
    assert 'PATH="$DIR/bin:$PATH"' in texts["run-wren.sh"]


# ----------------------------------------------------------------
# dependency_check: the new bundled checks
# ----------------------------------------------------------------

def test_depcheck_clap_present():
    ok, detail = depmod._check_clap(BASE)
    assert ok is True
    assert "matches the official files" in detail


def test_depcheck_clap_missing(tmp_path):
    ok, detail = depmod._check_clap(tmp_path)
    assert ok is None
    assert "not in models/" in detail


def test_depcheck_clap_damaged(tmp_path):
    d = tmp_path / "models" / "clap_general"
    d.mkdir(parents=True)
    (d / "config.json").write_bytes(b"wrong")
    ok, detail = depmod._check_clap(tmp_path)
    assert ok is False
    assert "damaged" in detail
    assert "config.json" in detail


def test_depcheck_voice_missing_names_packages_and_the_real_fix(monkeypatch):
    # V36 (Nov 18): the missing-voice message used to say "run
    # the installer again (it installs them from the bundled
    # wheels, no internet needed)" — a lie on a Python the
    # installer has no wheels for. It now names what is
    # missing and the one real thing to do (run the installer
    # again — it installs them on its own now), and never
    # promises no internet.
    monkeypatch.setattr(
        depmod, "_import_ok",
        lambda py, m: m not in ("vosk", "onnxruntime"))
    ok, detail = depmod._check_voice_wheels("python3")
    assert ok is False
    assert "Voice packages missing: vosk, onnxruntime." in detail
    assert "run the installer again" in detail
    assert "installs them on its own now" in detail
    assert "no internet needed" not in detail
    assert "pip install vosk onnxruntime" in detail


def test_depcheck_voice_sounddevice_portaudio_names_the_system_fix(
        monkeypatch):
    # V36 (Nov 18): sounddevice is only a wrapper around the
    # system PortAudio library — pip installs the package
    # fine, but the import still fails on a Linux box without
    # libportaudio2. The message must not say "pip install
    # sounddevice" for that — pip cannot fix it. It names
    # PortAudio and the one real thing to do.
    monkeypatch.setattr(
        depmod, "_import_ok",
        lambda py, m: m != "sounddevice")
    monkeypatch.setattr(
        depmod, "_import_error",
        lambda py, m: ("Traceback (most recent call last):\n"
                       "OSError: PortAudio library not found\n")
        if m == "sounddevice" else "")
    ok, detail = depmod._check_voice_wheels("python3")
    assert ok is False
    assert "PortAudio" in detail
    assert "sudo apt install libportaudio2" in detail
    assert "pip install sounddevice" not in detail


def test_depcheck_voice_all_present(monkeypatch):
    monkeypatch.setattr(depmod, "_import_ok", lambda py, m: True)
    ok, detail = depmod._check_voice_wheels("python3")
    assert ok is True
    assert "all installed" in detail


def test_depcheck_ffmpeg_present():
    ok, detail = depmod._check_ffmpeg(BASE)
    assert ok is True
    assert "bundled copy in bin/" in detail


def test_depcheck_ffmpeg_damaged(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "ffmpeg").write_bytes(b"wrong")
    ok, detail = depmod._check_ffmpeg(tmp_path)
    assert ok is False
    assert "damaged" in detail


def test_depcheck_ffmpeg_missing(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda *a, **k: None)
    ok, detail = depmod._check_ffmpeg(tmp_path)
    assert ok is None
    assert "not installed" in detail


def test_depcheck_chromium_present():
    # The dev tree copy — _dev_tree(), not BASE (see
    # test_chromium_bundled_present: staging is Chromium-out).
    ok, detail = depmod._check_chromium(_dev_tree())
    assert ok is True
    assert "bundled copy in vendor/ms-playwright/" in detail


def test_depcheck_chromium_missing(tmp_path):
    ok, detail = depmod._check_chromium(tmp_path)
    assert ok is None
    assert "not downloaded yet" in detail
    assert "first time its own browser is needed" in detail


def test_depcheck_chromium_downloaded_cache_found(tmp_path, monkeypatch):
    # A Chromium Playwright downloaded itself into its own cache
    # counts as present — that is the V36 shape, no bundle.
    home = tmp_path / "home"
    exe = (home / ".cache" / "ms-playwright" / "chromium-1254"
           / "chrome-linux" / "chrome")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"fake")
    monkeypatch.setenv("HOME", str(home))
    ok, detail = depmod._check_chromium(tmp_path)
    assert ok is True
    assert "downloaded copy" in detail


def test_depcheck_chromium_downloaded_cache_new_layout(tmp_path, monkeypatch):
    # Same, for the newer Chrome-for-Testing layout in the
    # downloaded cache (chromium-1255/chrome-linux64/chrome).
    home = tmp_path / "home"
    exe = (home / ".cache" / "ms-playwright" / "chromium-1255"
           / "chrome-linux64" / "chrome")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"fake")
    monkeypatch.setenv("HOME", str(home))
    ok, detail = depmod._check_chromium(tmp_path)
    assert ok is True
    assert "downloaded copy" in detail


def test_depcheck_runner_damaged():
    # The real bundled runner is whole; a wrong-content copy is
    # damaged; a runner from PATH is never hash-checked.
    assert depmod._bundled_runner_damaged(
        BASE, BASE / "bin" / "llama-server") == []
    assert depmod._bundled_runner_damaged(
        BASE, Path("/usr/bin/llama-server")) is None


def test_depcheck_runner_damaged_names_the_file(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "llama-server").write_bytes(b"wrong")
    assert depmod._bundled_runner_damaged(
        tmp_path, tmp_path / "bin" / "llama-server") == ["llama-server"]


def test_depcheck_check_names():
    names = [c["name"] for c in
             depmod.check(BASE, auto_repair=False)["checks"]]
    assert names == ["runner", "vc_runtime", "linux_runner_libs",
                     "voice_wheels",
                     "vosk_model", "small_models", "starter_model",
                     "piper_voice", "titanet", "clap", "ffmpeg",
                     "chromium"]


def test_depcheck_linux_runner_libs_present():
    # V40.1 (Nov 24, 2026): the Linux half of the VC-runtime
    # check — libgomp, libssl, libcrypto and libstdc++ are all
    # on this box, so the check passes.
    ok, detail = depmod._check_linux_runner_libs()
    assert ok is True
    assert "libgomp" in detail
    assert "libssl" in detail


def test_depcheck_linux_runner_libs_missing_names_the_apt_line(
        monkeypatch):
    # V40.1: a missing library names the apt package, in plain
    # words, with the command to run.
    monkeypatch.setattr("ctypes.util.find_library",
                        lambda name: None if name in ("gomp", "ssl")
                        else "libx")
    ok, detail = depmod._check_linux_runner_libs()
    assert ok is False
    assert "libgomp" in detail
    assert "sudo apt install libgomp1 libssl3" in detail


def test_depcheck_titanet_missing_says_optional_and_say_yes():
    # V40.1 (Nov 24, 2026): the sherpa note says voice
    # separation is optional and to say yes at the installer's
    # voice-separation step — it never claims a decline
    # happened (no decline is recorded anywhere).
    ok, detail = depmod._check_titanet(BASE)
    assert ok is None
    assert "optional" in detail.lower()
    assert "say yes" in detail.lower()
    assert "declined" not in detail.lower()
    assert "said no" not in detail.lower()


def test_depcheck_runner_tries_every_candidate(tmp_path, monkeypatch):
    # V40.1 (Nov 24, 2026): the check used to take the first
    # candidate and fail on it — on the tester's machine that
    # was the Linux binary in a Windows tree, and the brain
    # still loaded on the real Windows runner afterwards,
    # leaving a stale warning standing. Now every candidate
    # is tried and the check passes on the first that answers.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "llama-server").write_bytes(b"\x7fELF fake")
    (bin_dir / "llama-server").chmod(0o755)
    (bin_dir / "llama").write_bytes(b"#!/bin/sh\n")
    (bin_dir / "llama").chmod(0o755)

    def fake_smoke(path, run=None):
        return (False, "boom") if path.endswith("llama-server") \
            else (True, "")

    monkeypatch.setattr(automod, "_smoke_test_runner", fake_smoke)
    monkeypatch.setattr(automod.shutil, "which", lambda name: None)
    ok, detail = depmod._check_runner(tmp_path, sys.executable)
    assert ok is True
    assert str(bin_dir / "llama") in detail


def test_depcheck_runner_reports_the_first_failure(tmp_path, monkeypatch):
    # V40.1: when no candidate answers, the failure names the
    # first one that was there (not a later PATH miss).
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "llama-server").write_bytes(b"\x7fELF fake")
    (bin_dir / "llama-server").chmod(0o755)
    monkeypatch.setattr(
        automod, "_smoke_test_runner",
        lambda path, run=None: (False, "boom"))
    monkeypatch.setattr(automod.shutil, "which", lambda name: None)
    ok, detail = depmod._check_runner(tmp_path, sys.executable)
    assert ok is False
    assert "will not run here" in detail
    assert "llama-server" in detail


# ----------------------------------------------------------------
# Pack manifest: every bundled file pinned, no brain GGUF
# ----------------------------------------------------------------

def test_pack_manifest_no_brain_gguf():
    mod = _load_pack_script()
    ggufs = [a for a in mod.ADD if a.endswith(".gguf")]
    assert set(ggufs) == HELPER_GGUFS, ggufs


def test_pack_manifest_add_files_exist_in_tree():
    mod = _load_pack_script()
    missing = [a for a in mod.ADD if not (BASE / a).exists()]
    assert missing == []


def test_pack_manifest_bundled_hashes_match_tree():
    mod = _load_pack_script()
    # 51 original pins + 28 picture-config pins (Nov 18).
    assert len(mod.BUNDLED_FILES) == 79
    for rel, size, sha in mod.BUNDLED_FILES:
        assert mod._sha256_matches(BASE / rel, size, sha), rel


def test_pack_manifest_has_no_chromium():
    # The V36 zip ships WITHOUT Chromium (Bunny, Nov 18 ~17:33).
    # The pack script must not load Chromium pins, and its zip
    # verify must refuse any Chromium file in the zip.
    src = Path(_load_pack_script().__file__).read_text(encoding="utf-8")
    assert "def _load_chromium_pins" not in src
    assert "CHROMIUM_PINS" not in src
    assert 'assert not any(n.startswith("vendor/ms-playwright/")' in src


def test_chromium_pins_file_for_folder_build():
    # The unzipped Drive folder DOES carry Chromium; its pins file
    # (chromium_pins_v36.json, generated Nov 18 2026 from the tree)
    # is what the folder build verifies against. The pack script
    # no longer reads it — this test keeps the pins honest.
    import json
    pins_path = (Path(__file__).resolve().parent.parent.parent
                 / "chromium_pins_v36.json")
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    assert len(pins) == 1184
    mod = _load_pack_script()
    expected = {
        "vendor/ms-playwright/chromium-1254/chrome-linux/chrome":
            309243208,
        "vendor/ms-playwright/chromium-1254/chrome-win/chrome.exe":
            4232704,
        "vendor/ms-playwright/chromium_headless_shell-1254/chrome-linux/chrome-headless-shell":
            216599888,
        "vendor/ms-playwright/chromium_headless_shell-1254/chrome-win/chrome-headless-shell.exe":
            224961536,
    }
    for rel, size in expected.items():
        assert pins[rel][0] == size, rel
        # The tree copy — _dev_tree(), not BASE: staging is
        # Chromium-out and has no such files to hash.
        assert mod._sha256_matches(_dev_tree() / rel, size, pins[rel][1]), rel
    for rel in (
            "vendor/ms-playwright/chromium-1254/chrome-linux/chrome",
            "vendor/ms-playwright/ffmpeg-1013/ffmpeg-linux",
            "vendor/ms-playwright/chromium_headless_shell-1254/chrome-win/chrome-headless-shell.exe"):
        size, sha = pins[rel]
        assert mod._sha256_matches(_dev_tree() / rel, size, sha), rel


def test_pack_manifest_size_gate_value():
    mod = _load_pack_script()
    # 1 GB (coordinator call, Nov 18): the measured estimate is
    # 903 MB — the 750 MB gate was set from a ~680 MB estimate
    # that did not count the GPT4All wheels (241 MB) and ffmpeg
    # (185 MB). Still the small Chromium-out zip; the full folder
    # with Chromium goes on Drive unzipped beside it.
    assert mod.MAX_ZIP_BYTES == 1024 * 1024 * 1024
    assert callable(mod.estimate_zip_size)
    assert callable(mod.verify_bundled_files)


def test_pack_manifest_about_models():
    mod = _load_pack_script()
    assert mod.ABOUT_MODELS_SRC.is_file()
    text = " ".join(mod.ABOUT_MODELS_SRC.read_text(
        encoding="utf-8").split())
    assert "no language model is bundled in this zip" in text


def test_depcheck_voice_missing_repairs_itself_at_startup(monkeypatch):
    # V36 (Nov 18, installer guarantee): the startup check
    # does not just report missing voice packages — with
    # auto_repair it RUNS the install itself (newest from PyPI
    # first, bundled wheels as fallback) and verifies by
    # import after. The PortAudio case is excluded: sounddevice
    # IS installed there, so no pip call can fix it.
    state = {"installed": False}

    def _import_ok(py, m):
        if m in ("vosk", "onnxruntime"):
            return state["installed"]
        return True

    class _FakeInstaller:
        def _install_voice_wheels(self, py, run=None, base=None):
            state["installed"] = True

    monkeypatch.setattr(depmod, "_import_ok", _import_ok)
    monkeypatch.setattr(depmod, "_install_module",
                        lambda: _FakeInstaller())
    ok, detail = depmod._check_voice_wheels("python3", auto_repair=True)
    assert ok is True
    assert "installed at startup" in detail
    assert "verified by import" in detail


def test_depcheck_voice_no_repair_without_auto_repair(monkeypatch):
    # Without auto_repair the check only reports — the
    # installer is not run on a plain status probe.
    calls = []

    class _FakeInstaller:
        def _install_voice_wheels(self, py, run=None, base=None):
            calls.append(py)

    monkeypatch.setattr(
        depmod, "_import_ok",
        lambda py, m: m not in ("vosk", "onnxruntime"))
    monkeypatch.setattr(depmod, "_install_module",
                        lambda: _FakeInstaller())
    ok, detail = depmod._check_voice_wheels("python3")
    assert ok is False
    assert calls == []
    assert "Voice packages missing: vosk, onnxruntime." in detail


class _FailingResp:
    """urlopen stand-in whose read() raises: the connection
    drops mid-download."""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        raise ConnectionError("the connection dropped")


def test_download_streaming_reads_in_chunks(tmp_path, monkeypatch):
    # The download streams in 1 MB chunks — a 2 MB file is
    # never held whole in RAM — and nothing lands at the final
    # path until the caller moves it there.
    seen = []
    data = b"x" * (2 * 1024 * 1024 + 10)

    class Resp:
        def __init__(self):
            self._pos = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            seen.append(n)
            if self._pos >= len(data):
                return b""
            end = min(len(data), self._pos + n)
            chunk = data[self._pos:end]
            self._pos = end
            return chunk

    monkeypatch.setattr(
        installmod.urllib.request, "urlopen",
        lambda *a, **k: Resp())
    dest = tmp_path / "voice.onnx"
    tmp = installmod._download_streaming(
        "http://x/voice.onnx", dest, 60)
    assert tmp is not None
    assert tmp.read_bytes() == data
    assert seen and all(n == 1024 * 1024 for n in seen)
    assert not dest.exists()
    tmp.unlink()


def test_download_streaming_failure_removes_the_temp(
        tmp_path, monkeypatch):
    monkeypatch.setattr(
        installmod.urllib.request, "urlopen",
        lambda *a, **k: _FailingResp())
    dest = tmp_path / "voice.onnx"
    assert installmod._download_streaming(
        "http://x/voice.onnx", dest, 60) is None
    assert list(tmp_path.iterdir()) == []


def test_piper_failed_download_leaves_no_partial_file(
        tmp_path, monkeypatch, capsys):
    # The old code wrote resp.read() straight to the final path,
    # so a dropped connection left a half-written voice file
    # behind pretending to be the real one.
    monkeypatch.setattr(
        installmod.urllib.request, "urlopen",
        lambda *a, **k: _FailingResp())
    ok = installmod._install_piper_voice(tmp_path)
    assert ok is False
    assert "did not download" in capsys.readouterr().out
    voices = tmp_path / "voices"
    assert not any(voices.iterdir()) if voices.exists() else True


def test_clap_failed_download_leaves_no_partial_file(
        tmp_path, monkeypatch, capsys):
    # The first file downloads, the second drops: no partial
    # file may be left behind in models/clap_general/.
    calls = []

    def _urlopen(url, timeout=None):
        calls.append(url)
        if len(calls) == 1:
            return _FakePiperResp()
        raise ConnectionError("the connection dropped")

    monkeypatch.setattr(
        installmod.urllib.request, "urlopen", _urlopen)
    ok = installmod._install_clap(tmp_path, ask_fn=lambda q: True)
    assert ok is False
    assert "did not download" in capsys.readouterr().out
    d = tmp_path / "models" / "clap_general"
    left = [p for p in d.rglob("*") if p.is_file()] if d.exists() else []
    assert left == []


def test_vc_runtime_uncheckable_is_not_present(monkeypatch):
    # An uncheckable VC runtime used to count as present, so a
    # Windows machine with a missing runtime started with no
    # warning and the brain server then failed to start. Now it
    # is None (unknown), which the caller lists as missing.
    class BrokenInstall:
        def _vc_redist_missing(self):
            raise RuntimeError("boom")

    monkeypatch.setattr(depmod.os, "name", "nt")
    monkeypatch.setattr(depmod, "_install_module",
                        lambda: BrokenInstall())
    ok, detail = depmod._check_vc_runtime()
    assert ok is None
    assert "could not be checked" in detail
    assert "not counted as present" in detail


def test_vc_runtime_unimportable_install_is_not_present(monkeypatch):
    monkeypatch.setattr(depmod.os, "name", "nt")
    monkeypatch.setattr(depmod, "_install_module", lambda: None)
    ok, detail = depmod._check_vc_runtime()
    assert ok is None
    assert "could not be checked" in detail
