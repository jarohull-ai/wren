"""Sight memory (V40.7): a sight Wren sees but does NOT narrate
is still stored in forever memory — description, timestamp,
and source (screen / camera) — so Wren remembers what it saw
and "what did you see on my screen earlier?" can find it.
Sights are stored by the decider tick (the room tick's choke
point: narrated, held back, or dropped by the answer path —
all of them) and by the seeing loop's judge when the loop has
a base of its own.
"""

import sys
import time
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import board as boardmod
from tools import forever_memory as fm
from tools import seeing_loop as seemod
from tools import thinker_memory as tmem

NOW = time.time()
ON = {"master": True, "screen": True, "vision_mode": "pictures",
      "vision_builtin": True, "vision_vlm": False}


def _mem_path(tmp_path):
    return tmp_path / "self" / "memories.json"


def _sight_rows(tmp_path):
    store = fm.load_memories(_mem_path(tmp_path))
    return [r for r in fm.live_rows(store) if r.get("kind") == "sight"]


def _sight(text, at=None, kind="screen"):
    return boardmod.sight_candidate(
        {"kind": kind, "text": text, "changed": True,
         "at": at if at is not None else NOW})


def _tick(tmp_path, sight, switches=None, board_state=None):
    """One room tick with a single sight, no other
    candidates waiting. Returns the decision."""
    if board_state is not None:
        boardmod.Board(board_state, base=str(tmp_path)).save(
            base=str(tmp_path))
    with mock.patch.object(boardmod, "collect_candidates",
                           return_value=[]):
        return boardmod.room_tick_once(
            base=str(tmp_path), switches=dict(switches or ON),
            hour=12, extra_candidates=[sight])


def test_held_back_sight_is_still_stored_by_the_tick(tmp_path):
    """A sight judged 'not worth speaking' — here held back
    because the same scene was already talked about — is
    still stored in memory by the decider tick."""
    dec = _tick(tmp_path, _sight("A red mug on the desk."),
                board_state={"last_spoken_sight_text":
                             "A red mug on the desk."})
    assert dec.get("action") == "silent", dec
    rows = _sight_rows(tmp_path)
    assert len(rows) == 1, rows
    row = rows[0]
    assert "red mug" in row.get("text")
    assert row.get("sight_source") == "screen"
    assert row.get("sight_at") == NOW


def test_narrated_sight_is_stored_too(tmp_path):
    """A sight that DOES become a thought is stored as well —
    memory holds every sight, not only the silent ones.
    (The sight must be worth thinking about — a static
    "red mug on the desk" is nothing a person would remark
    on, so the sight here appears.)"""
    dec = _tick(tmp_path, _sight("A red mug appeared on the desk."))
    assert dec.get("action") == "think_sight", dec
    rows = _sight_rows(tmp_path)
    assert len(rows) == 1, rows
    assert "red mug" in rows[0].get("text")


def test_stored_sight_is_retrievable_by_a_later_query(tmp_path):
    """A stored sight is retrievable later — by a direct
    sight query and through the thinker memory-read path
    the brain uses."""
    dec = _tick(tmp_path, _sight("Text in the picture: VICTORY"))
    assert dec.get("action") in ("think_sight", "silent"), dec
    store = fm.load_memories(_mem_path(tmp_path))
    found = fm.find_sights(store, "what did you see on my screen earlier?")
    assert len(found) == 1, found
    assert "VICTORY" in found[0].get("text")
    assert found[0].get("sight_source") == "screen"
    read = tmem.read_for_thinker(
        thought=None, context="what did you see on the screen?",
        store=store, people=fm.empty_people())
    texts = [m.get("text") or "" for m in read.get("memories") or []]
    assert any("VICTORY" in t for t in texts), texts


def test_camera_sight_records_camera_as_source(tmp_path):
    """A camera sight records its source as camera, distinct
    from a screen sight."""
    _tick(tmp_path, _sight("A cat walked across the desk.",
                           kind="look"))
    rows = _sight_rows(tmp_path)
    assert len(rows) == 1, rows
    assert rows[0].get("sight_source") == "camera"


def test_same_sight_seen_twice_stores_once(tmp_path):
    """The same scene seen again does not flood memory: a
    near-duplicate of a stored live sight stores once."""
    _tick(tmp_path, _sight("A red mug on the desk."))
    _tick(tmp_path, _sight("A red mug on the desk."))
    assert len(_sight_rows(tmp_path)) == 1


def test_silent_sight_is_stored_by_the_seeing_loop_judge(tmp_path):
    """The seeing loop's judge stores the sights it judges
    silent — here a brushed-off sight — when the loop has a
    base of its own."""
    loop = seemod.SeeingLoop(base=tmp_path, switches=dict(ON))
    loop.feed_observation("screen", "A bird landed on the sill.",
                          brushed_off=True, at=NOW)
    speaking, silent = loop.judge(board_state={}, switches=dict(ON),
                                  now=NOW, hour=12)
    assert speaking is None
    assert len(silent) == 1
    rows = _sight_rows(tmp_path)
    assert len(rows) == 1, rows
    assert "bird landed" in rows[0].get("text")


def test_master_off_stores_no_sight(tmp_path):
    """Master OFF writes nothing — sight memory included:
    a tick with Master off stores no sight."""
    off = dict(ON)
    off["master"] = False
    dec = _tick(tmp_path, _sight("A red mug on the desk."),
                switches=off)
    assert dec.get("action") == "silent", dec
    assert _sight_rows(tmp_path) == []
