"""Short reminders in chat (Nov 15, option (c)).

"remind me in 20 minutes to call mum" stores a tracker
deadline under the personal project, with its due date+time
in its text — exactly like a dated reminder — so the
existing 60-second GUI tick fires it within about a minute
of its time, once only, never twice, never before its time.
No new timer is built: the tick that already fires dated
reminders fires short ones too. The no-fixed-timers rule is
lifted for reminders ONLY.

Every test here is tmp-based: the fired file lives under
tmp_path, so the real self/reminders_fired.json is never
touched.
"""
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import tracker as trackermod
from tools.reminder_tick import due_now, mark_fired

_STAMP_RE = re.compile(r"\((\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})\)")


def _stored_stamp(items):
    assert len(items) == 1
    m = _STAMP_RE.search(items[0]["text"])
    assert m is not None, items[0]["text"]
    return datetime(int(m.group(1)[:4]), int(m.group(1)[5:7]),
                    int(m.group(1)[8:10]),
                    int(m.group(2)), int(m.group(3)))


def _items(base):
    # Today, not the day this file was written: reminders()
    # lists overdue + due today + due within 7 days, so a
    # reminder stored today only lists when "today" is today.
    # The hardcoded 2026-11-15 hid every reminder stored
    # after Nov 22 (bug found by the heartbeat once-over,
    # Nov 23 — same calendar-bound class as the heartbeat
    # tests' own Nov-22 assumption).
    return trackermod.reminders(
        projects_dir=str(Path(base) / "projects"),
        today=date.today().isoformat())["items"]


def test_in_20_minutes_stores_and_fires_at_due_time(tmp_path):
    base = str(tmp_path)
    fired = str(tmp_path / "fired.json")
    reply = trackermod.handle_chat_turn(
        "remind me in 20 minutes to call mum", base=base)
    assert reply is not None
    assert "in 20 minutes" in reply
    assert "call mum" in reply
    items = _items(base)
    due = _stored_stamp(items)
    # Within about a minute of its time: not before, due after.
    assert due_now(items, now=due - timedelta(minutes=2),
                   fired_path=fired) == []
    assert len(due_now(items, now=due + timedelta(minutes=1),
                       fired_path=fired)) == 1


def test_in_2_hours_and_last_form_and_fridge_phrasing(tmp_path):
    base = str(tmp_path)
    reply = trackermod.handle_chat_turn(
        "remind me to water the plants in 2 hours", base=base)
    assert reply is not None
    assert "in 2 hours" in reply
    assert "water the plants" in reply
    # "look in the fridge in 20 minutes" keeps its whole what.
    reply = trackermod.handle_chat_turn(
        "remind me to look in the fridge in 20 minutes",
        base=base)
    assert reply is not None
    assert "look in the fridge" in reply
    items = _items(base)
    assert len(items) == 2


def test_bare_in_20_minutes_asks_what(tmp_path):
    base = str(tmp_path)
    reply = trackermod.handle_chat_turn(
        "remind me in 20 minutes", base=base)
    assert reply is not None
    assert "What should I remind you about" in reply
    assert "in 20 minutes" in reply
    assert _items(base) == []


def test_fires_once_only_and_never_after_restart(tmp_path):
    base = str(tmp_path)
    fired = str(tmp_path / "fired.json")
    trackermod.handle_chat_turn(
        "remind me in 20 minutes to call mum", base=base)
    items = _items(base)
    due = _stored_stamp(items)
    assert len(due_now(items, now=due + timedelta(minutes=1),
                       fired_path=fired)) == 1
    mark_fired(items, now=due + timedelta(minutes=1),
               fired_path=fired)
    # Same tick again, and a fresh start reading the same
    # fired file late the same day, never re-fire it.
    assert due_now(items, now=due + timedelta(minutes=2),
                   fired_path=fired) == []
    end_of_day = datetime(due.year, due.month, due.day, 23, 59)
    assert due_now(items, now=end_of_day,
                   fired_path=fired) == []


def test_fires_late_not_before_when_wren_was_closed(tmp_path):
    base = str(tmp_path)
    fired = str(tmp_path / "fired.json")
    trackermod.handle_chat_turn(
        "remind me in 20 minutes to call mum", base=base)
    items = _items(base)
    due = _stored_stamp(items)
    # Closed at its time, reopened later the same day: it
    # fires late, never before.
    assert due_now(items, now=due - timedelta(minutes=5),
                   fired_path=fired) == []
    end_of_day = datetime(due.year, due.month, due.day, 23, 59)
    assert len(due_now(items, now=end_of_day,
                       fired_path=fired)) == 1


def test_dated_reminders_still_fire(tmp_path):
    base = str(tmp_path)
    fired = str(tmp_path / "fired.json")
    trackermod.handle_chat_turn(
        "remind me in 20 minutes to call mum", base=base)
    trackermod.handle_chat_turn(
        "remind me tomorrow morning to water the plants",
        base=base)
    items = _items(base)
    assert len(items) == 2
    short = [i for i in items if "call mum" in i["text"]][0]
    dated = [i for i in items if "water the plants" in i["text"]][0]
    due = _stored_stamp([short])
    # The short one fires at its time; the dated one waits
    # for tomorrow morning.
    assert len(due_now(items, now=due + timedelta(minutes=1),
                       fired_path=fired)) == 1
    mark_fired([short], now=due + timedelta(minutes=1),
               fired_path=fired)
    # The dated reminder's own day — not the short one's due
    # date, which lands a day late when the run crosses
    # midnight (bug-hunt, Nov 16).
    tomorrow = _stored_stamp([dated]).date()
    early = datetime(tomorrow.year, tomorrow.month, tomorrow.day,
                     8, 0)
    late = datetime(tomorrow.year, tomorrow.month, tomorrow.day,
                    10, 0)
    assert due_now(items, now=early, fired_path=fired) == []
    assert due_now(items, now=late, fired_path=fired) == [dated]


def test_timed_reminder_fires_just_after_midnight(tmp_path):
    # A reminder due at 23:59 fires at 00:00 the next day —
    # the old same-day check dropped it at midnight. Written
    # with fixed datetimes, so it holds at any hour of the day
    # (bug-hunt, Nov 16).
    fired = str(tmp_path / "fired.json")
    items = [{"date": "2026-11-16",
              "text": "call mum (2026-11-16 23:59)", "done": False}]
    assert due_now(items, now=datetime(2026, 11, 16, 23, 58),
                   fired_path=fired) == []
    assert len(due_now(items, now=datetime(2026, 11, 17, 0, 0),
                       fired_path=fired)) == 1


def test_negation_and_topic_chat_do_not_create(tmp_path):
    base = str(tmp_path)
    assert trackermod.handle_chat_turn(
        "don't remind me in 20 minutes to call mum",
        base=base) is None
    assert trackermod.handle_chat_turn(
        "never remind me in 20 minutes to call mum",
        base=base) is None
    # Clock times and bare "later" are not short reminders.
    assert trackermod.handle_chat_turn(
        "remind me to call mum until 9", base=base) is None
    reply = trackermod.handle_chat_turn(
        "remind me later to call mum", base=base)
    assert reply is not None
    assert "tonight" in reply and "tomorrow morning" in reply
    assert _items(base) == []


def test_vague_lengths_name_their_time(tmp_path):
    base = str(tmp_path)
    reply = trackermod.handle_chat_turn(
        "remind me in a little while to call mum", base=base)
    assert reply is not None
    # "a little while" is the 30-minute default, named plainly.
    assert "in about 30 minutes" in reply
    assert _items(base) != []
