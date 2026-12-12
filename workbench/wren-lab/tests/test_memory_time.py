"""Tests for Stage 3 S3-2, memory-time date half
(tools/forever_memory.py + tools/reminder_tick.py).

A dated memory becomes a reminder on its date, in one plain
line saying what it is, when it is for, and where it came
from. "Stopped mattering" supersedes with a reason and keeps
history visible — never a silent demotion, never a delete.
All examples are invented.
"""

import sys
from datetime import datetime
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import forever_memory as fm  # noqa: E402
from tools import reminder_tick as rt  # noqa: E402

D = "2026-11-12"


def fresh():
    return fm.empty_store(), fm.empty_corrections()


def _dated_row(store):
    return fm.store_row(
        store, "Call Violet about the EP on 2026-11-20",
        kind="episodic", importance=80, confidence=90,
        source="owner turn", topic="Violet EP", date="2026-11-12")


# --- Dated memory -> reminder -----------------------------------------

def test_dated_memory_surfaces_as_a_reminder_on_its_date(tmp_path):
    store, _ = fresh()
    row = _dated_row(store)
    fired = tmp_path / "fired.json"
    # Not its date yet: nothing due.
    assert rt.memory_due_now(store, now=datetime(2026, 11, 19, 9, 0),
                             fired_path=fired) == []
    # On its date: due, once, in the exact chosen wording.
    due = rt.memory_due_now(store, now=datetime(2026, 11, 20, 9, 0),
                            fired_path=fired)
    assert len(due) == 1
    line = rt.fire_line(due[0])
    assert line == ("Reminder for 2026-11-20: Call Violet about the EP "
                    "on 2026-11-20 — from a memory you saved on "
                    "2026-11-12 (row #%d)." % row["id"])
    assert "2026-11-20" in line and "row #%d" % row["id"] in line
    rt.mark_memory_fired(due, now=datetime(2026, 11, 20, 9, 5),
                         fired_path=fired)
    assert rt.memory_due_now(store, now=datetime(2026, 11, 20, 9, 6),
                             fired_path=fired) == []


def test_row_created_on_a_day_is_not_a_reminder_for_that_day(tmp_path):
    store, _ = fresh()
    fm.store_row(store, "User likes brass hinges", kind="semantic",
                 importance=70, confidence=90, source="seed",
                 topic="brass hinges", date="2026-11-12")
    fired = tmp_path / "fired.json"
    assert rt.memory_due_now(store, now=datetime(2026, 11, 12, 9, 0),
                             fired_path=fired) == []
    # But date-aware recall still finds what was saved that day.
    found = fm.memories_for_date(store, "2026-11-12")
    assert len(found) == 1
    assert found[0]["why"] == "saved this day"


def test_superseded_memory_never_reminds(tmp_path):
    store, log = fresh()
    row = _dated_row(store)
    fm.mark_stopped_mattering(store, "Violet EP", date="2026-11-13",
                              log=log)
    assert row["status"] == "superseded"
    fired = tmp_path / "fired.json"
    assert rt.memory_due_now(store, now=datetime(2026, 11, 20, 9, 0),
                             fired_path=fired) == []


# --- "Stopped mattering" -----------------------------------------------

def test_stopped_mattering_supersedes_with_reason_and_keeps_history():
    store, log = fresh()
    row = fm.store_row(store, "User likes: The Neon Owls",
                       kind="semantic", importance=75, confidence=95,
                       source="seed", topic="The Neon Owls",
                       date="2026-01-05", polarity="like")
    res = fm.correct(store, "I don't care about The Neon Owls anymore",
                     date=D, log=log)
    assert res["changed"] is True
    assert len(res["applied"]) == 1
    outcome = res["applied"][0]
    assert outcome["action"] == "stopped_mattering"
    assert row["status"] == "superseded"
    assert row["valid_to"] == D
    # The old text is never rewritten; the change of mind is a
    # new live row, and the reason is recorded.
    assert row["text"] == "User likes: The Neon Owls"
    new_row = outcome["new_row"]
    assert new_row is not None
    assert new_row["status"] == "live"
    assert new_row["text"] == "Used to matter, now doesn't: The Neon Owls"
    assert row["superseded_by"] == new_row["id"]
    assert log["entries"][-1]["reason"] == \
        "owner said it stopped mattering"
    assert "doesn't matter anymore" in res["reply_text"]
    # History stays visible.
    history = fm.stopped_mattering_history(store, log)
    assert len(history) == 1
    assert history[0]["old_text"] == "User likes: The Neon Owls"
    assert history[0]["new_text"] == \
        "Used to matter, now doesn't: The Neon Owls"
    # And the point-in-time answer can still see the old row.
    answer = fm.answer_point_in_time(store, "The Neon Owls in 2026")
    assert "Neon Owls" in answer["answer"]


def test_stopped_mattering_cited_form_and_no_time_demise():
    store, log = fresh()
    row = fm.store_row(store, "User likes: brass hinges",
                       kind="semantic", importance=75, confidence=95,
                       source="seed", topic="brass hinges",
                       date="2020-01-05", polarity="like")
    # Six years old and still live: age alone never demotes.
    assert row["status"] == "live"
    res = fm.correct(store, "I don't care about that anymore", date=D,
                     last_cited_ids=[row["id"]], log=log)
    assert res["changed"] is True
    assert row["status"] == "superseded"
    assert fm.stopped_mattering_history(store, log)[0]["date"] == D


def test_plain_dont_care_without_anymore_is_only_a_downweight():
    store, log = fresh()
    row = fm.store_row(store, "User likes: The Neon Owls",
                       kind="semantic", importance=75, confidence=95,
                       source="seed", topic="The Neon Owls",
                       date="2026-01-05", polarity="like")
    res = fm.correct(store, "I don't care about The Neon Owls",
                     date=D, log=log)
    assert row["status"] == "live"
    assert row["importance"] == 65
    assert fm.stopped_mattering_history(store, log) == []


def test_stopped_mattering_with_nothing_stored_changes_nothing():
    store, log = fresh()
    res = fm.mark_stopped_mattering(store, "The Neon Owls", date=D, log=log)
    assert res["changed"] is False
    assert res["nothing_found"] is True
    assert store["rows"] == []
