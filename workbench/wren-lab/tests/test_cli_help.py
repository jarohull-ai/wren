"""Every subcommand's --help must exit 0.

`finance --help` crashed with a raw traceback (2026-11-08):
argparse %-interpolates help strings, and "5% for" read as a
float format spec. The fix was escaping %% — and this test
makes sure no subcommand's help can crash the same way again.
--help exits inside argparse, before any dispatch, so running
it against the live tree touches no state.
"""

import re
import subprocess
import sys
import unittest
from pathlib import Path

TREE = Path(__file__).resolve().parent.parent
MAIN = TREE / "main.py"


def subcommand_names():
    """Subcommand names from the parser definitions in main.py."""
    names = re.findall(r'add_parser\("([^"]+)"', MAIN.read_text())
    return sorted(set(names))


class CliHelpTestCase(unittest.TestCase):
    def test_every_subcommand_help_exits_zero(self):
        names = subcommand_names()
        # The list must be real: if the parser ever loses a
        # subcommand, this test should notice, not go quiet.
        self.assertGreater(len(names), 20, names)
        for name in names:
            with self.subTest(subcommand=name):
                r = subprocess.run(
                    [sys.executable, str(MAIN), name, "--help"],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_finance_help_shows_percent_signs(self):
        # The original crash: "5% for" / "6% for" in the finance
        # help text. %% in the source must render as a plain %.
        r = subprocess.run(
            [sys.executable, str(MAIN), "finance", "--help"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("5% for", r.stdout)
        self.assertIn("6% for", r.stdout)


# Bare subcommands do the sensible thing (2026-11-09, Fix 3):
# "tasks" lists, "backup" shows status, the rest print a plain
# "unknown operation" line — never an argparse "arguments are
# required" error. Run in a temp copy of the tree, never the
# live one: bare commands dispatch for real now.
IGNORE = ("models", "bin", "runs", "__pycache__", ".git",
          "phase7-scratch", "phase7-clean-test")

# Bare invocation -> the safe read-only default it runs.
BARE_DEFAULTS = {
    "memory": "list", "brain": "status", "slots": "status",
    "curiosity": "list", "research": "sources", "sources": "list",
    "soak": "status", "sysaudio": "status", "sdr": "hardware",
    "net": "status", "voice": "status", "notes": "list",
    "tasks": "list", "tracker": "list", "backup": "status",
    "watch": "list",
}


class CliBareSubcommandTestCase(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "helper"
        shutil.copytree(TREE, self.root,
                        ignore=shutil.ignore_patterns(*IGNORE))

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        r = subprocess.run(
            [sys.executable, "main.py", *args], cwd=str(self.root),
            capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout + r.stderr

    def test_bare_subcommands_run_their_default(self):
        for name in sorted(BARE_DEFAULTS):
            with self.subTest(subcommand=name):
                rc, out = self._run(name)
                self.assertEqual(rc, 0, out)
                self.assertNotIn("Traceback", out)
                self.assertNotIn("arguments are required", out)

    def test_bare_signal_says_plainly_what_it_needs(self):
        # No safe default: every signal op needs a file or
        # hardware, so bare `signal` gets the plain message.
        rc, out = self._run("signal")
        self.assertEqual(rc, 2, out)
        self.assertIn("unknown signal operation", out)
        self.assertNotIn("Traceback", out)
        self.assertNotIn("arguments are required", out)

    def test_tool_with_domain_but_no_op_says_plainly(self):
        rc, out = self._run("tool", "physics")
        self.assertEqual(rc, 2, out)
        self.assertIn("unknown tool operation", out)
        self.assertNotIn("Traceback", out)


if __name__ == "__main__":
    unittest.main()
