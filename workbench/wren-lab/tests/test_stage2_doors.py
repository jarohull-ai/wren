"""Stage 2 module tests (Nov 15, 2026, forgiving matching):
the doing doors and the understanding stores, each tested
alone before the talk path. Every test uses a tmp base, so
no real file, switch or store is ever touched.

The three doing doors:
- switch_flip: flips a named switch by chat, never master /
  the memory switches / the permission gate.
- file_ops: move/copy/delete (confirm-first)/rename/title/
  edit with snapshot-before-write + undo.
- make_a_way: the offer when no door owns a doing turn,
  routed to write-and-test (stub writer = proven run),
  research, or teach-me.
The understanding stores:
- dialogue_state, paraphrase, phrase_match fuzzy +
  correct_turn, aliases, preferences, proactive "later".
"""
import json
import time
from pathlib import Path

from tools import aliases as al
from tools import dialogue_state as ds
from tools import file_ops as fo
from tools import make_a_way as maw
from tools import paraphrase as para
from tools import phrase_match as pm
from tools import preferences as pref
from tools import proactive_state as ps
from tools import switch_flip as flip
from tools import write_and_test as wt


def _base(tmp_path):
    for d in ("self", "workbench", "projects", "runs"):
        (tmp_path / d).mkdir(exist_ok=True)
    return str(tmp_path)


def _switches(tmp_path, **over):
    sw = {"master": True, "files": True, "voice": False,
          "avatar": True, "avatar_motion": True,
          "workbench": True, "teach_me": False,
          "network": False, "app_control": False}
    sw.update(over)
    p = tmp_path / "switches.json"
    p.write_text(json.dumps(sw))
    return str(p)


# ---- switch_flip ------------------------------------------------

def test_flip_on_off_query(tmp_path):
    sp = _switches(tmp_path)
    assert flip.handle_chat_turn("turn on voice",
                                 switches_path=sp) == \
        "Voice is now on."
    assert json.loads(Path(sp).read_text())["voice"] is True
    assert flip.handle_chat_turn("turn on voice",
                                 switches_path=sp) == \
        "Voice is already on."
    assert flip.handle_chat_turn("is voice on?",
                                 switches_path=sp) == \
        "Voice is on."
    assert flip.handle_chat_turn("turn off voice",
                                 switches_path=sp) == \
        "Voice is now off."
    assert json.loads(Path(sp).read_text())["voice"] is False


def test_flip_name_before_on_off(tmp_path):
    # Bug-hunt, Nov 16: "turn the avatar on" fell through to
    # the brain (which rambled a self-description) instead of
    # flipping — only "turn on X" matched. Both orders flip.
    sp = _switches(tmp_path)
    assert flip.handle_chat_turn("turn the voice on",
                                 switches_path=sp) == \
        "Voice is now on."
    assert json.loads(Path(sp).read_text())["voice"] is True
    assert flip.handle_chat_turn("turn the voice off",
                                 switches_path=sp) == \
        "Voice is now off."
    assert json.loads(Path(sp).read_text())["voice"] is False
    # The other verb, and a two-word name, in the same order.
    assert flip.handle_chat_turn("switch the voice on",
                                 switches_path=sp) == \
        "Voice is now on."
    sp2 = _switches(tmp_path, avatar_motion=False)
    assert flip.handle_chat_turn("turn avatar motion on",
                                 switches_path=sp2) == \
        "Avatar motion is now on."
    # Negation still refuses, and a two-flip turn does not
    # half-match — one flip per turn, like the first order.
    assert flip.handle_chat_turn("don't turn the voice on",
                                 switches_path=sp) is None
    assert flip.handle_chat_turn(
        "turn the voice on and the avatar off",
        switches_path=sp) is None
    # An unknown name in the second order gets the plain no,
    # not a brain ramble.
    assert "don't know a switch" in flip.handle_chat_turn(
        "turn the warp drive on", switches_path=sp)


def test_paraphrase_leaves_date_questions_alone(tmp_path):
    # Bug-hunt, Nov 16: "what day is it today?" scored 1.0
    # against "what do I have today" and was rewritten into
    # "what's on today" — the wrong question answered.
    assert para.score_paraphrase("what day is it today?") is None
    assert para.score_paraphrase("what is today's date?") is None
    assert para.score_paraphrase("what's the date?") is None
    # The real calendar paraphrases still land.
    got = para.score_paraphrase("what do i have today")
    assert got is not None and got[0] == "what's on today"


def test_flip_longest_match_wins(tmp_path):
    sp = _switches(tmp_path, voice=True)
    # "voice separation" is the voice_session switch's label,
    # not "voice" — the flip lands on voice_session.
    reply = flip.handle_chat_turn("turn on voice separation",
                                  switches_path=sp)
    assert reply == "Voice separation is now on."
    assert json.loads(Path(sp).read_text())["voice_session"] \
        is True


def test_flip_never_master_memory(tmp_path):
    # The "turn off private mode" leg is gone with the Nov 24,
    # 2026 Private Mode removal — that switch no longer exists,
    # so there is nothing left to refuse. The master and memory
    # legs below are unchanged.
    sp = _switches(tmp_path)
    assert "switches tab" in flip.handle_chat_turn(
        "turn off master", switches_path=sp).lower()
    assert "memory" in flip.handle_chat_turn(
        "turn off memory write", switches_path=sp).lower()
    # Nothing was flipped.
    state = json.loads(Path(sp).read_text())
    assert state["master"] is True


def test_flip_unknown_and_negation(tmp_path):
    sp = _switches(tmp_path)
    assert "don't know a switch" in flip.handle_chat_turn(
        "turn on the warp drive", switches_path=sp)
    assert flip.handle_chat_turn("don't turn on voice",
                                 switches_path=sp) is None
    assert flip.handle_chat_turn("what's the weather like?",
                                 switches_path=sp) is None


def test_flip_garbled_name_falls_through(tmp_path):
    # A near-miss is the fuzzy fallback's job, not a flat
    # no — the flip door returns None so the wrapper's
    # fuzzy step can correct the name or ask first.
    sp = _switches(tmp_path)
    assert flip.handle_chat_turn("turn on voic",
                                 switches_path=sp) is None
    assert flip.handle_chat_turn("turn on abatir",
                                 switches_path=sp) is None
    # A clearly different name still gets the plain no.
    assert "don't know a switch" in flip.handle_chat_turn(
        "turn on the warp drive", switches_path=sp)


# ---- file_ops ----------------------------------------------------

def _library(tmp_path):
    docs = tmp_path / "docs"
    arch = tmp_path / "archive"
    docs.mkdir(exist_ok=True)
    arch.mkdir(exist_ok=True)
    (tmp_path / "self" / "library.json").write_text(json.dumps(
        {"folders": [str(docs), str(arch)]}))
    (docs / "report.txt").write_text("Shopping list\ntea\n")
    (docs / "notes.md").write_text("# Old Title\nsome notes\n")
    return docs, arch


def test_file_move_copy_undo(tmp_path):
    base = _base(tmp_path)
    docs, arch = _library(tmp_path)
    sw = {"master": True, "files": True}
    assert fo.handle_chat_turn(
        "move the report.txt to the archive folder",
        switches=sw, base=base) == "Moved report.txt to archive."
    assert (arch / "report.txt").exists()
    assert not (docs / "report.txt").exists()
    assert fo.handle_chat_turn("undo that", switches=sw,
                               base=base).startswith("Undid it")
    assert (docs / "report.txt").exists()
    assert fo.handle_chat_turn(
        "copy the report.txt to the archive folder",
        switches=sw, base=base) == "Copied report.txt to archive."
    assert (arch / "report.txt").exists()
    assert (docs / "report.txt").exists()
    assert fo.handle_chat_turn("undo that", switches=sw,
                               base=base).startswith("Undid it")
    assert not (arch / "report.txt").exists()


def test_file_delete_confirm_and_undo(tmp_path):
    base = _base(tmp_path)
    docs, arch = _library(tmp_path)
    sw = {"master": True, "files": True}
    assert "Delete report.txt?" in fo.handle_chat_turn(
        "delete the report.txt", switches=sw, base=base)
    assert "Kept it" in fo.handle_chat_turn(
        "no", switches=sw, base=base)
    assert (docs / "report.txt").exists()
    assert "Delete report.txt?" in fo.handle_chat_turn(
        "delete the report.txt", switches=sw, base=base)
    assert "Deleted report.txt" in fo.handle_chat_turn(
        "yes", switches=sw, base=base)
    assert not (docs / "report.txt").exists()
    assert "back how it was" in fo.handle_chat_turn(
        "undo that", switches=sw, base=base)
    assert (docs / "report.txt").exists()


def test_file_rename_title_edit(tmp_path):
    base = _base(tmp_path)
    docs, arch = _library(tmp_path)
    sw = {"master": True, "files": True}
    assert "Renamed notes.md to shopping.md" in fo.handle_chat_turn(
        "rename the notes.md to shopping.md",
        switches=sw, base=base)
    assert (docs / "shopping.md").exists()
    assert "Changed the title" in fo.handle_chat_turn(
        "change the title of the shopping.md to Shopping",
        switches=sw, base=base)
    assert (docs / "shopping.md").read_text().splitlines()[0] \
        == "# Shopping"
    assert "Changed 1 place" in fo.handle_chat_turn(
        "in the report.txt, change tea to coffee",
        switches=sw, base=base)
    assert "coffee" in (docs / "report.txt").read_text()
    assert "Changed 1 place" in fo.handle_chat_turn(
        "change coffee to tea in the report.txt",
        switches=sw, base=base)
    assert "tea" in (docs / "report.txt").read_text()


def test_file_ambiguous_asks_which(tmp_path):
    base = _base(tmp_path)
    docs, arch = _library(tmp_path)
    (arch / "list.txt").write_text("b\n")
    (docs / "list.txt").write_text("a\n")
    sw = {"master": True, "files": True}
    reply = fo.handle_chat_turn(
        "delete the list.txt", switches=sw, base=base)
    assert "which one" in reply
    # A pick routes to the delete confirm, not a bare reply.
    reply = fo.handle_chat_turn("the second one", switches=sw,
                                base=base)
    assert "Delete list.txt?" in reply
    assert "Deleted list.txt" in fo.handle_chat_turn(
        "yes", switches=sw, base=base)
    assert not (arch / "list.txt").exists()
    assert (docs / "list.txt").exists()


def test_file_denied_and_gated(tmp_path):
    base = _base(tmp_path)
    docs, arch = _library(tmp_path)
    sw = {"master": True, "files": True}
    # Wren's own code and system files are never touched.
    assert "won't touch" in fo.handle_chat_turn(
        "delete /etc/hostname", switches=sw, base=base)
    assert "couldn't find" in fo.handle_chat_turn(
        "move main.py to the docs folder", switches=sw, base=base)
    # Files switch off: plain refusal, no fall-through.
    off = {"master": True, "files": False}
    assert "files switch is OFF" in fo.handle_chat_turn(
        "move the report.txt to the archive folder",
        switches=off, base=base)
    assert (docs / "report.txt").exists()
    # Ordinary chat is not a file op.
    assert fo.handle_chat_turn("what's the weather like?",
                               switches=sw, base=base) is None


# ---- make_a_way --------------------------------------------------

def _stub_writer(purpose, failure):
    return "print(1 + 1)\n"


def _fake_brain(*texts):
    """A stub brain answering each call with the next text."""
    calls = {"n": 0}

    def fake(*a, **k):
        calls["n"] += 1
        idx = min(calls["n"] - 1, len(texts) - 1)
        return {"ok": True, "text": texts[idx]}
    return fake


def test_make_a_way_offer_and_no(tmp_path):
    # V37, no canned replies: the offer is the brain's own
    # words about the facts — the three ways forward, and how
    # to answer — fresh every time, never the fixed sentence.
    # The decline is the brain's own words too.
    base = _base(tmp_path)
    sw = {"master": True, "workbench": True}
    reply = maw.handle_chat_turn(
        "sort my photos by date", switches=sw, base=base,
        generate_fn=_fake_brain(
            "I can't sort your photos yet — but I could write a "
            "program for it, look it up online, or you could "
            "teach me how. Just say yes, 'look it up', or "
            "'teach me'."))
    assert reply is not None
    assert "I can't do that yet" not in reply
    assert "write a program" in reply
    assert "look it up" in reply
    assert "teach" in reply
    assert "yes" in reply.lower()
    decline = maw.handle_chat_turn(
        "no", switches=sw, base=base,
        generate_fn=_fake_brain(
            "Okay — I won't try that one then. Ask me any time "
            "and I'll have another go."))
    assert "won't try that one" in decline


def test_make_a_way_offer_falls_back_when_no_brain(tmp_path):
    # The brain genuinely unavailable is the one place the
    # plain offer sentence is still used: a last resort.
    base = _base(tmp_path)
    sw = {"master": True, "workbench": True}
    failing = lambda *a, **k: {"ok": False, "error": "no brain"}
    reply = maw.handle_chat_turn("sort my photos by date",
                                 switches=sw, base=base,
                                 generate_fn=failing)
    assert reply is not None
    assert "I can't do that yet" in reply
    assert "write a program" in reply
    assert "won't try that one" in maw.handle_chat_turn(
        "no", switches=sw, base=base, generate_fn=failing)


def test_make_a_way_yes_proves_a_program(tmp_path):
    base = _base(tmp_path)
    sw = {"master": True, "workbench": True}
    maw.handle_chat_turn("make a program that adds two numbers",
                         switches=sw, base=base,
                         generate_fn=_fake_brain(
                             "I can't do that yet — want me to "
                             "write a program for it, look it up, "
                             "or you could teach me how? Say yes, "
                             "'look it up', or 'teach me'."))
    reply = maw.handle_chat_turn("yes", switches=sw, base=base,
                                 writer=_stub_writer)
    assert "proven" in reply
    assert (tmp_path / "workbench" /
            "program_adds_two_numbers.py").exists()
    proven, _ = wt.is_proven(
        "workbench/program_adds_two_numbers.py", base=base)
    assert proven is True


def test_make_a_way_guards(tmp_path):
    base = _base(tmp_path)
    sw = {"master": True, "workbench": True}
    assert maw.handle_chat_turn("how are you", switches=sw,
                                base=base) is None
    assert maw.handle_chat_turn("do that", switches=sw,
                                base=base) is None
    assert maw.handle_chat_turn("don't make a program",
                                switches=sw, base=base) is None
    # Mis-routing fix (Nov 20): a "do you ..." question is a
    # question, not a doing-verb command — "do you like me?"
    # asks how Wren feels, it never gets the program offer.
    # The guard is on the leading pronoun, not the topic, so a
    # real "do" task still offers.
    assert maw.handle_chat_turn("do you like me?", switches=sw,
                                base=base) is None
    assert maw.handle_chat_turn("do you love me?", switches=sw,
                                base=base) is None
    assert maw.handle_chat_turn("do you think I'm nice?",
                                switches=sw, base=base) is None
    assert maw.handle_chat_turn("do your homework", switches=sw,
                                base=base) is not None
    # Mis-routing fix (Nov 20, round 2): a creative-writing ask
    # is the brain's work, not a program to write — "can you
    # write me a poem" is a poem Wren can write in its own
    # words, never the program offer. Writing code stays a
    # task: "write a program" still offers.
    assert maw.handle_chat_turn("can you write me a poem",
                                switches=sw, base=base) is None
    assert maw.handle_chat_turn("write me a story", switches=sw,
                                base=base) is None
    assert maw.handle_chat_turn("compose a song for me",
                                switches=sw, base=base) is None
    assert maw._is_make_turn("write a program to sort my files")
    assert maw._is_make_turn("write a script to back up my photos")


def test_make_a_way_teach_and_lookup_refuse_plainly(tmp_path):
    base = _base(tmp_path)
    # Both switches off in this dict, so both routes refuse
    # with the real reason instead of guessing. The brain is
    # stubbed to fail, so the offers and the lookup failure
    # use their plain fallbacks, deterministically.
    sw = {"master": True, "workbench": True, "teach_me": False,
          "network": False}
    failing = lambda *a, **k: {"ok": False, "error": "no brain"}
    maw.handle_chat_turn("automate my morning routine",
                         switches=sw, base=base,
                         generate_fn=failing)
    assert "teach-me switch is OFF" in maw.handle_chat_turn(
        "teach me", switches=sw, base=base, generate_fn=failing)
    maw.handle_chat_turn("automate my morning routine",
                         switches=sw, base=base,
                         generate_fn=failing)
    # (Nov 22, B4 fix: the lookup runs through the do-channel
    # now, so the refusal is the harness's switched-off refusal
    # — it names the switch ("Network tools") and tells the
    # owner to turn it on, same as every switched-off action,
    # instead of the door's old "network switch is OFF" line.)
    _refused = maw.handle_chat_turn(
        "look it up", switches=sw, base=base, generate_fn=failing)
    assert "Network tools switch is off" in _refused
    assert "Turn it on" in _refused


def test_make_a_way_look_it_up_stashes_for_the_brain(tmp_path, monkeypatch):
    # (Nov 22, B4 fix — the research door retired as an answerer:
    # answering "look it up" runs the lookup through the
    # do-channel and stashes the observation under the ORIGINAL
    # turn text, then returns None so the turn falls through to
    # decide(), whose stash-check sends it straight to the talk
    # reply. The door's old raw report as a reply is gone.)
    from tools import do_channel as dc
    from tools import research as researchmod
    base = _base(tmp_path)
    sw = {"master": True, "workbench": True, "network": True}
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **k: {"ok": True, "query": q, "results": [
            {"title": "Morning routine", "url": "https://ex.am/1",
             "snippet": "Automate the morning routine.",
             "source": "web", "date": "2026-11-22"}],
            "source": "test", "date": "2026-11-22",
            "preferred_sources": [], "note": ""})
    monkeypatch.setattr(
        researchmod, "fetch",
        lambda url, **k: {"ok": False, "error": "no fetch"})
    dc.take_observation("look it up")
    maw.handle_chat_turn("automate my morning routine",
                         switches=sw, base=base,
                         generate_fn=_fake_brain(
                             "I can't do that yet — want me to "
                             "write a program for it, look it up, "
                             "or you could teach me how?"))
    assert maw.handle_chat_turn("look it up", switches=sw,
                                base=base) is None
    assert dc.has_observation("look it up")
    obs = dc.take_observation("look it up")
    assert obs is not None and "Morning routine" in obs
    # And the stash-check: the same turn now decides straight
    # to a reply, with no brain call.
    dc.stash_observation("look it up", obs)
    calls = []

    def _counting_generate(*a, **k):
        calls.append(1)
        return {"ok": True, "text": "{}"}

    monkeypatch.setattr(dc._brain, "generate", _counting_generate)
    assert dc.decide("look it up", sw)["action"] == "reply"
    assert calls == []


# ---- dialogue_state ------------------------------------------------

def test_dialogue_record_and_repeat(tmp_path):
    base = _base(tmp_path)
    ds.record_action("talk to me more", "Okay — I'll talk more.",
                     base=base)
    assert ds.last_action(base=base) == "talk to me more"
    assert ds.resolve_follow_on("do it again", base=base) == \
        "talk to me more"
    assert ds.resolve_follow_on("again", base=base) == \
        "talk to me more"
    # The wrapper gates these, but the module resolves them
    # as written — the gate lives in the talk path, not here.
    assert ds.resolve_follow_on("that", base=base) == \
        "talk to me more"


def test_dialogue_other_one(tmp_path):
    base = _base(tmp_path)
    ds.record_options(
        [{"label": "open Chrome", "command": "open Chrome"},
         {"label": "open Firefox", "command": "open Firefox"}],
        base=base)
    ds.record_action("open Firefox", "opened Firefox", base=base)
    assert ds.resolve_follow_on("the other one", base=base) == \
        "open Chrome"
    assert ds.resolve_follow_on("no, the Chrome one",
                                base=base) == "open Chrome"


def test_dialogue_pending(tmp_path):
    base = _base(tmp_path)
    ds.set_pending("fuzzy", "Did you mean 'talk more'?",
                   "talk to me more", heard="tock more",
                   base=base)
    pend = ds.take_pending(base=base)
    assert pend["canonical"] == "talk to me more"
    assert ds.take_pending(base=base) is None


# ---- paraphrase ------------------------------------------------------

def test_paraphrase_bands_and_guards(tmp_path):
    base = _base(tmp_path)
    canonical, score, margin, band = para.score_paraphrase(
        "please talk to me a bit more", base=base)
    assert band == "act"
    assert canonical == "talk to me more"
    # A negation never paraphrases into the thing refused.
    assert para.score_paraphrase("don't talk more",
                                 base=base) is None
    # A topic is chat, not a command.
    assert para.score_paraphrase("talk more about the fence",
                                 base=base) is None


def test_paraphrase_added_synonyms_act(tmp_path):
    # The 11 measured-missing synonyms (Stage 2, ML step 2 in
    # its fitting form): each must ACT its intent at once.
    base = _base(tmp_path)
    cases = {
        "be chattier": "talk to me more",
        "be more talkative": "talk to me more",
        "pipe down": "stay quiet for a while",
        "pipe down for a bit": "stay quiet for a while",
        "hush for a while": "stay quiet for a while",
        "zip it for now": "stay quiet for a while",
        "shush": "stay quiet for a while",
        "give me a break from talking": "stay quiet for a while",
        "save a copy of everything": "back up now",
        "any post waiting for me": "are there any letters waiting",
        "check the mail": "are there any letters waiting",
    }
    for turn, canonical in cases.items():
        got = para.score_paraphrase(turn, base=base)
        assert got is not None, turn
        assert got[0] == canonical, turn
        assert got[3] == "act", turn


def test_paraphrase_weather_like_today_is_a_lookup(tmp_path):
    # V34, talk test Nov 17: "What is the weather like today?"
    # fell through to the brain, which guessed ("Clouds." on the
    # 1B, a full invented forecast on the 3B). The scorer tied
    # it between the calendar intent ("what do i have today",
    # 2/2) and the weather intent ("what is the weather today",
    # 3/3) at 1.0 with zero margin — the old hit/len(example)
    # score let a short example win on a partial match. Jaccard
    # counts the turn's words too, so the weather intent wins,
    # and the research door refuses plainly (network off) instead
    # of letting the brain guess. The bare "like?" ask still
    # lands, the real calendar paraphrase still lands, and the
    # date questions still stay alone.
    base = _base(tmp_path)
    for turn in ("What is the weather like today?",
                 "what's the weather like today?",
                 "What is the weather like?"):
        got = para.score_paraphrase(turn, base=base)
        assert got is not None, turn
        assert got[0] == "look up the weather", turn
        assert got[3] == "act", turn
    got = para.score_paraphrase("what do i have today", base=base)
    assert got is not None and got[0] == "what's on today"
    assert para.score_paraphrase("what day is it today?",
                                 base=base) is None


def test_paraphrase_weather_keeps_place(tmp_path):
    """(V35) A weather ask that names a place keeps the place
    in the canonical — "weather in Chicago" must not become a
    lookup for the search engine's own guess of a town. No
    place named, no change — the bare ask stays bare."""
    base = _base(tmp_path)
    got = para.score_paraphrase(
        "What is the weather like in Chicago today?", base=base)
    assert got is not None
    assert got[0] == "look up the weather in Chicago"
    assert got[3] == "act"
    got = para.score_paraphrase("What's the weather in Mandeville?",
                                base=base)
    assert got is not None
    assert got[0] == "look up the weather in Mandeville"
    assert got[3] == "act"
    got = para.score_paraphrase("What is the weather like today?",
                                base=base)
    assert got is not None
    assert got[0] == "look up the weather"


# ---- phrase_match: fuzzy + corrections --------------------------------

def test_fuzzy_distance_bands(tmp_path):
    phrases = ps.all_proactive_phrases()
    # One letter garbled: distance 1.
    found = pm.find_phrase_fuzzy("talk mor", phrases,
                                 topic_guard=True)
    assert found is not None and found[3] == 1
    # Two letters garbled: distance 2.
    found = pm.find_phrase_fuzzy("tock more", phrases,
                                 topic_guard=True)
    assert found is not None and found[3] == 2
    # Both words bent ("tock mor" is "talk more" twice over):
    # still matches, and always asks first (distance 2).
    found = pm.find_phrase_fuzzy("tock mor", phrases,
                                 topic_guard=True)
    assert found is not None and found[0] == "talk more"
    assert found[3] == 2
    # A one-word garble of the bare quiet phrase acts at once.
    found = pm.find_phrase_fuzzy("be quie", phrases,
                                 topic_guard=True)
    assert found is not None and found[0] == "be quiet"
    assert found[3] == 1
    # A clearly different word never fires.
    assert pm.find_phrase_fuzzy("talk about dogs", phrases,
                                topic_guard=True) is None


def test_correct_turn_basics(tmp_path):
    corrected, discarded = pm.correct_turn(
        "open Chrome — no wait, Firefox")
    assert corrected == "open Firefox"
    assert discarded == "open Chrome"
    corrected, discarded = pm.correct_turn(
        "look up the weather — no wait, the news")
    assert corrected == "look up the news"
    assert discarded == "look up the weather"
    # A double correction keeps the LAST repair and discards
    # the instruction it replaced.
    corrected, discarded = pm.correct_turn(
        "open Chrome — no wait, Firefox — no wait, Edge")
    assert corrected == "open Edge"
    assert discarded == "open Firefox"
    # No correction: unchanged.
    corrected, discarded = pm.correct_turn("open Chrome")
    assert corrected == "open Chrome" and discarded is None


def test_correct_turn_never_mangles_teaching(tmp_path):
    corrected, discarded = pm.correct_turn(
        "when I say give me some peace I mean stay quiet")
    assert corrected == \
        "when I say give me some peace I mean stay quiet"
    assert discarded is None


def test_split_commands_keeps_correction_comma(tmp_path):
    # A comma right after "no wait" belongs to the
    # correction, not to the split — the compound stays two
    # parts and the repair survives to the pre-pass.
    parts = pm.split_commands(
        "open Chrome and look up the weather — no wait, "
        "the news")
    assert len(parts) == 2
    assert parts[0] == "open Chrome"
    assert "no wait" in parts[1] and "the news" in parts[1]
    # An ordinary comma still splits.
    assert pm.split_commands("open Chrome, look up the weather") \
        == ["open Chrome", "look up the weather"]


# ---- aliases + preferences --------------------------------------------

def test_alias_teach_lookup_forget(tmp_path):
    base = _base(tmp_path)
    reply = al.handle_chat_turn(
        "when I say give me some peace I mean stay quiet",
        base=base)
    assert "Got it" in reply
    assert al.lookup_alias("give me some peace", base=base) == \
        ("stay quiet", "give me some peace")
    # A taught phrase inside a longer turn still rewrites.
    assert al.lookup_alias(
        "please give me some peace for a bit", base=base)[0] == \
        "stay quiet"
    # Negated: never.
    assert al.lookup_alias("don't give me some peace",
                           base=base) is None
    # "It means a lot to me" is chat, not teaching.
    assert al.handle_chat_turn("it means a lot to me",
                               base=base) is None
    reply = al.handle_chat_turn(
        "forget the phrase give me some peace", base=base)
    assert "forgot" in reply.lower()
    assert al.lookup_alias("give me some peace",
                           base=base) is None


def test_preferences_browser_and_later(tmp_path):
    base = _base(tmp_path)
    reply = pref.handle_chat_turn("always use Firefox", base=base)
    assert "Got it" in reply
    assert pref.default_browser(base=base) == "firefox"
    block = pref.preferences_block(base=base)
    assert "firefox" in block
    reply = pref.handle_chat_turn("later means 2 hours",
                                  base=base)
    assert "120 minutes" in reply
    assert pref.default_later_minutes(base=base) == 120
    # "later" with the taught value: quiet for 2 hours.
    until = ps.parse_duration("stay quiet for later",
                              now=1000000.0, base=base)
    assert until == 1000000.0 + 120 * 60
    # Untaught "later" is still vague, never guessed.
    assert ps.parse_duration("stay quiet for later",
                             now=1000000.0, base=None) is None


def test_preferences_forget(tmp_path):
    base = _base(tmp_path)
    pref.handle_chat_turn("always use Firefox", base=base)
    reply = pref.handle_chat_turn("stop always using Firefox",
                                  base=base)
    assert "no default browser" in reply.lower()
    assert pref.default_browser(base=base) is None


# ---- garbled talk turns: the whole talk path ---------------------------

def _talk_tree(tmp_path, avatar=False):
    """A tmp tree the GUI talk path can run turns on, like the
    golden harness builds one. Returns (root, paths)."""
    from tools import forever_memory as fm
    root = tmp_path / "tree"
    (root / "self").mkdir(parents=True, exist_ok=True)
    (root / "self" / "memories.json").write_text("{}", encoding="utf-8")
    (root / "self" / "proactive_state.json").write_text(
        "{}", encoding="utf-8")
    sw = {"master": True, "files": True, "voice": False,
          "avatar": avatar, "avatar_motion": True,
          "workbench": True, "teach_me": False,
          "network": False, "app_control": True,
          "automation": True}
    sp = root / "switches.json"
    sp.write_text(json.dumps(sw), encoding="utf-8")
    paths = {"store": str(root / "self" / "memories.json"),
             "proactive_state": str(
                 root / "self" / "proactive_state.json"),
             "switches": str(sp)}
    return root, paths


def _talk_turn(tmp_path, turn, avatar=False):
    from gui import chat as chatmod
    from tools import forever_memory as fm
    root, paths = _talk_tree(tmp_path, avatar=avatar)
    store, people = fm.empty_store(), fm.empty_people()
    reply = chatmod._handle_command_turn(
        turn, store, people, "2026-11-14", paths=paths)
    return root, reply


def test_garbled_quiet_and_talk_turns_answer(tmp_path):
    # V36 talk-path gaps (probed, Nov 17): "be quie" and
    # "tock mor" returned nothing at all. Now the quiet one
    # acts and the talk one asks first — the same as their
    # one-garble siblings.
    _root, reply = _talk_turn(tmp_path, "be quie")
    assert reply is not None and "stay quiet" in reply
    _root, reply = _talk_turn(tmp_path, "tock mor")
    assert reply == "Did you mean 'talk more'?"
    _root, reply = _talk_turn(tmp_path, "tock more")
    assert reply == "Did you mean 'talk more'?"


def test_garbled_switch_name_with_the_flips(tmp_path):
    # V36 talk-path gap (probed, Nov 17): "turn on the
    # avatir" got a flat "I don't know a switch" from the
    # flip door, while "turn on abatir" asked first — the
    # leading "the" blocked the fuzzy match. Now the garbled
    # name with "the" flips the switch, and the other
    # garbling still asks first.
    root, reply = _talk_turn(tmp_path, "turn on the avatir",
                             avatar=False)
    assert reply is not None and "now on" in reply
    sw = json.loads((root / "switches.json").read_text(
        encoding="utf-8"))
    assert sw["avatar"] is True
    _root, reply = _talk_turn(tmp_path, "turn on abatir",
                              avatar=False)
    assert reply == "Did you mean 'turn on avatar'?"
    _root, reply = _talk_turn(tmp_path, "turn on the warp drive")
    assert reply is not None and "don't know a switch" in reply
