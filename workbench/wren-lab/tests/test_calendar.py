"""Tests for the calendar (Stage 4 S6) — Radicale.

Everything runs against the fake endpoint in tmp dirs —
no server, no network, no Google. The live proof (one
calendar on the PC, synced to the phone over DAVx5, one
event round-tripped both ways) is device-gated.
"""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import calendar as calmod
from tools import home as homemod

ON = {"radicale": True, "master": True}
OFF = {"radicale": False, "master": True}

EVENT_ICS = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
    "BEGIN:VEVENT\r\nUID:evt-1\r\n"
    "DTSTAMP:20261101T120000Z\r\n"
    "DTSTART:20261112T150000Z\r\nDTEND:20261112T160000Z\r\n"
    "SUMMARY:Shop visit\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def _store(tmp_path, endpoint=None, switches=None):
    return calmod.CalendarStore(
        base=tmp_path, endpoint=endpoint,
        switches=dict(switches if switches is not None else ON))


def test_round_trip_one_event_through_the_fake_endpoint(tmp_path):
    endpoint = calmod.FakeCalDAVEndpoint()
    store = _store(tmp_path, endpoint)
    ok, event = store.add_event(
        "Shop visit", "2026-11-12T15:00:00", "2026-11-12T16:00:00")
    assert ok is True
    assert event["uid"]
    # The add pushed it straight to the server (reachable).
    ok, server_events = endpoint.list_events("personal")
    assert ok is True
    assert event["uid"] in server_events
    # A fresh store with an empty local cache pulls it back.
    second = tmp_path / "second"
    second.mkdir()
    store2 = _store(second, endpoint)
    report = store2.sync()
    assert report["pulled"] == 1
    assert report["status"].startswith("Synced:")
    events = store2.list_events()
    assert len(events) == 1
    assert events[0]["summary"] == "Shop visit"


def test_date_question_answers_the_date_not_the_calendar(tmp_path):
    # Bug-hunt, Nov 16: "what day is it today?" was heard as
    # "what's on today" and answered "Nothing on today" — the
    # wrong question answered. A date question gets the date,
    # exactly, from the door itself.
    today = "Today is %s." % date.today().strftime("%A %d %B %Y")
    assert calmod.handle_chat_turn("what day is it today?") == today
    assert calmod.handle_chat_turn("what is today's date?") == today
    assert calmod.handle_chat_turn("what's the date?") == today
    assert calmod.handle_chat_turn("what date is it") == today
    # And the real calendar asks still work — an empty store
    # has nothing on today, and a date phrase is not one.
    assert calmod.handle_chat_turn("what's on today?",
                                   base=tmp_path) == \
        "Nothing on today."
    assert calmod.handle_chat_turn("what day is the party",
                                   base=tmp_path) is None


def test_time_question_answers_the_clock_not_the_brain(tmp_path):
    # Routing battery, Nov 20: "what time is it" shortlisted
    # ground/day and the brain had no time to answer with —
    # the prompt gives it today's DATE only, no clock — so it
    # would invent a time exactly as it once invented a date.
    # A time question gets the clock, exactly, from the door
    # itself, in local time. The shape is checked, not the
    # digits (the clock moves while the test runs).
    import re
    from datetime import datetime
    for text in ("what time is it", "what time is it?",
                 "what's the time?", "what is the time",
                 "tell me the time", "do you know what time it is"):
        reply = calmod.handle_chat_turn(text, base=tmp_path)
        assert reply is not None, text
        assert re.match(r"^It is \d{1,2}:\d{2} [AP]M\.$", reply), \
            (text, reply)
    # And the date asks still answer the date, not the time.
    today = "Today is %s." % date.today().strftime("%A %d %B %Y")
    assert calmod.handle_chat_turn("what day is it today?") == today
    # A time-shaped word inside a longer turn is not the ask.
    assert calmod.handle_chat_turn(
        "what time is the party", base=tmp_path) is None


def test_days_until_counts_exactly(tmp_path):
    # Bug-hunt, Nov 16: the brain knew the date but still
    # counted "29 days" from Nov 16 to Christmas, when it
    # is 39. Counting days is arithmetic — the door counts
    # them exactly. Expected counts are computed from today,
    # so the test holds on any date it runs.
    from datetime import timedelta
    today = date.today()
    # Christmas Day: next occurrence, rolled to next year
    # once it has passed.
    target = date(today.year, 12, 25)
    if target < today:
        target = date(today.year + 1, 12, 25)
    want = (target - today).days
    got = calmod.handle_chat_turn(
        "how many days are there from today until Christmas Day?")
    assert got == ("There are %d days until Christmas Day "
                   "(%s)." % (want, target.strftime("%d %B %Y")))
    # The short form, and a month/day phrase.
    got = calmod.handle_chat_turn("how many days till Christmas?")
    assert got is not None and str(want) in got
    target2 = date(today.year, 1, 1)
    if target2 < today:
        target2 = date(today.year + 1, 1, 1)
    want2 = (target2 - today).days
    got = calmod.handle_chat_turn(
        "how many days until January 1?")
    assert got is not None and str(want2) in got
    # An explicit past year is pinned, not rolled: it was
    # that many days ago.
    past = today - timedelta(days=10)
    got = calmod.handle_chat_turn(
        "how many days until %s?" % past.isoformat())
    assert got is not None and "was 10 days ago" in got
    # No date in the phrase falls through to the brain.
    assert calmod.handle_chat_turn(
        "how many days until mum's birthday") is None
    assert calmod.handle_chat_turn(
        "how many days are in November") is None
    # A negated ask never fires.
    assert calmod.handle_chat_turn(
        "don't tell me how many days until Christmas") is None


def test_create_read_round_trip_is_byte_faithful(tmp_path):
    endpoint = calmod.FakeCalDAVEndpoint()
    ok, _uid = endpoint.put_event("personal", "evt-1", EVENT_ICS)
    assert ok is True
    ok, events = endpoint.list_events("personal")
    assert ok is True
    assert events["evt-1"] == EVENT_ICS
    parsed = homemod.parse_ics(events["evt-1"])
    assert parsed["ok"] is True
    assert parsed["events"][0]["summary"] == "Shop visit"


def test_conflict_newer_stamp_wins_and_loser_is_kept(tmp_path):
    endpoint = calmod.FakeCalDAVEndpoint()
    store = _store(tmp_path, endpoint)
    ok, event = store.add_event(
        "Shop visit", "2026-11-12T15:00:00", "2026-11-12T16:00:00")
    assert ok is True
    uid = event["uid"]
    # The local copy changes first (renamed), with a local
    # modified time OLDER than the server's stamp — so the
    # server's newer stamp wins.
    store._replace_local(uid, dict(event, summary="Shop visit!!"))
    path = store.local_store_path()
    events = homemod._load_events(path)
    for e in events:
        if e.get("uid") == uid:
            e["modified"] = "2026-11-01T12:00:00+00:00"
    homemod._save_events(path, events)
    # Then the server copy changes, with a newer DTSTAMP.
    newer = EVENT_ICS.replace(
        "DTSTAMP:20261101T120000Z", "DTSTAMP:20261112T120000Z")
    newer = newer.replace("UID:evt-1", "UID:%s" % uid)
    newer = newer.replace("SUMMARY:Shop visit",
                          "SUMMARY:Shop visit moved")
    endpoint.put_event("personal", uid, newer)
    report = store.sync()
    assert len(report["conflicts"]) == 1
    kept = store._config()["conflicts"]
    assert len(kept) == 1
    assert kept[0]["kept"] == "server (newer)"
    assert "Shop visit" in kept[0]["note"]
    # The server's (newer) copy is now the local one.
    events = store.list_events()
    assert len(events) == 1
    assert events[0]["summary"] == "Shop visit moved"


def test_stale_rule_server_down_is_never_a_blank(tmp_path):
    endpoint = calmod.FakeCalDAVEndpoint()
    store = _store(tmp_path, endpoint)
    ok, _event = store.add_event(
        "Shop visit", "2026-11-12T15:00:00", "2026-11-12T16:00:00")
    assert ok is True
    report = store.sync()
    assert report["pulled"] == 0
    last = store._config()["last_synced"]
    assert last
    endpoint.down = True
    report = store.sync()
    assert "unreachable" in report["status"]
    assert "stale, last synced" in report["status"]
    # The cache still answers — never a blank.
    events = store.list_events()
    assert len(events) == 1
    assert events[0]["summary"] == "Shop visit"
    assert "stale, last synced %s" % last in store.stale_line()


def test_add_when_down_saves_locally_and_syncs_later(tmp_path):
    endpoint = calmod.FakeCalDAVEndpoint()
    endpoint.down = True
    store = _store(tmp_path, endpoint)
    ok, event = store.add_event(
        "Dentist", "2026-11-13T09:00:00", "2026-11-13T10:00:00")
    assert ok is True
    assert "will sync when the server comes back" in (
        event.get("note") or "")
    assert event["uid"] in store._config()["pending"]
    # The event is in the local calendar already.
    assert len(store.list_events()) == 1
    endpoint.down = False
    report = store.sync()
    assert report["pushed"] == 1
    assert store._config()["pending"] == []
    ok, server_events = endpoint.list_events("personal")
    assert event["uid"] in server_events


def test_switch_off_refuses_sync_but_local_still_works(tmp_path):
    endpoint = calmod.FakeCalDAVEndpoint()
    store = _store(tmp_path, endpoint, switches=OFF)
    report = store.sync()
    assert "Radicale sync is OFF" in report["status"]
    ok, _event = store.add_event(
        "Dentist", "2026-11-13T09:00:00", "2026-11-13T10:00:00")
    assert ok is True
    assert len(store.list_events()) == 1


def test_vcf_round_trip(tmp_path):
    contacts = [{"fn": "Violet Mallory", "tel": "+1 555 0100",
                 "email": "violet@example.org", "uid": "ct-1"}]
    text = calmod.export_vcf(contacts)
    assert "FN:Violet Mallory" in text
    assert "TEL:+1 555 0100" in text
    back = calmod.parse_vcf(text)
    assert len(back) == 1
    assert back[0]["fn"] == "Violet Mallory"
    assert back[0]["email"] == "violet@example.org"


def test_radicale_config_is_tailnet_only(tmp_path):
    text = calmod.generate_radicale_config(
        "100.64.1.5", "radicale-data")
    assert "hosts = 100.64.1.5:5232" in text
    assert "hosts = 0.0.0.0" not in text
    assert "htpasswd" in text
    assert "filesystem_folder" in text
    assert calmod.generate_radicale_config("", "x") == ""
    notes = calmod.radicale_setup_notes()
    assert "uptime, backups, and patching" in notes
    assert "never self-hosts email" in notes.lower() or \
        "never self-host email" in notes


def test_no_email_anywhere_in_the_calendar_module():
    """The hard line, guarded: no email sending in any form.
    The word "email" itself appears only as the hard line
    and as the .vcf EMAIL field — contact data, not
    sending — so the guard is on the mechanisms, not the
    word."""
    source = (BASE / "tools" / "calendar.py").read_text(
        encoding="utf-8")
    lowered = source.lower()
    for mechanism in ("smtplib", "imaplib", "poplib", "sendmail",
                      "smtp", "imap"):
        assert mechanism not in lowered, mechanism
    assert "send an email" not in lowered
    assert "send email" not in lowered
    # The hard line itself is stated.
    assert "never self-host" in lowered
    # And the .vcf EMAIL field (contact data) is present.
    assert "EMAIL:" in source


def test_home_ics_is_reused_not_rebuilt():
    source = (BASE / "tools" / "calendar.py").read_text(
        encoding="utf-8")
    assert "from tools import home as homemod" in source
    assert "def parse_ics" not in source
    assert "def export_ics" not in source


def test_radicale_switch_is_registered(tmp_path):
    import main as mainmod
    assert "radicale" in mainmod._DEFAULT_SWITCHES
    from gui import switches_info
    assert "radicale" in switches_info._DEFAULTS
    assert any(s.get("key") == "radicale"
               for s in switches_info.SWITCHES)
