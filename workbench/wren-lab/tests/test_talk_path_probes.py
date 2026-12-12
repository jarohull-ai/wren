"""End-to-end probes (Nov 14): her phrasing in, action runs,
evidence out — through the real talk path
(gui/chat.py _handle_command_turn), not the module functions
alone. Each probe asserts the ACTION's evidence (a state flip,
a stored row, a written file), not just the reply words.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gui import chat as chatmod
from tools import forever_memory as fm


def _cmd(text, tmp_path):
    return chatmod._handle_command_turn(
        text, fm.empty_store(), fm.empty_people(), "2026-11-14",
        paths={"store": str(tmp_path / "self" / "memories.json"),
               "proactive_state": str(
                   tmp_path / "proactive_state.json")})


def test_bunny_talk_more_sentence_flips_the_mode(tmp_path):
    reply = _cmd("talk to me more don't be so quiet", tmp_path)
    assert reply is not None
    from tools import proactive_state as pstate
    state = pstate.load_state(
        path=str(tmp_path / "proactive_state.json"))
    assert state["talk_more"] is True


def test_bunny_quiet_sentence_sets_a_dated_snooze(tmp_path):
    reply = _cmd(
        "can you just give me like a little while to quiet "
        "and not talk for a few hours", tmp_path)
    assert reply is not None
    assert "how long" not in reply.lower()
    from tools import proactive_state as pstate
    state = pstate.load_state(
        path=str(tmp_path / "proactive_state.json"))
    assert state["quiet_until"] is not None


def test_voice_note_stores_through_the_talk_path(tmp_path):
    import json
    paths = {"store": str(tmp_path / "self" / "memories.json"),
             "corrections": str(tmp_path / "self" / "corrections.json"),
             "people": str(tmp_path / "self" / "people.json"),
             "profile": str(tmp_path / "self" / "profile.json"),
             "chat_log": str(tmp_path / "runs" / "chat.jsonl")}
    result = chatmod.chat_turn(
        "can you remember this, buy more tea please", paths=paths)
    assert result["ok"]
    assert "Noted" in result["reply"]
    store = fm.load_memories(paths["store"])
    assert any("buy more tea" in (r.get("text") or "")
               for r in store.get("rows", []))


def test_teach_me_starts_through_the_talk_path(tmp_path):
    import json
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps(
        {"master": True, "teach_me": True}), encoding="utf-8")
    reply = chatmod._handle_command_turn(
        "can you teach you how to make tea please",
        fm.empty_store(), fm.empty_people(), "2026-11-14",
        paths={"store": str(tmp_path / "self" / "memories.json"),
               "proactive_state": str(
                   tmp_path / "proactive_state.json"),
               "switches": str(switches)})
    assert reply is not None
    assert "make tea" in reply.lower()


def test_stock_adds_through_the_talk_path(tmp_path):
    reply = _cmd("can you add 2 kg flour to my stock please",
                 tmp_path)
    assert reply is not None
    assert "Added to stock" in reply
    from tools import home as homemod
    items = homemod.list_stock(homemod.stock_path(str(tmp_path)))
    assert any(i.get("product") == "flour" for i in items)


def test_backup_writes_through_the_talk_path(tmp_path):
    reply = _cmd("back up now please", tmp_path)
    assert reply is not None
    assert "Wrote" in reply
    assert list((tmp_path / "self" / "backups").glob("*.json"))


def test_agenda_adds_through_the_talk_path(tmp_path):
    reply = _cmd("add call the dentist to the agenda please",
                 tmp_path)
    assert reply is not None
    assert "Added to the agenda" in reply
    from tools import agenda as agendamod
    items = agendamod.load_items(base=str(tmp_path))
    assert any("call the dentist" in i.get("text", "")
               for i in items)


def test_calendar_reads_through_the_talk_path(tmp_path):
    from tools import calendar as calmod
    store = calmod.CalendarStore(base=str(tmp_path), switches={})
    from datetime import date
    today = date.today().isoformat()
    ok, _e = store.add_event("Dentist", "%sT09:00:00" % today,
                             "%sT10:00:00" % today)
    assert ok
    reply = _cmd("what's on today please", tmp_path)
    assert reply is not None
    assert "Dentist" in reply


def test_picture_refuses_plainly_without_a_model(tmp_path):
    reply = _cmd("can you make a picture of a cat please",
                 tmp_path)
    assert reply is not None
    assert "image_gen switch is OFF" in reply


def test_search_runs_through_the_talk_path(tmp_path, monkeypatch):
    import json
    from tools import do_channel as dcmod
    from tools import research as researchmod
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **kw: {"ok": True, "query": q, "results": [
            {"title": "Sunny", "url": "https://ex.am/w",
             "snippet": "", "source": "web", "date": ""}],
            "source": "test", "date": "2026-11-14",
            "preferred_sources": [], "note": ""})
    # Its own switches file, network ON — the shared _cmd
    # reads the real switches file, where network is
    # currently OFF, so without this the search door refuses
    # before it ever runs (bug found by the heartbeat
    # once-over, Nov 23). Same pattern as the teach-me probe
    # above: a probe brings its own switches, never the
    # ambient ones.
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps(
        {"master": True, "network": True}), encoding="utf-8")
    text = "can you look up the weather please"
    reply = chatmod._handle_command_turn(
        text, fm.empty_store(), fm.empty_people(), "2026-11-14",
        paths={"store": str(tmp_path / "self" / "memories.json"),
               "proactive_state": str(
                   tmp_path / "proactive_state.json"),
               "switches": str(switches)})
    # Post-B4 shape (Nov 22: the research door is retired):
    # the lookup runs in the do-channel and its observation
    # is stashed for the talk brain to answer with — the
    # command turn itself returns None, by design. The
    # evidence is the stash, not the reply words: the search
    # ran, and its result is in the observation.
    assert reply is None
    assert dcmod.has_observation(text)
    assert "Sunny" in (dcmod.take_observation(text) or "")
