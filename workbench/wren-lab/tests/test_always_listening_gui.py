"""GUI tests for the always-listening voice mode (V21).

Needs a display — run under xvfb. The hearing session, the
capture, and the loop are fakes; the button, the row layout,
and the toggle wiring are real.
"""

import sys
import threading
import time
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import switches_info
from gui.app import WrenGui
from gui.guide_text import GUIDE_TEXT
from tools import always_listening as almod
from tools import robot_hearing as rhmod
from tools import voice as voicemod

MIN_CHAT_HEIGHT = 480


def _fake_switches(monkeypatch, **overrides):
    """Fake the switch store in memory — the real switches file
    is never touched (same shape as test_chat_layout)."""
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


def _fake_voice_gates(monkeypatch):
    """The voice gates pass: voice on, a mic, a recogniser."""
    monkeypatch.setattr(voicemod, "voice_blocked_reason",
                        lambda switches_path=None: "")
    monkeypatch.setattr(voicemod, "voice_status",
                        lambda switches_path=None: {})
    monkeypatch.setattr(voicemod, "mic_available", lambda: True)


def _build_window(monkeypatch, width=980, height=720):
    _fake_switches(monkeypatch)
    _fake_voice_gates(monkeypatch)
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI test (%s)" % e)
    root.geometry("%dx%d" % (width, height))
    app = WrenGui(root)
    root.update_idletasks()
    root.update()
    return root, app


class _FakeHearingSession:
    separator = object()
    embed_fn = object()

    def end_session(self):
        return 0


class _FakeCapture:
    def open(self):
        return True, ""

    def read_turn(self):
        return [], None, ""

    def close(self):
        pass


class _FakeLoop:
    """A loop whose run() waits until stop() is called."""

    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs
        self.stopped = False
        self._release = threading.Event()

    def run(self):
        self._release.wait(timeout=10.0)
        return {"stopped_reason": ""}

    def stop(self):
        self.stopped = True
        self._release.set()


def _fake_hearing(monkeypatch):
    monkeypatch.setattr(
        rhmod, "start_hearing_session",
        lambda *a, **k: (_FakeHearingSession(), ""))
    monkeypatch.setattr(almod, "LiveCapture", _FakeCapture)
    monkeypatch.setattr(almod, "AlwaysListeningLoop", _FakeLoop)
    monkeypatch.setattr(almod, "detect_headphones", lambda: True)


def _chat_text(app):
    return app.chat_log.get("1.0", "end")


# --- the button: there, labelled, described, in the row ----------

def test_always_listening_button_exists_with_exact_label(monkeypatch):
    root, app = _build_window(monkeypatch)
    try:
        assert app.always_listening_btn.cget("text") == \
            almod.BUTTON_TEXT
        assert almod.BUTTON_TEXT == "actual voice listening real time"
        assert app.always_listening_btn.winfo_parent() == \
            str(app.handsfree_row)
        assert app.always_listening_note.cget("text") == \
            almod.HEADPHONES_NOTE
        assert app.always_listening_note.winfo_parent() == \
            str(app.handsfree_row)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


@pytest.mark.parametrize("size", ["big", "half", "off"])
def test_always_listening_button_fits_the_row_in_every_size(monkeypatch,
                                                            size):
    """The button and its note fit the hands-free row in every
    avatar size — nothing overflows onto the Avatar box, the chat
    boxes, or the input area — and the chat list keeps its
    480 px floor."""
    root, app = _build_window(monkeypatch)
    try:
        app._set_avatar_size(size)
        root.update_idletasks()
        root.update()
        row = app.handsfree_row
        # The real overflow check: the rightmost child's right
        # edge must sit inside the row (pack never wraps — an
        # over-wide row just clips its last widgets).
        right = max(child.winfo_x() + child.winfo_width()
                    for child in row.winfo_children())
        assert right <= row.winfo_width(), (
            "%s: hands-free row's last widget ends at %d px, past "
            "the row's %d px — the always-listening button "
            "overflows the row"
            % (size, right, row.winfo_width()))
        assert app.chat_log.winfo_height() >= MIN_CHAT_HEIGHT, (
            "%s: message list %d px, below the %d px floor"
            % (size, app.chat_log.winfo_height(), MIN_CHAT_HEIGHT))
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_always_listening_button_fits_at_the_minimum_width(monkeypatch):
    """At the 900 px minimum window width the row still fits."""
    root, app = _build_window(monkeypatch, width=900, height=620)
    try:
        row = app.handsfree_row
        right = max(child.winfo_x() + child.winfo_width()
                    for child in row.winfo_children())
        assert right <= row.winfo_width(), (
            "minimum width: hands-free row's last widget ends at "
            "%d px, past the row's %d px"
            % (right, row.winfo_width()))
        assert app.chat_log.winfo_height() >= MIN_CHAT_HEIGHT
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


# --- the button is wired: it turns the mode on and off -----------

def test_always_listening_button_turns_the_mode_on_and_off(monkeypatch):
    root, app = _build_window(monkeypatch)
    _fake_hearing(monkeypatch)
    try:
        assert app._always_listening_on is False
        app.always_listening_btn.invoke()
        root.update_idletasks()
        root.update()
        assert app._always_listening_on is True
        assert app.always_listening_btn.cget("text") == "Stop listening"
        assert app._always_listening_loop is not None
        assert "Always-listening is on" in _chat_text(app)
        assert "best with headphones" in _chat_text(app).lower()
        app.always_listening_btn.invoke()
        root.update_idletasks()
        root.update()
        assert app._always_listening_on is False
        assert app._always_listening_loop is None
        assert app.always_listening_btn.cget("text") == \
            almod.BUTTON_TEXT
    finally:
        try:
            if app._always_listening_on:
                app._toggle_always_listening()
            # Let the loop thread post its finish while the root
            # is still alive, or it raises on a dead window.
            time.sleep(0.3)
            root.update_idletasks()
            root.update()
            root.destroy()
        except tk.TclError:
            pass


def test_always_listening_stops_handsfree_when_it_starts(monkeypatch):
    """One listener at a time: starting the mode stops
    hands-free instead of talking over it."""
    root, app = _build_window(monkeypatch)
    _fake_hearing(monkeypatch)
    try:
        # Hands-free on first (its own loop is faked the same way
        # the mode's is — the toggle only needs the flag).
        app._handsfree_on = True
        app.handsfree_btn.configure(text="Stop hands-free")
        app.always_listening_btn.invoke()
        root.update_idletasks()
        root.update()
        assert app._always_listening_on is True
        assert app._handsfree_on is False
        assert app.handsfree_btn.cget("text") == "Hands-free"
    finally:
        try:
            if app._always_listening_on:
                app._toggle_always_listening()
            time.sleep(0.3)
            root.update_idletasks()
            root.update()
            root.destroy()
        except tk.TclError:
            pass


def test_always_listening_refuses_when_voice_blocked(monkeypatch):
    root, app = _build_window(monkeypatch)
    monkeypatch.setattr(
        voicemod, "voice_blocked_reason",
        lambda switches_path=None: "Master switch is OFF — voice stops.")
    try:
        app.always_listening_btn.invoke()
        root.update_idletasks()
        root.update()
        assert app._always_listening_on is False
        assert app._always_listening_loop is None
        assert "Master" in _chat_text(app)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_always_listening_refuses_when_hearing_cannot_start(monkeypatch):
    root, app = _build_window(monkeypatch)
    monkeypatch.setattr(
        rhmod, "start_hearing_session",
        lambda *a, **k: (None, "Voice separation is not installed."))
    try:
        app.always_listening_btn.invoke()
        root.update_idletasks()
        root.update()
        assert app._always_listening_on is False
        assert "Voice separation is not installed" in _chat_text(app)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


# --- docs ----------------------------------------------------------

def test_features_heading_count_stays_95():
    """The Learned voice section (Nov 16, V28, item 8) adds one
    ### heading, the Self-summary section (Nov 16, V28, item 9)
    adds one, and the Watch-and-listen section (Nov 16, V28,
    item 3) adds one — the count moves 91 -> 94. V36 adds two
    more: Hearing sounds (the audio stack, Nov 17) and
    Handling the day's work (the day-runner note, Nov 18) —
    the count moves 94 -> 96. Nov 24 removes the Private Mode
    section, so the count moves 96 -> 95. Before that, 91 once the
    Pictures and files in chat section (Nov 15, V26) added its
    heading on top of the Trust section (Nov 15) and the
    Machine learning section (Nov 15, Stage 2)."""
    text = (BASE / "SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    headings = [line for line in text.splitlines()
                if line.startswith("### ")]
    assert len(headings) == 95, (
        "features file has %d ### headings, expected 95"
        % len(headings))
    assert "Always-listening voice mode" in text
    assert "best with headphones" in text.lower()


def test_guide_covers_the_mode():
    # The guide text is line-wrapped, so check with whitespace
    # flattened — the same way test_guide checks its sentences.
    flat = " ".join(GUIDE_TEXT.split())
    assert "Always-listening voice mode" in flat
    assert "actual voice listening real time" in flat
    assert "best with headphones" in flat.lower()
    assert "still being built" not in flat
