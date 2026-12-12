"""Tests for the thinker notebook (proactive chattiness rework,
Nov 13, 2026).

The notebook is where Wren holds thoughts for later: every note
carries its source, a saw-vs-guessed honesty tag, a freshness
date, a return condition, and the QUESTION it raised — not just
the fact. Wonders never expire. The notebook is never visible
in the GUI; Wren shares a thought only when it wants to, in the
regular chat and/or out loud.
"""

import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import thinker_notebook as nb

NOW = 1762000000.0


def _path(tmp_path):
    return tmp_path / "thinker_notes.json"


def test_add_wonder_stores_the_whole_thought(tmp_path):
    note = nb.add_wonder("Is that cat yours?",
                         "senses stream: camera at 14:02",
                         honesty="saw",
                         return_condition={"kind": "topic",
                                           "value": "cat"},
                         path=_path(tmp_path))
    assert note is not None
    assert note["kind"] == "wonder"
    assert note["question"] == "Is that cat yours?"
    assert note["source"] == "senses stream: camera at 14:02"
    assert note["honesty"] == "saw"
    assert note["return_condition"] == {"kind": "topic",
                                        "value": "cat"}
    assert note["status"] == "parked"
    assert note["created_at"] is not None
    assert note["freshness"]  # a date, not a timestamp
    assert note["spoken_at"] is None


def test_add_wonder_dedupes_the_same_question(tmp_path):
    first = nb.add_wonder("Is that cat yours?", "camera",
                          path=_path(tmp_path))
    second = nb.add_wonder("Is that cat yours?", "camera",
                           path=_path(tmp_path))
    assert second["id"] == first["id"]
    assert len(nb.load_notes(_path(tmp_path))) == 1


def test_add_note_refuses_bad_kind_and_empty_question(tmp_path):
    assert nb.add_note("nonsense", "Is that cat yours?", "camera",
                       path=_path(tmp_path)) is None
    assert nb.add_note("wonder", "   ", "camera",
                       path=_path(tmp_path)) is None


def test_add_self_note_is_where_wren_thinks_about_itself(tmp_path):
    note = nb.add_self_note(
        "I want to be better at noticing when she is tired.",
        "thinking about itself", path=_path(tmp_path))
    assert note is not None
    assert note["kind"] == "self"
    assert note["status"] == "parked"
    assert "tired" in note["question"]


def test_open_wonders_only_lists_parked_wonders(tmp_path):
    nb.add_wonder("Is that cat yours?", "camera",
                  path=_path(tmp_path))
    nb.add_note("watching", "Watch the download", "screen",
                path=_path(tmp_path))
    done = nb.add_wonder("What is that song?", "audio",
                         path=_path(tmp_path))
    nb.mark_done(done["id"], path=_path(tmp_path))
    open_rows = nb.open_wonders(_path(tmp_path))
    assert [w["question"] for w in open_rows] == ["Is that cat yours?"]


def test_due_wonders_fire_when_the_topic_comes_up(tmp_path):
    nb.add_wonder("Is that cat yours?", "camera",
                  return_condition={"kind": "topic", "value": "cat"},
                  path=_path(tmp_path))
    # No mention of the cat: not due.
    assert nb.due_wonders({"thread": "the weather is nice",
                           "topics": [], "events": []},
                          now=NOW, path=_path(tmp_path)) == []
    # She mentions the cat: due.
    due = nb.due_wonders({"thread": "the cat is on the desk",
                          "topics": [], "events": []},
                         now=NOW, path=_path(tmp_path))
    assert len(due) == 1
    assert due[0]["question"] == "Is that cat yours?"


def test_due_wonders_never_expire(tmp_path):
    # A wonder whose moment never came is brought up anyway
    # after a day — wonders never expire, they are raised at
    # a real pause. (The clock here is the real one: the
    # wonder's created_at is stamped when it is added.)
    note = nb.add_wonder("What was that song from yesterday?",
                         "audio",
                         return_condition={"kind": "topic",
                                           "value": "song"},
                         path=_path(tmp_path))
    # Fresh: not due without its condition.
    assert nb.due_wonders({"thread": "nothing about it",
                           "topics": [], "events": []},
                          now=time.time(), path=_path(tmp_path)) == []
    # A day and a bit later: due anyway, no condition needed.
    due = nb.due_wonders({"thread": "nothing about it",
                          "topics": [], "events": []},
                         now=time.time() + 25 * 3600,
                         path=_path(tmp_path))
    assert [w["id"] for w in due] == [note["id"]]


def test_mark_spoken_marks_it_done_and_stamps_when(tmp_path):
    note = nb.add_wonder("Is that cat yours?", "camera",
                         path=_path(tmp_path))
    spoken = nb.mark_spoken(note["id"], now=NOW,
                            path=_path(tmp_path))
    assert spoken["status"] == "done"
    assert spoken["spoken_at"] == NOW
    assert nb.open_wonders(_path(tmp_path)) == []


def test_wonder_openers_rotate_and_never_repeat(tmp_path):
    first = nb.next_wonder_opener()
    second = nb.next_wonder_opener(first)
    third = nb.next_wonder_opener(second)
    assert first != second
    assert second != third
    # Six openers, then it wraps — never a repeated template.
    seen = {first}
    last = first
    for _ in range(5):
        last = nb.next_wonder_opener(last)
        seen.add(last)
    assert len(seen) == 6


def test_wonder_text_is_opener_plus_question(tmp_path):
    note = nb.add_wonder("Is that cat yours?", "camera",
                         path=_path(tmp_path))
    text = nb.wonder_text(note, path=_path(tmp_path))
    assert " — " in text
    assert text.endswith("Is that cat yours?")
    # The opener used is remembered: the next wonder gets a
    # different one.
    note2 = nb.add_wonder("What is that song?", "audio",
                          path=_path(tmp_path))
    text2 = nb.wonder_text(note2, path=_path(tmp_path))
    assert text2.split(" — ")[0] != text.split(" — ")[0]


def test_last_look_and_look_changed(tmp_path):
    assert nb.get_last_look(_path(tmp_path)) is None
    nb.set_last_look("A cat on the desk.", source="camera",
                     path=_path(tmp_path))
    # The last look is a note: the description is its question.
    assert nb.get_last_look(_path(tmp_path))["question"] == \
        "A cat on the desk."
    # The same scene: not changed.
    changed, _reason = nb.look_changed("A cat on the desk.",
                                       path=_path(tmp_path))
    assert changed is False
    # A different scene: changed.
    changed, _reason = nb.look_changed("A dog asleep on the rug.",
                                       path=_path(tmp_path))
    assert changed is True
