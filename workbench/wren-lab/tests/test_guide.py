"""Tests for the Guide tab text (Wren PC).

Mocked, no GUI needed except the two xvfb checks at the end:
the Guide tab builds and shows the full text, and an import
failure still shows the short fallback text instead of a blank
tab. The guide itself is plain language, one section per area,
each saying WHAT it does and HOW to do it - only things
actually built, no personal names, no prices, no donate link,
no placeholders.
"""

import re
import sys
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui.guide_text import GUIDE_TEXT
from gui.app import WrenGui

HEADINGS = [
    "1. TALKING TO WREN",
    "2. REMEMBERING",
    "3. PEOPLE YOU INTRODUCE",
    "4. TASKS, PROJECTS, AND ROUTINES",
    "5. WREN'S OPEN QUESTIONS - LETTERS AND THE VOICE OFFER",
    "6. VOICE AND HANDS-FREE",
    "7. THE AVATAR AND MOTION",
    "8. THE BLINKING EYE",
    "9. MODELS AND BRAIN SLOTS",
    "10. PICTURES AND MUSIC",
    "11. MAKING VIDEOS",
    "12. THE BUSINESS DESK AND MONEY BOOKS",
    "13. RESEARCH",
    "14. FILES AND CHORES",
    "15. THE ROOM AND THE LIVE TAB",
    "16. SWITCHES AND WHAT WREN NEVER DOES ALONE",
    "17. BACKUP AND RESTORE",
    "18. DIAGNOSTICS AND THE REVIEW TAB",
    "19. WHAT WREN CANNOT DO",
    "20. USE AT YOUR OWN RISK",
    "21. COMING - NOT IN THIS BUILD YET",
]

# Coverage the owner asked for: one spot phrase per area, so a
# section silently dropped shows up here.
COVERAGE = [
    "GPT4All",                    # runner choice
    "Open Questions",             # letters
    "voice offer",                # voice letters offer (lowered below)
    "avatar motion",
    "blinking eye",
    "ledger",
    "tax rate",
    "tasks.md",
    "Run my list",
    "Ask my files",
    "knowledge graph",
    "room-vision",
    "remote token",
    "manual-backup",
    "Run diagnostics",
    "two-model option",
    "think-and-speak",
    "Unattended access",
    "ffmpeg",                     # video maker
    "sync",
]

# Personal names: whole words only - "Same event changed" is not
# the name Sam, and "brain" is not the name Rain.
BANNED_NAMES = ["Mara", "Joe", "Priya", "Sam", "Jordan", "Violet",
                "Bunny", "Noor", "Rain", "Zoeflapjacks", "Huey"]

BANNED_PHRASES = ["TODO", "lorem", "placeholder", "TBD", "XXX",
                  "coming soon", "as an AI", "Cash App", "$"]


def test_guide_text_imports_and_is_long():
    """The guide is one constant, and it is detailed, not a stub."""
    assert isinstance(GUIDE_TEXT, str)
    assert len(GUIDE_TEXT) > 8000, (
        "guide is only %d chars - the owner asked for very detailed"
        % len(GUIDE_TEXT))


def test_guide_has_every_section_heading():
    """Every planned section is present, in order."""
    positions = [GUIDE_TEXT.index(h) for h in HEADINGS]
    assert positions == sorted(positions), (
        "section headings out of order")


def test_guide_covers_the_areas_asked_for():
    """One spot phrase per area the owner asked the guide to cover."""
    lowered = GUIDE_TEXT.lower()
    for phrase in COVERAGE:
        assert phrase.lower() in lowered, (
            "guide never mentions %r" % phrase)


def test_guide_has_no_placeholders_or_banned_phrases():
    """No TODOs, no lorem, no 'coming soon' inside the main sections,
    no AI-authorship phrases, no prices, no donate link."""
    lowered = GUIDE_TEXT.lower()
    for phrase in BANNED_PHRASES:
        assert phrase.lower() not in lowered, (
            "guide contains banned phrase %r" % phrase)


def test_guide_has_no_personal_names():
    """No test people, no real names - the guide speaks to 'you'."""
    for name in BANNED_NAMES:
        assert re.search(r"\b%s\b" % re.escape(name),
                         GUIDE_TEXT) is None, (
            "guide names %r" % name)


def test_guide_has_no_gendered_language_about_the_owner():
    """The owner is 'you' throughout - no he/she/his/her about them.
    Whole words only: 'other', 'whether' and 'together' are fine."""
    found = re.findall(r"\b(he|she|his|hers|him|her)\b",
                       GUIDE_TEXT, re.IGNORECASE)
    assert found == [], "gendered words about the owner: %r" % found


def test_guide_has_the_use_at_your_own_risk_section():
    """Bunny's own label, in her words: this AI can make its own
    decisions, and the builder is not responsible for what happens
    with it or how you use it. Near the end, in its own short
    section, plain language, no hedging."""
    assert "20. USE AT YOUR OWN RISK" in GUIDE_TEXT
    # The guide text is line-wrapped, so check the sentence with
    # whitespace flattened - the words are Bunny's, kept.
    flat = " ".join(GUIDE_TEXT.split())
    assert "can make its own decisions" in flat
    assert ("the builder of this AI software is not responsible "
            "for what happens with it or how you use it"
            ) in flat
    assert "Use at your own risk" in flat


def test_guide_coming_section_is_the_only_future_claim():
    """Future work lives only in the clearly-marked Coming section
    at the end - nothing before it claims a future piece. The word
    'coming' itself appears innocently twice before it ('sound is
    coming through the PC', 'someone coming in'), so those two
    phrases are set aside before the check."""
    coming_at = GUIDE_TEXT.index("21. COMING - NOT IN THIS BUILD YET")
    main = GUIDE_TEXT[:coming_at]
    assert "not in this build yet" not in main.lower()
    cleaned = main.lower().replace(
        "someone coming in", "").replace(
        "sound is coming through", "")
    assert "coming" not in cleaned, (
        "future claim outside the Coming section")


# --- GUI checks (need a display; Xvfb counts) -------------------

def _build_gui():
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    root.withdraw()
    return root, WrenGui(root)


def test_guide_tab_builds_and_shows_the_text():
    """The Guide tab builds and shows the full detailed text."""
    root, app = _build_gui()
    try:
        root.update_idletasks()
        widget = getattr(app, "_guide_text", None)
        assert widget is not None, "Guide tab text widget not stored"
        shown = widget.get("1.0", "end")
        assert shown.startswith("WREN - THE GUIDE")
        assert "21. COMING - NOT IN THIS BUILD YET" in shown
        assert len(shown) > 8000
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_guide_tab_falls_back_when_the_module_cannot_import(monkeypatch):
    """If the guide module ever fails to import, the tab still shows
    the short text - never a blank tab, never a crash."""
    root, app = _build_gui()
    try:
        root.update_idletasks()
        first = app._guide_text.get("1.0", "end")
        assert "TALKING TO WREN" in first
        root.destroy()
        monkeypatch.setitem(sys.modules, "gui.guide_text", None)
        root2, app2 = _build_gui()
        try:
            root2.update_idletasks()
            shown = app2._guide_text.get("1.0", "end")
            assert "Wren for PC" in shown
            assert "TALKING TO WREN" not in shown, (
                "fallback tab shows the full guide - the import "
                "failure did not take the fallback path")
        finally:
            try:
                root2.destroy()
            except tk.TclError:
                pass
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
