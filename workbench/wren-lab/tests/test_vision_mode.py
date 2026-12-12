"""Tests for real-time vision (Nov 28, V40.2): the Pictures /
Real-time vision mode, the session-only name book, and the
memory wiring.

Scripted only — no camera, no screen, no model. Faces are
scripted boxes, never real people. The mode flip, the
bundles, the effective halves, the continuous sampling, the
narration filter on real-time sights, the room pipeline's
Person names, the continuous looker (fake capture + fake
detector), and the binding turn's people record are all
proven here; the live behaviour (a real camera, a real
screen, a real vision model) is proven on Bunny's PC, not
here.

The boundary, asserted throughout: a told name may attach
to a face for the session (RAM only); the link is forgotten
at session end; the NAME is filed in the people record like
any told name, but no face label, face print, or face-to-name
link ever lands in memory.
"""

import json
import sys
import threading
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod
from gui import switches_info
from tools import board as boardmod
from tools import looker as lookmod
from tools import people_session as psmod
from tools import room_vision as rvmod
from tools import screen_watch as swmod
from tools import seeing_loop as seemod
from tools import switch_bundles as bundles
from tools import switches as switches_mod
from tools import forever_memory as fm
import main as mainmod

NOW = 1_762_000_000
ON = {"master": True, "camera": True, "people_tracker": True}
CENTRED = (400, 350, 200, 250)
LEFT = (100, 350, 150, 200)


def _seed(tmp_path, **states):
    path = tmp_path / "switches.json"
    path.write_text(json.dumps(states), encoding="utf-8")
    return str(path)


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _vision(switches=None):
    vision = rvmod.RoomVision(switches=dict(switches or ON))
    vision.start_session()
    return vision


def _feed(vision, boxes, at, vlm_text=None, hand_raised=None):
    return vision.feed_frame(boxes=boxes, vlm_text=vlm_text,
                             hand_raised=hand_raised, at=at)


# --- The mode setting ----------------------------------------------


def test_mode_defaults_to_pictures():
    assert switches_info._DEFAULTS["vision_mode"] == "pictures"
    assert mainmod._DEFAULT_SWITCHES["vision_mode"] == "pictures"
    assert switches_mod.vision_mode({}) == "pictures"
    assert switches_mod.vision_mode({"vision_mode": "realtime"}) \
        == "realtime"
    assert switches_mod.vision_mode({"vision_mode": "banana"}) \
        == "pictures"


def test_no_new_switch():
    # A mode is a stored string, not a switch. Adding the
    # save_pictures switch (V40.10) moved the counts to
    # SWITCHES 59 / _DEFAULTS 64 / main _DEFAULT_SWITCHES 63.
    # V40.10 adds three switches (initiative, reach_out,
    # money_actions) and one mode (stream_replies, a stored
    # string like vision_mode — no Switches-tab entry): the
    # counts move to SWITCHES 62 / _DEFAULTS 68 / main
    # _DEFAULT_SWITCHES 67.
    assert len(switches_info.SWITCHES) == 62
    assert len(switches_info._DEFAULTS) == 68
    assert len(mainmod._DEFAULT_SWITCHES) == 67


def test_flip_to_realtime_bundles_what_it_needs(tmp_path):
    path = _seed(tmp_path, master=True)
    ok, msg = switches_info.set_vision_mode("realtime",
                                            switches_path=path)
    assert ok
    data = _read(path)
    assert data["vision_mode"] == "realtime"
    assert data["look_and_talk"] is True
    assert data["camera"] is True
    assert data["screen"] is True
    assert data["people_tracker"] is True
    # The built-in engine is on by default, so the merged
    # states report it on — the file itself only holds keys
    # the owner (or a cascade) actually set.
    states = switches_info.read_switches(path)
    assert states["vision_builtin"] is True
    # Master is never cascaded.
    assert data["master"] is True
    assert "Look-and-talk came on with it" in msg
    assert "Camera came on with it" in msg
    assert "Screen watch came on with it" in msg
    assert "People tracker came on with it" in msg


def test_flip_to_realtime_bundles_an_engine_when_none_is_on(tmp_path):
    path = _seed(tmp_path, master=True, vision_builtin=False,
                 vision_vlm=False)
    ok, _msg = switches_info.set_vision_mode("realtime",
                                             switches_path=path)
    assert ok
    assert _read(path)["vision_builtin"] is True


def test_flip_to_realtime_with_an_engine_on_does_not_swap_it(tmp_path):
    path = _seed(tmp_path, master=True, vision_vlm=True,
                 vision_builtin=False)
    ok, _msg = switches_info.set_vision_mode("realtime",
                                             switches_path=path)
    assert ok
    data = _read(path)
    assert data["vision_vlm"] is True
    assert data["vision_builtin"] is False


def test_flip_back_to_pictures_turns_nothing_off(tmp_path):
    path = _seed(tmp_path, master=True)
    switches_info.set_vision_mode("realtime", switches_path=path)
    ok, msg = switches_info.set_vision_mode("pictures",
                                            switches_path=path)
    assert ok
    assert msg == ""
    data = _read(path)
    assert data["vision_mode"] == "pictures"
    assert data["camera"] is True
    assert data["screen"] is True
    assert data["look_and_talk"] is True
    assert data["people_tracker"] is True


def test_unknown_mode_falls_back_to_pictures(tmp_path):
    path = _seed(tmp_path)
    ok, _msg = switches_info.set_vision_mode("banana",
                                             switches_path=path)
    assert ok
    # "pictures" is already the effective value, so the flip
    # is a no-change and nothing is written — the merged
    # states still read "pictures".
    assert switches_info.read_switches(path)["vision_mode"] \
        == "pictures"


def test_set_switch_refuses_vision_mode_as_a_boolean(tmp_path):
    path = _seed(tmp_path)
    ok, msg = switches_info.set_switch("vision_mode", True,
                                       switches_path=path)
    assert not ok
    assert "not a switch" in msg
    assert "vision_mode" not in _read(path)


def test_master_is_never_cascaded_by_the_mode_flip(tmp_path):
    path = _seed(tmp_path, master=False)
    ok, _msg = switches_info.set_vision_mode("realtime",
                                             switches_path=path)
    assert ok
    assert _read(path)["master"] is False


# --- The bundle map --------------------------------------------------


def test_vision_mode_bundle_entries():
    is_on = lambda k: False
    cascaded = bundles.resolve_on("vision_mode", is_on)
    keys = [c.key for c in cascaded]
    assert "look_and_talk" in keys
    assert "camera" in keys
    assert "screen" in keys
    assert "vision_builtin" in keys
    assert "people_tracker" in keys
    assert "master" not in keys
    assert "parallel_watch" not in keys
    assert "vision_vlm" not in keys
    assert "vision_mode" not in keys


def test_vision_mode_has_no_off_mirror():
    is_on = lambda k: True
    assert bundles.resolve_off("vision_mode", True, is_on) == []


# --- The effective mode and its halves --------------------------------


def _realtime_switches(**overrides):
    sw = {"master": True, "vision_mode": "realtime",
          "vision_builtin": True, "vision_vlm": False,
          "camera": True, "screen": True, "look_and_talk": True,
          "people_tracker": True}
    sw.update(overrides)
    return sw


def test_realtime_active_needs_mode_master_and_an_engine():
    assert switches_mod.realtime_active(_realtime_switches())
    assert not switches_mod.realtime_active(
        _realtime_switches(master=False))
    assert not switches_mod.realtime_active(
        _realtime_switches(vision_builtin=False))
    assert not switches_mod.realtime_active(
        _realtime_switches(vision_mode="pictures"))
    # The vision model alone is an engine too.
    assert switches_mod.realtime_active(_realtime_switches(
        vision_builtin=False, vision_vlm=True))


def test_camera_off_drops_only_the_camera_half():
    halves = switches_mod.vision_halves(
        _realtime_switches(camera=False))
    assert halves == {"camera": False, "screen": True}
    halves = switches_mod.vision_halves(
        _realtime_switches(screen=False))
    assert halves == {"camera": True, "screen": False}
    halves = switches_mod.vision_halves(
        _realtime_switches(camera=False, screen=False))
    assert halves == {"camera": False, "screen": False}


def test_camera_half_needs_the_look_consent_gate():
    halves = switches_mod.vision_halves(
        _realtime_switches(look_and_talk=False))
    assert halves["camera"] is False
    assert halves["screen"] is True
    # Eyes-free is the other leg of the gate.
    halves = switches_mod.vision_halves(
        _realtime_switches(look_and_talk=False, eyes_free=True))
    assert halves["camera"] is True


# --- The seeing loop ----------------------------------------------------


def test_sample_due_continuous_in_realtime():
    loop = seemod.SeeingLoop(switches=_realtime_switches())
    result = loop.sample_due(now=NOW, switches=_realtime_switches())
    assert "screen" in result["due"]
    assert "camera" in result["due"]
    assert "Real-time vision" in result["reason"]


def test_sample_due_pictures_mode_is_cadence_only():
    loop = seemod.SeeingLoop(switches=_realtime_switches(
        vision_mode="pictures"))
    first = loop.sample_due(
        now=NOW, switches=_realtime_switches(vision_mode="pictures"))
    second = loop.sample_due(
        now=NOW + 1,
        switches=_realtime_switches(vision_mode="pictures"))
    # A second tick one second later has nothing due again —
    # the cadences have not elapsed, and real-time is off.
    assert second["due"] == []


def test_describe_busy_means_the_next_frame_is_skipped():
    loop = seemod.SeeingLoop(switches=dict(ON))
    started = threading.Event()

    def slow_describe(path):
        started.set()
        time.sleep(0.4)
        return "a slow describe"

    assert loop.describe_async(slow_describe, "/tmp/x.jpg") is True
    assert started.wait(timeout=2.0)
    # A describe is running: the next frame is skipped,
    # never queued.
    assert loop.describe_async(slow_describe, "/tmp/y.jpg") is False
    time.sleep(0.6)
    assert loop.describe_async(slow_describe, "/tmp/z.jpg") is True
    time.sleep(0.6)


def test_narration_filter_still_judges_realtime_sights():
    loop = seemod.SeeingLoop(switches=_realtime_switches())
    loop.feed_observation(
        "camera", "A cat walked across the desk.", at=NOW)
    speaking, silent = loop.judge(
        board_state={}, switches=_realtime_switches(),
        now=NOW, hour=12)
    assert speaking is not None
    assert speaking["text"] == "A cat walked across the desk."
    assert silent == []


def test_same_scene_stays_silent_with_a_reason():
    loop = seemod.SeeingLoop(switches=_realtime_switches())
    board = boardmod.Board({}, base=None)
    loop.feed_observation(
        "camera", "A cat walked across the desk.", at=NOW)
    speaking, silent = loop.judge(
        board_state=board.state, switches=_realtime_switches(),
        now=NOW, hour=12)
    assert speaking is not None
    # The board records what spoke, the way decide() does —
    # the repeat layer reads it on the next judgment.
    board.state["last_spoken_sight_text"] = speaking["text"]
    # The same scene again: content overlap with the last
    # spoken sight, so it stays silent — with a reason.
    loop.feed_observation(
        "camera", "A cat walked across the desk.", at=NOW + 5)
    speaking2, silent2 = loop.judge(
        board_state=board.state, switches=_realtime_switches(),
        now=NOW + 5, hour=12)
    assert speaking2 is None
    assert silent2
    assert silent2[0].get("reason")


# --- The screen session --------------------------------------------------


def test_screen_session_intervals():
    assert swmod.DEFAULT_INTERVAL_SECONDS == 2.0
    assert swmod.REALTIME_INTERVAL_SECONDS == 0.5
    session = swmod.ScreenSession(lambda text: None,
                                  interval=swmod.REALTIME_INTERVAL_SECONDS)
    assert session.interval == 0.5
    pictures = swmod.ScreenSession(lambda text: None)
    assert pictures.interval == 2.0


# --- The room pipeline's Person names -----------------------------------


def test_entered_unnamed_face_emits_a_fact_note():
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    fired = _feed(vision, [LEFT, CENTRED], NOW + 1)
    assert len(fired) == 1
    assert fired[0]["kind"] == "entered"
    # The trigger keeps the raw label; the text is a fact
    # note, and carries no "name" key. The brain asks who
    # it is in its own words (V40.7) — the facts say the
    # name is not known yet, and no fixed question line
    # is spoken.
    assert fired[0]["label"] == "Face 2"
    assert fired[0]["text"] == "entered: Person 2"
    assert fired[0]["facts"]["needs_name"] is True
    assert "name" not in fired[0]
    assert "name" not in fired[0]["text"].lower()


def test_entered_named_face_uses_the_name_and_does_not_ask():
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    flow = vision.name_flow
    handled, reply = flow.handle("That is Person 2, Violet")
    assert handled
    assert "Is Person 2 Violet" in reply
    handled, reply = flow.handle("yes")
    assert handled
    assert "Got it" in reply
    assert flow.name_for("Face 2") == "Violet"
    # The face blinks off for one frame and comes back:
    # within the grace window it keeps its label and its
    # name, and the room does not announce an entrance for
    # someone who never left. (CENTRED has sat still for
    # three frames by now, so a "looking" trigger may fire
    # on the gap frame — only entrances count there.)
    assert not [t for t in _feed(vision, [CENTRED], NOW + 2)
                if t["kind"] == "entered"]
    assert _feed(vision, [LEFT, CENTRED], NOW + 3) == []
    assert flow.name_for("Face 2") == "Violet"
    assert vision.display_faces_now() == ["Person 1", "Violet"]


def test_named_face_gone_long_gets_a_fresh_label():
    # Nov 28, V40.2 — label fix: a face gone past the
    # grace window retires its label, so coming back is a
    # new face. The name is remembered in the people
    # record, but the face link is not. (V40.7: the room
    # emits a fact note; the brain asks who it is in its
    # own words — no fixed question line is spoken.)
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    flow = vision.name_flow
    flow.handle("That is Person 2, Violet")
    flow.handle("yes")
    assert flow.name_for("Face 2") == "Violet"
    # (CENTRED sits still, so a "looking" trigger may fire
    # on the second frame — only entrances count there.)
    assert not [t for t in _feed(vision, [CENTRED], NOW + 2)
                if t["kind"] == "entered"]
    assert _feed(vision, [CENTRED], NOW + 3) == []
    assert _feed(vision, [CENTRED], NOW + 4) == []
    fired = _feed(vision, [LEFT, CENTRED], NOW + 5)
    assert len(fired) == 1
    assert fired[0]["label"] == "Face 3"
    assert fired[0]["text"] == "entered: Person 3"
    assert fired[0]["facts"]["needs_name"] is True


def test_bare_name_answer_binds_after_the_question():
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    flow = vision.name_flow
    # A bare "That's Violet" binds the face the room just
    # asked about — after the usual confirmation.
    handled, reply = flow.handle("That's Violet")
    assert handled
    assert "Is Person 2 Violet" in reply
    handled, reply = flow.handle("yes")
    assert handled
    assert flow.name_for("Face 2") == "Violet"
    assert vision.display_faces_now() == ["Person 1", "Violet"]


def test_bare_name_is_not_swallowed_without_a_question():
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    # Nobody asked: a bare name is ordinary chat, not a bind.
    handled, _reply = flow.handle("Violet")
    assert not handled
    handled, _reply = flow.handle("That's Violet")
    assert not handled
    assert flow.name_for("Face 1") is None


def test_binding_to_a_face_not_in_view_refuses_plainly():
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    handled, reply = flow.handle("That is Person 2, Violet")
    assert handled
    assert "do not see Person 2" in reply
    assert flow.name_for("Face 2") is None


def test_no_means_no_name_linked():
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    flow = vision.name_flow
    flow.handle("That is Person 2, Violet")
    handled, reply = flow.handle("no")
    assert handled
    assert "no name linked" in reply
    assert flow.name_for("Face 2") is None


def test_display_faces_now_uses_person_labels_and_owner():
    vision = _vision()
    tracker = vision.tracker
    _feed(vision, [CENTRED, LEFT], NOW)
    tracker.mark_owner("Face 1")
    assert vision.display_faces_now() == [
        "Person 1 — Owner (this session)", "Person 2"]


def test_end_session_clears_every_label_frame_and_binding():
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    flow = vision.name_flow
    flow.handle("That is Person 2, Violet")
    flow.handle("yes")
    assert flow.name_for("Face 2") == "Violet"
    assert vision.end_session() is True
    assert flow.name_for("Face 2") is None
    assert flow.last_bound is None
    assert vision.faces_now() == []
    assert vision.display_faces_now() == []
    assert vision.status()["window_frames"] == 0
    assert vision.status()["fired_count"] == 0


def test_room_vision_writes_nothing_to_disk(tmp_path):
    vision = _vision()
    before = {p.name for p in tmp_path.iterdir()}
    _feed(vision, [CENTRED], NOW)
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    flow = vision.name_flow
    flow.handle("That is Person 2, Violet")
    flow.handle("yes")
    vision.end_session()
    after = {p.name for p in tmp_path.iterdir()}
    assert after == before


def test_detect_faces_array_refuses_plainly_without_a_cascade():
    assert rvmod.face_detector_available() is False
    found = rvmod.detect_faces_array(None)
    assert found["ok"] is False
    assert found["boxes"] == []
    assert "face detector" in found["error"].lower()


# --- The continuous looker ----------------------------------------------


class _FakeCapture:
    """A scripted camera: read() hands back frames, then
    keeps handing back the last one. Never a real camera."""

    def __init__(self, frames):
        self._frames = list(frames)
        self.released = False
        self._n = 0

    def isOpened(self):
        return not self.released

    def read(self):
        if self.released or not self._frames:
            return False, None
        frame = self._frames[min(self._n, len(self._frames) - 1)]
        self._n += 1
        return True, frame

    def release(self):
        self.released = True


def _fake_frame():
    import numpy as np
    return np.zeros((100, 100, 3), dtype=np.uint8)


def test_continuous_feeds_boxes_and_describes():
    looker = lookmod.Looker()
    looker.consent = True
    looker.active = True
    boxes_seen = []
    describes = []

    def fake_detect(frame):
        return {"ok": True, "boxes": [(100, 100, 50, 50)]}

    def fake_describe_async(path):
        describes.append(path)
        return True

    ok, err = looker.start_continuous(
        on_boxes=boxes_seen.append,
        describe_async_fn=fake_describe_async,
        frame_interval=0.05, describe_interval=0.2,
        capture=_FakeCapture([_fake_frame()]),
        detect_fn=fake_detect)
    assert ok, err
    assert looker.continuous is True
    time.sleep(0.7)
    assert len(boxes_seen) >= 3
    assert boxes_seen[0] == [(100, 100, 50, 50)]
    assert len(describes) >= 1
    # Bug V2 (vision cycle, Dec 5): each describe gets its OWN
    # still file now, so a slow describe reads the frame it was
    # called with — not a shared file overwritten under it.
    assert "wren_look_realtime_" in describes[0]
    assert describes[0].endswith(".jpg")
    # The random timer is suspended while continuous runs.
    ok, reason = looker.look_once()
    assert not ok
    assert "continuous watching is on" in reason
    assert looker.stop_continuous() is True
    assert looker.continuous is False
    # The camera is released and the timer resumes fresh.
    assert looker._continuous_capture is None
    assert looker.next_at > time.time()


def test_continuous_refuses_without_a_session():
    looker = lookmod.Looker()
    ok, reason = looker.start_continuous(
        capture=_FakeCapture([_fake_frame()]),
        detect_fn=lambda f: {"ok": True, "boxes": []})
    assert not ok
    assert "not on for this session" in reason


def test_continuous_describe_skipped_when_busy_still_feeds():
    looker = lookmod.Looker()
    looker.consent = True
    looker.active = True
    boxes_seen = []
    attempts = []

    def busy_describe_async(path):
        attempts.append(path)
        return False  # busy — skipped, never queued

    ok, err = looker.start_continuous(
        on_boxes=boxes_seen.append,
        describe_async_fn=busy_describe_async,
        frame_interval=0.05, describe_interval=0.15,
        capture=_FakeCapture([_fake_frame()]),
        detect_fn=lambda f: {"ok": True, "boxes": []})
    assert ok, err
    time.sleep(0.6)
    assert looker.stop_continuous() is True
    # Boxes kept feeding while describes were skipped, and
    # the describe was attempted again on the next interval —
    # latest wins, nothing queued.
    assert len(boxes_seen) >= 3
    assert len(attempts) >= 2


def test_end_session_stops_continuous():
    looker = lookmod.Looker()
    looker.consent = True
    looker.active = True
    ok, err = looker.start_continuous(
        on_boxes=lambda boxes: None,
        frame_interval=0.05, describe_interval=10.0,
        capture=_FakeCapture([_fake_frame()]),
        detect_fn=lambda f: {"ok": True, "boxes": []})
    assert ok, err
    assert looker.continuous is True
    assert looker.end_session() is True
    assert looker.continuous is False
    assert looker.active is False


# --- The binding turn's memory wiring -----------------------------------


def _chat_paths(tmp_path):
    paths = {}
    for key, name in (
            ("store", "memories.json"),
            ("corrections", "corrections.json"),
            ("people", "people.json"),
            ("profile", "profile.json"),
            ("chat_log", "chat.jsonl"),
            ("proactive_state", "proactive_state.json"),
            ("soak_state", "soak_state.json"),
            ("switches", "switches.json"),
            ("last_cited", "last_cited.json")):
        p = tmp_path / name
        p.write_text("{}", encoding="utf-8")
        paths[key] = str(p)
    return paths


def _people_record(tmp_path):
    data = json.loads((tmp_path / "people.json").read_text())
    return (data.get("people") or {}).get("Violet")


def test_binding_turn_files_the_name_not_the_face(tmp_path):
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn("That is Person 1, Violet",
                               paths=paths, name_flow=flow)
    assert result["ok"] is True
    assert "Is Person 1 Violet" in result["reply"]
    # Asked, not confirmed: no record yet.
    assert _people_record(tmp_path) is None
    result = chatmod.chat_turn("yes", paths=paths, name_flow=flow)
    assert result["ok"] is True
    assert "Got it" in result["reply"]
    record = _people_record(tmp_path)
    assert record is not None
    assert record["name"] == "Violet"
    assert "met in the room" in record.get("notes", [])
    # The record holds the name only — no face label, no
    # face link, nothing that could identify a face later.
    blob = json.dumps(record)
    assert "Face" not in blob
    assert "Person 1" not in blob
    assert "label" not in blob.lower()
    # And the chat log holds both turns, so the day review
    # sees them.
    log = (tmp_path / "chat.jsonl").read_text(encoding="utf-8")
    assert "That is Person 1, Violet" in log
    assert "Got it" in log


def test_ordinary_chat_is_not_swallowed_by_the_name_flow(tmp_path):
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    paths = _chat_paths(tmp_path)
    # No question was asked: "Violet is my friend" is
    # ordinary chat — the flow returns handled=False and the
    # turn goes through the normal path (no brain here, so a
    # rule reply). The flow bound nothing, and the person
    # record came from the turn's own introduction ("my
    # friend"), not from the flow.
    result = chatmod.chat_turn("Violet is my friend",
                               paths=paths, name_flow=flow)
    assert flow.name_for("Face 1") is None
    record = _people_record(tmp_path)
    assert record is not None
    assert record.get("notes") == ["my friend"]


# --- §5 verification fixes (Nov 28) -------------------------------------
# The final thoroughness pass found three gaps in the first build:
# a continuous describe ran while Wren was speaking or listening,
# the status line never recommended parallel-watch (§3), and a
# describe asked for a vision model that was not on disk. These
# tests pin the fixes. The GUI methods are called unbound with a
# dummy self — they read switches and describe pictures, they
# never touch a window — so no display is needed here.


def _gui_appmod():
    from gui import app as appmod
    return appmod


def _realtime_states(**over):
    states = {"master": True, "vision_mode": "realtime",
              "camera": True, "screen": True,
              "look_and_talk": True, "vision_builtin": True,
              "vision_vlm": False, "two_model": False,
              "parallel_watch": False}
    states.update(over)
    return states


def test_describe_look_skips_vlm_when_no_model_on_disk(monkeypatch):
    appmod = _gui_appmod()
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_states(vision_vlm=True))
    monkeypatch.setattr(rvmod, "vlm_model_on_disk", lambda: False)
    seen = {}

    def fake_describe(path, prompt=None, models_dir=None,
                      use_vlm=True, switches=None):
        seen["use_vlm"] = use_vlm
        return "a red chair"

    from tools import vision as visionmod
    monkeypatch.setattr(visionmod, "describe_picture", fake_describe)
    assert appmod.WrenGui._describe_look(object(), "/tmp/x.png") \
        == "a red chair"
    # The switch is on but no model is on disk: the VLM half is
    # not asked for, so no "Vision model: ..." error line lands
    # in the description.
    assert seen["use_vlm"] is False


def test_describe_look_uses_vlm_when_model_on_disk(monkeypatch):
    appmod = _gui_appmod()
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_states(vision_vlm=True))
    monkeypatch.setattr(rvmod, "vlm_model_on_disk", lambda: True)
    seen = {}

    def fake_describe(path, prompt=None, models_dir=None,
                      use_vlm=True, switches=None):
        seen["use_vlm"] = use_vlm
        return "a red chair"

    from tools import vision as visionmod
    monkeypatch.setattr(visionmod, "describe_picture", fake_describe)
    assert appmod.WrenGui._describe_look(object(), "/tmp/x.png") \
        == "a red chair"
    assert seen["use_vlm"] is True


def test_status_line_names_halves_and_engine(monkeypatch):
    appmod = _gui_appmod()
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_states())
    monkeypatch.setattr(seemod, "_free_ram_bytes", lambda: 0)
    line = appmod.WrenGui._vision_status_line(object())
    assert "watching live (camera + screen)" in line
    assert "described by built-in vision." in line
    assert "Turn Parallel-watch on" not in line


def test_status_line_says_when_no_vision_model_is_on_disk(monkeypatch):
    appmod = _gui_appmod()
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_states(vision_vlm=True))
    monkeypatch.setattr(rvmod, "vlm_model_on_disk", lambda: False)
    monkeypatch.setattr(seemod, "_free_ram_bytes", lambda: 0)
    line = appmod.WrenGui._vision_status_line(object())
    assert "described by built-in vision." in line
    assert "No vision model is on disk." in line


def test_status_line_names_the_vision_model_when_it_is_there(
        monkeypatch):
    appmod = _gui_appmod()
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_states(vision_vlm=True))
    monkeypatch.setattr(rvmod, "vlm_model_on_disk", lambda: True)
    monkeypatch.setattr(seemod, "_free_ram_bytes", lambda: 0)
    line = appmod.WrenGui._vision_status_line(object())
    assert "described by the vision model." in line
    assert "No vision model is on disk" not in line


def test_status_line_recommends_parallel_watch_when_the_gate_allows(
        monkeypatch):
    appmod = _gui_appmod()
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_states(two_model=True))
    monkeypatch.setattr(seemod, "_free_ram_bytes",
                        lambda: 16 * 1024 ** 3)
    line = appmod.WrenGui._vision_status_line(object())
    assert "Turn Parallel-watch on for talk-while-watching." in line


def test_status_line_does_not_recommend_parallel_watch_when_it_cannot(
        monkeypatch):
    appmod = _gui_appmod()
    # Two-model off: flipping parallel-watch on alone would do
    # nothing, so no recommendation.
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_states(two_model=False))
    monkeypatch.setattr(seemod, "_free_ram_bytes",
                        lambda: 16 * 1024 ** 3)
    line = appmod.WrenGui._vision_status_line(object())
    assert "Turn Parallel-watch on" not in line
    # Two-model on but not enough free RAM: the gate refuses.
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_states(two_model=True))
    monkeypatch.setattr(seemod, "_free_ram_bytes",
                        lambda: 1 * 1024 ** 3)
    line = appmod.WrenGui._vision_status_line(object())
    assert "Turn Parallel-watch on" not in line
    # Parallel-watch already on: nothing to recommend.
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_states(
            two_model=True, parallel_watch=True))
    monkeypatch.setattr(seemod, "_free_ram_bytes",
                        lambda: 16 * 1024 ** 3)
    line = appmod.WrenGui._vision_status_line(object())
    assert "Turn Parallel-watch on" not in line


def test_continuous_describe_skips_while_wren_is_busy(monkeypatch):
    appmod = _gui_appmod()

    class _Dummy:
        _room_answering = True
        _avatar_last_speaking = False
        _avatar_last_listening = False

        def _look_busy(self):
            return appmod.WrenGui._look_busy(self)

        def _get_seeing_loop(self):
            raise AssertionError(
                "busy must skip before the loop is touched")

    dummy = _Dummy()
    assert appmod.WrenGui._describe_look_async(dummy, "/tmp/x.png") \
        is False


# --- Voice name binding (Nov 28, V40.2 — §11) ------------------------
# The typed and spoken halves of the binding flow: the pending
# question lives one turn with a 120-second backstop, the
# confirm re-checks the face is still in view, the relation
# rides the binding into the people record, and the mouth
# motion of the face speaking attributes a turn to its bound
# name — all session-only, nothing about a face on disk.


def _binding_flow():
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50), (200, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    flow.note_asked("Face 2")
    return tracker, flow


def test_binding_unclear_answer_binds_nothing():
    _tracker, flow = _binding_flow()
    handled, reply = flow.handle("That is Person 2, Violet")
    assert handled
    assert "Is Person 2 Violet" in reply
    # "hmm" is not an answer: the pending question is
    # dropped, and the turn is ordinary chat.
    handled, _reply = flow.handle("hmm")
    assert not handled
    assert flow.name_for("Face 2") is None
    # A later "yes" binds nothing — the question is gone.
    handled, _reply = flow.handle("yes")
    assert not handled
    assert flow.name_for("Face 2") is None


def test_binding_pending_expires_after_120_seconds():
    _tracker, flow = _binding_flow()
    handled, _reply = flow.handle("That is Person 2, Violet",
                                  now=1000.0)
    assert handled
    # Two minutes later the "yes" is too late: the question
    # went stale, nothing is bound, and the turn is not even
    # handled — it is ordinary chat.
    handled, _reply = flow.handle("yes", now=1000.0 + 121.0)
    assert not handled
    assert flow.name_for("Face 2") is None
    # Naming the face again asks a fresh question.
    handled, reply = flow.handle("That is Person 2, Violet",
                                 now=1000.0 + 121.0)
    assert handled
    assert "Is Person 2 Violet" in reply


def test_binding_confirm_refuses_when_face_left():
    tracker, flow = _binding_flow()
    handled, _reply = flow.handle("That is Person 2, Violet")
    assert handled
    # Face 2 leaves between the question and the answer.
    tracker.update([(50, 10, 50, 50)])
    handled, reply = flow.handle("yes")
    assert handled
    assert "left the room" in reply
    assert flow.name_for("Face 2") is None


def test_binding_pronoun_relation_rides_the_binding(tmp_path):
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    flow.note_asked("Face 1")
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn("That's Violet, she's my girlfriend",
                               paths=paths, name_flow=flow)
    assert result["ok"] is True
    assert "Is Person 1 Violet" in result["reply"]
    result = chatmod.chat_turn("yes", paths=paths, name_flow=flow)
    assert result["ok"] is True
    assert "Got it" in result["reply"]
    record = _people_record(tmp_path)
    assert record is not None
    assert record["name"] == "Violet"
    assert "met in the room" in record.get("notes", [])
    assert "my girlfriend" in record.get("notes", [])
    # The record holds the name only — no face label, no
    # face link, nothing that could identify a face later.
    blob = json.dumps(record)
    assert "Face" not in blob
    assert "Person 1" not in blob
    assert "label" not in blob.lower()


def _mouth_frames():
    import numpy as np
    base = np.full((100, 100), 128, dtype=np.uint8)
    moved = base.copy()
    # The mouth region of the (10, 10, 50, 50) face box on a
    # 100x100 frame: the lower third of the box, rows 4-6,
    # columns 1-6 in pixels.
    moved[4:6, 1:6] = 200
    return base, moved


def test_mouth_change_scores_a_moving_mouth():
    base, moved = _mouth_frames()
    # The mouth moved: a big score, well over the threshold.
    assert lookmod.mouth_change(base, moved, (10, 10, 50, 50)) \
        >= lookmod.MOUTH_CHANGE_THRESHOLD
    # A face whose mouth did not move scores nothing.
    assert lookmod.mouth_change(base, moved, (500, 10, 50, 50)) == 0.0
    # No previous frame means no motion at all.
    assert lookmod.mouth_change(None, moved, (10, 10, 50, 50)) == 0.0


def test_mouth_moving_boxes_tracks_one_moving_face():
    base, moved = _mouth_frames()
    looker = lookmod.Looker()
    boxes = [(10, 10, 50, 50), (500, 10, 50, 50)]
    now = time.monotonic()
    looker._mouth_update(base, boxes)
    assert looker.mouth_moving_boxes(now=now) == []
    looker._mouth_update(moved, boxes)
    assert looker.mouth_moving_boxes(now=now) == [(10, 10, 50, 50)]
    # Past the window the motion is forgotten.
    assert looker.mouth_moving_boxes(now=now + 5.0) == []


def test_mouth_moving_labels_maps_boxes_to_faces():
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    # Labels are overlap-stable: CENTRED kept Face 1 and
    # LEFT is the new Face 2 — a new face entering on the
    # left does not shift existing labels. LEFT's mouth
    # moves, so the moving label is Face 2.
    now = time.monotonic()
    assert vision.note_mouth_moving([LEFT], now=now) is True
    assert vision.mouth_moving_labels(now=now) == ["Face 2"]
    # A box that matches no face maps to nothing.
    assert vision.note_mouth_moving([(900, 900, 10, 10)], now=now) \
        is True
    assert vision.mouth_moving_labels(now=now) == ["Face 2"]
    # Past the window the label is forgotten.
    assert vision.mouth_moving_labels(now=now + 5.0) == []


def test_mouth_attribution_stays_with_the_person_after_a_new_face_enters():
    # Nov 28, V40.2 — label fix: the mouth attribution
    # rides the stable label, so a new face entering on
    # the left cannot steal the speaking turn.
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    flow = vision.name_flow
    flow.handle("That is Person 2, Violet")
    flow.handle("yes")
    assert flow.name_for("Face 2") == "Violet"
    far_left = (0, 350, 90, 180)
    _feed(vision, [far_left, LEFT, CENTRED], NOW + 2)
    now = time.monotonic()
    assert vision.note_mouth_moving([LEFT], now=now) is True
    assert vision.mouth_moving_labels(now=now) == ["Face 2"]
    assert flow.name_for("Face 2") == "Violet"


def test_mouth_attribution_forgotten_at_session_end():
    vision = _vision()
    _feed(vision, [CENTRED], NOW)
    now = time.monotonic()
    assert vision.note_mouth_moving([CENTRED], now=now) is True
    assert vision.mouth_moving_labels(now=now) == ["Face 1"]
    assert vision.end_session() is True
    assert vision.mouth_moving_labels(now=now) == []


def test_feed_look_boxes_feeds_mouth_motion(monkeypatch):
    appmod = _gui_appmod()
    monkeypatch.setattr(
        switches_info, "read_switches",
        lambda switches_path=None: _realtime_switches())
    vision = _vision()
    _feed(vision, [CENTRED], NOW)
    looker = lookmod.Looker()
    looker._mouth_boxes = [(CENTRED, time.monotonic())]

    class _Dummy:
        def _get_seeing_loop(self):
            return self._seeing_loop

    dummy = _Dummy()
    dummy._seeing_loop = type(
        "Loop", (), {"room_vision": vision})()
    dummy._looker = looker
    appmod.WrenGui._feed_look_boxes(dummy, [CENTRED])
    assert vision.mouth_moving_labels() == ["Face 1"]
