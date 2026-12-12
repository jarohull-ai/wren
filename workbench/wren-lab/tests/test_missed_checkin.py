"""Missed-reminder check-in (Nov 15, Bunny's fix).

The next-day gap: due_now only fires same-day items, so a
reminder whose day passed while Wren was closed never fired
as a spoken reminder — it only surfaced as overdue in the
reminders block on the next reply. The check-in closes it:
when Wren opens, missed reminders (due before today, never
fired, not yet asked about) are asked about once each, in
plain words — "I was closed when your reminder to call mum
came due — did you make it?" Yes marks it done, no offers
help or a new reminder, anything else lets the question
lapse. Covers short and dated reminders alike (same path).

Also fixed here (Nov 15): the GUI tick passed the whole
reminders() dict to due_now(), which iterates dict keys, so
nothing ever fired. due_now() and missed_now() now accept
the list or the dict — with a regression test proving the
dict shape fires.

Every test here is tmp-based: fired/asked/dialogue state
and the deadlines all live under tmp_path, so the real
self/ is never touched.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import dialogue_state as dsmod
from tools import tracker as trackermod
from tools.reminder_tick import (
    answer_checkin,
    checkin_canonical,
    checkin_line,
    due_now,
    mark_asked,
    mark_fired,
    missed_now,
)

TODAY = "2026-11-15"
YESTERDAY = "2026-11-14"
NOW = datetime(2026, 11, 15, 9, 0)


def _base(tmp_path):
    return str(tmp_path)


def _projects(tmp_path):
    return str(Path(tmp_path) / "projects")


def _store(tmp_path, date_str, text, project="personal"):
    ok, _msg, _parsed = trackermod.add_deadline(
        project, date_str, text, projects_dir=_projects(tmp_path))
    assert ok, _msg


def _items(tmp_path, today=TODAY):
    return trackermod.reminders(
        projects_dir=_projects(tmp_path), today=today)["items"]


def _paths(tmp_path):
    return (str(tmp_path / "fired.json"),
            str(tmp_path / "asked.json"))


def test_missed_short_reminder_due_yesterday_surfaces(tmp_path):
    # A short reminder stores exactly like this (see
    # _store_short_reminder): what + " (YYYY-MM-DD HH:MM)".
    _store(tmp_path, YESTERDAY, "call mum (2026-11-14 14:20)")
    fired, asked = _paths(tmp_path)
    missed = missed_now(_items(tmp_path), now=NOW,
                        fired_path=fired, asked_path=asked)
    assert len(missed) == 1
    assert checkin_line(missed[0]) == (
        "I was closed when your reminder to call mum came "
        "due — did you make it?")


def test_missed_dated_reminder_due_yesterday_surfaces(tmp_path):
    _store(tmp_path, YESTERDAY, "call mum (2026-11-14 18:00)")
    fired, asked = _paths(tmp_path)
    missed = missed_now(_items(tmp_path), now=NOW,
                        fired_path=fired, asked_path=asked)
    assert len(missed) == 1
    assert "call mum" in checkin_line(missed[0])
    assert "did you make it?" in checkin_line(missed[0])


def test_task_wording_did_you_do_it(tmp_path):
    _store(tmp_path, YESTERDAY, "finish the shelf (2026-11-14 18:00)")
    fired, asked = _paths(tmp_path)
    missed = missed_now(_items(tmp_path), now=NOW,
                        fired_path=fired, asked_path=asked)
    assert len(missed) == 1
    assert checkin_line(missed[0]) == (
        "I was closed when your reminder to finish the shelf "
        "came due — did you do it?")


def test_missed_earliest_first(tmp_path):
    _store(tmp_path, "2026-11-13", "water the plants (2026-11-13 09:00)")
    _store(tmp_path, YESTERDAY, "call mum (2026-11-14 14:20)")
    fired, asked = _paths(tmp_path)
    missed = missed_now(_items(tmp_path), now=NOW,
                        fired_path=fired, asked_path=asked)
    assert [m["text"] for m in missed] == [
        "water the plants (2026-11-13 09:00)",
        "call mum (2026-11-14 14:20)",
    ]


def test_asked_once_only(tmp_path):
    _store(tmp_path, YESTERDAY, "call mum (2026-11-14 14:20)")
    fired, asked = _paths(tmp_path)
    items = _items(tmp_path)
    assert len(missed_now(items, now=NOW, fired_path=fired,
                          asked_path=asked)) == 1
    mark_asked(items, now=NOW, asked_path=asked)
    # A second open does not ask again.
    assert missed_now(items, now=NOW, fired_path=fired,
                      asked_path=asked) == []


def test_due_today_still_fires_on_time_not_missed(tmp_path):
    _store(tmp_path, TODAY, "call mum (2026-11-15 14:20)")
    fired, asked = _paths(tmp_path)
    items = _items(tmp_path)
    late = datetime(2026, 11, 15, 15, 0)
    assert len(due_now(items, now=late, fired_path=fired)) == 1
    assert missed_now(items, now=late, fired_path=fired,
                      asked_path=asked) == []


def test_fired_never_becomes_missed(tmp_path):
    _store(tmp_path, YESTERDAY, "call mum (2026-11-14 14:20)")
    fired, asked = _paths(tmp_path)
    items = _items(tmp_path)
    mark_fired(items, now=NOW, fired_path=fired)
    assert missed_now(items, now=NOW, fired_path=fired,
                      asked_path=asked) == []


def test_before_time_never_fires_or_missed(tmp_path):
    _store(tmp_path, TODAY, "call mum (2026-11-15 18:00)")
    fired, asked = _paths(tmp_path)
    items = _items(tmp_path)
    early = datetime(2026, 11, 15, 15, 0)
    assert due_now(items, now=early, fired_path=fired) == []
    assert missed_now(items, now=early, fired_path=fired,
                      asked_path=asked) == []


def test_due_now_accepts_reminders_dict(tmp_path):
    # REGRESSION (Nov 15): the GUI passed the whole
    # reminders() dict to due_now() and nothing ever fired.
    _store(tmp_path, TODAY, "call mum (2026-11-15 14:20)")
    fired, _asked = _paths(tmp_path)
    res = trackermod.reminders(
        projects_dir=_projects(tmp_path), today=TODAY)
    assert isinstance(res, dict)
    late = datetime(2026, 11, 15, 15, 0)
    assert len(due_now(res, now=late, fired_path=fired)) == 1


def test_missed_now_accepts_reminders_dict(tmp_path):
    _store(tmp_path, YESTERDAY, "call mum (2026-11-14 14:20)")
    fired, asked = _paths(tmp_path)
    res = trackermod.reminders(
        projects_dir=_projects(tmp_path), today=TODAY)
    assert len(missed_now(res, now=NOW, fired_path=fired,
                          asked_path=asked)) == 1


def test_checkin_canonical_roundtrip(tmp_path):
    _store(tmp_path, YESTERDAY, "call mum (2026-11-14 14:20)")
    item = _items(tmp_path)[0]
    info = json.loads(checkin_canonical(item))
    assert info == {"project": "personal",
                    "date": YESTERDAY,
                    "text": "call mum (2026-11-14 14:20)"}


def _pending_checkin(tmp_path):
    """One missed item, asked and pending, ready to answer."""
    base = _base(tmp_path)
    _store(tmp_path, YESTERDAY, "call mum (2026-11-14 14:20)")
    fired, asked = _paths(tmp_path)
    items = _items(tmp_path)
    missed = missed_now(items, now=NOW, fired_path=fired,
                        asked_path=asked)
    assert len(missed) == 1
    item = missed[0]
    line = checkin_line(item)
    mark_asked([item], now=NOW, asked_path=asked)
    assert dsmod.set_pending("missed_checkin", line,
                             checkin_canonical(item), base=base)
    pend = dsmod.take_pending(base=base)
    assert pend is not None
    assert pend.get("kind") == "missed_checkin"
    return base, pend


def test_answer_yes_marks_done(tmp_path):
    base, pend = _pending_checkin(tmp_path)
    reply = answer_checkin(pend, "yes", base=base)
    assert reply == "Glad you made it — I've marked it done."
    done = [d for d in trackermod.list_deadlines(
        "personal", projects_dir=_projects(tmp_path))]
    assert len(done) == 1
    assert done[0]["done"] is True


def test_answer_no_offers_help(tmp_path):
    base, pend = _pending_checkin(tmp_path)
    reply = answer_checkin(pend, "no", base=base)
    assert reply == ("No worries — want me to help with it "
                     "now, or remind you again later?")
    done = [d for d in trackermod.list_deadlines(
        "personal", projects_dir=_projects(tmp_path))]
    assert done[0]["done"] is False


def test_answer_other_lapses(tmp_path):
    base, pend = _pending_checkin(tmp_path)
    assert answer_checkin(pend, "maybe later", base=base) is None
    done = [d for d in trackermod.list_deadlines(
        "personal", projects_dir=_projects(tmp_path))]
    assert done[0]["done"] is False


def test_dont_remind_me_still_refuses(tmp_path):
    base = _base(tmp_path)
    assert trackermod.handle_chat_turn(
        "don't remind me in 20 minutes to call mum",
        base=base) is None
    assert _items(tmp_path) == []


def test_mark_done_by_key(tmp_path):
    _store(tmp_path, YESTERDAY, "call mum (2026-11-14 14:20)")
    _store(tmp_path, TODAY, "water the plants (2026-11-15 09:00)")
    projects = _projects(tmp_path)
    ok, _msg = trackermod.mark_done_by_key(
        "personal", TODAY, "water the plants (2026-11-15 09:00)",
        projects_dir=projects)
    assert ok
    listed = trackermod.list_deadlines("personal",
                                       projects_dir=projects)
    by_text = {d["text"]: d for d in listed}
    assert by_text["call mum (2026-11-14 14:20)"]["done"] is False
    assert by_text["water the plants (2026-11-15 09:00)"]["done"] \
        is True
    ok, _msg = trackermod.mark_done_by_key(
        "personal", TODAY, "no such reminder",
        projects_dir=projects)
    assert not ok
