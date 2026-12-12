"""New deterministic chat doors (Nov 14, Phase B).

Capabilities that had no chat door at all — backup, agenda,
letters, picture, tune, web search, browser open, invoices,
calendar — now answer plain-word asks in chat, and the action
actually runs: the backup file appears, the agenda row is
stored, the picture/tune refusal is plain when the model is
not there. Guards: a negation before the phrase refuses, and
a switch-off still gets a plain answer, never silence.
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import agenda as agendamod
from tools import backup as backupmod
from tools import browser as browsermod
from tools import calendar as calmod
from tools import desk as deskmod
from tools import image_gen as imagemod
from tools import letters as lettersmod
from tools import music_gen as musicmod
from tools import research as researchmod


def test_backup_door_writes_the_file(tmp_path):
    reply = backupmod.handle_chat_turn(
        "can you back up now please", base=str(tmp_path))
    assert reply is not None
    assert "Wrote" in reply
    written = list((tmp_path / "self" / "backups").glob("*.json"))
    assert len(written) == 1
    assert json.loads(written[0].read_text(encoding="utf-8"))[
        "format"] == backupmod.FORMAT
    assert backupmod.handle_chat_turn(
        "don't back up now", base=str(tmp_path)) is None
    assert "Manual backup" in backupmod.handle_chat_turn(
        "backup status please", base=str(tmp_path))


def test_agenda_door_add_list_done(tmp_path):
    base = str(tmp_path)
    reply = agendamod.handle_chat_turn(
        "can you add call the dentist to the agenda please",
        base=base)
    assert reply is not None
    assert "Added to the agenda" in reply
    assert agendamod.handle_chat_turn(
        "don't add call mum to the agenda", base=base) is None
    reply = agendamod.handle_chat_turn(
        "what is on the agenda", base=base)
    assert "call the dentist" in reply
    reply = agendamod.handle_chat_turn(
        "agenda item 1 is done please", base=base)
    assert reply is not None
    assert "marked done" in reply
    assert "call the dentist" in agendamod.handle_chat_turn(
        "show the agenda", base=base)


def test_letters_door_reads_the_pile(tmp_path):
    base = str(tmp_path)
    reply = lettersmod.handle_chat_turn(
        "are there any letters waiting please", base=base)
    assert reply is not None
    assert "No letters yet" in reply
    outbox = tmp_path / "self" / "noor" / "outbox"
    outbox.mkdir(parents=True)
    (outbox / "2026-11-15-test.md").write_text(
        "Hello from Wren.\n", encoding="utf-8")
    reply = lettersmod.handle_chat_turn(
        "any letters waiting", base=base)
    assert "1 waiting" in reply
    assert "2026-11-15-test.md" in reply
    assert lettersmod.handle_chat_turn(
        "don't check the letters", base=base) is None


def test_picture_door_switch_off_and_fake_run(monkeypatch):
    assert imagemod.handle_chat_turn(
        "can you make a picture of a cat please") is not None
    assert "image_gen switch is OFF" in imagemod.handle_chat_turn(
        "can you make a picture of a cat please")
    assert imagemod.handle_chat_turn("hello") is None
    assert imagemod.handle_chat_turn(
        "don't make a picture of a cat",
        switches={"image_gen": True}) is None

    class FakeRunner:
        def generate(self, prompt, out, **kw):
            Path(out).write_text("fake picture", encoding="utf-8")
            return {"ok": True, "path": out}

    monkeypatch.setattr(imagemod, "get_image_runner",
                        lambda: FakeRunner())
    reply = imagemod.handle_chat_turn(
        "can you make a picture of a cat please",
        switches={"image_gen": True}, base="/tmp/pic-test")
    assert reply is not None
    assert "Picture saved to" in reply
    assert Path(reply.rsplit(" ", 1)[-1].rstrip(".")).exists()
    assert "What should the picture be of?" in (
        imagemod.handle_chat_turn(
            "make a picture please", switches={"image_gen": True}))


def test_tune_door_switch_off_and_fake_run(monkeypatch):
    assert "music_gen switch is OFF" in musicmod.handle_chat_turn(
        "can you make a tune about rain please")
    assert musicmod.handle_chat_turn("hello") is None
    assert musicmod.handle_chat_turn(
        "don't make a tune about rain",
        switches={"music_gen": True}) is None

    class FakeRunner:
        def generate(self, prompt, out, **kw):
            Path(out).write_text("fake tune", encoding="utf-8")
            return {"ok": True, "path": out}

    monkeypatch.setattr(musicmod, "get_music_runner",
                        lambda: FakeRunner())
    reply = musicmod.handle_chat_turn(
        "make me some music about the rain please",
        switches={"music_gen": True}, base="/tmp/tune-test")
    assert reply is not None
    assert "Tune saved to" in reply
    assert "What should the tune be about?" in (
        musicmod.handle_chat_turn(
            "make a tune please", switches={"music_gen": True}))


def test_search_and_read_lists_hits(monkeypatch):
    """The research lookup in chat: search, then the page's own
    words — the answer gets read, not just listed. (V35: the
    lookup opens the top page and reports sentences from it, and
    shows each hit's snippet; the "like" probe stays unclaimed.
    Nov 22, B4 fix: the report goes to the talk brain now, not
    straight to the owner — this pins the report itself.)
    """
    def fake_search(query, **kw):
        return {"ok": True, "query": query, "results": [
            {"title": "Rain in Mandeville", "url": "https://ex.am/1",
             "snippet": "Rain in Mandeville today, with a high near 60.",
             "source": "web", "date": "2026-11-14"},
            {"title": "Second hit", "url": "https://ex.am/2",
             "snippet": "more", "source": "web", "date": ""}],
            "source": "test", "date": "2026-11-14",
            "preferred_sources": [], "note": ""}

    def fake_fetch(url, **kw):
        return {"ok": True, "title": "Rain in Mandeville",
                "url": url,
                "text": ("Navigation and menus. Rain in Mandeville "
                         "today, with a high near 60 and a low near "
                         "45. The page was written by a weather "
                         "reporter for the town."),
                "fetched_date": "2026-11-14", "source": "ex.am",
                "truncated": False, "trust": "unchecked"}

    monkeypatch.setattr(researchmod, "search", fake_search)
    monkeypatch.setattr(researchmod, "fetch", fake_fetch)
    query = researchmod.research_query(
        "can you look up the weather please")
    assert query == "weather today"
    got = researchmod.search_and_read(query)
    assert got["ok"] is True
    reply = got["text"]
    # The query keeps the day ("weather today"), the answer is
    # read from the page (not just linked), and the hit's
    # snippet is shown.
    assert "weather today" in reply
    assert "Rain in Mandeville today, with a high near 60" in reply
    assert "Rain in Mandeville" in reply
    assert "https://ex.am/1" in reply
    assert researchmod.research_query(
        "don't look up the weather") is None
    monkeypatch.setattr(researchmod, "search",
                        lambda q, **kw: {"ok": False, "error": "offline",
                                         "results": []})
    # The offline error comes back as the plain reason — the
    # talk brain explains it in its own words (V37, no canned
    # replies), so no reasoned sentence is assembled here.
    got = researchmod.search_and_read("weather today")
    assert got["ok"] is False
    assert got["error"] == "offline"
    # The bare weather ask is a lookup; a "like"-framed
    # question is chat for the brain, not a lookup (Nov 15 —
    # the writing tests use it as their ordinary-chat probe).
    monkeypatch.setattr(researchmod, "search", fake_search)
    assert researchmod.research_query(
        "what is the weather like?") is None
    assert researchmod.research_query(
        "what's the weather like today?") is None
    assert researchmod.research_query(
        "what's the weather tomorrow") == "weather tomorrow"


def test_network_gate_names_switch_and_remedy(tmp_path):
    """(V35, Bunny) A switch-off refusal names the switch AND
    tells the owner to turn it on — every time, for every
    capability. The weather refusal is the proof case."""
    import json

    import tools.research as researchmod

    sw = tmp_path / "switches.json"
    sw.write_text(json.dumps({"master": True, "network": False}),
                  encoding="utf-8")
    msg = researchmod.network_gate(switches_path=str(sw))
    assert msg is not None
    assert "network switch is OFF" in msg
    assert "turn the network switch on" in msg


def test_search_and_read_names_place_and_fetch_failure(monkeypatch):
    """(V35) A weather ask keeps the place the owner named,
    and when the pages won't open the report says so plainly
    instead of guessing. (Nov 22, B4 fix: the report goes to
    the talk brain now, not straight to the owner.)
    """
    seen = {}

    def fake_search(query, **kw):
        seen["query"] = query
        return {"ok": True, "query": query, "results": [
            {"title": "Chicago weather",
             "url": "https://ex.am/chi",
             "snippet": "Chicago weather today.",
             "source": "web", "date": "2026-11-14"}],
            "source": "test", "date": "2026-11-14",
            "preferred_sources": [], "note": ""}

    def fail_fetch(url, **kw):
        return {"ok": False,
                "error": ("Fetching %s failed: the server answered "
                          "with HTTP 403 — nothing was fetched, and "
                          "no summary was guessed." % url),
                "url": url, "refused": False}

    monkeypatch.setattr(researchmod, "search", fake_search)
    monkeypatch.setattr(researchmod, "fetch", fail_fetch)
    query = researchmod.research_query("look up the weather in Chicago")
    assert query == "weather in Chicago today"
    got = researchmod.search_and_read(query)
    assert got["ok"] is True
    reply = got["text"]
    assert seen["query"] == "weather in Chicago today"
    assert "Chicago weather" in reply
    assert "https://ex.am/chi" in reply
    assert "couldn't open ex.am" in reply
    assert "HTTP 403" in reply


def test_browser_door_opens_url(monkeypatch):
    assert "browser_control switch is OFF" in (
        browsermod.handle_chat_turn(
            "can you open https://example.com please"))
    assert browsermod.handle_chat_turn("hello") is None
    assert browsermod.handle_chat_turn(
        "don't open the browser",
        switches={"browser_control": True}) is None
    monkeypatch.setattr(
        browsermod, "launch_installed_browser",
        lambda url=None, **kw: {"ok": True, "browser": "chrome",
                                "reason": ""})
    reply = browsermod.handle_chat_turn(
        "can you open https://example.com please",
        switches={"browser_control": True})
    assert reply is not None
    assert "Opened chrome at https://example.com" in reply


def test_desk_door_lists_invoices(tmp_path):
    base = str(tmp_path)
    assert "No invoices yet" in deskmod.handle_chat_turn(
        "can you list my invoices please", base=base)
    desk_dir = tmp_path / "self" / "desk"
    desk_dir.mkdir(parents=True)
    (desk_dir / "invoices.json").write_text(json.dumps({"records": [
        {"number": "INV-1", "contact_name": "Acme",
         "total": "120.00", "status": "issued",
         "due_date": "2026-12-01"}]}), encoding="utf-8")
    reply = deskmod.handle_chat_turn("show my invoices", base=base)
    assert "INV-1" in reply
    assert "Acme" in reply
    assert deskmod.handle_chat_turn(
        "don't list my invoices", base=base) is None


def test_calendar_door_reads_today(tmp_path):
    base = str(tmp_path)
    reply = calmod.handle_chat_turn(
        "what's on today please", base=base)
    assert reply is not None
    assert "Nothing on today" in reply
    store = calmod.CalendarStore(base=base, switches={})
    today = date.today().isoformat()
    ok, _event = store.add_event(
        "Dentist", "%sT09:00:00" % today, "%sT10:00:00" % today)
    assert ok
    reply = calmod.handle_chat_turn("what's on today", base=base)
    assert "Dentist" in reply
    assert "09:00" in reply
    assert calmod.handle_chat_turn(
        "don't tell me what's on today", base=base) is None
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    ok, _event = store.add_event(
        "Call with Violet", "%sT14:00:00" % tomorrow,
        "%sT15:00:00" % tomorrow)
    assert ok
    reply = calmod.handle_chat_turn(
        "what's on tomorrow please", base=base)
    assert "Call with Violet" in reply
