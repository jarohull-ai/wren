"""Forgiving phrasing across the smaller command doors (Nov 14).

Each door here had a start-anchored or exact-equality match that
missed the owner's plain-word phrasing ("can you ... please").
These tests pin the forgiving behaviour plus the guards that must
hold: a negation before the verb refuses, and a noun phrase
("a tidy room", "the find command") is not a command.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import briefing as briefmod
from tools import chores as choresmod
from tools import past_talk as pastmod
from tools import pentest as penmod
from tools import reply_drafting as draftmod
from tools import skill_learning as skillmod


def test_chores_forgiving_phrasing():
    assert choresmod.parse_chore(
        "can you tidy up the downloads please") == (
            "tidy", "downloads")
    assert choresmod.parse_chore(
        "please find the coop plan for me") == (
            "find", "coop plan")
    assert choresmod.parse_chore(
        "can you draft a letter please") == (
            "draft", "letter")
    # Negations refuse.
    assert choresmod.parse_chore(
        "don't tidy the downloads") == (None, None)
    assert choresmod.parse_chore(
        "don't find the coop plan") == (None, None)
    # Noun phrases are not commands.
    assert choresmod.parse_chore("a tidy room") == (None, None)
    assert choresmod.parse_chore(
        "the find command is useful") == (None, None)
    assert choresmod.parse_chore(
        "a draft of the report") == (None, None)
    # Plain forms still work.
    assert choresmod.parse_chore("tidy downloads") == (
        "tidy", "downloads")


def test_past_talk_forgiving_phrasing():
    assert pastmod.is_past_talk_question(
        "can you tell me what did we talk about please")
    assert pastmod.is_past_talk_question(
        "what did we talk about")
    assert not pastmod.is_past_talk_question(
        "don't tell me what we talked about")
    assert pastmod.named_topic(
        "can you tell me what did we talk about the fence") == \
        "the fence"
    assert pastmod.named_topic(
        "what did we talk about yesterday") == ""


def test_briefing_forgiving_phrasing():
    assert briefmod.parse_briefing_command(
        "can you follow the coop build please") == (
            "follow", "the coop build")
    assert briefmod.parse_briefing_command(
        "please unfollow the coop build") == (
            "unfollow", "the coop build")
    assert briefmod.parse_briefing_command(
        "can you brief me please") == ("brief", None)
    assert briefmod.parse_briefing_command(
        "don't follow the news") == (None, None)
    assert briefmod.parse_briefing_command(
        "don't unfollow the news") == (None, None)
    assert briefmod.parse_briefing_command("hello") == (None, None)
    # "watch" is also a capability verb: a screen-watch
    # question is never a follow request (Nov 14 — the
    # search form of this matcher swallowed it whole).
    assert briefmod.parse_briefing_command(
        "can you watch my screen?") == (None, None)
    assert briefmod.parse_briefing_command(
        "can you watch my screen and tell me what you see?") == (
            None, None)


def test_reply_drafting_forgiving_phrasing():
    assert draftmod.parse_draft_request(
        "can you draft a reply to hello there please") == \
        "hello there"
    assert draftmod.parse_draft_request(
        "don't draft a reply to hello") is None
    assert draftmod.parse_draft_request("hello") is None


def test_skill_learning_forgiving_phrasing():
    assert skillmod.parse_skill_request(
        "please, how do I convert pdf to text?") == \
        "convert pdf to text"
    assert skillmod.parse_skill_request(
        "how do I convert pdf to text please") == \
        "convert pdf to text"
    # Topic-chat stays chat: "can you tell me about the fence"
    # is not a capability ask.
    assert skillmod.parse_skill_request(
        "can you tell me about the fence") is None
    assert skillmod.parse_skill_request(
        "can you talk about the fence") is None
    assert skillmod.parse_skill_request("hello") is None


def test_skill_learning_knowledge_and_social_are_not_requests():
    # Mis-routing fix (Nov 20): a knowledge "how to" and a
    # social question are for the brain, never a capability
    # ask — the model answers from what it knows, and only if
    # it does not know does Wren offer to look it up / learn /
    # be taught. The rephrased egg question parses as nothing
    # too, so the loop never starts.
    for text in ("how to cook eggs",
                 "hey can you tell me how to cook eggs?",
                 "how do I boil an egg", "how do I tie my shoes",
                 "how do I change a tire",
                 "how does a refrigerator work",
                 "how do I make pancakes",
                 "if you were going to cook eggs how would you "
                 "do it?",
                 "how do I use the web search",
                 "will you be my friend?",
                 "do you like me?", "are you happy?",
                 "can we talk?", "I love you", "I'm sad",
                 "tell me something nice"):
        assert skillmod.parse_skill_request(text) is None, text
    # A real computer task still parses, as before.
    assert skillmod.parse_skill_request(
        "how do I convert pdf to text?") == "convert pdf to text"
    assert skillmod.parse_skill_request(
        "how do I sort my photos") == "sort my photos"


def test_pentest_bare_yes_forgiving_phrasing(tmp_path, monkeypatch):
    # A pending download waits for a plain yes; politeness
    # around the yes still counts.
    base = str(tmp_path)
    penmod.save_pending({"tool": "nmap", "target": "127.0.0.1"},
                        base=base)
    monkeypatch.setattr(
        penmod, "_do_download",
        lambda *a, **k: "DOWNLOADED")
    assert penmod.handle_chat_turn(
        "yes please", base=base) == "DOWNLOADED"
    penmod.save_pending({"tool": "nmap", "target": "127.0.0.1"},
                        base=base)
    assert penmod.handle_chat_turn(
        "can you go ahead please", base=base) == "DOWNLOADED"


def test_video_forgiving_phrasing():
    from tools import video_maker as vidmod
    req = vidmod.parse_video_request(
        "can you make a video explaining the fence please")
    assert req is not None
    assert req["kind"] == "explainer"
    assert req["topic"] == "the fence"
    req = vidmod.parse_video_request("make a video please")
    assert req is not None
    assert req["kind"] == "ask_topic"
    # Chat about a video is not an ask.
    assert vidmod.parse_video_request(
        "I watched a video explaining the fence") is None
    assert vidmod.parse_video_request(
        "don't make a video explaining the fence") is None


def test_write_and_test_forgiving_phrasing():
    from tools import write_and_test as wtmod
    name, purpose = wtmod.parse_write_request(
        "can you write a program to sort my files please")
    assert purpose == "sort my files"
    assert wtmod.parse_write_request(
        "don't write a program to sort my files") == (None, None)
    kind, ref = wtmod.parse_test_request(
        "can you test workbench/x.py please")
    assert kind == "test"
    assert ref is not None
    assert wtmod.parse_test_request(
        "don't test workbench/x.py") == (None, None)
