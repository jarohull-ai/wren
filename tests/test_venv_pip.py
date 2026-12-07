"""Tests for tools/venv_pip.py (V36, Nov 18).

Wren runs from its own private .venv, so a bare "pip install
..." in a message installs into the SYSTEM Python and Wren
still cannot see the package — the tester proved it. Every
missing-dependency message must print the exact venv command
instead. These tests pin the helper; the per-site messages are
covered by the suites for those modules.
"""

import sys
import unittest
from unittest import mock
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import venv_pip


class VenvPipTest(unittest.TestCase):
    def test_explicit_py_wins(self):
        cmd = venv_pip.venv_pip_command(
            "vosk", "numpy", py=r"C:\Wren\.venv\Scripts\python.exe")
        self.assertEqual(
            cmd, r"C:\Wren\.venv\Scripts\python.exe -m pip install "
                 "vosk numpy")
        self.assertNotIn("\npip install", cmd)

    def test_linux_default_is_venv_bin_python(self):
        # On this Linux box, with no explicit py and a system
        # interpreter (not in a .venv), the default is the
        # relative Linux venv path — never bare "pip install".
        with mock.patch.object(sys, "executable", "/usr/bin/python3"):
            cmd = venv_pip.venv_pip_command("duckdb")
        self.assertTrue(cmd.startswith(".venv/bin/python -m pip install "))
        self.assertIn("duckdb", cmd)

    def test_venv_interpreter_is_used_as_is(self):
        cmd = venv_pip.venv_pip_command(
            "torch", py="/home/wren/.venv/bin/python")
        self.assertTrue(cmd.startswith(
            "/home/wren/.venv/bin/python -m pip install torch"))

    def test_piper_maps_to_piper_tts(self):
        # piper-tts 1.8.0 imports as `piper`, not `piper_tts` —
        # the pip name is piper-tts, the import name is piper.
        cmd = venv_pip.venv_pip_command_for_imports(
            "vosk", "piper", "numpy", py="python3")
        self.assertEqual(
            cmd, "python3 -m pip install vosk piper-tts numpy")

    def test_no_bare_pip_install_anywhere(self):
        # The command never contains a bare "pip install" —
        # every install goes through "<python> -m pip install".
        for cmd in (venv_pip.venv_pip_command("a", "b"),
                    venv_pip.venv_pip_command_for_imports("a")):
            self.assertIn("-m pip install", cmd)
            self.assertFalse(cmd.startswith("pip install"))


class EnsurePackagesTest(unittest.TestCase):
    def _fake_run(self, installed, pip_to_import=None):
        # installed: set of import names that "import" fine.
        # A pip install call adds its packages' imports.
        calls = []
        pip_to_import = pip_to_import or {}

        class _R:
            def __init__(self, rc):
                self.returncode = rc

        def run(cmd, **kw):
            calls.append(cmd)
            if "-c" in cmd:
                mod = cmd[cmd.index("-c") + 1].split()[-1]
                return _R(0 if mod in installed else 1)
            for pkg in cmd[cmd.index("install") + 1:]:
                installed.add(pip_to_import.get(pkg, pkg))
            return _R(0)

        return run, calls

    def test_already_installed_installs_nothing(self):
        run, calls = self._fake_run({"duckdb"})
        ok, detail = venv_pip.ensure_packages(
            "python3", ["duckdb"], run=run)
        self.assertTrue(ok)
        self.assertEqual([c for c in calls if "install" in c], [])

    def test_missing_installs_then_verifies_by_import(self):
        run, calls = self._fake_run(set())
        ok, detail = venv_pip.ensure_packages(
            "python3", ["duckdb"], run=run)
        self.assertTrue(ok)
        self.assertIn("verified by import", detail)
        pip_calls = [c for c in calls if "install" in c]
        self.assertEqual(len(pip_calls), 1)
        self.assertEqual(pip_calls[0][:4],
                         ["python3", "-m", "pip", "install"])

    def test_system_python_gets_break_system_packages(self):
        # PEP 668: a system Python refuses "pip install"
        # outright unless --break-system-packages is passed
        # (Nov 23: the duckdb auto-install always failed on
        # this box for exactly that). The flag goes on the
        # install call for a bare system python.
        run, calls = self._fake_run(set())
        ok, _detail = venv_pip.ensure_packages(
            "python3", ["duckdb"], run=run)
        self.assertTrue(ok)
        pip_calls = [c for c in calls if "install" in c]
        self.assertEqual(len(pip_calls), 1)
        self.assertIn("--break-system-packages", pip_calls[0])

    def test_venv_python_gets_no_break_flag(self):
        # A venv is exempt from PEP 668, so it never needs
        # the flag — and an old pip (< 23.1) would reject the
        # unknown option, so it must not be passed there.
        run, calls = self._fake_run(set())
        ok, _detail = venv_pip.ensure_packages(
            "/home/wren/.venv/bin/python", ["duckdb"], run=run)
        self.assertTrue(ok)
        pip_calls = [c for c in calls if "install" in c]
        self.assertEqual(len(pip_calls), 1)
        self.assertNotIn("--break-system-packages", pip_calls[0])

    def test_still_missing_after_retry_says_the_venv_command(self):
        # The import probe never passes: two pip attempts, then
        # a plain failure naming the venv command — never a
        # silent carry-on.
        class _R:
            def __init__(self, rc):
                self.returncode = rc

        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return _R(1)

        ok, detail = venv_pip.ensure_packages(
            "python3", ["duckdb"], run=run)
        self.assertFalse(ok)
        pip_calls = [c for c in calls if "install" in c]
        self.assertEqual(len(pip_calls), 2)
        self.assertIn("python3 -m pip install duckdb", detail)
        self.assertNotIn("\npip install", detail)

    def test_pip_ok_but_import_fails_says_so_plainly(self):
        # pip exits 0 but the import still fails (pyautogui
        # without a display is the known case): the message
        # must say "installed but still cannot be imported",
        # not "could not install".
        class _R:
            def __init__(self, rc):
                self.returncode = rc

        def run(cmd, **kw):
            if "-c" in cmd:
                return _R(1)
            return _R(0)

        ok, detail = venv_pip.ensure_packages(
            "python3", ["pyautogui"], run=run)
        self.assertFalse(ok)
        self.assertIn("still cannot be imported", detail)
        self.assertNotIn("Could not install", detail)
        self.assertIn("python3 -m pip install pyautogui", detail)

    def test_import_to_pip_mapping(self):
        # telegram imports as `telegram` but installs as
        # python-telegram-bot.
        run, calls = self._fake_run(
            set(), {"python-telegram-bot": "telegram"})
        ok, _ = venv_pip.ensure_packages(
            "python3", ["python-telegram-bot"], imports=["telegram"],
            pip_map={"telegram": "python-telegram-bot"}, run=run)
        self.assertTrue(ok)
        pip_calls = [c for c in calls if "install" in c]
        self.assertIn("python-telegram-bot", pip_calls[0])


if __name__ == "__main__":
    unittest.main()
