"""The Donate tab (V19): Donate is its own tab, last in the
tab row — the same words as the old Switches-tab row (V7),
shown directly on the tab instead of behind a panel. The
Switches tab keeps everything else; only the Donate box
moved. No new links, no prices, the handle is still
$Zoeflapjacks.

The words and the build order are headless-testable. The
live window proof (tab is last, copy fires on the tab, no
Donate box left on Switches) needs a display and skips
plainly without one — run it under Xvfb (xvfb-run) to prove
it live. The switch reads/writes are faked in memory for
the life of each test, so the real switches file is never
touched.
"""

import inspect
import sys
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import donate as donate_mod
from gui import guide_text as guide_mod
from gui import switches_info
from gui.app import WrenGui


# --- Headless: the words never changed ---------------------------

def test_donate_words_unchanged():
    """The move relocates the words — it does not rewrite
    them. Same handle, same heading, same detail. (V40.9:
    the heading is Bunny's new sentence.)"""
    assert donate_mod.HANDLE == "$Zoeflapjacks"
    assert donate_mod.HEADING == (
        "Please donate to help improve Wren and keep the project going.")
    assert donate_mod.DETAIL == "donate to $Zoeflapjacks on Cash App"
    assert donate_mod.COPY_BUTTON_TEXT == \
        "Tap to copy $Zoeflapjacks"
    assert donate_mod.donate_lines() == [
        donate_mod.HEADING, donate_mod.DETAIL, donate_mod.HANDLE]
    assert donate_mod.donate_text() == "\n".join(
        donate_mod.donate_lines())


# --- Headless: the build order pins Donate last ------------------

def test_build_calls_donate_last_and_switches_has_no_donate():
    """_build() calls _build_donate after every other tab, and
    _build_switches no longer mentions donate at all. (V26:
    13 calls before the Images tab went away, 12 after —
    pictures live in chat now. V40.7: the Licenses tab joins
    between Review and Donate, 13 calls.)"""
    build_src = inspect.getsource(WrenGui._build)
    calls = [line.strip() for line in build_src.splitlines()
             if line.strip().startswith("self._build_")]
    assert calls[-1] == "self._build_donate()", calls
    assert calls[-2] == "self._build_licenses()", calls
    assert calls[-3] == "self._build_review()", calls
    assert len(calls) == 13, calls
    switches_src = inspect.getsource(WrenGui._build_switches)
    assert "donate" not in switches_src.lower()
    assert "Donate" not in switches_src


def test_contact_line_words_and_link_verbatim():
    """The Donate tab carries Bunny's own contact line, word
    for word, with her Facebook link exactly as given."""
    assert donate_mod.CONTACT_URL == (
        "https://www.facebook.com/profile.php?"
        "id=61595590571273&mibextid=ZbWKwL")
    assert donate_mod.CONTACT_LINE == (
        "For issues, contact the developer on Facebook at "
        "https://www.facebook.com/profile.php?"
        "id=61595590571273&mibextid=ZbWKwL")


def test_guide_no_longer_lists_donate_as_coming():
    """The Guide's Coming section listed a Donate tab of its
    own as not yet built — it is built now, so the bullet
    is gone (the section still lists what is really coming)."""
    coming = guide_mod.GUIDE_TEXT.split(
        "21. COMING - NOT IN THIS BUILD YET", 1)[1]
    assert "Donate tab" not in coming
    assert "model slot picker" in coming


# --- Live window proof (needs a display; Xvfb counts) -------------

def _fake_switches(monkeypatch):
    """Fake the switch store in memory: reads return a dict
    built over the real defaults, writes update that dict —
    the real switches file is never touched."""
    state = switches_info.read_switches()
    state.update({"avatar": True, "avatar_motion": False,
                  "avatar_size": "half", "handsfree": False,
                  "voice": False})

    def _read(switches_path=None):
        return dict(state)

    def _set_pair(on, size, switches_path=None):
        size = size if size in ("big", "half", "off") else "half"
        state["avatar"] = bool(on)
        state["avatar_size"] = size
        return True

    def _set_switch(key, value, switches_path=None, bundle=True):
        state[key] = bool(value)
        return True, ""

    monkeypatch.setattr(switches_info, "read_switches", _read)
    monkeypatch.setattr(switches_info, "set_avatar_pair", _set_pair)
    monkeypatch.setattr(switches_info, "set_switch", _set_switch)
    return state


def _texts(widget):
    out = []
    try:
        out.append(widget.cget("text"))
    except Exception:
        pass
    for child in widget.winfo_children():
        out.extend(_texts(child))
    return out


def test_donate_tab_is_last_and_copy_fires(monkeypatch):
    _fake_switches(monkeypatch)
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the Donate tab test (%s)" % e)
    try:
        root.withdraw()
        root.geometry("980x720")
        app = WrenGui(root)
        root.update_idletasks()
        root.update()

        titles = [app.notebook.tab(tab, "text")
                  for tab in app.notebook.tabs()]
        assert titles == ["Chat", "Wren's Open Questions",
                          "Memory", "Tools", "Switches", "Models",
                          "Projects", "Diagnostics",
                          "Guide", "Live", "Review & Permissions",
                          "Donate"], titles

        # The Donate tab shows the same words in plain
        # language: heading, detail, handle, explanation.
        donate_texts = _texts(app._donate_tab)
        assert any(donate_mod.HEADING in t
                   for t in donate_texts)
        assert any(donate_mod.DETAIL in t for t in donate_texts)
        assert any("$Zoeflapjacks" in t for t in donate_texts)
        assert any(donate_mod.ROW_EXPLANATION in t
                   for t in donate_texts)

        # The contact line is on the tab, word for word, and
        # the address itself is the clickable link — tapping
        # it opens that address, nothing else.
        assert any("For issues, contact the developer on "
                   "Facebook at" in t for t in donate_texts)
        assert any(donate_mod.CONTACT_URL in t
                   for t in donate_texts)
        assert app.donate_contact_link.cget("text") == \
            donate_mod.CONTACT_URL
        opened = {}

        def _fake_open(url):
            opened["url"] = url
            return True

        monkeypatch.setattr("webbrowser.open", _fake_open)
        app.donate_contact_link.event_generate("<Button-1>")
        root.update_idletasks()
        assert opened == {"url": donate_mod.CONTACT_URL}, opened

        # Nothing Donate-shaped is left on the Switches tab —
        # no box, no button — and nothing leaked onto Chat.
        assert not hasattr(app, "donate_button"), (
            "the old Switches-tab Donate button is still there")
        assert not any("Donate" in t
                       for t in _texts(app._switches_inner)), (
            "a Donate box is still on the Switches tab")
        assert not any("Donate" in t
                       for t in _texts(app._chat_tab)), (
            "a Donate entry leaked onto the Chat tab")

        # Tap-to-copy fires on the tab: the handle lands on
        # the clipboard and the tab confirms it in plain words.
        assert app.donate_copy_button.cget("text") == \
            donate_mod.COPY_BUTTON_TEXT
        app.donate_copy_button.invoke()
        root.update_idletasks()
        assert app.donate_copy_ok is True
        assert root.clipboard_get() == "$Zoeflapjacks"
        assert "Copied" in app.donate_confirm_label.cget("text")
        assert "$Zoeflapjacks" in \
            app.donate_confirm_label.cget("text")
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
