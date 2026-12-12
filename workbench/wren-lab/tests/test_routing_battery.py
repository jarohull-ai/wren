"""Routing battery (Nov 20, V37): the expanded routing test
Bunny ordered — MUCH more than the egg question.

The brain has to know WHEN to look things up, WHEN it does
not need to, and WHEN it can just use its own model. These
tests run at the gates + shortlist + stubbed-decision-brain
level (no chat GGUF on disk in this sandbox, so no live-brain
probe — the live proof is Bunny's T430 device test; the full
input list with live embedder scores lives in
~/workspace/routing-probes/probe_battery.py).

The embedder is neutered here (keyword path only), so these
tests are deterministic and fast; the live-embedder half is
covered by test_do_channel's live tests and the probe script.
Known embed-level residuals ("what is photosynthesis" days at
0.181 live, "how many days are in a year" days at 0.216) are
NOT re-litigated here — the decision brain must reject them,
and the probe script records them unchanged.
"""

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import main as mainmod  # noqa: E402
from tools import capabilities as capmod  # noqa: E402
from tools import do_channel as dc  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import make_a_way as maw  # noqa: E402
from tools import phrase_match as pm  # noqa: E402
from tools import reasoned as reasonedmod  # noqa: E402
from tools import research as resmod  # noqa: E402
from tools import skill_learning as skl  # noqa: E402

ON = {"master": True, "network": False,
      "skill_learning": False, "memory_recall": True}

# Knowledge the model already has -> the brain answers, no
# web search, no skill-learn canned reply, no program offer.
BRAIN = (
    "how to cook eggs", "how do I change a tire",
    "how to make bread", "what is the capital of France",
    "how do I boil water", "how to tie a shoe",
    "how to write a resume",
    # Rephrases: the same knowledge question three ways.
    "how would you cook an egg", "tell me how to make eggs",
    "how would I change a flat tire",
    "tell me how to change a tire",
    "how could I change a tire", "how might I change a tire",
    "how do I bake bread", "tell me how to make bread",
    # Greetings / social / emotional -> plain reply.
    "how are you today", "will you be my friend", "hello",
    "I'm sad", "good morning",
    # Things the model does not know that are still plain
    # brain: the WHEN_TO_USE teaching (say so plainly, offer
    # to look it up or be taught) covers them. The two
    # measured unknowable turns ("how many grains of sand are
    # on the beach at Grand Isle", "what is my neighbour's
    # dog's favourite food") are NOT here any more: the
    # unknowable door (V37, tools/unknowable.py) claims them
    # in the chain, because the 1B invents answers for them
    # (V22 live 1B probe round 3) — see
    # tests/test_unknowable.py.
)


@pytest.fixture(autouse=True)
def _no_embedder(monkeypatch):
    # Keyword path only: deterministic, no model load.
    monkeypatch.setattr(dc, "_embed_shortlist", lambda text: None)


def _is_plain_brain(text):
    """Nothing steals the turn: no gate fires the wrong way,
    no skill parses, no program offer, no research ask, no
    shortlist — the chain falls through to the brain."""
    assert skl.parse_skill_request(text) is None, text
    assert not maw._is_make_turn(text), text
    assert resmod.research_query(text) is None, text
    assert dc.shortlist_turn(text, ON) == [], text


def test_battery_knowledge_greeting_social_dontknow_are_plain_brain():
    # Every knowledge / greeting / social / don't-know input:
    # shortlist [], skill None, make False, research None.
    for text in BRAIN:
        _is_plain_brain(text)


def test_battery_knowledge_rephrases_all_gate_to_brain():
    # The rephrase test: all three ways of asking about eggs,
    # and all three ways about the tire, gate to the brain —
    # never a canned reply, never a loop. "how would I" was
    # the hole: _HOW_START_RE had "how would you" but not
    # "how would I", so "how would I change a flat tire"
    # shortlisted workbench live (0.207). Round 2 found the
    # same hole for "how could I" / "how might I" (workbench
    # 0.26 / 0.271 live) — same fix, same guards: a build /
    # computer task still stays a task.
    for text in ("how to cook eggs", "how would you cook an egg",
                 "tell me how to make eggs",
                 "how do I change a tire",
                 "how would I change a flat tire",
                 "how could I change a tire",
                 "how might I change a tire",
                 "tell me how to change a tire"):
        assert pm.is_knowledge_howto(text), text
        assert dc.shortlist_turn(text, ON) == [], text


def test_battery_today_trio_three_routings(monkeypatch):
    # The boundary test: the word "today" in three turns must
    # NOT route the same way. A greeting gates to nothing even
    # when a fake embedder offers day/ground/research; a
    # current-events ask keeps research in the shortlist.
    monkeypatch.setattr(dc, "_embed_shortlist",
                        lambda text: ["day", "ground", "research"])
    assert dc.shortlist_turn("how are you today", ON) == []
    assert "research" in dc.shortlist_turn("what happened today", ON)
    assert "research" in dc.shortlist_turn(
        "what's the weather today", ON)


def test_battery_current_events_reach_research():
    # Current / time-sensitive things the model cannot know ->
    # research is in the shortlist for the decision brain.
    for text in ("what's the news today",
                 "who won the game last night",
                 "how much is a gallon of gas right now",
                 "what happened today",
                 "what is happening in the world"):
        assert "research" in dc.shortlist_turn(text, ON), text


def test_battery_chain_falls_through_to_brain():
    # The full deterministic door chain claims none of the
    # plain-brain turns: they return None and the talk brain
    # answers. (There is no research door any more — Nov 22,
    # B4 fix — so a weather ask falls through to the do-channel
    # below, which refuses with the switch-off explanation when
    # the network is off; covered live by the probe script, not
    # asserted here.)
    store = fm.empty_store()
    people = fm.empty_people()
    profile = fm.empty_profile()
    for text in BRAIN:
        assert mainmod._handle_command_turn_inner(
            text, store, people, profile, "2026-11-20", ON) is None, text


def test_battery_time_question_is_answered_by_the_door():
    # "what time is it" is answered exactly by the calendar
    # door (see test_calendar) — it never reaches the brain,
    # which has the date in its prompt but no clock.
    store = fm.empty_store()
    people = fm.empty_people()
    profile = fm.empty_profile()
    reply = mainmod._handle_command_turn_inner(
        "what time is it", store, people, profile, "2026-11-20", ON)
    assert reply is not None and reply.startswith("It is "), reply


def test_battery_tasks_screen_routing_decided():
    # DECIDED by Bunny (Nov 20 ~04:52, combined): the feature-help
    # door catches "teach me how to use the Tasks screen" and the
    # brain explains it in its own words — this test used to
    # record the decision as open ("reported, not decided").
    # What is asserted now: the help door claims the turn in the
    # full chain (the brain explains it in its own words — a
    # brain IS loadable in this sandbox now, so the reply is the
    # brain's wording, checked against must_mention, not the
    # plain help text), the shortlist is empty (the gate), and
    # the day's tasks never run for it. "handle my work for the
    # day" is a fact in the help text but NOT in must_mention
    # ("Tasks", "Add task", "Run my list" — tools/feature_help.py),
    # so the brain may paraphrase it away; it is not asserted.
    # The must_mention check itself is word-level, not
    # substring-level (tools/reasoned.py carries_facts: every
    # word of each phrase must appear, anywhere) — the brain
    # may say "run a list of open tasks" instead of "Run my
    # list", and the design accepts that, so the test asserts
    # the same check the design enforces.
    store = fm.empty_store()
    people = fm.empty_people()
    profile = fm.empty_profile()
    reply = mainmod._handle_command_turn_inner(
        "teach me how to use the Tasks screen", store, people,
        profile, "2026-11-20", ON)
    assert reply is not None
    assert reasonedmod.carries_facts(
        reply, ("Tasks", "Add task", "Run my list")), reply
    assert dc.shortlist_turn(
        "teach me how to use the Tasks screen", ON) == []


def _decision_json(action, args=None, guess=False):
    import json
    return json.dumps({"action": action,
                       "args": args or {}, "guess": guess})


def test_battery_stubbed_brain_decides_routing(monkeypatch):
    # The brain DECIDES the routing, not a keyword rule: a
    # pick inside the shortlist is honoured; a pick outside
    # it (or for a turn with an empty shortlist) falls back
    # to a plain reply.
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True, "text": fake_generate.text}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    monkeypatch.setattr(dc, "_decision_brain_loadable",
                        lambda models_dir=None: True)
    fake_generate.text = _decision_json(
        "research", {"query": "news today"})
    # Bare "search X" reaches the brain: research_query returns
    # None for it, so the explicit-lookup rule (Nov 23) does not
    # fire. A lookup verb ("look up ...") goes straight to
    # research without asking the decision model at all since
    # that fix, and the bare "what's the news today" did the
    # same under the generalised rule (Nov 21) — so neither can
    # prove the brain decides anything any more.
    assert dc.decide("search the news today", ON)["action"] == "research"
    fake_generate.text = _decision_json(
        "research", {"query": "eggs"})
    assert dc.decide("how to cook eggs", ON)["action"] == "reply"
    fake_generate.text = _decision_json(
        "research", {"query": "today"})
    assert dc.decide("how are you today", ON)["action"] == "reply"
    # The greeting never called the brain at all.
    assert len(calls) == 1


def test_battery_dontknow_teaching_is_in_the_talk_prompt():
    # The don't-know path is the WHEN_TO_USE teaching in the
    # talk prompt: when the brain does not know something it
    # says so plainly and offers, in its own words, to look
    # it up online or to be taught — never a canned reply.
    summary = capmod.build_capabilities_summary(ON)
    assert "When you do not know something, say so plainly" in summary
    assert "offer, in your own words, to look it up online" in summary
    assert "or to be taught by the owner" in summary
