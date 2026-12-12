"""Chat-tab layout: the message list must stay visible and
readable in every avatar size (V11 lesson from Neuro Sentin).

The old Chat tab let fixed-height text below the message list
eat the chat: a 217-character hint wrapped into a 162 px block
in Big (chat column ~240 px wide), leaving the message list
402 px tall. The hint is now one short line, so the list is
~522 px in Big and ~542 px in Half/Off at the default 980x720
window. These tests pin that: a minimum message-list height in
each size, a cap on the hint's height, and the Half 50/50
default.

The live tests need a display; they skip plainly without one
— run them under Xvfb (xvfb-run) to prove them live. They never
touch the real switches file: the switch reads/writes are
faked in memory for the life of each test.

The entry row had the same squeeze in reverse: it lived
inside the chat column with the Send and Listen buttons, so
in Big it was 52 px wide — about seven characters. It now
spans the full window width below the split, and a test pins
a usable typing width in every size.
"""

import sys
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import switches_info
from gui.app import WrenGui, avatar_layout

# Default 980x720 window, all three sizes. The before-fix Big
# list was 402 px with a 162 px hint; the after-fix numbers are
# ~522 px (Big) and ~542 px (Half/Off) with a hint of at most
# 42 px (two wrapped lines in Big). The floors sit well below
# the after-fix numbers and well above the before-fix Big one,
# so a regression back to the tall hint fails loudly.
MIN_CHAT_HEIGHT = 480
MAX_HINT_HEIGHT = 50
MIN_CHAT_LINES = 28
MIN_CHAT_WIDTH_BIG = 200
# Typing width: 300 px shows roughly 40 characters at the
# default entry font — a sentence the owner can actually see
# while typing. The before-fix Big entry was 52 px (about
# seven characters); the after-fix entry is ~788 px in every
# size at 980x720, so the floor sits far below the real number
# and far above the broken one.
MIN_ENTRY_WIDTH = 300


def test_avatar_layout_weights():
    """Pure layout rule: Half is 50/50, Big is 1/4 chat and 3/4
    avatar, switch off is full-screen chat."""
    assert avatar_layout("half", True) == ("half", 1, 1)
    assert avatar_layout("big", True) == ("big", 1, 3)
    # "Off" only ever pairs with the switch off (the size row
    # writes both together); a stale "off" size with the switch
    # on falls back to Half, like any unknown size.
    assert avatar_layout("off", False) == ("off", 1, 0)
    assert avatar_layout("off", True) == ("half", 1, 1)
    assert avatar_layout("half", False) == ("off", 1, 0)
    assert avatar_layout("big", False) == ("off", 1, 0)
    # A stale or unknown stored size falls back to Half.
    assert avatar_layout("weird", True) == ("half", 1, 1)


def _fake_switches(monkeypatch, **overrides):
    """Fake the switch store in memory: reads return a dict
    built over the real defaults, writes update that dict —
    the real switches file is never touched."""
    state = switches_info.read_switches()
    state.update({"avatar": True, "avatar_motion": False,
                  "avatar_size": "half", "handsfree": False,
                  "voice": False})
    state.update(overrides)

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


def _build_window(monkeypatch):
    """One live window at the default size, avatar on at Half."""
    _fake_switches(monkeypatch)
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI layout test (%s)" % e)
    root.geometry("980x720")
    app = WrenGui(root)
    root.update_idletasks()
    root.update()
    return root, app


def _measure(root, app, size):
    """Switch to ``size`` the way the size row does, let the
    debounced avatar fit run, then read the live geometry."""
    app._set_avatar_size(size)
    root.update_idletasks()
    root.update()
    root.after(400, root.quit)
    root.mainloop()
    root.update_idletasks()
    root.update()
    font = tkfont.Font(font=app.chat_log.cget("font"))
    linespace = font.metrics("linespace")
    return {
        "chat_h": app.chat_log.winfo_height(),
        "chat_w": app.chat_log.winfo_width(),
        "chat_lines": app.chat_log.winfo_height() / linespace,
        "hint_h": app.chat_hint.winfo_height(),
        "hint_text": app.chat_hint.cget("text"),
        "entry_w": app.chat_entry.winfo_width(),
    }


@pytest.mark.parametrize("size", ["big", "half", "off"])
def test_chat_list_stays_tall_in_every_avatar_size(monkeypatch, size):
    root, app = _build_window(monkeypatch)
    try:
        m = _measure(root, app, size)
        assert m["chat_h"] >= MIN_CHAT_HEIGHT, (
            "%s: message list %d px, below the %d px floor — "
            "something above or below it is eating the chat"
            % (size, m["chat_h"], MIN_CHAT_HEIGHT))
        assert m["chat_lines"] >= MIN_CHAT_LINES, (
            "%s: message list shows %.1f lines, below %d"
            % (size, m["chat_lines"], MIN_CHAT_LINES))
        assert m["hint_h"] <= MAX_HINT_HEIGHT, (
            "%s: hint under the chat is %d px tall (over %d px) — "
            "a long note is squeezing the message list again"
            % (size, m["hint_h"], MAX_HINT_HEIGHT))
        if size == "big":
            # Narrowest chat column: still wide enough to read.
            assert m["chat_w"] >= MIN_CHAT_WIDTH_BIG, (
                "Big: message list %d px wide, below %d px"
                % (m["chat_w"], MIN_CHAT_WIDTH_BIG))
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


@pytest.mark.parametrize("size", ["big", "half", "off"])
def test_entry_row_is_wide_enough_to_type_in(monkeypatch, size):
    """The typing row spans the full window width below the
    split, so it is usable in every avatar size — in Big it
    used to be squeezed into the 1/4 chat column at 52 px,
    about seven characters. The floor is 300 px (roughly 40
    characters at the default font); the real width at 980x720
    is ~788 px in every size."""
    root, app = _build_window(monkeypatch)
    try:
        m = _measure(root, app, size)
        assert m["entry_w"] >= MIN_ENTRY_WIDTH, (
            "%s: typing entry %d px wide, below the %d px floor — "
            "it is squeezed into the narrow chat column again"
            % (size, m["entry_w"], MIN_ENTRY_WIDTH))
        if size == "big":
            # Structural check: the entry is wider than the Big
            # chat column itself, so it really does span outside
            # the split instead of living inside it.
            assert m["entry_w"] > m["chat_w"], (
                "Big: entry %d px is not wider than the chat "
                "column %d px — it is inside the split again"
                % (m["entry_w"], m["chat_w"]))
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_chat_hint_is_one_short_line(monkeypatch):
    """The hint under the entry is one short sentence; the
    Listen / no-brain detail lives in the Switches tab and on
    the reply itself, not in a tall block on the Chat tab."""
    root, app = _build_window(monkeypatch)
    try:
        text = app.chat_hint.cget("text")
        assert len(text) <= 80, (
            "hint grew back to %d characters: %r" % (len(text), text))
        assert "Switches" in text
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_half_is_the_default_avatar_size(monkeypatch):
    """A fresh launch with the avatar on shows Half (50/50),
    and an unknown stored size falls back to Half, not Big."""
    state = _fake_switches(monkeypatch, avatar_size="bogus")
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI layout test (%s)" % e)
    try:
        root.geometry("980x720")
        app = WrenGui(root)
        root.update_idletasks()
        root.update()
        assert app._avatar_size() == "half"
        assert avatar_layout(app._avatar_size(), True) == ("half", 1, 1)
        assert state["avatar_size"] == "bogus"  # store untouched
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
