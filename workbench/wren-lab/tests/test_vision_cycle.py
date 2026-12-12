"""Vision test+fix cycle (Dec 5, 2026 — Bunny's vision-first round).

Scripted only — no display, no camera, no model, no brain.
Tests the watching features working TOGETHER: screen + camera +
talk at the same time, memory while watching, and watching
someone through the camera (person tracking).

Bug V1 (decide, tools/board.py): a fresh sight handed to a tick
where a below-threshold side-conversation message is waiting is
silently dropped. ``decide()`` returns "silent" for the side
conversation BEFORE it ever runs the narration filter over the
sights — the sight was drained from the seeing loop, so it is
gone: never spoken, never logged as held back, and the reason
says "Nothing was dropped" when a sight was in fact dropped.
Wren stays silent on the message AND loses the sight. The fix:
judge the sights before the side-conversation early return, so
a sight that passes the filter becomes a thought when Wren is
otherwise staying silent (V40.7: a sight never narrates — it
parks as a thought for the brain, which phrases anything said
about it in its own words, or says nothing).
"""

import sys
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import board as boardmod
from tools import seeing_loop as seemod

NOW = time.time()
ON = {"master": True, "screen": True, "vision_mode": "pictures",
      "vision_builtin": True, "vision_vlm": False}


def _sight(text, at=None):
    return boardmod.sight_candidate(
        {"kind": "screen", "text": text, "changed": True,
         "at": at if at is not None else NOW})


def _side_message(text="yeah whatever", at=None):
    return {"kind": "room_message", "id": 1, "author": "someone",
            "role": "general", "text": text, "topic": "whatever",
            "thread": None, "direct": False, "is_question": False,
            "received_at": at if at is not None else NOW}


def test_side_conversation_does_not_kill_a_fresh_sight(tmp_path):
    """Bug V1: a below-threshold side message is waiting and a
    fresh sight arrives. Wren stays silent on the message — so
    the sight that passes the filter should become a thought,
    not be silently dropped with a reason claiming nothing was
    dropped. (V40.7: the sight becomes a thought, never a
    narration — the brain phrases anything said about it.)"""
    board = boardmod.Board({}, base=str(tmp_path))
    sight = _sight("The word VICTORY suddenly appeared on the screen.")
    msg = _side_message()
    dec = boardmod.decide(board, [msg, sight], switches=dict(ON),
                          busy=False, now=NOW, base=str(tmp_path))
    assert dec.get("action") == "think_sight", \
        "sight lost to a side conversation: %s" % dec
    assert (dec.get("candidate") or {}).get("text") == \
        "The word VICTORY suddenly appeared on the screen."


def test_side_conversation_still_silent_when_sight_is_not_worth_saying(tmp_path):
    """The other side of V1: when the sight is NOT worth saying
    (nothing real in it), the side conversation still stays
    silent — the fix must not make every sight narrate."""
    board = boardmod.Board({}, base=str(tmp_path))
    sight = _sight("nothing here")
    msg = _side_message()
    dec = boardmod.decide(board, [msg, sight], switches=dict(ON),
                          busy=False, now=NOW, base=str(tmp_path))
    assert dec.get("action") == "silent"


# --- Bug V2: the shared still file changes under a running describe ---


class _ChangingCapture:
    """A scripted camera whose frames change value every read,
    so the still file's content identifies which frame was
    written."""

    def __init__(self):
        self.released = False
        self.n = 0

    def isOpened(self):
        return not self.released

    def read(self):
        import numpy as np
        self.n += 1
        # Frame value = the read count, so each frame is distinct.
        return True, np.full((100, 100, 3), self.n % 256,
                             dtype=np.uint8)

    def release(self):
        self.released = True


def test_describe_gets_the_frame_it_was_called_with(tmp_path):
    """Bug V2: the continuous looker writes every describe to
    ONE shared still file (wren_look_realtime.jpg). A describe
    runs on a worker thread (describe_async, non-blocking), so
    the loop keeps reading frames and overwrites the file on
    the next interval while the describe is still running — a
    slow describe (a VLM takes seconds) then reads a LATER
    frame than the one it was called with. A describe must get
    the frame it was called with, not whatever frame happens
    to be in the file when it finally reads it."""
    import numpy as np

    from tools import looker as lookmod
    from tools import seeing_loop as seemod
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    looker = lookmod.Looker()
    looker.consent = True
    looker.active = True
    cap = _ChangingCapture()
    # The describe reads the still file AFTER a delay (a slow
    # VLM), and records which frame value it actually read.
    read_values = []
    call_values = []

    def slow_describe(path):
        # Snapshot the frame value at the moment the describe
        # STARTS (what it was called with), then read it again
        # after a delay (what it actually describes).
        try:
            import cv2
            frame = cv2.imread(str(path))
            if frame is not None:
                call_values.append(int(frame[0, 0, 0]))
        except Exception:
            pass
        time.sleep(0.6)
        try:
            import cv2
            frame = cv2.imread(str(path))
            if frame is not None:
                read_values.append(int(frame[0, 0, 0]))
        except Exception:
            pass
        return "a frame"

    def describe_async_fn(path):
        # The seeing loop's non-blocking describe: a worker
        # thread, so the loop keeps going and overwrites the
        # still while this describe runs.
        return loop.describe_async(slow_describe, path)

    ok, err = looker.start_continuous(
        on_boxes=lambda boxes: None,
        describe_async_fn=describe_async_fn,
        frame_interval=0.05, describe_interval=0.2,
        capture=cap,
        detect_fn=lambda f: {"ok": True, "boxes": []})
    assert ok, err
    try:
        # Wait for at least two describes to have been called
        # and read.
        deadline = time.time() + 20
        while len(read_values) < 2 and time.time() < deadline:
            time.sleep(0.05)
        assert len(call_values) >= 2, \
            "describes never started: %r" % call_values
        assert len(read_values) >= 2, \
            "describes never read the file: %r" % read_values
        # Each describe must read the SAME frame value it was
        # called with. If the shared file was overwritten under
        # a slow describe, the read value is LATER (larger)
        # than the call value.
        for i, (called, read) in enumerate(
                zip(call_values, read_values)):
            assert read == called, \
                "describe %d read frame %d but was called with " \
                "frame %d — the shared still file changed under it" \
                % (i, read, called)
    finally:
        assert looker.stop_continuous() is True


# --- Area 2: memory while watching -------------------------------------
# A seen fact must be stored somewhere the brain can recall it
# later, and watching must not break ordinary memory writes.


def test_sight_is_recorded_in_the_senses_stream(tmp_path):
    """A sight fed to the seeing loop is recorded in the senses
    stream, so the thinker sees it even if it is never
    narrated. The stream is the one feed for all three senses."""
    from tools import senses_stream as streammod
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    loop.feed_observation("screen", "Text in the picture: VICTORY",
                          at=NOW)
    path = tmp_path / "self" / "senses_stream.json"
    lines = streammod.lines(path=str(path))
    assert any("VICTORY" in (l.get("text") or "") for l in lines), \
        "sight never reached the senses stream: %r" % lines


def test_memory_write_still_works_while_sights_flow(tmp_path):
    """Watching must not break ordinary memory writes: while
    sights are flowing into the loop, a fact remembered in the
    same moment is still there afterwards."""
    from tools import forever_memory as fm
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    for i in range(5):
        loop.feed_observation(
            "screen", "Text in the picture: FRAME %d" % i, at=NOW + i)
    store = fm.load_memories(tmp_path / "self" / "memories.json")
    fm.learn_turn(store, "Bunny likes coffee instead of tea.",
                  speaker="owner")
    fm.save_memories(store, tmp_path / "self" / "memories.json")
    again = fm.load_memories(tmp_path / "self" / "memories.json")
    texts = [r.get("text") or "" for r in fm.live_rows(again)]
    # learn_turn parses the preference into a stored row
    # ("Bunny likes: coffee") — the fact is there.
    assert any("coffee" in t for t in texts), \
        "memory write lost while sights flowed: %r" % texts
    # And the sights are still queued for the room tick.
    assert len(loop.queued()) == 5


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
        from gui import app as appmod
        return appmod.WrenGui._room_think_sight(self, decision)

    def _refresh_live(self):
        self.refreshed += 1


def _stub_room_tick(monkeypatch, pending=0, busy=False,
                    tick_once=None):
    """Stub everything _room_tick reads outside itself."""
    from gui import switches_info
    from tools import live_room as livemod
    from tools import remote as remotemod
    from gui import app as appmod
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


def test_thought_sight_parks_as_a_thought_for_later_recall(
        monkeypatch, tmp_path):
    """A picked sight parks as a thought, so the brain can
    recall it in a later turn ("what did you see?") — the
    parked thought is the recall path for a seen fact.
    (V40.7: a sight never narrates. It parks in the thought
    tray as CONTEXT for the brain — never read out verbatim —
    and the tray releases it only at a genuine pause, where
    the brain phrases anything said about it in its own
    words, or says nothing.)"""
    from gui import app as appmod
    from tools import thought_tray as traymod
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    loop.feed_observation("look", "A red mug on the desk.", at=NOW)

    def fake_tick_once(**kwargs):
        return {"action": "think_sight",
                "candidate": {"kind": "sight",
                              "text": "A red mug on the desk."},
                "score": 0, "reason": "passed the filter",
                "eye": "looking"}

    parked = []
    monkeypatch.setattr(traymod, "park",
                        lambda thought: parked.append(thought))
    _stub_room_tick(monkeypatch, tick_once=fake_tick_once)
    dummy = _RoomTickDummy(loop)
    appmod.WrenGui._room_tick(dummy)
    # The sight was parked as a thought — never spoken
    # verbatim into chat, never read out as narration.
    assert len(parked) == 1
    assert parked[0]["text"] == "A red mug on the desk."
    assert parked[0]["kind"] == "sight"
    assert parked[0]["needs_brain"] is True
    assert ("Wren", "A red mug on the desk.") not in dummy.chat
    assert "A red mug on the desk." not in dummy.spoken
    # The parked thought holds the seen fact, so a later
    # turn can ask about it and the brain sees it.
    assert "red mug" in parked[0]["text"]


# --- Area 3: watching someone through the camera ----------------------
# Person tracking is already covered by test_room_vision.py
# (label drop, ask-again, grace window, binding, no label
# reuse) and test_vision_mode.py / test_always_listening.py
# (mouth-motion attribution, never guessing when two move,
# forgotten at session end). These tests pin the two
# behaviours the task names that were NOT yet pinned: the
# told name is filed in the people record (conversation
# memory) while the face link itself never leaves the
# session, and a returning face that was bound before is
# asked about again under its NEW label (the old name does
# not slide onto it).


def test_told_name_is_filed_but_the_face_link_never_leaves_the_session(tmp_path):
    """When the owner names a face and confirms, the NAME is
    filed in the people record (conversation memory) — but
    the face-to-name link itself lives only in RAM and dies
    with the session. A new session never re-identifies the
    face from stored data."""
    from tools import room_vision as rvmod
    vision = rvmod.RoomVision(
        switches={"camera": True, "people_tracker": True})
    centred = (400, 300, 200, 200)
    vision.feed_frame(boxes=[centred], at=NOW)
    vision.feed_frame(boxes=[(100, 300, 200, 200), centred],
                      at=NOW + 1)
    flow = vision.name_flow
    handled, _r = flow.handle("That is Person 2, Violet")
    assert handled
    handled, _r = flow.handle("yes")
    assert handled
    assert flow.name_for("Face 2") == "Violet"
    # The binding is the session's: the name is what gets
    # filed (last_bound), never the face.
    assert flow.last_bound is not None
    assert flow.last_bound[1] == "Violet"
    # End the session: every label and every binding is gone.
    # A new session starts the numbering over and knows no names.
    vision.end_session()
    assert flow.name_for("Face 2") is None
    assert flow.bindings == {}
    assert flow.last_bound is None


def test_returning_face_is_asked_again_and_does_not_reuse_the_old_name(tmp_path):
    """A face that was bound to a name, leaves past the grace
    window, and comes back gets a FRESH label and is asked
    about again — the old name does not slide onto the new
    label, and Wren never re-identifies the face. (V40.7:
    the room emits a fact note — "entered: Person 3" — and
    the BRAIN asks who it is in its own words; no fixed
    question line is spoken. The facts carry needs_name.)"""
    from tools import room_vision as rvmod
    vision = rvmod.RoomVision(
        switches={"camera": True, "people_tracker": True})
    centred = (400, 300, 200, 200)
    left = (100, 300, 200, 200)
    vision.feed_frame(boxes=[centred], at=NOW)
    vision.feed_frame(boxes=[left, centred], at=NOW + 1)
    flow = vision.name_flow
    flow.handle("That is Person 2, Violet")
    flow.handle("yes")
    assert flow.name_for("Face 2") == "Violet"
    # Face 2 leaves for three frames — past the grace — so
    # its label retires.
    vision.feed_frame(boxes=[centred], at=NOW + 2)
    vision.feed_frame(boxes=[centred], at=NOW + 3)
    vision.feed_frame(boxes=[centred], at=NOW + 4)
    assert "Face 2" not in vision.tracker.labels()
    # It comes back: a fresh label, asked about again, and
    # the old name is NOT attached to the new label.
    fired = vision.feed_frame(boxes=[left, centred], at=NOW + 5)
    entered = [f for f in fired if f.get("kind") == "entered"]
    assert len(entered) == 1
    new_label = entered[0]["label"]
    assert new_label != "Face 2"
    assert entered[0]["text"] == "entered: Person 3"
    assert entered[0]["facts"]["needs_name"] is True
    assert flow.name_for(new_label) is None
