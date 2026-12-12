"""Tests for watch-together (Dec 5 bug hunt): Wren watching
something while being talked to.

Scripted only — no display, no camera, no model, no brain.
Frames are scripted bytes / numpy arrays, the GUI methods are
called unbound with dummy selves (the established pattern in
test_vision_mode.py), and the room tick's collaborators are
stubbed so no live self/ file is ever read or written.

The four bugs pinned here:

1. A narrated sight never reached chat: the decider returns
   action "narrate", but ``_room_tick`` had no branch for it,
   so the sight was drained from the seeing loop and then
   silently dropped.
2. A busy tick (or Master off) drained sights it never
   judged: ``sight_candidates()`` ran before the decider
   could say "wait", so the sights were lost despite the
   "nothing was dropped" promise.
3. The screen was never described: ``_screen_tick`` built
   its ScreenSession with no describe function, so every
   screen change fed the literal "The screen changed." —
   and the repeat filter then silenced every later change
   as the same scene.
4. The continuous looker's first describe imported cv2
   inside the frame loop, stalling box feeding mid-stream
   for the whole import (over a minute on a loaded box).

Stale sights (older than two minutes) are dropped rather
than narrated late — a screen or a room from minutes ago
is not news any more.
"""

import importlib.abc
import sys
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import app as appmod
from gui import switches_info
from tools import board as boardmod
from tools import looker as lookmod
from tools import screen_watch as swmod
from tools import seeing_loop as seemod
from tools import vision as visionmod

ON = {"master": True, "screen": True, "vision_mode": "pictures",
      "vision_builtin": True, "vision_vlm": False}
REALTIME = dict(ON, vision_mode="realtime")


# --- Dummy GUI selves -------------------------------------------------


class _EyeLabel:
    def __init__(self):
        self.text = ""

    def configure(self, text=""):
        self.text = text


class _Root:
    def __init__(self):
        self.after_calls = []

    def after(self, ms, fn):
        self.after_calls.append((ms, fn))
        return len(self.after_calls)


class _RoomTickDummy:
    """Enough of a WrenGui to run _room_tick unbound."""

    def __init__(self, loop):
        self.root = _Root()
        self._seeing_loop = loop
        self._room_eye_label = _EyeLabel()
        self._room_answering = False
        self._avatar_last_listening = False
        self.chat = []
        self.spoken = []
        self.refreshed = 0
        self.answered = []

    def _get_seeing_loop(self):
        return self._seeing_loop

    def _maybe_start_remote(self):
        return None

    def _set_status(self, text):
        return None

    def _append_chat(self, who, text):
        self.chat.append((who, text))

    def _speak_then(self, text, after=None):
        self.spoken.append(text)

    def _drain_input_queue(self):
        return None

    def _room_answer(self, decision):
        self.answered.append(decision)

    def _room_think_sight(self, decision):
        return appmod.WrenGui._room_think_sight(self, decision)

    def _refresh_live(self):
        self.refreshed += 1


def _stub_room_tick(monkeypatch, pending=0, busy=False,
                    tick_once=None):
    """Stub everything _room_tick reads outside itself."""
    from tools import live_room as livemod
    from tools import remote as remotemod
    monkeypatch.setattr(livemod, "pending_count", lambda: pending)
    monkeypatch.setattr(remotemod, "session_status",
                        lambda: {"active": False})
    monkeypatch.setattr(switches_info, "read_switches",
                        lambda switches_path=None: dict(ON))

    class _Runner:
        @staticmethod
        def generation_busy():
            return busy

    monkeypatch.setattr(appmod, "runnermod", _Runner)
    if tick_once is not None:
        monkeypatch.setattr(boardmod, "room_tick_once", tick_once)


# --- Bug 1: narrate reaches chat ---------------------------------------


def test_thought_sight_parks_as_a_thought(monkeypatch, tmp_path):
    from tools import thought_tray as traymod
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    # Fed at a fresh time.time(), NOT a module-level constant:
    # sight_candidates() drops sights older than 120s, so a
    # timestamp captured at import goes stale when a slow test
    # file (test_voice.py, ~6 min) runs first in the same
    # process — that was the V40.8 full-pass failure.
    loop.feed_observation("look", "A cat walked across the desk.",
                          at=time.time())
    seen = {}

    def fake_tick_once(**kwargs):
        seen["extra"] = kwargs.get("extra_candidates")
        return {"action": "think_sight",
                "candidate": {"kind": "sight",
                              "text": "A cat walked across the desk."},
                "score": 0, "reason": "passed the filter",
                "eye": "looking"}

    parked = []
    monkeypatch.setattr(traymod, "park",
                        lambda thought: parked.append(thought))
    _stub_room_tick(monkeypatch, tick_once=fake_tick_once)
    dummy = _RoomTickDummy(loop)
    appmod.WrenGui._room_tick(dummy)
    # The sight was handed to the tick (not withheld) and
    # parked as a thought — never spoken verbatim into
    # chat, never read out as narration (V40.7: a sight
    # becomes a thought; the brain phrases anything said
    # about it in its own words, or says nothing).
    assert seen["extra"] and len(seen["extra"]) == 1
    assert len(parked) == 1
    assert parked[0]["text"] == "A cat walked across the desk."
    assert parked[0]["kind"] == "sight"
    assert parked[0]["needs_brain"] is True
    assert ("Wren", "A cat walked across the desk.") not in dummy.chat
    assert "A cat walked across the desk." not in dummy.spoken


def test_room_think_sight_parks_nothing_for_an_empty_sight(monkeypatch):
    from tools import thought_tray as traymod
    parked = []
    monkeypatch.setattr(traymod, "park",
                        lambda thought: parked.append(thought))
    dummy = _RoomTickDummy(None)
    appmod.WrenGui._room_think_sight(
        dummy, {"action": "think_sight", "candidate": {"text": "  "}})
    assert parked == []
    assert dummy.chat == []
    assert dummy.spoken == []


# --- Bug 2: busy / master-off ticks keep sights queued ------------------


def test_busy_tick_keeps_sights_queued(monkeypatch, tmp_path):
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    loop.feed_observation("screen", "Text in the picture: VICTORY",
                          at=time.time())
    seen = {}

    def fake_tick_once(**kwargs):
        seen["extra"] = kwargs.get("extra_candidates")
        return {"action": "wait", "candidate": None, "score": 0,
                "reason": "busy", "eye": "thinking"}

    _stub_room_tick(monkeypatch, busy=True, tick_once=fake_tick_once)
    dummy = _RoomTickDummy(loop)
    appmod.WrenGui._room_tick(dummy)
    # Nothing was handed to a tick that cannot judge it, so
    # the sight is still queued for the next tick.
    assert seen["extra"] is None
    assert len(loop.queued()) == 1
    assert loop.queued()[0]["text"] == \
        "Text in the picture: VICTORY"


def test_master_off_tick_keeps_sights_queued(monkeypatch, tmp_path):
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    loop.feed_observation("screen", "Text in the picture: VICTORY",
                          at=time.time())
    seen = {}

    def fake_tick_once(**kwargs):
        seen["extra"] = kwargs.get("extra_candidates")
        return {"action": "silent", "candidate": None, "score": 0,
                "reason": "Master switch is OFF", "eye": "looking"}

    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: dict(ON, master=False))
    from tools import live_room as livemod
    from tools import remote as remotemod
    monkeypatch.setattr(livemod, "pending_count", lambda: 0)
    monkeypatch.setattr(remotemod, "session_status",
                        lambda: {"active": False})

    class _Runner:
        @staticmethod
        def generation_busy():
            return False

    monkeypatch.setattr(appmod, "runnermod", _Runner)
    monkeypatch.setattr(boardmod, "room_tick_once", fake_tick_once)
    dummy = _RoomTickDummy(loop)
    appmod.WrenGui._room_tick(dummy)
    assert seen["extra"] is None
    assert len(loop.queued()) == 1


def test_stale_sights_are_dropped_not_narrated_late(tmp_path):
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    now = time.time()
    loop.feed_observation("screen", "Text in the picture: OLD",
                          at=now - 200)
    loop.feed_observation("screen", "Text in the picture: NEW",
                          at=now)
    cands = loop.sight_candidates(now=now)
    assert [c["text"] for c in cands] == \
        ["Text in the picture: NEW"]
    assert loop.queued() == []
    # With no ``now`` nothing is pruned — on-demand callers
    # (and scripted sights with fixed epochs) see the queue
    # exactly as fed.
    loop.feed_observation("screen", "Text in the picture: OLD",
                          at=now - 200)
    assert len(loop.sight_candidates()) == 1


# --- Bug 3: the screen is described, not just "changed" ----------------


class _ScreenTickDummy:
    """Enough of a WrenGui to run _screen_tick unbound."""

    def __init__(self, loop):
        self._screen_session = None
        self._screen_interval = None
        self._screen_failed = False
        self._seeing_loop = loop

    def _get_seeing_loop(self):
        return self._seeing_loop

    def _set_vision_status(self):
        return None

    def _describe_screen(self, _frame_hash=None):
        return appmod.WrenGui._describe_screen(self, _frame_hash)


def _scripted_grabs(monkeypatch, frames):
    state = {"i": 0}

    def grab():
        i = state["i"]
        state["i"] += 1
        return frames[min(i, len(frames) - 1)]

    monkeypatch.setattr(swmod, "_grab_small", grab)


def _stop_session(dummy):
    session = dummy._screen_session
    if session is not None:
        try:
            session.stop()
        except Exception:
            pass
        time.sleep(0.1)


def test_screen_change_is_described_not_just_changed(
        monkeypatch, tmp_path):
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    dummy = _ScreenTickDummy(loop)
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: dict(ON))
    # A video playing: one scene, then another.
    _scripted_grabs(monkeypatch, [b"A" * 14400, b"B" * 14400])
    monkeypatch.setattr(
        swmod, "capture_screenshot",
        lambda path=None: ("/tmp/fake-screen.png", ""))
    monkeypatch.setattr(
        visionmod, "describe_picture",
        lambda path, use_vlm=True, switches=None:
            "Text in the picture: VICTORY")
    try:
        appmod.WrenGui._screen_tick(dummy)
        assert dummy._screen_interval == 2.0
        deadline = time.time() + 15
        while not loop.queued() and time.time() < deadline:
            time.sleep(0.05)
        texts = [o["text"] for o in loop.queued()]
        assert texts, "no screen sight reached the loop"
        assert "Text in the picture: VICTORY" in texts
        assert "The screen changed." not in texts
    finally:
        _stop_session(dummy)


def test_screen_mode_switch_recreates_the_session(
        monkeypatch, tmp_path):
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    dummy = _ScreenTickDummy(loop)
    states = {"sw": dict(ON)}
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: dict(states["sw"]))
    _scripted_grabs(monkeypatch, [b"A" * 14400])
    monkeypatch.setattr(
        swmod, "capture_screenshot",
        lambda path=None: ("/tmp/fake-screen.png", ""))
    monkeypatch.setattr(
        visionmod, "describe_picture",
        lambda path, use_vlm=True, switches=None: "a still scene")
    try:
        appmod.WrenGui._screen_tick(dummy)
        first = dummy._screen_session
        assert first is not None and first.interval == 2.0
        # Flip Pictures -> Real-time: a new session at the
        # half-second interval, and the old one stopped.
        states["sw"] = dict(REALTIME)
        appmod.WrenGui._screen_tick(dummy)
        assert dummy._screen_interval == 0.5
        assert dummy._screen_session is not first
        assert dummy._screen_session.interval == 0.5
        assert first.active is False
    finally:
        _stop_session(dummy)


def test_describe_screen_falls_back_when_capture_fails(
        monkeypatch):
    dummy = _ScreenTickDummy(None)
    monkeypatch.setattr(
        swmod, "capture_screenshot", lambda path=None: (None, "no"))
    assert appmod.WrenGui._describe_screen(dummy) is None


# --- The continuous looker: gaps, sudden change, no cv2 ----------------


class _FakeCapture:
    """A scripted camera: frames, then a dead gap, then
    different frames. Never a real camera."""

    def __init__(self, gap_after=8, gap_len=20):
        self.released = False
        self.n = 0
        self.gap_after = gap_after
        self.gap_len = gap_len

    def isOpened(self):
        return not self.released

    def read(self):
        import numpy as np
        self.n += 1
        if self.n <= self.gap_after:
            return True, np.full((100, 100, 3), 50, dtype=np.uint8)
        if self.n <= self.gap_after + self.gap_len:
            return False, None
        return True, np.full((100, 100, 3), 220, dtype=np.uint8)

    def release(self):
        self.released = True


def test_continuous_survives_a_frame_gap_and_resumes():
    looker = lookmod.Looker()
    looker.consent = True
    looker.active = True
    boxes_seen = []
    cap = _FakeCapture()
    ok, err = looker.start_continuous(
        on_boxes=boxes_seen.append,
        describe_async_fn=lambda path: True,
        frame_interval=0.05, describe_interval=3600,
        capture=cap,
        detect_fn=lambda f: {"ok": True, "boxes": [(100, 100, 50, 50)]})
    assert ok, err
    try:
        # Poll past the gap instead of assuming a fixed
        # number of reads in a fixed window — on a loaded
        # box the loop thread is scheduled slowly, but the
        # reads must get past the gap and the boxes must
        # resume on the other side.
        deadline = time.time() + 20
        while cap.n <= cap.gap_after + cap.gap_len \
                and time.time() < deadline:
            time.sleep(0.1)
        assert cap.n > cap.gap_after + cap.gap_len, \
            "reads never got past the gap: %d" % cap.n
        assert looker._continuous_thread is not None
        assert looker._continuous_thread.is_alive()
        # Boxes must resume on the other side of the gap:
        # 8 before it, then more after it.
        while len(boxes_seen) < 10 and time.time() < deadline:
            time.sleep(0.1)
        assert len(boxes_seen) >= 10, \
            "boxes did not resume after the gap: %d" \
            % len(boxes_seen)
    finally:
        assert looker.stop_continuous() is True
    assert looker.continuous is False
    assert cap.released is True


def test_continuous_feeds_boxes_without_cv2(monkeypatch):
    """No cv2 at all: describes are skipped, frames still
    feed — the camera half never dies for a missing writer."""
    monkeypatch.setitem(sys.modules, "cv2", None)
    looker = lookmod.Looker()
    looker.consent = True
    looker.active = True
    boxes_seen = []
    describes = []
    ok, err = looker.start_continuous(
        on_boxes=boxes_seen.append,
        describe_async_fn=lambda p: describes.append(p) or True,
        frame_interval=0.05, describe_interval=0.1,
        capture=_FakeCapture(gap_after=100, gap_len=0),
        detect_fn=lambda f: {"ok": True, "boxes": []})
    assert ok, err
    try:
        # Poll for boxes instead of assuming a fixed count
        # in a fixed window — on a loaded box the loop
        # thread is scheduled slowly.
        deadline = time.time() + 15
        while len(boxes_seen) < 3 and time.time() < deadline:
            time.sleep(0.1)
        assert len(boxes_seen) >= 3
        assert describes == []
    finally:
        assert looker.stop_continuous() is True
        monkeypatch.delitem(sys.modules, "cv2", raising=False)


class _SlowCv2Finder(importlib.abc.MetaPathFinder):
    """A cv2 that takes 3 seconds to import, with a fake
    imwrite — so the import stall is observable without
    the real (slow) cv2."""

    def __init__(self, delay=3.0):
        self.delay = delay
        self.imported_at = None

    def find_spec(self, fullname, path=None, target=None):
        if fullname != "cv2":
            return None
        import importlib.util
        spec = importlib.util.spec_from_loader(
            "cv2", _SlowCv2Loader(self))
        return spec


class _SlowCv2Loader(importlib.abc.Loader):
    def __init__(self, finder):
        self.finder = finder

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        time.sleep(self.finder.delay)
        self.finder.imported_at = time.monotonic()
        module.imwrite = lambda *args: True


def test_slow_cv2_import_does_not_stall_box_feeding(monkeypatch):
    """Bug 4: the first describe imported cv2 inside the
    frame loop, so box feeding froze mid-stream for the
    whole import. With the import moved before the loop,
    boxes start after the import and then flow without a
    multi-second gap."""
    monkeypatch.delitem(sys.modules, "cv2", raising=False)
    finder = _SlowCv2Finder(delay=3.0)
    sys.meta_path.insert(0, finder)
    try:
        looker = lookmod.Looker()
        looker.consent = True
        looker.active = True
        stamped = []
        ok, err = looker.start_continuous(
            on_boxes=lambda boxes: stamped.append(time.monotonic()),
            describe_async_fn=lambda path: True,
            frame_interval=0.05, describe_interval=0.2,
            capture=_FakeCapture(gap_after=1000, gap_len=0),
            detect_fn=lambda f: {"ok": True, "boxes": []})
        assert ok, err
        try:
            deadline = time.time() + 10
            while len(stamped) < 4 and time.time() < deadline:
                time.sleep(0.05)
            assert len(stamped) >= 4, \
                "boxes never flowed: %d" % len(stamped)
            gaps = [b - a for a, b in zip(stamped, stamped[1:])]
            assert max(gaps) < 2.0, \
                "box feeding stalled mid-stream: gaps %s" % gaps
        finally:
            assert looker.stop_continuous() is True
    finally:
        sys.meta_path.remove(finder)
        monkeypatch.delitem(sys.modules, "cv2", raising=False)
