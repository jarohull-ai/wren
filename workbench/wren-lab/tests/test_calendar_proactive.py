"""Calendar proactive reads (V40.10, Gate 4): today's
events, the next event, next-hour events, conflicts, the
day-ahead line, the picker source, the availability hold,
and event-anchored reminders. All reads come from the local
cache — no server, no network, no Google. The Radicale live
proof (PC<->phone sync round-trip) is device-gated and
still owed."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tools import calendar as calmod
from tools import reminder_tick as rt
from tools import think as thinkmod
from tools import tracker as trackmod

# A fixed "now": Tuesday 2026-12-08, 13:00 local. Every
# event time below is built from it, so the tests never
# depend on the real clock.
NOW = datetime(2026, 12, 8, 13, 0, 0)


def _iso(dt):
    return dt.isoformat()


def _store(tmp_path):
    return calmod.CalendarStore(base=tmp_path, switches={})


def _add(tmp_path, summary, start, end=None, uid=None):
    store = _store(tmp_path)
    ok, event = store.add_event(summary, _iso(start),
                                _iso(end) if end else None)
    assert ok is True, event
    if uid:
        # Give the event a stable uid for the anchor tests.
        path = store.local_store_path()
        events = json.loads(Path(path).read_text(
            encoding="utf-8"))
        for row in events:
            if row["uid"] == event["uid"]:
                row["uid"] = uid
        Path(path).write_text(json.dumps(events, indent=2),
                              encoding="utf-8")
        event = dict(event, uid=uid)
    return event


def _seed_day(tmp_path):
    """Dentist 14:00-15:00, call with Sam 14:30-15:30 (an
    overlap), and a walk tomorrow 09:00."""
    dentist = _add(tmp_path, "Dentist",
                   NOW.replace(hour=14, minute=0),
                   NOW.replace(hour=15, minute=0),
                   uid="evt-dentist")
    _add(tmp_path, "Call with Sam",
         NOW.replace(hour=14, minute=30),
         NOW.replace(hour=15, minute=30),
         uid="evt-sam")
    _add(tmp_path, "Walk",
         NOW.replace(hour=9, minute=0) + timedelta(days=1),
         NOW.replace(hour=10, minute=0) + timedelta(days=1),
         uid="evt-walk")
    return dentist


# --- Proactive reads -----------------------------------------------------


def test_todays_events_next_event_and_next_hour(tmp_path):
    _seed_day(tmp_path)
    today = calmod.todays_events(base=tmp_path, now=NOW)
    assert [e["summary"] for e in today] == [
        "Dentist", "Call with Sam"]
    nxt = calmod.next_event(base=tmp_path, now=NOW)
    assert nxt["summary"] == "Dentist"
    within_hour = calmod.events_in_next_hour(base=tmp_path, now=NOW)
    assert [e["summary"] for e in within_hour] == ["Dentist"]
    # At 15:00 the dentist is over and the Sam call (14:30)
    # has already started — the next event STARTING after
    # now is the walk tomorrow.
    later = NOW.replace(hour=15, minute=0)
    assert calmod.next_event(
        base=tmp_path, now=later)["summary"] == "Walk"


def test_event_now_and_availability_hold(tmp_path):
    _seed_day(tmp_path)
    assert calmod.event_now(base=tmp_path, now=NOW) is None
    during = NOW.replace(hour=14, minute=15)
    event = calmod.event_now(base=tmp_path, now=during)
    assert event["summary"] == "Dentist"
    # At exactly the end, the event is over.
    assert calmod.event_now(
        base=tmp_path,
        now=NOW.replace(hour=15, minute=0))["summary"] \
        == "Call with Sam"


def test_find_todays_conflicts(tmp_path):
    _seed_day(tmp_path)
    pairs = calmod.find_todays_conflicts(base=tmp_path, now=NOW)
    assert len(pairs) == 1
    first, second = pairs[0]
    assert {first["summary"], second["summary"]} == {
        "Dentist", "Call with Sam"}


def test_day_ahead_line(tmp_path):
    _seed_day(tmp_path)
    assert calmod.day_ahead_line(base=tmp_path, now=NOW) == \
        "Next: Dentist, 2pm"
    # Nothing next at all: no line.
    empty = calmod.CalendarStore(base=tmp_path / "empty")
    assert calmod.day_ahead_line(
        base=tmp_path / "empty", now=NOW) == ""
    # Tomorrow's event, named with its day.
    later = NOW.replace(hour=16, minute=0)
    assert calmod.day_ahead_line(
        base=tmp_path, now=later) == "Next: Walk, tomorrow 9am"


def test_calendar_findings_conflict_not_next_event(tmp_path):
    _seed_day(tmp_path)
    findings = calmod.calendar_findings(base=tmp_path, now=NOW)
    assert len(findings) == 1
    assert "Dentist" in findings[0]["line"]
    assert "Call with Sam" in findings[0]["line"]
    assert findings[0]["fix"] == "Move one of them."
    # No conflict, no findings — a plain next event is a
    # thought, never a finding.
    single = tmp_path / "single"
    _add(single, "Dentist",
         NOW.replace(hour=14, minute=0),
         NOW.replace(hour=15, minute=0))
    assert calmod.calendar_findings(base=single, now=NOW) == []


def test_calendar_pick_candidates_next_hour_only(tmp_path):
    _seed_day(tmp_path)
    cands = calmod.calendar_pick_candidates(base=tmp_path, now=NOW)
    assert len(cands) == 1
    assert "Dentist" in cands[0]["text"]
    assert "2pm" in cands[0]["text"]
    # At 16:00 nothing starts within the hour: no candidate.
    assert calmod.calendar_pick_candidates(
        base=tmp_path,
        now=NOW.replace(hour=16, minute=0)) == []


def test_find_event_by_name(tmp_path):
    _seed_day(tmp_path)
    event = calmod.find_event_by_name("dentist", base=tmp_path,
                                      now=NOW)
    assert event["summary"] == "Dentist"
    event = calmod.find_event_by_name("meeting violet",
                                      base=tmp_path, now=NOW)
    assert event is None
    _add(tmp_path, "Meeting with Violet",
         NOW.replace(hour=17, minute=0),
         NOW.replace(hour=18, minute=0))
    event = calmod.find_event_by_name("meeting violet",
                                      base=tmp_path, now=NOW)
    assert event["summary"] == "Meeting with Violet"


# --- Picker wiring -------------------------------------------------------


def test_picker_calendar_after_followup_before_memory():
    followup = {"question": "How did the fence quote go?",
                "topic": "the fence quote", "status": "open",
                "id": 1}
    memory = {"text": "Bunny likes blueberry bread.",
              "topic": "blueberry bread", "kind": "episodic"}
    cand = {"text": "You have Dentist at 2pm.",
            "topic": "upcoming: Dentist"}
    # Follow-up still beats the calendar candidate.
    thought = thinkmod.pick(
        curiosities=[], followups=[followup], calendar=[cand],
        memory_rows=[memory], research_fn=lambda: None,
        context={"thread": "blueberry bread"})
    assert thought["source"] == "follow_up"
    # With no follow-up, the calendar candidate beats memory.
    thought = thinkmod.pick(
        curiosities=[], followups=[], calendar=[cand],
        memory_rows=[memory], research_fn=lambda: None,
        context={"thread": "blueberry bread"})
    assert thought["source"] == "calendar"
    assert "Dentist" in thought["text"]
    assert thought["needs_brain"] is True


def test_thinker_tick_hold_picker_skips_picker_not_health(tmp_path):
    # The availability hold: while an event is on, the picker
    # is skipped, but the health watch still runs. The tick
    # is armed with a past next_at so it runs at once.
    _seed_day(tmp_path)
    thinker = thinkmod.Thinker()
    thinker.next_at = 0.0
    thinker.last_spoken_at = None
    thinker.last_owner_at = None
    cand = {"text": "You have Dentist at 2pm.",
            "topic": "upcoming: Dentist"}
    # Held: no thought from the picker, even with a candidate.
    thought = thinker.tick(
        curiosities=[], followups=[], calendar=[cand],
        hold_picker=True,
        now=NOW.replace(hour=14, minute=15).timestamp(),
        health_fn=lambda: [], research_fn=lambda: None)
    # (The tick returns None when the picker is held and
    # nothing else is due — the hold is the only difference
    # from the unheld tick below.)
    assert thought is None
    # Unheld: the same tick picks the calendar candidate.
    thinker2 = thinkmod.Thinker()
    thinker2.next_at = 0.0
    thinker2.last_spoken_at = None
    thinker2.last_owner_at = None
    thought = thinker2.tick(
        curiosities=[], followups=[], calendar=[cand],
        now=NOW.replace(hour=14, minute=15).timestamp(),
        health_fn=lambda: [], research_fn=lambda: None)
    assert thought is not None
    assert thought["source"] == "calendar"


# --- Event-anchored reminders --------------------------------------------


def _anchor_item(tmp_path, minutes=30):
    dentist = _seed_day(tmp_path)
    return {"project": "personal",
            "date": NOW.date().isoformat(),
            "text": "Dentist (%d minutes before)" % minutes,
            "event_uid": dentist["uid"],
            "minutes_before": minutes,
            "done": False}


def test_event_anchored_reminder_fires_before_event(tmp_path):
    item = _anchor_item(tmp_path, minutes=30)
    # 13:29 — not yet (the dentist is 14:00, minus 30 is
    # 13:30). 13:30 — due.
    assert rt.due_now(
        [item], now=NOW.replace(hour=13, minute=29),
        base=tmp_path) == []
    assert rt.due_now(
        [item], now=NOW.replace(hour=13, minute=30),
        base=tmp_path) == [item]


def test_event_anchored_reminder_moves_with_event(tmp_path):
    item = _anchor_item(tmp_path, minutes=30)
    # Move the dentist to 16:00: the reminder moves with it
    # (due 15:30, not 13:30).
    store = _store(tmp_path)
    path = store.local_store_path()
    events = json.loads(Path(path).read_text(encoding="utf-8"))
    for row in events:
        if row["uid"] == "evt-dentist":
            row["start"] = _iso(NOW.replace(hour=16, minute=0))
            row["end"] = _iso(NOW.replace(hour=17, minute=0))
    Path(path).write_text(json.dumps(events, indent=2),
                          encoding="utf-8")
    assert rt.due_now(
        [item], now=NOW.replace(hour=13, minute=30),
        base=tmp_path) == []
    assert rt.due_now(
        [item], now=NOW.replace(hour=15, minute=30),
        base=tmp_path) == [item]


def test_event_anchored_reminder_dies_when_cancelled(tmp_path):
    item = _anchor_item(tmp_path, minutes=30)
    # Cancel the dentist: the reminder dies — never due.
    store = _store(tmp_path)
    path = store.local_store_path()
    events = [row for row in json.loads(
        Path(path).read_text(encoding="utf-8"))
        if row["uid"] != "evt-dentist"]
    Path(path).write_text(json.dumps(events, indent=2),
                          encoding="utf-8")
    assert rt.due_now(
        [item], now=NOW.replace(hour=13, minute=30),
        base=tmp_path) == []
    assert rt.dead_event_reminders([item], base=tmp_path) == [item]


def test_tracker_door_remind_me_before_event(tmp_path):
    # Time-independent: the dentist is seeded 2 hours from the
    # REAL now, so it is always upcoming. (The old version used
    # _seed_day's fixed dentist at Dec 8 14:00, but
    # find_event_by_name only returns UPCOMING events — so after
    # 14:00 on Dec 8 it stopped finding the dentist and the test
    # failed for every run after that. The product is right: you
    # cannot be reminded 30 minutes before an event that already
    # started. The other tests in this file pass now=NOW
    # explicitly, so they never touch the real clock.)
    start = datetime.now() + timedelta(hours=2)
    _add(tmp_path, "Dentist", start, start + timedelta(hours=1),
         uid="evt-dentist")
    reply = trackmod.handle_chat_turn(
        "remind me 30 minutes before my dentist", base=tmp_path)
    assert reply == "I'll remind you 30 minutes before your Dentist."
    items = trackmod.reminders(
        projects_dir=tmp_path / "projects")["items"]
    # The anchor rides in the stored text (deadlines.md only
    # keeps date + text) — and it fires off the fresh event.
    anchored = [i for i in items
                if "(event evt-dentist)" in (i.get("text") or "")]
    assert len(anchored) == 1
    assert "30 minutes before" in anchored[0]["text"]
    due = start - timedelta(minutes=30)
    assert rt.due_now(items, now=due, base=tmp_path) == anchored
    assert rt.due_now(
        items, now=due - timedelta(minutes=1),
        base=tmp_path) == []
    # The fired line never shows the machine anchor.
    assert "evt-dentist" not in rt.fire_line(anchored[0])
    assert "30 minutes before" in rt.fire_line(anchored[0])
    # Unknown event: plain refusal, never a guess.
    reply = trackmod.handle_chat_turn(
        "remind me 30 minutes before my rocket launch",
        base=tmp_path)
    assert "don't see rocket launch on your calendar" in reply
