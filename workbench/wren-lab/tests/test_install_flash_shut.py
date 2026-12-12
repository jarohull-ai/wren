"""Installer flash-shut bug (Nov 2026): a non-technical owner
reported "the command prompt comes up and the window opens and
closes for them."

install-wren.bat was already fine — it pauses. The bugs were:
  1. install.py had no top-level try/except and no pause: a
     crash printed a traceback and the double-clicked window
     closed at once.
  2. run-wren.bat / run-wren-gui.bat (written by the installer)
     had no pause at all: a Wren that exits at once on an error
     flashed the window shut.

Fix: install.py catches any uncaught error, says in plain words
what went wrong and what to do, and pauses; known plain failures
(sys.exit(1)) pause too when install.py is double-clicked
directly; the .bat launchers pause on failure only (exit code
!= 0), never on success. INSTALL-README says at the very top
to double-click install-wren.bat, NOT install.py.

The sandbox has no Windows and no GUI, so the .bat text is
pinned here and the crash is proven by running install.py as a
subprocess. Live double-click proof on real Windows is
device-gated — never claimed here.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import install as installmod


# ----------------------------------------------------------------
# The .bat launchers: pause on failure, never on success
# ----------------------------------------------------------------

def test_run_wren_bat_pauses_on_failure_only():
    text = installmod._launcher_texts()["run-wren.bat"]
    assert "if errorlevel 1" in text
    assert "Wren stopped with an error" in text
    assert "staying open" in text
    # The pause sits inside the failure block, after the
    # errorlevel check — it is not an unconditional pause, so
    # a successful Wren still closes the window as before.
    assert text.index("if errorlevel 1") < text.index("pause")
    assert text.count("pause") == 1


def test_run_wren_gui_bat_pauses_on_failure_only():
    text = installmod._launcher_texts()["run-wren-gui.bat"]
    assert "if errorlevel 1" in text
    assert "Wren's window stopped with an error" in text
    assert "staying open" in text
    assert text.index("if errorlevel 1") < text.index("pause")
    assert text.count("pause") == 1


def test_write_launchers_writes_both_bats_with_pause(tmp_path):
    texts = installmod._write_launchers(tmp_path)
    for name in ("run-wren.bat", "run-wren-gui.bat",
                 "run-wren.sh", "run-wren-gui.sh"):
        assert (tmp_path / name).is_file()
        # read_bytes, not read_text: the .bat files use CRLF and
        # read_text() translates it away on Linux.
        assert (tmp_path / name).read_bytes() == texts[name].encode()
    for name in ("run-wren.bat", "run-wren-gui.bat"):
        written = (tmp_path / name).read_text()
        assert "if errorlevel 1" in written
        assert "pause" in written


def test_launcher_texts_have_exact_line_endings():
    # V36: the shipped V35 install-wren.bat was LF-only and the
    # window flashed shut on Windows. The launchers install.py
    # writes carry their endings explicitly — CRLF for the .bat
    # files, LF for the .sh files — and _write_launchers writes
    # with newline="" so they land byte-for-byte on every
    # platform (the default write would turn the .bat CRLF into
    # \\r\\r\\n on Windows).
    texts = installmod._launcher_texts()
    for name in ("run-wren.bat", "run-wren-gui.bat"):
        text = texts[name]
        assert text.count("\n") == text.count("\r\n") > 0, name
        assert "\r" not in text.replace("\r\n", ""), name
    for name in ("run-wren.sh", "run-wren-gui.sh"):
        text = texts[name]
        assert "\r" not in text, name
        assert text.count("\n") > 0, name


def test_install_wren_bat_in_tree_is_crlf():
    # V36: the tree copy of install-wren.bat was LF-only too
    # (87 lines, 0 CRLF) — the same bug the V35 zip shipped.
    # The pack script's verify_bat_crlf is the ship gate; this
    # is the early warning in the tree.
    data = (BASE / "install-wren.bat").read_bytes()
    lf = data.count(b"\n")
    assert lf > 0 and lf == data.count(b"\r\n"), \
        "install-wren.bat is not CRLF throughout (%d LF, %d CRLF)" \
        % (lf, data.count(b"\r\n"))


# ----------------------------------------------------------------
# install.py crash: plain words, no bare traceback, and it waits
# ----------------------------------------------------------------

def test_crash_hook_is_test_only_and_guarded_by_env():
    src = (BASE / "install.py").read_text(encoding="utf-8")
    assert 'os.environ.get("WREN_INSTALL_CRASH_TEST") == "1"' in src
    # No other way to raise it: the hook fires only on that
    # exact value, never in a real install.
    assert src.count("WREN_INSTALL_CRASH_TEST") == 2


def test_crashed_install_prints_plain_words_and_pauses():
    """Run install.py as a subprocess with the forced early
    crash, stdin open but nothing sent: it must still be
    waiting (the pause) — then one Enter lets it exit, with
    plain words and no bare traceback in the output."""
    env = dict(os.environ)
    env["WREN_INSTALL_CRASH_TEST"] = "1"
    proc = subprocess.Popen(
        [sys.executable, str(BASE / "install.py")],
        cwd=str(BASE), env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    try:
        # The crash happens at once; the pause must then hold
        # the process open while stdin stays silent.
        time.sleep(1.0)
        assert proc.poll() is None, \
            "crashed installer exited at once instead of pausing"
        proc.stdin.write("\n")
        proc.stdin.flush()
        out, _ = proc.communicate(timeout=15)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    assert proc.returncode == 1
    assert "Traceback (most recent call last)" not in out
    assert "The installer stopped because of an unexpected problem." in out
    assert "What to do:" in out
    assert "install-wren.bat" in out
    assert "not install.py" in out or "install.py" in out
    assert "Press Enter to close this window" in out


def test_say_install_crashed_is_plain_words_not_traceback(capsys):
    installmod._say_install_crashed(
        RuntimeError("something broke in a step"))
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert "unexpected problem" in out
    assert "something broke in a step" in out
    assert "What to do:" in out
    assert "install-wren.bat" in out


def test_pause_before_exit_returns_on_eof(monkeypatch):
    monkeypatch.setattr("builtins.input",
                        lambda *a, **k: (_ for _ in ()).throw(EOFError))
    installmod._pause_before_exit()  # must not raise, must not hang


# ----------------------------------------------------------------
# INSTALL-README: the right file to double-click, at the top
# ----------------------------------------------------------------

def test_readme_says_bat_not_py_at_the_very_top():
    text = (BASE / "INSTALL-README.md").read_text(encoding="utf-8")
    top = text[:500]
    assert "install-wren.bat" in top
    assert "NOT `install.py`" in top
    assert top.index("install-wren.bat") < top.index("install.py")


# ----------------------------------------------------------------
# install-wren.bat, no-Python branch: offer to fetch Python 3.12
# (Bunny, Nov 17: the person had no Python at all). The .bat is
# a static file in the tree root — no script generates it — so
# this pins its text. Windows live proof is device-gated.
# ----------------------------------------------------------------

def _bat_text():
    return (BASE / "install-wren.bat").read_text(encoding="utf-8")


def test_bat_no_python_branch_offers_to_fetch_python():
    text = _bat_text()
    assert "Python is not installed" in text
    assert "Do you want me to get Python for you?" in text
    # The offer comes before any download is attempted.
    assert text.index("Do you want me to get Python") < \
        text.index("winget install")
    # Saying no still ends plainly: the manual path + a pause.
    assert "https://www.python.org/downloads/" in text
    assert text.count("pause") >= 3
    assert "exit /b 1" in text


def test_bat_fetches_python_312_winget_first_then_python_org():
    text = _bat_text()
    # winget first (Windows 11 / recent Windows 10).
    assert "winget install -e --id Python.Python.3.12" in text
    assert "--accept-source-agreements" in text
    # Else the python.org installer: 3.12.10 was the last 3.12
    # release with binary installers, and 3.12 is the version
    # the tree's wheels are built for (see install.py).
    assert "https://www.python.org/ftp/python/3.12.10/" \
        "python-3.12.10-amd64.exe" in text
    assert "/quiet" in text and "PrependPath=1" in text
    # winget is tried before the python.org download.
    assert text.index("winget install") < \
        text.index("python-3.12.10-amd64.exe")
    # A failed fetch still ends plainly, with a pause.
    assert "I could not get Python for you automatically." in text


def test_bat_fetched_python_version_fits_the_tree():
    # What the .bat fetches must be a Python the installer
    # accepts and has wheels for: 3.10 <= 3.12 <= 3.13.
    assert installmod.MIN_PY <= (3, 12) <= installmod.TESTED_PY_MAX
    assert (3, 12) in installmod.WHEELED_PY
    assert "Python.Python.3.12" in _bat_text()


def test_bat_continues_the_install_after_fetching_python():
    text = _bat_text()
    fetch = text[text.index(":getpython"):]
    # After a fetch it runs install.py itself (explicit install
    # folders first — a fresh PATH does not reach this window —
    # then py / python), instead of just telling the owner to
    # double-click again.
    assert "install.py" in fetch
    assert r"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" in fetch
    assert "py install.py" in fetch
    # If even that cannot see the new Python, it says so plainly
    # and pauses instead of flashing shut.
    assert "cannot see it yet" in fetch
    assert "double-click install-wren.bat again" in fetch


def test_bat_still_runs_installer_when_python_present():
    text = _bat_text()
    assert "py install.py" in text
    assert "python install.py" in text
    # The success path still ends with a pause, as before.
    assert text.rstrip().endswith("pause")
