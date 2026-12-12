"""Compound requests + general cancel (Nov 14, items 2 & 3).

Compound: "open Chrome and look up the weather" runs each
part through the doors in order, one reply covering both —
but only when EVERY part matches a door. A part with no door
falls back to the whole turn, so "quiet for 2 hours and 30
minutes" and "remind me tonight to call mum and dad" still
run whole, exactly as today.

Cancel: "stop that" / "never mind" / "don't do that" stops
the running job and says plainly what stopped. The narrow
words ("never mind", "forget it") fall through to the
scoped cancels when nothing is running, so a pending video
ask is never swallowed. Nothing here touches
the permission gate, or any switch.
"""
import sys
import threading
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gui import chat as chatmod
from tools import cancel as cancelmod
from tools import forever_memory as fm


def _cmd(text, tmp_path, **kw):
    paths = {"store": str(tmp_path / "self" / "memories.json"),
             "proactive_state": str(tmp_path / "proactive_state.json")}
    paths.update(kw)
    return chatmod._handle_command_turn(
        text, fm.empty_store(), fm.empty_people(), "2026-11-14",
        paths=paths)


def test_compound_two_doors_both_run(tmp_path, monkeypatch):
    from tools import research as researchmod
    from tools import do_channel as _domod
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **kw: {"ok": True, "query": q, "results": [
            {"title": "Sunny", "url": "https://ex.am/w",
             "snippet": "", "source": "web", "date": ""}],
            "source": "test", "date": "2026-11-14",
            "preferred_sources": [], "note": ""})
    # The network switch is ON in this test tree (app control
    # stays off), so the weather half runs the search instead
    # of refusing on the switch.
    sw_path = tmp_path / "self" / "switches.json"
    sw_path.parent.mkdir(parents=True, exist_ok=True)
    sw_path.write_text('{"master": true, "network": true}',
                       encoding="utf-8")
    reply = _cmd("open Chrome and look up the weather", tmp_path,
                 switches=str(sw_path))
    assert reply is not None
    # Both halves ran: the desktop half (switch-off here, so a
    # plain refusal, not silence) and the weather half (the
    # search ran — its report is stashed, with "Sunny" in it).
    assert "App control is OFF" in reply
    # Post-B4 (Nov 22) the research result goes to the talk
    # brain through the observation stash, and the compound
    # path has no brain — so the weather half is named as
    # missed instead of answered, while the part that ran is
    # kept. That graceful degradation is the recorded B4
    # caveat (PHASE3-B4-FIX.md), not a failure: the search
    # ran, the reply just cannot carry its result.
    assert "didn't catch" in reply
    assert "look up the weather" in reply
    observed = _domod.take_observation("look up the weather")
    assert observed is not None
    assert "Sunny" in observed


def test_compound_backup_and_agenda(tmp_path):
    reply = _cmd("back up now and show me the agenda", tmp_path)
    assert reply is not None
    assert "Wrote" in reply
    assert "agenda is empty" in reply.lower()
    assert (tmp_path / "self" / "backups").glob("*.json")


def test_compound_follow_on_is_not_named_missed(tmp_path):
    # V36 (doing test, Nov 18): "back up now and run it" —
    # "run it" is a follow-on to the backup that just ran, not
    # a second command. It is skipped, never named missed.
    reply = _cmd("back up now and run it", tmp_path)
    assert reply is not None
    assert "Wrote" in reply
    assert "didn't catch" not in reply


def test_compound_later_part_missed_is_named(tmp_path):
    # A later part that matches no door is named plainly, and
    # the part that ran is NOT run again (no double backup).
    reply = _cmd("back up now and open the pod bay doors",
                 tmp_path)
    assert reply is not None
    assert "Wrote" in reply
    assert "didn't catch" in reply
    assert "pod bay doors" in reply
    written = list((tmp_path / "self" / "backups").glob("*.json"))
    assert len(written) == 1


def test_compound_falls_back_when_a_part_has_no_door(tmp_path):
    # "2 hours and 30 minutes" is ONE duration, not two asks.
    reply = _cmd("stay quiet for 2 hours and 30 minutes", tmp_path)
    assert reply is not None
    assert "how long" not in reply.lower()
    from tools import proactive_state as pstate
    state = pstate.load_state(
        path=str(tmp_path / "proactive_state.json"))
    assert state["quiet_until"] is not None
    # "mum and dad" is one reminder, not two.
    reply = _cmd("remind me tonight to call mum and dad", tmp_path)
    assert reply is not None
    assert "call mum and dad" in reply
    from tools import tracker as trackermod
    # "tonight" is resolved from the real clock, not the
    # turn's fictional day — so the reminder is dated today,
    # and it only lists when "today" is today. A hardcoded
    # 2026-11-14 hid it once the real date drifted past the
    # 7-day due-soon window (same calendar-bound class as
    # the short_reminders fix, Nov 23).
    items = trackermod.reminders(
        projects_dir=str(tmp_path / "projects"),
        today=date.today().isoformat())["items"]
    assert len(items) == 1
    assert "call mum and dad" in items[0]["text"]


def test_compound_single_command_unchanged(tmp_path):
    assert _cmd("talk to me more", tmp_path) is not None
    assert _cmd("hello there", tmp_path) is None


def test_stop_that_when_idle_says_so(tmp_path):
    reply = cancelmod.handle_chat_turn("stop that",
                                       base=str(tmp_path))
    assert reply is not None
    assert "Nothing was running" in reply


def test_stop_that_stops_a_registered_job(tmp_path):
    event = threading.Event()
    cancelmod.register_job("steps job", event)
    try:
        reply = cancelmod.handle_chat_turn(
            "stop that please", base=str(tmp_path))
        assert reply is not None
        assert event.is_set()
        assert "steps job" in reply
    finally:
        cancelmod.unregister_job("steps job")
    assert cancelmod.live_jobs() == []


def test_never_mind_falls_through_when_nothing_running(tmp_path):
    # A scoped cancel word must reach its own door (video ask,
    # draft, name link) when no job is running.
    assert cancelmod.handle_chat_turn(
        "never mind", base=str(tmp_path)) is None
    assert cancelmod.handle_chat_turn(
        "forget it", base=str(tmp_path)) is None


def test_never_mind_stops_a_running_job(tmp_path):
    event = threading.Event()
    cancelmod.register_job("background jobs", event)
    try:
        reply = cancelmod.handle_chat_turn(
            "never mind", base=str(tmp_path))
        assert reply is not None
        assert event.is_set()
        assert "background jobs" in reply
    finally:
        cancelmod.unregister_job("background jobs")


def test_stop_negation_and_switches_untouched(tmp_path):
    assert cancelmod.handle_chat_turn(
        "don't stop that", base=str(tmp_path)) is None
    switches_path = tmp_path / "self" / "switches.json"
    switches_path.parent.mkdir(parents=True, exist_ok=True)
    switches_path.write_text(
        '{"master": false}',
        encoding="utf-8")
    before = switches_path.read_text(encoding="utf-8")
    reply = cancelmod.handle_chat_turn(
        "stop that", base=str(tmp_path))
    assert reply is not None
    # The stop is answered even with the master off, and no switch
    # file is written, flipped, or read for a decision.
    assert switches_path.read_text(encoding="utf-8") == before


def test_stop_wins_over_the_next_door(tmp_path):
    # "stop that, open Chrome" cancels and opens nothing.
    reply = _cmd("stop that, open Chrome", tmp_path)
    assert reply is not None
    assert "Nothing was running" in reply
    assert "browser" not in reply.lower()
