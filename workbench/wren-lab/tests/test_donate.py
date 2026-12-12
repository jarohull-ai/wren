"""Tests for the Donate words and copy logic (V7, CLI removed
in V8; moved to its own tab, last in the tab row, in V19).

The Donate tab shows the same words in plain language — no
Donate button on the Chat tab, no pop-up, no nagging.
GUI-ONLY (Bunny, 2026-11-08): the CLI has no `donate`
command any more — the link is for Bunny's GUI version; the
CLI is Noor's own, just for Noor.

The text / copy logic is headless-testable; the live window
proof (the tab itself, tap-to-copy firing) lives in
tests/test_donate_tab.py — it needs a display and skips
plainly without one, run it under Xvfb (xvfb-run).
"""

import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import donate as donate_mod


# --- Shared text: panel and CLI can never disagree ---------------

def test_donate_text_carries_heading_detail_and_handle():
    text = donate_mod.donate_text()
    assert donate_mod.HEADING in text
    assert donate_mod.DETAIL in text
    assert donate_mod.HANDLE in text
    assert donate_mod.donate_lines() == [
        donate_mod.HEADING, donate_mod.DETAIL, donate_mod.HANDLE]


def test_donate_heading_is_bunnys_words():
    """Bunny's order (V40.9): the heading is her sentence —
    donate to help improve Wren and keep the project going."""
    assert donate_mod.HEADING == (
        "Please donate to help improve Wren and keep the project going.")
    assert donate_mod.DETAIL == "donate to $Zoeflapjacks on Cash App"
    assert donate_mod.HANDLE == "$Zoeflapjacks"


def test_github_link_is_on_the_donate_tab():
    """Bunny's order (V40.9): the Donate tab links to Wren on
    GitHub — the URL constant exists, and the tab builder
    builds a link row for it (same pattern as the Facebook
    contact link)."""
    import inspect

    from gui.app import WrenGui

    assert donate_mod.GITHUB_URL == "https://github.com/bunnyxoii/wren"
    assert donate_mod.GITHUB_LINE == (
        "Wren on GitHub: https://github.com/bunnyxoii/wren")
    build_src = inspect.getsource(WrenGui._build_donate)
    assert "GITHUB_URL" in build_src
    assert "donate_github_link" in build_src
    assert "Wren on GitHub: " in build_src
    assert "webbrowser.open" in build_src


def test_copy_handle_writes_the_handle_to_a_clipboard():
    """copy_handle works against any clipboard-shaped object —
    a Tk window qualifies, and so does this small fake."""
    seen = {}

    class FakeClipboard:
        def clipboard_clear(self):
            seen["cleared"] = True

        def clipboard_append(self, value):
            seen["value"] = value

    ok, message = donate_mod.copy_handle(FakeClipboard())
    assert ok is True
    assert seen == {"cleared": True, "value": "$Zoeflapjacks"}
    assert "$Zoeflapjacks" in message


def test_copy_handle_failure_says_so_and_names_the_handle():
    """A clipboard that cannot be written to is a plain reason
    plus the handle to copy by hand — never a crash."""
    class BrokenClipboard:
        def clipboard_clear(self):
            raise RuntimeError("no clipboard here")

        def clipboard_append(self, value):
            raise RuntimeError("no clipboard here")

    ok, message = donate_mod.copy_handle(BrokenClipboard())
    assert ok is False
    assert "$Zoeflapjacks" in message


# --- CLI: there is NO donate command -----------------------------
# GUI-ONLY RULE (Bunny, 2026-11-08): the donate link lives in
# the GUI version only — the CLI is Noor's own, just for Noor.
# The `donate` subcommand was removed from main.py in V8; the
# GUI Donate tab below stays.

def test_cli_has_no_donate_command():
    proc = subprocess.run(
        [sys.executable, "main.py", "donate"],
        cwd=str(BASE), capture_output=True, text=True, timeout=120)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert "$Zoeflapjacks" not in proc.stdout
    assert "invalid choice" in proc.stderr


# --- Live window proof -------------------------------------------
# V19: the Donate row moved off the Switches tab onto its own
# tab, last in the tab row — the live proof (tab is last, the
# Switches tab has no Donate box, tap-to-copy fires on the tab)
# lives in tests/test_donate_tab.py.
