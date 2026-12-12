"""Dated reminders in chat (Nov 14, item 1).

"remind me tonight to call mum" stores a dated tracker
deadline under the personal project, with the clock time in
its text, so the existing due-reminder firing reads it on
the right day — through the dated path, never a timer. The
firing itself is verified here with due_now: tonight's item
fires tonight (not before 6pm, not tomorrow), tomorrow's
fires tomorrow morning. Short reminders ("remind me in 20
minutes") are caught too now — option (c), Nov 15, fired by
the same 60-second tick — and are covered in
test_short_reminders.py.
"""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import tracker as trackermod
from tools.reminder_tick import due_now


def test_remind_tonight_stores_and_fires_tonight(tmp_path):
    base = str(tmp_path)
    reply = trackermod.handle_chat_turn(
        "can you remind me tonight to call mum please", base=base)
    assert reply is not None
    assert "tonight at 6" in reply
    assert "call mum" in reply
    items = trackermod.reminders(
        projects_dir=str(tmp_path / "projects"),
        today=datetime.now().date().isoformat())["items"]
    assert len(items) == 1
    assert items[0]["date"] == datetime.now().date().isoformat()
    # Fires tonight after 6pm, never before, never tomorrow.
    today = datetime.now().date()
    before = datetime(today.year, today.month, today.day, 17, 0)
    after = datetime(today.year, today.month, today.day, 19, 0)
    assert due_now(items, now=before) == []
    assert len(due_now(items, now=after)) == 1


def test_remind_tomorrow_morning_fires_tomorrow(tmp_path):
    base = str(tmp_path)
    reply = trackermod.handle_chat_turn(
        "remind me to water the plants tomorrow morning",
        base=base)
    assert reply is not None
    assert "tomorrow morning at 9" in reply
    items = trackermod.reminders(
        projects_dir=str(tmp_path / "projects"),
        today=datetime.now().date().isoformat())["items"]
    assert len(items) == 1
    today = datetime.now().date()
    tonight = datetime(today.year, today.month, today.day, 19, 0)
    assert due_now(items, now=tonight) == []
    from datetime import timedelta
    tomorrow = today + timedelta(days=1)
    early = datetime(tomorrow.year, tomorrow.month, tomorrow.day,
                     8, 0)
    late = datetime(tomorrow.year, tomorrow.month, tomorrow.day,
                    10, 0)
    assert due_now(items, now=early) == []
    assert len(due_now(items, now=late)) == 1


def test_remind_later_asks_and_negation_refuses(tmp_path):
    base = str(tmp_path)
    reply = trackermod.handle_chat_turn(
        "remind me later to call mum", base=base)
    assert reply is not None
    assert "tonight" in reply and "tomorrow morning" in reply
    assert trackermod.handle_chat_turn(
        "remind me tonight", base=base) is not None
    assert "What should I remind you about" in (
        trackermod.handle_chat_turn("remind me tonight", base=base))
    # Negation refuses.
    assert trackermod.handle_chat_turn(
        "don't remind me tonight to call mum", base=base) is None
    # Nothing was stored by the asks or the refusals.
    items = trackermod.reminders(
        projects_dir=str(tmp_path / "projects"),
        today="2026-11-15")["items"]
    assert items == []
