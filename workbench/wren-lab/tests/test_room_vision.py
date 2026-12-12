"""Tests for Stage 5 S6: the camera-aware room pipeline
(tools/room_vision.py + board.visual_trigger_candidate +
seeing_loop.attach_room_vision + the looker on_frame hook).

The scripted room: frames are fed by hand — face boxes in
the 0-1000 space, VLM words, injected hand signals — with
known actions, asserting the triggers fire (raised hand,
looking at the camera, entering the room, each with its
reason string) and the silences are scored, not assumed
(no trigger on an unchanged room, no trigger in quiet
hours, never while someone is talking).

Faces are scripted boxes, never real people. The module
writes no files and names nobody: a trigger carries a kind,
an anonymous Face label, a compact fact note, and a facts
dict — never a name, never a canned sentence, never a
picture. The brain reacts in its own words, off the facts
(V40.7 Slice 2). The face detector
is not available in this sandbox (OpenCV without its
cascade file), so detect_faces refuses plainly here; the
7B vision model is never loaded in tests — the VLM leg is
tested through a stubbed brain.generate_vision, the way
test_grounding does it.
"""

import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import board as boardmod
from tools import looker as lookmod
from tools import people_session as psmod
from tools import room_vision as rvmod
from tools import seeing_loop as seemod

NOW = 1_762_000_000
ON = {"master": True, "camera": True,
      "people_tracker": True}
OFF_CAMERA = {"master": True, "camera": False}

# One centred face, 200x250 in the 0-1000 space.
CENTRED = (400, 350, 200, 250)
# A second face, left of the first.
LEFT = (100, 350, 150, 200)
# A face at the edge — never centred.
EDGE = (50, 350, 150, 200)


def _vision(switches=None):
    vision = rvmod.RoomVision(switches=dict(switches or ON))
    vision.start_session()
    return vision


def _feed(vision, boxes, at, vlm_text=None, hand_raised=None):
    return vision.feed_frame(boxes=boxes, vlm_text=vlm_text,
                             hand_raised=hand_raised, at=at)


def _entered_only(fired):
    """The 'entered' triggers in a feed — other triggers
    (a face looking at the camera after three still
    frames) do not count here."""
    return [t for t in fired if t["kind"] == "entered"]


# --- Entering ----------------------------------------------------------


def test_first_frame_is_the_baseline_not_an_entry():
    vision = _vision()
    assert _feed(vision, [CENTRED, LEFT], NOW) == []
    assert _feed(vision, [CENTRED, LEFT], NOW + 1) == []


def test_entering_fires_once_when_a_new_face_appears():
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    fired = _feed(vision, [LEFT, CENTRED], NOW + 1)
    assert len(fired) == 1
    assert fired[0]["kind"] == "entered"
    assert fired[0]["label"] == "Face 2"
    # V40.7 Slice 2: the trigger is facts, never a canned
    # sentence — the brain reacts in its own words.
    assert fired[0]["text"] == "entered: Person 2"
    facts = fired[0]["facts"]
    assert facts["event"] == "entered"
    assert facts["display"] == "Person 2"
    assert facts["needs_name"] is True
    assert fired[0]["reason"]
    # The same room again: no repeat entrance. (CENTRED
    # has sat still for three frames by now, so a
    # "looking" trigger may fire — only entrances count
    # here.)
    assert _entered_only(_feed(vision, [LEFT, CENTRED], NOW + 2)) \
        == []


def test_entering_fires_again_after_a_face_leaves_and_returns():
    vision = _vision()
    _feed(vision, [CENTRED], NOW)
    assert len(_feed(vision, [LEFT, CENTRED], NOW + 1)) == 1
    # LEFT leaves for three frames — past the two-frame
    # grace, so its label retires — and comes back as a
    # new face, asked about again. (CENTRED sits still, so
    # a "looking" trigger may fire on the second frame —
    # only entrances count here.)
    assert _entered_only(_feed(vision, [CENTRED], NOW + 2)) == []
    assert _feed(vision, [CENTRED], NOW + 3) == []
    assert _feed(vision, [CENTRED], NOW + 4) == []
    fired = _feed(vision, [LEFT, CENTRED], NOW + 5)
    assert len(fired) == 1
    assert fired[0]["kind"] == "entered"
    assert fired[0]["label"] == "Face 3"


# --- Overlap-stable labels -------------------------------------------
# (Nov 28, V40.2 — label fix): labels follow the person by
# box overlap, not screen position. A new face entering on
# the left must not shift existing labels, or a name bound
# to a label could slide onto a different person.

FAR_LEFT = (0, 350, 90, 180)


def test_new_face_on_the_left_does_not_shift_labels():
    vision = _vision()
    _feed(vision, [CENTRED], NOW)
    tracker = vision.tracker
    assert tracker.faces["Face 1"]["box"] == CENTRED
    fired = _feed(vision, [LEFT, CENTRED], NOW + 1)
    assert len(fired) == 1
    assert fired[0]["label"] == "Face 2"
    # CENTRED kept its label; LEFT is the new face.
    assert tracker.faces["Face 1"]["box"] == CENTRED
    assert tracker.faces["Face 2"]["box"] == LEFT
    # A third face further left: still no shift.
    _feed(vision, [FAR_LEFT, LEFT, CENTRED], NOW + 2)
    assert tracker.faces["Face 1"]["box"] == CENTRED
    assert tracker.faces["Face 2"]["box"] == LEFT
    assert tracker.faces["Face 3"]["box"] == FAR_LEFT


def test_binding_still_points_at_the_same_person_after_a_new_face_enters():
    vision = _vision()
    _feed(vision, [CENTRED], NOW)
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    flow = vision.name_flow
    flow.handle("That is Person 2, Violet")
    handled, reply = flow.handle("yes")
    assert handled and flow.name_for("Face 2") == "Violet"
    # A new face walks in on the left: Face 2 is still
    # LEFT, and the name still points at that face.
    _feed(vision, [FAR_LEFT, LEFT, CENTRED], NOW + 2)
    assert vision.tracker.faces["Face 2"]["box"] == LEFT
    assert flow.name_for("Face 2") == "Violet"
    assert vision.display_faces_now() == [
        "Person 1", "Violet", "Person 3"]


def test_brief_gap_keeps_the_label_and_fires_no_re_entry():
    vision = _vision()
    _feed(vision, [CENTRED], NOW)
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    # LEFT blinks off for one frame, then comes back: same
    # label, and the room does not announce an entrance for
    # someone who never left. (CENTRED has sat still for
    # three frames by now, so a "looking" trigger may fire
    # on the gap frame — only entrances count there.)
    assert _entered_only(_feed(vision, [CENTRED], NOW + 2)) == []
    fired = _feed(vision, [LEFT, CENTRED], NOW + 3)
    assert fired == []
    assert vision.tracker.faces["Face 2"]["box"] == LEFT


def test_face_gone_past_the_grace_gets_a_fresh_label():
    vision = _vision()
    _feed(vision, [CENTRED], NOW)
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    # LEFT leaves for three frames: past the two-frame
    # grace, its label retires and is never reused.
    # (CENTRED sits still, so a "looking" trigger may fire
    # on the second frame — only entrances count there.)
    assert _entered_only(_feed(vision, [CENTRED], NOW + 2)) == []
    assert _feed(vision, [CENTRED], NOW + 3) == []
    assert _feed(vision, [CENTRED], NOW + 4) == []
    assert "Face 2" not in vision.tracker.labels()
    assert vision.tracker.held_labels() == []
    # It comes back: a new face, asked about again.
    fired = _feed(vision, [LEFT, CENTRED], NOW + 5)
    assert len(fired) == 1
    assert fired[0]["kind"] == "entered"
    assert fired[0]["label"] == "Face 3"
    # The new face is unnamed, so the facts say the brain
    # does not know who this is yet — the question itself
    # is the brain's to phrase, never a fixed line.
    assert fired[0]["facts"]["needs_name"] is True
    assert "Who is that?" not in fired[0]["text"]


def test_labels_start_fresh_each_session():
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([CENTRED])
    tracker.update([LEFT, CENTRED])
    assert tracker.labels() == ["Face 1", "Face 2"]
    assert tracker.end_session() is True
    assert tracker.labels() == []
    assert tracker.held_labels() == []
    # A new session starts the numbering over: Face 1 in
    # the new session is a different face, and nothing
    # about the old session's labels survives.
    tracker.start()
    assert tracker.update([CENTRED]) == {"Face 1": CENTRED}


def test_entering_two_unnamed_faces_asks_only_the_leftmost():
    # V40.2, voice binding build (Nov 28, §11): one question
    # at a time. When several unnamed faces enter in one
    # frame, only the leftmost is asked about — the room
    # asks one question, the owner answers one name, and
    # the others wait. The facts still name every entrance
    # (V40.7 Slice 2: facts, never canned sentences).
    vision = _vision()
    assert _feed(vision, [], NOW) == []
    right = (700, 350, 150, 200)
    fired = _feed(vision, [LEFT, CENTRED, right], NOW + 1)
    assert len(fired) == 3
    assert fired[0]["label"] == "Face 1"
    assert fired[0]["text"] == "entered: Person 1"
    assert fired[0]["facts"]["needs_name"] is True
    assert fired[1]["label"] == "Face 2"
    assert fired[1]["text"] == "entered: Person 2"
    assert fired[1]["facts"]["needs_name"] is False
    assert fired[2]["label"] == "Face 3"
    assert fired[2]["text"] == "entered: Person 3"
    assert fired[2]["facts"]["needs_name"] is False
    # Only the leftmost was asked: a bare name binds Face 1.
    flow = vision.name_flow
    handled, reply = flow.handle("That's Violet")
    assert handled
    assert "Is Person 1 Violet" in reply


# --- Looking -----------------------------------------------------------


def test_looking_fires_after_three_still_centred_frames():
    vision = _vision()
    assert _feed(vision, [CENTRED], NOW) == []
    assert _feed(vision, [CENTRED], NOW + 1) == []
    fired = _feed(vision, [CENTRED], NOW + 2)
    assert len(fired) == 1
    assert fired[0]["kind"] == "looking"
    assert fired[0]["label"] == "Face 1"
    assert fired[0]["text"] == "looking: Person 1"
    assert fired[0]["facts"]["event"] == "looking"
    assert fired[0]["reason"]
    # Still looking: no repeat while the face stays put.
    assert _feed(vision, [CENTRED], NOW + 3) == []


def test_looking_needs_a_centred_face():
    vision = _vision()
    for i in range(4):
        assert _feed(vision, [EDGE], NOW + i) == []


def test_looking_needs_stillness():
    vision = _vision()
    assert _feed(vision, [(400, 350, 200, 250)], NOW) == []
    assert _feed(vision, [(460, 350, 200, 250)], NOW + 1) == []
    assert _feed(vision, [(520, 350, 200, 250)], NOW + 2) == []


def test_looking_from_the_vlm_words_has_no_label():
    vision = _vision()
    fired = _feed(vision, [], NOW,
                  vlm_text="Someone is looking at the camera.")
    assert len(fired) == 1
    assert fired[0]["kind"] == "looking"
    assert fired[0]["label"] == ""
    assert fired[0]["text"] == "looking: someone"
    assert fired[0]["facts"]["event"] == "looking"
    # The same words again: no repeat until the look drops.
    assert _feed(vision, [], NOW + 1,
                 vlm_text="Someone is looking at the camera.") == []
    assert _feed(vision, [], NOW + 2,
                 vlm_text="Two people sitting and talking.") == []
    fired = _feed(vision, [], NOW + 3,
                  vlm_text="Someone is looking at the camera.")
    assert len(fired) == 1


# --- Raised hand -------------------------------------------------------


def test_raised_hand_from_the_vlm_words():
    vision = _vision()
    fired = _feed(
        vision, [], NOW,
        vlm_text="A person in the room is raising her hand.")
    assert len(fired) == 1
    assert fired[0]["kind"] == "raised_hand"
    assert fired[0]["label"] == ""
    assert fired[0]["text"] == "raised hand: someone"
    assert fired[0]["facts"]["event"] == "raised_hand"
    assert fired[0]["reason"]
    # A held-up hand never retriggers.
    assert _feed(vision, [], NOW + 1,
                 vlm_text="A person is raising her hand.") == []
    # A frame that positively says no hand clears the latch.
    assert _feed(vision, [], NOW + 2,
                 vlm_text="Two people sitting and talking.") == []
    fired = _feed(vision, [], NOW + 3,
                  vlm_text="A person is raising her hand.")
    assert len(fired) == 1


def test_raised_hand_from_an_injected_signal():
    vision = _vision()
    fired = _feed(vision, [], NOW, hand_raised=True)
    assert len(fired) == 1
    assert fired[0]["kind"] == "raised_hand"
    assert _feed(vision, [], NOW + 1, hand_raised=True) == []
    assert _feed(vision, [], NOW + 2, hand_raised=False) == []
    fired = _feed(vision, [], NOW + 3, hand_raised=True)
    assert len(fired) == 1


def test_vlm_words_without_a_hand_fire_nothing():
    vision = _vision()
    assert _feed(vision, [], NOW,
                 vlm_text="Two people sitting and talking.") == []


# --- Silences ----------------------------------------------------------


def test_unchanged_room_fires_nothing():
    vision = _vision()
    for i in range(5):
        assert _feed(vision, [EDGE], NOW + i) == []


def test_camera_off_takes_no_frames():
    vision = rvmod.RoomVision(switches=dict(OFF_CAMERA))
    vision.start_session()
    assert vision.feed_frame(boxes=[CENTRED], at=NOW) == []
    assert "camera" in vision.status()["last_refusal"].lower()


def test_frames_flow():
    vision = _vision()
    fired = _feed(vision, [], NOW, hand_raised=True)
    assert fired != []
    assert fired[0]["kind"] == "raised_hand"


# --- Privacy -----------------------------------------------------------


def test_triggers_carry_no_name_and_nothing_is_stored():
    vision = _vision()
    _feed(vision, [CENTRED], NOW)
    _feed(vision, [LEFT, CENTRED], NOW + 1)
    _feed(vision, [CENTRED], NOW + 2)
    _feed(vision, [CENTRED], NOW + 3)
    _feed(vision, [CENTRED], NOW + 4,
          vlm_text="A person is raising her hand.")
    fired = vision._fired
    assert len(fired) >= 3
    for trigger in fired:
        assert set(trigger.keys()) == {
            "kind", "label", "text", "reason", "at", "facts"}
        assert "name" not in trigger
        assert "name" not in trigger["text"].lower()
        assert "name" not in trigger["facts"]
    assert vision.end_session() is True
    assert vision.faces_now() == []
    assert vision.status()["window_frames"] == 0
    assert vision.status()["fired_count"] == 0


# --- The detector and the VLM leg --------------------------------------


def test_detect_faces_refuses_plainly_without_a_cascade():
    assert rvmod.face_detector_available() is False
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "room.png"
        Image.new("RGB", (200, 200), "white").save(path)
        found = rvmod.detect_faces(path)
    assert found["ok"] is False
    assert found["boxes"] == []
    assert "face detector" in found["error"].lower()


def test_describe_frame_vlm_passes_the_no_model_refusal_through():
    with mock.patch("tools.brain.generate_vision",
                    return_value={
                        "ok": False,
                        "error": "no vision model is loaded — "
                                 "load a vision slot first."}):
        result = rvmod.describe_frame_vlm("/tmp/no-such-frame.png")
    assert result["ok"] is False
    assert "no vision model" in result["error"]


def test_describe_frame_vlm_passes_a_real_answer_through():
    with mock.patch("tools.brain.generate_vision",
                    return_value={
                        "ok": True,
                        "text": "A person is raising a hand."}):
        result = rvmod.describe_frame_vlm("/tmp/no-such-frame.png")
    assert result["ok"] is True
    assert "raising a hand" in result["text"]


def test_feed_image_feeds_a_frame_with_no_boxes_when_no_detector():
    vision = _vision()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "room.png"
        Image.new("RGB", (200, 200), "white").save(path)
        triggers, error = vision.feed_image(path, at=NOW)
    assert triggers == []
    assert "face detector" in error.lower()


def test_status_is_plain_words():
    # The VLM model is a user download, not part of the shipped
    # bundle: skip when it is not on disk (near-zero goal, Nov 21).
    # The plain-words shape is still proven in staging, where the
    # VLM file is present.
    _models = Path(__file__).resolve().parent.parent / "models"
    if not any(_models.glob(rvmod.VLM_MODEL_GLOB)):
        pytest.skip("no VLM model file on disk")
    vision = _vision()
    status = vision.status()
    assert status["camera_on"] is True
    assert status["detector_available"] is False
    assert status["vlm_model_on_disk"] is True
    assert "Room vision" in status["status"]


# --- The decider scores visual triggers -------------------------------


def _trigger_candidate(kind, label, text):
    return boardmod.visual_trigger_candidate({
        "kind": kind, "label": label, "text": text,
        "reason": "scripted", "at": NOW})


def test_visual_trigger_becomes_a_thought_when_the_room_is_quiet():
    cand = _trigger_candidate(
        "entered", "Face 2",
        "Person 2 just came into the room. Who is that?")
    board = boardmod.Board({}, base=None)
    decision = boardmod.decide(
        board, [cand], switches=dict(ON), now=NOW, hour=12,
        snoozed=False)
    assert decision["action"] == "think_sight"
    assert "came into the room" in (
        decision.get("candidate") or {}).get("text", "")


def test_visual_trigger_thinks_at_night_and_stays_silent_when_snoozed():
    # No quiet hours (Bunny, Nov 13 ~23:11): a trigger at
    # 23:00 becomes a thought. A snooze ("that's enough",
    # "stay quiet for a while") does silence it.
    cand = _trigger_candidate(
        "entered", "Face 2",
        "Person 2 just came into the room. Who is that?")
    board = boardmod.Board({}, base=None)
    decision = boardmod.decide(
        board, [cand], switches=dict(ON), now=NOW, hour=23,
        snoozed=False)
    assert decision["action"] == "think_sight"
    board2 = boardmod.Board({}, base=None)
    decision2 = boardmod.decide(
        board2, [cand], switches=dict(ON), now=NOW, hour=12,
        snoozed=True)
    assert decision2["action"] == "silent"
    reasons = [e.get("reason") or ""
               for e in board2.state.get("activity") or []]
    assert any("quiet for a while" in r for r in reasons)


def test_visual_trigger_fires():
    cand = _trigger_candidate(
        "raised_hand", "", "Someone in the room raised a hand.")
    board = boardmod.Board({}, base=None)
    decision = boardmod.decide(
        board, [cand], switches=dict(ON), now=NOW, hour=12)
    assert decision["action"] != "silent"


def test_visual_trigger_never_interrupts_someone_talking():
    cand = _trigger_candidate(
        "looking", "Face 1", "Person 1 is looking at the camera.")
    board = boardmod.Board({}, base=None)
    decision = boardmod.decide(
        board, [cand], switches=dict(ON), busy=True,
        now=NOW, hour=12)
    assert decision["action"] == "wait"


def test_a_waiting_message_beats_a_visual_trigger():
    msg = boardmod.room_candidate({
        "id": 1, "author": "Alex", "role": "owner",
        "text": "Wren, what time is it?", "received_at": NOW})
    cand = _trigger_candidate(
        "entered", "Face 2",
        "Person 2 just came into the room. Who is that?")
    board = boardmod.Board({}, base=None)
    decision = boardmod.decide(
        board, [msg, cand], switches=dict(ON), now=NOW, hour=12)
    assert decision["action"] == "answer"
    assert (decision.get("candidate") or {}).get("kind") == \
        "room_message"


def test_visual_trigger_topic_is_per_face():
    first = boardmod.visual_trigger_candidate({
        "kind": "entered", "label": "Face 2",
        "text": "Person 2 just came into the room. Who is that?",
        "reason": "scripted", "at": NOW})
    second = boardmod.visual_trigger_candidate({
        "kind": "entered", "label": "Face 3",
        "text": "Person 3 just came into the room. Who is that?",
        "reason": "scripted", "at": NOW})
    assert first["topic"] != second["topic"]
    assert first["kind"] == "sight"
    assert first["changed"] is True


# --- The seeing loop ----------------------------------------------------


def test_room_vision_triggers_feed_the_seeing_loop():
    loop = seemod.SeeingLoop(switches=dict(ON))
    vision = rvmod.RoomVision(switches=dict(ON))
    assert loop.attach_room_vision(vision) is True
    assert loop.attach_room_vision(None) is False
    vision.start_session()
    vision.feed_frame(boxes=[CENTRED], at=NOW)
    vision.feed_frame(boxes=[LEFT, CENTRED], at=NOW + 1)
    queued = loop.queued()
    assert len(queued) == 1
    assert queued[0]["kind"] == "visual"
    assert queued[0]["text"] == "entered: Person 2"
    assert queued[0]["facts"]["event"] == "entered"
    cands = loop.sight_candidates()
    assert len(cands) == 1
    assert cands[0]["kind"] == "sight"
    assert cands[0]["text"] == "entered: Person 2"
    assert loop.queued() == []


def test_room_vision_becomes_a_thought_through_the_loop_and_tick():
    loop = seemod.SeeingLoop(switches=dict(ON))
    vision = rvmod.RoomVision(switches=dict(ON))
    loop.attach_room_vision(vision)
    vision.start_session()
    vision.feed_frame(boxes=[CENTRED], at=NOW)
    vision.feed_frame(boxes=[LEFT, CENTRED], at=NOW + 1)
    board = boardmod.Board({}, base=None)
    decision = boardmod.decide(
        board, loop.sight_candidates(), switches=dict(ON),
        now=NOW + 1, hour=12, snoozed=False)
    assert decision["action"] == "think_sight"


# --- The looker feeds the pipeline --------------------------------------


def test_looker_calls_on_frame_after_a_capture():
    seen = []
    looker = lookmod.Looker(
        describe_fn=lambda p: "A cat.",
        on_frame=lambda p: seen.append(p))
    looker.active = True
    looker.consent = True
    looker.next_at = 0
    with mock.patch.object(lookmod, "capture_once",
                           return_value=(True, "")):
        done, text = looker.look_once(path="/tmp/wren_look.jpg",
                                      now=NOW)
    assert done is True
    assert seen == ["/tmp/wren_look.jpg"]
    assert "cat" in text


def test_looker_without_on_frame_still_looks():
    looker = lookmod.Looker(describe_fn=lambda p: "A cat.")
    looker.active = True
    looker.consent = True
    looker.next_at = 0
    with mock.patch.object(lookmod, "capture_once",
                           return_value=(True, "")):
        done, text = looker.look_once(path="/tmp/wren_look.jpg",
                                      now=NOW)
    assert done is True
