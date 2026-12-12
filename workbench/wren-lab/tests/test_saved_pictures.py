"""Saved pictures Wren wants to remember (V40.10, Bunny Dec 7 ~22:37 CST).

What is proven here:
- Save a screen screenshot / camera photo Wren (or the owner) decided
  is worth remembering, with a label (why + info wanted) — the file
  lands in self/pictures/, the registry row carries the label.
- Find a saved picture by its label later, and look at it again to
  get the info (views count up).
- Delete: the FILE goes, the MEMORY stays (archived forever-memory
  row + action-ledger entry), announced plainly. Keep ("don't delete
  that one") protects a picture from prune. Prune deletes least
  important first, never a kept picture.
- The save_pictures switch (default OFF, owner-only): OFF refuses
  plainly; ON puts it on the CAN list, OFF leaves it off the list.
- The "never stores raw screenshots" rule for CONTINUOUS watching
  still holds — this feature is deliberate saves only (see
  test_screen_watch.py for the continuous-watch proof; here the
  save path is only ever called deliberately).
- The chat door: "remember this", "what pictures have you saved",
  "show me the picture of X", "delete the picture of X",
  "don't delete X".

All file use is in temp dirs. The real self/ is never touched.
Capture/describe are injected (this box has no display or camera);
the live-brain proof is a separate live test.
"""

import json
import sys
import time
from pathlib import Path
from unittest import mock

from PIL import Image

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import action_ledger as ledger  # noqa: E402
from tools import capabilities as cap  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import saved_pictures as sp  # noqa: E402
from tools import think as thinkmod  # noqa: E402

ON = {"master": True, "screen": True, "camera": True,
      "save_pictures": True, "vision_vlm": False, "vision_builtin": True}
OFF = {"master": True, "screen": True, "camera": True,
       "save_pictures": False, "vision_vlm": False, "vision_builtin": True}


def _capture(source, path):
    """Test capture: writes a small blue PNG. Returns (ok, error)."""
    Image.new("RGB", (20, 20), "blue").save(str(path))
    return True, ""


def _describe(path, use_vlm, switches):
    return "A blue square, 20 by 20."


def _mem_rows(tmp_path):
    store = fm.load_memories(tmp_path / "self" / "memories.json")
    return fm.live_rows(store)


def test_save_screen_writes_file_and_registry(tmp_path):
    ok, message, entry = sp.save_picture(
        "screen", "the chocolate cake recipe",
        "the recipe so I can make it later",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    assert ok, message
    assert "chocolate cake recipe" in message
    assert entry is not None
    assert entry["source"] == "screen"
    assert entry["label"] == "the chocolate cake recipe"
    assert entry["info_wanted"] == "the recipe so I can make it later"
    assert entry["views"] == 0 and entry["keep"] is False
    assert entry["deleted"] is False
    assert (tmp_path / "self" / "pictures" / entry["file"]).is_file()
    rows = sp.load_registry(tmp_path)
    assert len(rows) == 1 and rows[0]["id"] == entry["id"]


def test_save_camera(tmp_path):
    ok, message, entry = sp.save_picture(
        "camera", "the funny dog on the camera",
        "the dog, because it made you laugh",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    assert ok, message
    assert entry["source"] == "camera"
    assert (tmp_path / "self" / "pictures" / entry["file"]).is_file()


def test_save_refused_when_switch_off(tmp_path):
    ok, message, entry = sp.save_picture(
        "screen", "the recipe", "the recipe",
        switches=dict(OFF), base=tmp_path, capture_fn=_capture)
    assert not ok and entry is None
    assert "save-pictures switch is OFF" in message
    assert sp.load_registry(tmp_path) == []
    assert not (tmp_path / "self" / "pictures").exists()


def test_save_refused_when_master_off(tmp_path):
    sw = dict(ON, master=False)
    ok, message, entry = sp.save_picture(
        "screen", "the recipe", "the recipe",
        switches=sw, base=tmp_path, capture_fn=_capture)
    assert not ok and "Master switch is OFF" in message


def test_save_refused_when_source_switch_off(tmp_path):
    sw = dict(ON, screen=False)
    ok, message, entry = sp.save_picture(
        "screen", "the recipe", "the recipe",
        switches=sw, base=tmp_path, capture_fn=_capture)
    assert not ok and "screen switch is OFF" in message
    sw = dict(ON, camera=False)
    ok, message, entry = sp.save_picture(
        "camera", "the dog", "the dog",
        switches=sw, base=tmp_path, capture_fn=_capture)
    assert not ok and "camera switch is OFF" in message


def test_save_refused_when_capture_fails(tmp_path):
    def _fail(source, path):
        return False, "No camera was found — I cannot look."
    ok, message, entry = sp.save_picture(
        "camera", "the dog", "the dog",
        switches=dict(ON), base=tmp_path, capture_fn=_fail)
    assert not ok and entry is None
    assert "No camera was found" in message
    assert sp.load_registry(tmp_path) == []


def test_save_records_action_ledger(tmp_path):
    sp.save_picture("screen", "the recipe", "the recipe",
                    switches=dict(ON), base=tmp_path, capture_fn=_capture)
    rows = ledger.load(tmp_path)
    assert len(rows) == 1, rows
    assert rows[0]["action"] == "save_picture"
    assert "recipe" in (rows[0]["did"] or "")
    assert rows[0]["source"] == "own"
    assert rows[0]["outcome"] == "ok"


def test_find_by_label(tmp_path):
    sp.save_picture("screen", "the chocolate cake recipe", "the recipe",
                    switches=dict(ON), base=tmp_path, capture_fn=_capture)
    sp.save_picture("camera", "the funny dog", "the dog",
                    switches=dict(ON), base=tmp_path, capture_fn=_capture)
    got = sp.find_pictures("chocolate cake", tmp_path)
    assert len(got) == 1 and got[0]["label"] == "the chocolate cake recipe"
    got = sp.find_pictures("dog", tmp_path)
    assert len(got) == 1 and got[0]["source"] == "camera"
    assert sp.find_pictures("spaceship", tmp_path) == []


def test_list_most_recent_first(tmp_path):
    sp.save_picture("screen", "first picture", "first",
                    switches=dict(ON), base=tmp_path, capture_fn=_capture)
    sp.save_picture("screen", "second picture", "second",
                    switches=dict(ON), base=tmp_path, capture_fn=_capture)
    pics = sp.list_pictures(tmp_path)
    assert [p["label"] for p in pics] == ["second picture", "first picture"]


def test_look_again_returns_info_and_counts_views(tmp_path):
    _ok, _msg, entry = sp.save_picture(
        "screen", "the blue square", "what colour it was",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    ok, text, found = sp.look_at_picture(
        entry["id"], base=tmp_path, switches=dict(ON),
        describe_fn=_describe)
    assert ok, text
    assert "blue square" in text
    assert found["id"] == entry["id"]
    rows = sp.load_registry(tmp_path)
    assert rows[0]["views"] == 1
    # Looking again by label works too.
    ok, text, found = sp.look_at_picture(
        "blue square", base=tmp_path, switches=dict(ON),
        describe_fn=_describe)
    assert ok and rows[0]["views"] == 1  # registry re-read below
    assert sp.load_registry(tmp_path)[0]["views"] == 2


def test_look_at_missing_picture(tmp_path):
    ok, text, entry = sp.look_at_picture(
        "spaceship", base=tmp_path, switches=dict(ON),
        describe_fn=_describe)
    assert not ok and entry is None
    assert "could not find" in text


def test_delete_file_goes_memory_stays(tmp_path):
    _ok, _msg, entry = sp.save_picture(
        "screen", "the chocolate cake recipe", "the recipe",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    path = tmp_path / "self" / "pictures" / entry["file"]
    assert path.is_file()
    ok, message, deleted = sp.delete_picture(
        entry["id"], base=tmp_path,
        reason="I was running out of room", by_owner=False)
    assert ok, message
    assert "chocolate cake recipe" in message
    assert "running out of room" in message
    assert not path.exists()  # the FILE is gone
    rows = sp.load_registry(tmp_path)
    assert len(rows) == 1
    assert rows[0]["deleted"] is True
    assert rows[0]["deleted_reason"] == "I was running out of room"
    assert rows[0]["deleted_at"] is not None
    # The MEMORY stays: an archived forever-memory row.
    mem = _mem_rows(tmp_path)
    archived = [r for r in mem if r.get("source") == "self-action"]
    assert len(archived) == 1, mem
    assert "chocolate cake recipe" in archived[0]["text"]
    assert "running out of room" in archived[0]["text"]
    assert archived[0]["kind"] == "episodic"
    # The deletion is in the action ledger.
    led = ledger.load(tmp_path)
    assert any(r["action"] == "delete_picture" for r in led), led
    # A deleted picture is never found again.
    assert sp.find_pictures("chocolate cake", tmp_path) == []
    assert sp.list_pictures(tmp_path) == []


def test_keep_protects_from_prune(tmp_path):
    _ok, _m, first = sp.save_picture(
        "screen", "first picture", "first",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    _ok, _m, second = sp.save_picture(
        "screen", "second picture", "second",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    ok, message, kept = sp.keep_picture(first["id"], base=tmp_path)
    assert ok and "keep the picture of first picture" in message
    victim, message = sp.prune_for_room(tmp_path)
    assert victim is not None
    assert victim["id"] == second["id"]  # the kept one survives
    assert sp.load_registry(tmp_path)[0]["keep"] is True
    # With only the kept picture left, prune finds nothing to delete.
    victim, message = sp.prune_for_room(tmp_path)
    assert victim is None
    assert "nothing I can delete" in message


def test_prune_least_important_first(tmp_path):
    _ok, _m, old = sp.save_picture(
        "screen", "old picture", "old",
        switches=dict(ON), base=tmp_path, capture_fn=_capture, at=1000.0)
    _ok, _m, new = sp.save_picture(
        "screen", "new picture", "new",
        switches=dict(ON), base=tmp_path, capture_fn=_capture, at=2000.0)
    # The new one was looked at twice — viewed more, kept longer.
    sp.look_at_picture(new["id"], base=tmp_path, switches=dict(ON),
                       describe_fn=_describe)
    sp.look_at_picture(new["id"], base=tmp_path, switches=dict(ON),
                       describe_fn=_describe)
    victim, _message = sp.prune_for_room(tmp_path)
    assert victim["id"] == old["id"]  # oldest, least viewed goes first


def test_decide_save_vivid_new_and_switched_on(tmp_path):
    should, label, _info = sp.decide_save(
        "A red mug on the desk next to a blue book.",
        "screen", switches=dict(ON), base=tmp_path)
    assert should is True, (should, label)
    assert "red mug" in label


def test_decide_save_boring_sight_is_no(tmp_path):
    should, _label, _info = sp.decide_save(
        "I could not see anything.", "screen",
        switches=dict(ON), base=tmp_path)
    assert should is False


def test_decide_save_switch_off_is_no(tmp_path):
    should, _label, _info = sp.decide_save(
        "A red mug on the desk next to a blue book.",
        "screen", switches=dict(OFF), base=tmp_path)
    assert should is False


def test_decide_save_repeat_of_recent_save_is_no(tmp_path):
    sp.save_picture("screen", "A red mug on the desk next to a blue book.",
                    "the mug", switches=dict(ON), base=tmp_path,
                    capture_fn=_capture)
    should, _label, _info = sp.decide_save(
        "A red mug on the desk next to a blue book.",
        "screen", switches=dict(ON), base=tmp_path)
    assert should is False


def test_remember_sight_saves_when_vivid(tmp_path):
    ok, message, entry = sp.remember_sight(
        "A red mug on the desk next to a blue book.", "screen",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    assert ok, message
    assert entry is not None
    assert (tmp_path / "self" / "pictures" / entry["file"]).is_file()


def test_thinker_hook_saves_once_then_throttles(tmp_path):
    # The thinker calls remember_sight when a sight passes the
    # narration filter. The thinker carries no base, so the save
    # goes to the modules' own BASE — patch both to the tmp tree
    # so the test never touches the live self/. The capture is
    # patched too (this box has no display).
    with mock.patch.object(sp, "BASE", tmp_path), \
         mock.patch.object(ledger, "BASE", tmp_path), \
         mock.patch.object(sp, "_default_capture",
                           side_effect=lambda source, path: (
                               _capture(source, path))):
        thinker = thinkmod.Thinker()
        # A sight WITH a remark signal (a living thing doing
        # something) — a static mug on a desk correctly stays
        # silent through the narration filter, so it is the
        # wrong sight for this hook.
        obs = {"kind": "screen",
               "text": "A cat walked across the desk.",
               "changed": True}
        thought = thinker._observation_thought(
            [obs], switches=dict(ON), now=1000000.0)
        assert thought is not None  # the thought itself is unchanged
        assert thought["kind"] == "sight"
        pics = sp.list_pictures(tmp_path)
        assert len(pics) == 1, pics  # the hook saved the picture
        assert pics[0]["label"] == "A cat walked across the desk."
        assert pics[0]["source"] == "screen"
        assert thinker.last_auto_save_at == 1000000.0
        # Second vivid sight inside 30 min: throttled, no new save.
        thought2 = thinker._observation_thought(
            [dict(obs, text="A dog ran through the room.")],
            switches=dict(ON), now=1000000.0 + 60)
        assert thought2 is not None
        assert thinker.last_auto_save_at == 1000000.0
        assert len(sp.list_pictures(tmp_path)) == 1


# --- The chat door --------------------------------------------------------


def test_door_remember_this_saves(tmp_path):
    reply = sp.handle_chat_turn(
        "remember this", switches=dict(ON), base=tmp_path,
        capture_fn=_capture)
    assert reply is not None and "Saved a picture of" in reply
    assert len(sp.list_pictures(tmp_path)) == 1


def test_door_save_picture_of_screen(tmp_path):
    reply = sp.handle_chat_turn(
        "save a picture of the screen", switches=dict(ON),
        base=tmp_path, capture_fn=_capture)
    assert reply is not None and "Saved a picture of" in reply


def test_door_take_camera_picture(tmp_path):
    reply = sp.handle_chat_turn(
        "take a picture with the camera and remember it",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    assert reply is not None and "Saved a picture of" in reply
    assert sp.list_pictures(tmp_path)[0]["source"] == "camera"


def test_door_list(tmp_path):
    sp.save_picture("screen", "the recipe", "the recipe",
                    switches=dict(ON), base=tmp_path, capture_fn=_capture)
    reply = sp.handle_chat_turn(
        "what pictures have you saved", switches=dict(ON), base=tmp_path)
    assert reply is not None
    assert "the recipe" in reply


def test_door_list_empty(tmp_path):
    reply = sp.handle_chat_turn(
        "what pictures have you saved", switches=dict(ON), base=tmp_path)
    assert reply is not None and "not saved any pictures" in reply


def test_door_look_at_picture(tmp_path):
    sp.save_picture("screen", "the blue square", "the colour",
                    switches=dict(ON), base=tmp_path, capture_fn=_capture)
    with mock.patch.object(sp, "_describe",
                           return_value="A blue square, 20 by 20."):
        reply = sp.handle_chat_turn(
            "show me the picture of the blue square",
            switches=dict(ON), base=tmp_path)
    assert reply is not None
    assert "blue square" in reply


def test_door_delete_and_keep(tmp_path):
    sp.save_picture("screen", "the recipe", "the recipe",
                    switches=dict(ON), base=tmp_path, capture_fn=_capture)
    reply = sp.handle_chat_turn(
        "don't delete the recipe", switches=dict(ON), base=tmp_path)
    assert reply is not None and "keep the picture of the recipe" in reply
    reply = sp.handle_chat_turn(
        "delete the picture of the recipe", switches=dict(ON),
        base=tmp_path)
    assert reply is not None and "Deleted the picture of the recipe" in reply
    assert sp.list_pictures(tmp_path) == []


def test_door_switch_off_is_plain_refusal(tmp_path):
    reply = sp.handle_chat_turn(
        "remember this", switches=dict(OFF), base=tmp_path,
        capture_fn=_capture)
    assert reply is not None
    assert "save-pictures switch is OFF" in reply
    assert sp.list_pictures(tmp_path) == []


def test_door_not_a_picture_turn_returns_none(tmp_path):
    assert sp.handle_chat_turn(
        "what time is it", switches=dict(ON), base=tmp_path) is None
    assert sp.handle_chat_turn(
        "tell me a joke", switches=dict(ON), base=tmp_path) is None


# --- Switch awareness: the CAN list ---------------------------------------


def test_save_pictures_on_the_can_list_when_on():
    summary = cap.build_capabilities_summary(dict(ON))
    on_part = summary.split("Anything not listed")[0]
    assert "Save pictures Wren wants to remember" in on_part


def test_save_pictures_absent_from_can_list_when_off():
    summary = cap.build_capabilities_summary(dict(OFF))
    assert "Save pictures Wren wants to remember" not in summary
    answer = cap.capabilities_answer(dict(OFF))
    assert "Save pictures Wren wants to remember" in answer


def test_save_strips_think_tags_from_label(tmp_path):
    # Live 4B proof (Dec 7 ~23:50 CST): the brain's label came back
    # with a <think> block and the raw tags were stored. A stored
    # label must be clean words only.
    ok, message, entry = sp.save_picture(
        "screen",
        "<think>\n\n</think>\n\nI see the chocolate cake recipe",
        "the recipe so I can make it later",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    assert ok, message
    assert entry["label"] == "I see the chocolate cake recipe"
    assert "<think" not in message
    assert "<think" not in entry["label"]
    found = sp.find_pictures("cake", tmp_path)
    assert len(found) == 1 and found[0]["id"] == entry["id"]


def test_save_label_only_think_block_falls_back(tmp_path):
    ok, message, entry = sp.save_picture(
        "screen", "<think>\n\n</think>\n\n",
        "something", switches=dict(ON), base=tmp_path,
        capture_fn=_capture)
    assert ok, message
    assert entry["label"] == "what was on the screen"


def test_save_strips_think_tags_from_info_wanted(tmp_path):
    ok, message, entry = sp.save_picture(
        "screen", "the chocolate cake recipe",
        "<think>private</think> the recipe so I can make it later",
        switches=dict(ON), base=tmp_path, capture_fn=_capture)
    assert ok, message
    assert entry["info_wanted"] == "the recipe so I can make it later"
    assert "<think" not in entry["info_wanted"]
