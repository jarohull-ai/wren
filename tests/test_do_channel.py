"""Tests for the V36 do-channel (tools/do_channel.py + main.py hook).

What is proven here:
  * the registry is the shortlist source (7 direct actions incl.
    "plan" and "day"), never the whole catalogue; shortlist is at most 5;
  * shortlist by keywords when the embedder fails, and by the
    embedder live when it loads (greetings shortlist nothing);
  * decide() is one short grammar-constrained call at temp 0 with
    the plain-reply branch always present; a missing brain, a
    failed call, or bad JSON is a plain reply; "ask" sets
    dialogue_state pending with one short question;
  * execute() refuses an unshortlisted action and a switched-off
    action (switch named, "turn it on" — the V35 wording);
    a low-confidence guess escalates the DECISION to the bigger
    brain and falls back to TRY when that fails;
  * each action runs through its underlying function and returns
    the observation; file reads stay inside the tree and never
    read secrets;
  * run_plan() calls draft_and_run, and falls back to
    draft_plan -> approve_plan -> run_job when it is absent;
  * the main.py hook: a decided action stashes its observation
    for the talk reply, a refusal is the reply, "plan" returns
    the plan reply.

All file use is in temp dirs except the live embedder shortlist
test, which reads the repo's own embedder model file (read-only).
The real switches file, memory store, and self/ are never touched.
The 8B is never loaded here. Genderless language throughout.
"""

import sys
from pathlib import Path

import pytest
from unittest import mock

from fake_gguf import FAKE_SIZES, make_fake_gguf

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import do_channel as dc  # noqa: E402
import main as mainmod  # noqa: E402

ON = {"master": True, "network": True,
      "memory_recall": True, "ask_my_files": True, "screen": True,
      "workbench": True, "automation": True}


@pytest.fixture(autouse=True)
def _unpin_model_hashes():
    """The routing tests below use fake GGUFs (near-zero goal,
    Nov 21): the fakes are not the official files, so the
    fingerprint pin is off for these logic tests. The hash itself
    is covered in tests/test_v32_fixes.py with the real files."""
    from tools import runner as _runnermod
    with mock.patch.dict(_runnermod.KNOWN_MODEL_SHA256, {}, clear=True):
        yield

_REAL_EMBED_SHORTLIST = dc._embed_shortlist


class _GuideStub:
    """Stand-in for tools/self_guide: records verify calls."""

    def __init__(self):
        self.verified = []
        self.lessons_calls = []

    def verify_and_reflect(self, kind, asked, outcome, base=None,
                           switches=None):
        self.verified.append((kind, asked, outcome))
        return {"checked": True, "verified": True, "failed": False,
                "lesson": None, "note": "It did what was asked.",
                "standing": {}}

    def lessons_for(self, kind, base=None):
        self.lessons_calls.append(kind)
        return ""


class _CorrStub:
    """Stand-in for tools/corrections: records show-back calls."""

    def __init__(self):
        self.shown = []

    def show_back_action(self, action, base=None):
        self.shown.append(action)
        return ""


@pytest.fixture(autouse=True)
def _stub_guide(monkeypatch):
    """The guide is stubbed everywhere: no test ever writes a
    lesson to the live corrections store. The real round-trip
    test restores the real modules with a tmp base."""
    guide = _GuideStub()
    corr = _CorrStub()
    monkeypatch.setattr(dc, "_self_guide", guide)
    monkeypatch.setattr(dc, "_corrections", corr)
    return guide, corr


@pytest.fixture(autouse=True)
def _no_embedder(monkeypatch):
    """Keyword path by default: fast, deterministic, no server."""
    monkeypatch.setattr(dc, "_embed_shortlist", lambda text: None)


def _decision_json(action="research", args=None, guess=True):
    import json
    return json.dumps({"action": action,
                       "args": args if args is not None else
                       {"query": "weather in Mandeville"},
                       "guess": guess})


# --- The registry ------------------------------------------------------


def test_registry_is_the_shortlist_source():
    names = [a["name"] for a in dc.DIRECT_ACTIONS]
    assert names == ["research", "recall", "file", "ground",
                     "workbench", "plan", "day", "think"]
    for action in dc.DIRECT_ACTIONS:
        assert action["description"]
        assert action["switch"]
        assert isinstance(action["side_effect"], bool)
        assert action["arg_fields"] or action["name"] == "ground"
    assert dc._ACTION_BY_NAME["plan"]["side_effect"] is True
    assert dc._ACTION_BY_NAME["research"]["side_effect"] is False
    # Grammar fix (Nov 23 audit): the action alternatives carry
    # escaped quotes ("\"reply\"") so a grammar-constrained
    # decision emits valid JSON — the old bare literals
    # ("reply") matched unquoted values, which json.loads
    # rejects, so no live brain decision ever parsed.
    assert "reply" in dc.DECISION_GRAMMAR
    assert "ask" in dc.DECISION_GRAMMAR
    for name in names:
        assert '"\\"%s\\""' % name in dc.DECISION_GRAMMAR


# --- Shortlist ---------------------------------------------------------


def test_keyword_shortlist_by_turn():
    assert dc.shortlist_turn("look up the weather tomorrow", ON) == \
        ["research"]
    assert dc.shortlist_turn(
        "what did I say about the fence last time?", ON) == ["recall"]
    assert dc.shortlist_turn(
        "read the file notes.txt and tell me what is in the file",
        ON) == ["file"]
    assert dc.shortlist_turn("what is on the screen right now", ON) == \
        ["ground"]
    assert dc.shortlist_turn("run the script workbench/sort.py", ON) == \
        ["workbench"]
    assert dc.shortlist_turn("plan out a birthday party for me", ON) == \
        ["plan"]


def test_shortlist_never_more_than_five_and_never_for_chat():
    assert dc.shortlist_turn("hello there", ON) == []
    many = dc.shortlist_turn(
        "look up the weather and remember what I said and read the "
        "file and look at the screen and run the script and plan it",
        ON)
    assert len(many) <= 5


def test_shortlist_runs():
    assert dc.shortlist_turn("look up the weather", ON) == ["research"]
    assert dc.shortlist_turn("look up the weather", {
        "master": False}) == []


def test_embedder_failure_falls_back_to_keywords(monkeypatch):
    monkeypatch.setattr(
        dc, "_embed_shortlist",
        lambda text: (_ for _ in ()).throw(RuntimeError("boom")))
    assert dc.shortlist_turn("look up the weather tomorrow", ON) == \
        ["research"]


def test_embedder_shortlist_live(monkeypatch):
    # The embedder model file is in the repo; a greeting
    # shortlists nothing, a real ask shortlists research.
    # (The autouse fixture neuters the embedder; restore the
    # real one for this test only.)
    monkeypatch.setattr(dc, "_embed_shortlist", _REAL_EMBED_SHORTLIST)
    assert dc._embed_shortlist("hello there") == []
    listed = dc._embed_shortlist("look up the weather tomorrow")
    assert listed is not None and "research" in listed
    assert len(listed) <= 5


# --- Mis-routing fix (Nov 20) ----------------------------------------
# Greetings, knowledge "how to" questions and social /
# emotional questions are plain talk: they shortlist nothing
# and decide() makes no brain call at all. The gates carry
# this, not the embedder floor — measured live, the embedder
# scores "how are you doing today" day 0.305, "how to cook
# eggs" plan 0.181, "can we talk?" recall and "I feel sad"
# ground, all above the 0.15 floor, on the wrong actions.

_PLAIN_TALK = (
    # Greetings.
    "how are you today", "how are you", "hi", "hello",
    "good morning", "hey how's it going",
    "how are you doing today",
    # Knowledge how-to.
    "how to cook eggs", "hey can you tell me how to cook eggs?",
    "how do I boil an egg", "how do I tie my shoes",
    "how do I change a tire", "how does a refrigerator work",
    "how do I make pancakes",
    "if you were going to cook eggs how would you do it?",
    "how do I use the web search",
    # Social / emotional.
    "will you be my friend?", "will you be my best friend?",
    "can you be my friend?", "do you like me?",
    "do you love me?", "are you happy?", "are you lonely?",
    "can we talk?", "I love you", "I'm sad", "I feel sad",
    "tell me something nice",
    # Plain chat the embedder mistakes for an ask (round 2).
    "how was your day", "how was your day going",
    "what did you do today", "what are you doing",
    "what are you doing right now", "what should I do today",
    "can you see me", "can you hear me",
    "I got a new job", "I got a new job today",
    "guess what", "tell me a story", "tell me a joke",
    "nice weather today", "lovely weather today",
    "it's nice weather today",
)


def test_shortlist_plain_talk_is_nothing():
    # Keyword path (the autouse fixture neuters the embedder):
    # the gates run before either shortlist source.
    for text in _PLAIN_TALK:
        assert dc.shortlist_turn(text, ON) == [], text


def test_shortlist_plain_talk_is_nothing_live_embedder(monkeypatch):
    # The same, with the real embedder loaded: the scores
    # above the floor on the wrong actions must not leak
    # through. A representative subset, to keep this test
    # fast — the full list is covered on the keyword path.
    monkeypatch.setattr(dc, "_embed_shortlist", _REAL_EMBED_SHORTLIST)
    for text in ("how are you today", "how are you doing today",
                 "how to cook eggs",
                 "hey can you tell me how to cook eggs?",
                 "how do I change a tire",
                 "will you be my friend?", "can we talk?",
                 "I feel sad", "how was your day",
                 "what did you do today", "what are you doing",
                 "what should I do today", "I got a new job",
                 "can you see me", "tell me a story",
                 "nice weather today"):
        assert dc.shortlist_turn(text, ON) == [], text


# Creative writing (round 3): the brain writes it, so it
# shortlists nothing — "write me a story" plans at 0.201 and
# "write me a poem" plans at 0.171 live, the write-a-program
# confusion in embedder form. Writing code stays a task.
_CREATIVE_WRITING = (
    "can you write me a poem", "write me a poem",
    "write me a story", "compose a song for me",
    "write a haiku about rain", "write me a letter to mum",
)


def test_shortlist_creative_writing_is_nothing(monkeypatch):
    for text in _CREATIVE_WRITING:
        assert dc.shortlist_turn(text, ON) == [], text
    # Writing code still shortlists: the gate is on the
    # creative piece, never on the verb alone. With a fake
    # embedder offering plan, a poem is gated to nothing
    # while a program keeps the offer.
    monkeypatch.setattr(dc, "_embed_shortlist",
                        lambda text: ["plan"])
    assert dc.shortlist_turn("write me a poem", ON) == []
    assert dc.shortlist_turn("write a program to sort my files",
                             ON) == ["plan"]


def test_shortlist_creative_writing_is_nothing_live_embedder(
        monkeypatch):
    monkeypatch.setattr(dc, "_embed_shortlist", _REAL_EMBED_SHORTLIST)
    for text in ("write me a poem", "write me a story",
                 "compose a song for me"):
        assert dc.shortlist_turn(text, ON) == [], text


def test_decide_plain_talk_never_calls_brain(monkeypatch):
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True,
                "text": _decision_json(action="reply", args={},
                                       guess=False)}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    for text in _PLAIN_TALK:
        assert dc.decide(text, ON)["action"] == "reply", text
    assert calls == []


def test_shortlist_current_events_plain_words():
    # A real current-events ask in plain words still reaches
    # research — "did anything happen in the election
    # yesterday" names no lookup verb, so "happen" and
    # "yesterday" carry it.
    assert dc.shortlist_turn(
        "did anything happen in the election yesterday",
        ON) == ["research"]
    assert dc.shortlist_turn(
        "what's happening with the hurricane today",
        ON) == ["research"]
    assert dc.shortlist_turn("what's the news today",
                             ON) == ["research"]


def test_shortlist_current_events_reach_research_live_embedder(
        monkeypatch):
    # With the real embedder loaded, the keywords are unioned
    # into the embed list: the embedder alone ranks "what's
    # happening with the hurricane today" at research 0.029 —
    # below any floor — while the keywords catch it, so
    # research stays reachable instead of unreachable.
    monkeypatch.setattr(dc, "_embed_shortlist", _REAL_EMBED_SHORTLIST)
    for text in ("what's happening with the hurricane today",
                 "what's the news today",
                 "did anything happen in the election yesterday"):
        assert "research" in dc.shortlist_turn(text, ON), text


# --- Decide ------------------------------------------------------------


def test_decide_calls_brain_once_with_grammar_at_temp_zero(monkeypatch):
    seen = {}

    def fake_generate(task, prompt, models_dir=None, max_tokens=None,
                      temperature=None, grammar=None, force_single=None):
        seen.update(task=task, max_tokens=max_tokens,
                    temperature=temperature, grammar=grammar,
                    force_single=force_single, prompt=prompt)
        return {"ok": True, "text": _decision_json()}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    decision = dc.decide("how much is a train ticket", ON)
    assert decision["action"] == "research"
    assert decision["args"] == {"query": "weather in Mandeville"}
    assert decision["guess"] is True
    assert decision["shortlist"] == ["research"]
    assert seen["temperature"] == 0
    assert seen["grammar"] == dc.DECISION_GRAMMAR
    assert seen["max_tokens"] == dc.DECISION_MAX_TOKENS
    assert "reply" in seen["prompt"]
    assert "TRY" in seen["prompt"] or "try your best guess" in seen["prompt"]


def test_decide_plain_reply_branch_and_no_call_for_chat(monkeypatch):
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True,
                "text": _decision_json(action="reply", args={},
                                       guess=False)}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    # A greeting shortlists nothing: no brain call at all.
    assert dc.decide("hello there", ON)["action"] == "reply"
    assert calls == []
    # A shortlisted turn where the brain picks reply: still reply.
    assert dc.decide("how much is a train ticket", ON)["action"] == \
        "reply"
    assert len(calls) == 1


def test_decide_bare_current_events_skip_brain(monkeypatch):
    # Deep test, Nov 21, live 3B: \"what's the news today\",
    # \"what's the weather right now\", \"what is happening in the
    # world\", \"what is the latest news about the weather\" ALL
    # shortlist [research] under v3 and ALL come back \"reply\"
    # from the brain — the same bias the bare \"what happened\"
    # rule was built for. A bare current-events question goes
    # straight to research; the brain is never asked, so it
    # cannot override a correct shortlist with a stale reply.
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True,
                "text": _decision_json(action="reply", args={},
                                       guess=False)}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    # A weather ask keeps the door's query (place + day); the other
    # bare phrasings use the turn itself.
    for text, query in (("what's the news today",
                         "what's the news today"),
                        ("what's the weather right now", "weather today"),
                        ("what is happening in the world",
                         "what is happening in the world"),
                        ("what is the latest news about the weather",
                         "what is the latest news about the weather"),
                        ("what happened today", "what happened today")):
        decision = dc.decide(text, ON)
        assert decision["action"] == "research", text
        assert decision["args"] == {"query": query}, text
        assert decision["shortlist"] == ["research"], text
    assert calls == []


def test_decide_current_events_guards_still_call_brain(monkeypatch):
    # The bare-current-events rule must NOT swallow the cases
    # where the brain still has real work: a personal object (it
    # is about the owner's own stuff, and reply is the right
    # call), or a vague location (it asks which town). Each of
    # these still reaches the brain, and the brain's answer
    # stands. A lookup verb that is NOT a weather ask used to
    # be in that list too — it extracts the query — but the
    # Nov 23 B4 lookup-verb fix routes it straight to research
    # instead: the 1B decide brain picks "reply" for lookup
    # verbs, so leaving it to the brain was the defect, not a
    # guard. It no longer reaches the brain at all.
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True,
                "text": _decision_json(action="reply", args={},
                                       guess=False)}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    assert dc.decide("search for the best fence paint", ON)["action"] == \
        "research"
    assert dc.decide("what happened to my keys", ON)["action"] == "reply"
    assert dc.decide("what is the news about my friend", ON)["action"] \
        == "reply"
    assert dc.decide("what is the weather like there", ON)["action"] == \
        "reply"
    assert len(calls) == 3


def test_decide_indirect_musing_is_reply_without_brain(monkeypatch):
    # D14 (Phase 2 live, Nov 21): "I wonder about the weather"
    # ran a web search for those literal words — the 1B decide
    # brain (v2) fires the "question about something current →
    # research" rule on "the weather", and v2 lacks v3's
    # "I was thinking about the weather → reply" example. The
    # direct-only rule says an indirect wonder/wish/musing is
    # chat, never a lookup — so it goes straight to reply and
    # the brain is never asked, so it cannot override the rule.
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True,
                "text": _decision_json(action="research",
                                       args={"query": "the weather"},
                                       guess=False)}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    for text in ("I wonder about the weather",
                 "I wonder if it will rain tomorrow",
                 "I wonder whether the shop is open",
                 "I wish I could do this work but I'm too sleepy",
                 "I was thinking about the weather earlier",
                 "I've been thinking about the garden"):
        decision = dc.decide(text, ON)
        assert decision["action"] == "reply", text
    assert calls == []


def test_decide_indirect_musing_guard_does_not_swallow_questions(monkeypatch):
    # The guard must NOT swallow a real question: an embedded
    # WH-question ("I wonder what the weather is") is a question,
    # so it still goes to research (here via the bare-current-
    # events rule, which fires on "weather"); a direct question
    # with a lookup verb ("search for the best fence paint")
    # reaches research too — since the Nov 23 B4 lookup-verb
    # fix, via the deterministic rule, not via the brain.
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True,
                "text": _decision_json(action="research",
                                       args={"query": "the weather"},
                                       guess=False)}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    assert dc.decide("I wonder what the weather is", ON)["action"] == \
        "research"
    assert dc.decide("search for the best fence paint", ON)["action"] == \
        "research"
    assert len(calls) == 0


def test_decide_failure_is_a_plain_reply(monkeypatch):
    def failing(*a, **k):
        return {"ok": False, "error": "no brain loaded"}

    monkeypatch.setattr(dc._brain, "generate", failing)
    assert dc.decide("how much is a train ticket", ON)["action"] == \
        "reply"
    monkeypatch.setattr(dc._brain, "generate",
                        lambda *a, **k: {"ok": True, "text": "not json"})
    assert dc.decide("how much is a train ticket", ON)["action"] == \
        "reply"
    monkeypatch.setattr(
        dc._brain, "generate",
        lambda *a, **k: {"ok": True,
                         "text": _decision_json(action="nuke")})
    assert dc.decide("how much is a train ticket", ON)["action"] == \
        "reply"


def test_decide_ask_sets_pending(monkeypatch):
    monkeypatch.setattr(
        dc._brain, "generate",
        lambda *a, **k: {"ok": True, "text": _decision_json(
            action="ask", args={"question": "Which town?"},
            guess=False)})
    pending_calls = []
    monkeypatch.setattr(
        dc._dialogue_state, "set_pending",
        lambda kind, question, canonical, heard="": pending_calls.append(
            (kind, question, canonical)))
    decision = dc.decide("what is the weather like there", ON)
    assert decision["action"] == "ask"
    assert pending_calls == [("intent", "Which town?",
                              "what is the weather like there")]


# --- Execute: validation -----------------------------------------------


def test_execute_records_the_action_in_the_ledger(tmp_path):
    # V40.10: the do-channel writer — one ledger entry per
    # executed action, so the already-did-it door can match a
    # repeat of the same ask later. The file action reads a
    # local file, no brain or network needed.
    from tools import action_ledger as ledger_mod
    (tmp_path / "note.txt").write_text("the moon is bright tonight",
                                       encoding="utf-8")
    result = dc.execute("file", {"path": "note.txt"}, ON,
                        shortlist=["file"], base=tmp_path,
                        asked="read note.txt")
    assert result["ok"] is True
    rows = ledger_mod.load(base=tmp_path)
    assert len(rows) == 1
    assert rows[0]["action"] == "file"
    assert rows[0]["outcome"] == "ok"
    assert "moon is bright" in (rows[0].get("did") or "")
    assert rows[0]["context"] == "read note.txt"


def test_execute_refuses_unshortlisted_action():
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["recall"])
    assert result["ok"] is False
    assert "shortlist" in (result["error"] or "")


def test_execute_refuses_switched_off_action_naming_the_switch():
    # V37, no canned replies: the refusal is the brain's own
    # words about the facts — the switch named, "off", the
    # remedy — fresh every time, never the fixed sentence.
    first = dc.execute("research", {"query": "weather"},
                       {"master": True,
                        "network": False},
                       shortlist=["research"],
                       generate_fn=lambda *a, **k: {
                           "ok": True,
                           "text": "Network tools is off right "
                                   "now, so I can't search the "
                                   "web — turn it on in Switches "
                                   "and I'll look it up."})
    second = dc.execute("research", {"query": "weather"},
                        {"master": True,
                         "network": False},
                        shortlist=["research"],
                        generate_fn=lambda *a, **k: {
                            "ok": True,
                            "text": "I can't look that up at the "
                                    "moment because the Network "
                                    "tools switch is off — flip it "
                                    "on and ask me again."})
    for result in (first, second):
        assert result["ok"] is False
        assert result["refusal"] is not None
        assert "Network tools" in result["refusal"]
        assert "off" in result["refusal"].lower()
    assert first["refusal"] != second["refusal"]
    canned = ("The Network tools switch is off right now, so I "
              "cannot do that.")
    assert canned not in first["refusal"]
    assert canned not in second["refusal"]


def test_execute_refusal_falls_back_when_no_brain():
    # The brain genuinely unavailable is the one place the
    # plain V35 sentence is still used: a last resort.
    result = dc.execute("research", {"query": "weather"},
                        {"master": True,
                         "network": False},
                        shortlist=["research"],
                        generate_fn=lambda *a, **k: {
                            "ok": False, "error": "no brain"})
    assert result["ok"] is False
    assert result["refusal"] is not None
    assert "Network tools" in result["refusal"]
    assert "Turn it on" in result["refusal"]


def test_execute_plan_goes_elsewhere():
    result = dc.execute("plan", {"task": "tidy the desk"}, ON,
                        shortlist=["plan"])
    assert result["ok"] is False
    assert "draft_and_run" in (result["error"] or "")


# --- Execute: observations ---------------------------------------------


def test_execute_research_returns_observation(monkeypatch, tmp_path):
    from tools import research as researchmod
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **k: {"ok": True, "query": q, "source": "test",
                   "date": "2026-11-17", "note": "",
                   "results": [{"title": "Sunny", "url": "http://x/",
                                "snippet": "Sunny in Mandeville",
                                "source": "test",
                                "date": "2026-11-17"}]})
    monkeypatch.setattr(
        researchmod, "fetch",
        lambda url, **k: {"ok": True, "title": "Sunny", "url": url,
                     "text": "Tomorrow looks sunny in Mandeville with a high near 70.",
                     "fetched_date": "2026-11-17", "source": "test",
                     "truncated": False, "trust": "unchecked"})
    # base=tmp_path: the run observes into the situation model,
    # and without a base that write lands on the LIVE
    # self/dialogue_state.json (D8 hygiene, Nov 21).
    result = dc.execute("research", {"query": "weather in Mandeville"},
                        ON, shortlist=["research"], base=str(tmp_path))
    assert result["ok"] is True
    assert "Sunny in Mandeville" in result["observation"]
    assert "Tomorrow looks sunny" in result["observation"]


def test_execute_recall_returns_memory_lines(monkeypatch, tmp_path):
    from tools import forever_memory as fm
    monkeypatch.setattr(
        fm, "retrieve",
        lambda store, query, **k: [{"row": {"id": "r1"}, "score": 1.0}])
    monkeypatch.setattr(fm, "memory_block_line",
                        lambda row: "You like the fence blue.")
    result = dc.execute("recall", {"query": "fence colour"}, ON,
                        shortlist=["recall"], store={},
                        base=str(tmp_path))
    assert result["ok"] is True
    assert "You like the fence blue." in result["observation"]


def test_execute_recall_nothing_found_says_so(monkeypatch, tmp_path):
    from tools import forever_memory as fm
    monkeypatch.setattr(fm, "retrieve",
                        lambda store, query, **k: [])
    result = dc.execute("recall", {"query": "nothing at all"}, ON,
                        shortlist=["recall"], store={},
                        base=str(tmp_path))
    assert result["ok"] is True
    assert "Nothing in memory" in result["observation"]


def test_execute_file_read_inside_tree_and_refusals(tmp_path):
    good = tmp_path / "notes.txt"
    good.write_text("The fence is blue.\n", encoding="utf-8")
    result = dc.execute("file", {"path": "notes.txt"}, ON,
                        shortlist=["file"], base=str(tmp_path))
    assert result["ok"] is True
    assert "The fence is blue." in result["observation"]
    outside = dc.execute("file", {"path": "../secret.txt"}, ON,
                         shortlist=["file"], base=str(tmp_path))
    assert outside["ok"] is False
    secret = dc.execute("file", {"path": "self/switches.json"}, ON,
                        shortlist=["file"], base=str(tmp_path))
    assert secret["ok"] is False
    missing = dc.execute("file", {"path": "nope.txt"}, ON,
                         shortlist=["file"], base=str(tmp_path))
    assert missing["ok"] is False


def test_execute_ground_lists_screen(monkeypatch, tmp_path):
    from tools import grounding as groundmod
    monkeypatch.setattr(
        groundmod, "ground",
        lambda **k: {"ok": True, "elements": [], "screenshot": "",
                     "detector": "test", "error": ""})
    monkeypatch.setattr(groundmod, "format_list",
                        lambda built: "1. [button] OK")
    result = dc.execute("ground", {}, ON, shortlist=["ground"],
                        base=str(tmp_path))
    assert result["ok"] is True
    assert "1. [button] OK" in result["observation"]


def test_execute_workbench_runs_script(monkeypatch, tmp_path):
    from tools import workbench as wbmod
    monkeypatch.setattr(wbmod, "parse_script_ref",
                        lambda text: ("workbench/sort.py", []))
    monkeypatch.setattr(
        wbmod, "run_chat_script",
        lambda ref, **k: {"command": ["sandbox", ref], "returncode": 0,
                          "stdout": "sorted\n", "stderr": ""})
    monkeypatch.setattr(wbmod, "format_run_result",
                        lambda result, ref: "Ran %s: sorted" % ref)
    result = dc.execute("workbench", {"script": "workbench/sort.py"},
                        ON, shortlist=["workbench"], base=str(tmp_path))
    assert result["ok"] is True
    assert "sorted" in result["observation"]


# --- Execute: bigger brain ---------------------------------------------


def test_bigger_brain_overrides_a_guess(monkeypatch, tmp_path):
    from tools import research as researchmod
    from tools import forever_memory as fm
    monkeypatch.setattr(
        fm, "retrieve",
        lambda store, query, **k: [{"row": {"id": "r1"}, "score": 1.0}])
    monkeypatch.setattr(fm, "memory_block_line",
                        lambda row: "You like the fence blue.")
    monkeypatch.setattr(
        researchmod, "search",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")))

    class _PB:
        @staticmethod
        def decide_with_bigger_brain(prompt, switches, models_dir):
            return {"ok": True,
                    "text": _decision_json(action="recall",
                                           args={"query": "fence"},
                                           guess=False),
                    "error": "", "decider": "8B"}

    monkeypatch.setattr(dc, "_parallel_brains", _PB())
    decision = {"action": "research", "args": {"query": "weather"},
                "guess": True, "shortlist": ["research", "recall"]}
    result = dc.execute("research", {"query": "weather"}, ON,
                        decision=decision, decision_prompt="pick one",
                        shortlist=["research", "recall"], store={},
                        base=str(tmp_path))
    assert result["ok"] is True
    assert result["action"] == "recall"
    assert result["via_bigger_brain"] is True
    assert "fence blue" in result["observation"]


def test_bigger_brain_failure_falls_back_to_try(monkeypatch, tmp_path):
    from tools import research as researchmod
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **k: {"ok": True, "query": q, "source": "test",
                   "date": "2026-11-17", "note": "", "results": []})
    monkeypatch.setattr(researchmod, "fetch",
                        lambda url, **k: {"ok": False, "error": "nope"})

    class _PB:
        @staticmethod
        def decide_with_bigger_brain(prompt, switches, models_dir):
            return {"ok": False, "text": "", "error": "8B not loaded",
                    "decider": "8B"}

    monkeypatch.setattr(dc, "_parallel_brains", _PB())
    decision = {"action": "research", "args": {"query": "weather"},
                "guess": True, "shortlist": ["research"]}
    result = dc.execute("research", {"query": "weather"}, ON,
                        decision=decision, decision_prompt="pick one",
                        shortlist=["research"], base=str(tmp_path))
    assert result["ok"] is True
    assert result["action"] == "research"
    assert result["via_bigger_brain"] is False


# --- Plans ---------------------------------------------------------------


def test_run_plan_uses_draft_and_run(monkeypatch):
    class _SE:
        @staticmethod
        def draft_and_run(task_text, switches, models_dir):
            return ({"id": "j1"}, "Planned it and did it.", None)

    monkeypatch.setattr(dc, "_steps_engine", _SE())
    assert dc.run_plan("tidy the desk", ON) == "Planned it and did it."


def test_run_plan_error_is_plain(monkeypatch):
    class _SE:
        @staticmethod
        def draft_and_run(task_text, switches, models_dir):
            return (None, "", "I could not draft a plan (no brain).")

    monkeypatch.setattr(dc, "_steps_engine", _SE())
    assert "no brain" in dc.run_plan("tidy the desk", ON)


def test_run_plan_falls_back_to_draft_approve_run(monkeypatch):
    seen = {}

    class _SE:
        @staticmethod
        def draft_plan(task_text, switches=None, models_dir=None):
            seen["drafted"] = task_text
            return ({"id": "j2", "task_text": task_text}, None)

        @staticmethod
        def approve_plan(job):
            seen["approved"] = job["id"]
            job["status"] = "running"
            return (job, None)

        @staticmethod
        def run_job(job, switches=None):
            seen["ran"] = job["id"]
            return {"ok": True, "lines": ["Did step one.", "Done."]}

    monkeypatch.setattr(dc, "_steps_engine", _SE())
    assert dc.run_plan("tidy the desk", ON) == "Did step one.\nDone."
    assert seen == {"drafted": "tidy the desk", "approved": "j2",
                    "ran": "j2"}


# --- Observation stash ---------------------------------------------------


def test_verify_runs_after_action_and_lessons_shown_before(
        _stub_guide, monkeypatch, tmp_path):
    guide, corr = _stub_guide
    from tools import research as researchmod
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **k: {"ok": True, "query": q, "source": "test",
                   "date": "2026-11-17", "note": "", "results": []})
    result = dc.execute("research", {"query": "weather in Mandeville"},
                        ON, shortlist=["research"], base=str(tmp_path))
    assert result["ok"] is True
    # Lessons are shown back before the run...
    assert corr.shown == ["research"]
    # ...and the finished action is checked after it.
    assert len(guide.verified) == 1
    kind, asked, outcome = guide.verified[0]
    assert kind == "do_channel:research"
    assert asked == "weather in Mandeville"
    assert outcome["ok"] is True
    assert outcome["empty"] is False
    assert result["verification"]["verified"] is True
    assert result["lessons"] == ""


def test_lessons_prepended_to_observation(_stub_guide, monkeypatch,
                                          tmp_path):
    guide, corr = _stub_guide
    monkeypatch.setattr(
        corr, "show_back_action",
        lambda action, base=None: "Check the date on the page.")
    from tools import research as researchmod
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **k: {"ok": True, "query": q, "source": "test",
                   "date": "2026-11-17", "note": "",
                   "results": [{"title": "Sunny", "url": "http://x/",
                                "snippet": "Sunny in Mandeville",
                                "source": "test",
                                "date": "2026-11-17"}]})
    monkeypatch.setattr(
        researchmod, "fetch",
        lambda url, **k: {"ok": False, "error": "nope"})
    result = dc.execute("research", {"query": "weather in Mandeville"},
                        ON, shortlist=["research"], base=str(tmp_path))
    assert result["lessons"] == "Check the date on the page."
    assert result["observation"].startswith(
        "Lesson from last time:\nCheck the date on the page.\n\n")
    assert "Sunny in Mandeville" in result["observation"]
    # The check still ran, after the run.
    assert len(guide.verified) == 1


def test_verify_skipped_when_nothing_ran(_stub_guide):
    guide, corr = _stub_guide
    # The refusal is brain-reasoned (V37): with generate_fn=None
    # it would call the REAL brain — with the 8B now on disk that
    # loads a 5 GB server (D8, found Nov 21). The stub below
    # stands in for a brain that cannot answer, so the refusal
    # falls back to the plain sentence; the test's point is only
    # that nothing was verified when nothing ran.
    result = dc.execute("research", {"query": "weather"},
                        {"master": True,
                         "network": False},
                        shortlist=["research"],
                        generate_fn=lambda *a, **k: {
                            "ok": False, "error": "no brain"})
    assert result["refusal"] is not None
    assert corr.shown == []
    assert guide.verified == []
    assert result["verification"] is None


def test_verify_asked_uses_the_turn_text(_stub_guide, monkeypatch,
                                         tmp_path):
    guide, _corr = _stub_guide
    from tools import research as researchmod
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **k: {"ok": True, "query": q, "source": "test",
                   "date": "2026-11-17", "note": "", "results": []})
    dc.execute("research", {"query": "weather"}, ON,
               shortlist=["research"],
               asked="look up the weather tomorrow",
               base=str(tmp_path))
    assert guide.verified[0][1] == "look up the weather tomorrow"


def test_verify_failure_signal_reaches_the_guide(
        _stub_guide, monkeypatch, tmp_path):
    guide, _corr = _stub_guide
    from tools import research as researchmod
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **k: {"ok": False, "error": "network down",
                   "results": []})
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["research"], base=str(tmp_path))
    assert result["ok"] is False
    kind, _asked, outcome = guide.verified[0]
    assert kind == "do_channel:research"
    assert outcome["ok"] is False
    assert "network down" in outcome["error"]


def test_real_lesson_round_trip(tmp_path, monkeypatch):
    """A failed research writes a real lesson under a tmp base,
    and the next run of the same action shows it back."""
    from tools import research as researchmod
    from tools import self_guide as real_guide
    from tools import corrections as real_corr
    monkeypatch.setattr(dc, "_self_guide", real_guide)
    monkeypatch.setattr(dc, "_corrections", real_corr)
    base = str(tmp_path)
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **k: {"ok": False, "error": "network down",
                   "results": []})
    failed = dc.execute("research", {"query": "weather in Mandeville"},
                        ON, shortlist=["research"], base=base)
    assert failed["ok"] is False
    assert failed["verification"]["failed"] is True
    assert failed["verification"]["lesson"]
    stored = (tmp_path / "self" /
              "procedure_corrections.json").read_text(
                  encoding="utf-8")
    assert "research" in stored
    monkeypatch.setattr(
        researchmod, "search",
        lambda q, **k: {"ok": True, "query": q, "source": "test",
                   "date": "2026-11-17", "note": "",
                   "results": [{"title": "Sunny", "url": "http://x/",
                                "snippet": "Sunny in Mandeville",
                                "source": "test",
                                "date": "2026-11-17"}]})
    monkeypatch.setattr(
        researchmod, "fetch",
        lambda url, **k: {"ok": False, "error": "nope"})
    rerun = dc.execute("research", {"query": "weather in Mandeville"},
                       ON, shortlist=["research"], base=base)
    assert rerun["ok"] is True
    assert rerun["lessons"] != ""
    assert rerun["observation"].startswith("Lesson from last time:")
    assert "Sunny in Mandeville" in rerun["observation"]
    assert rerun["verification"]["verified"] is True


def test_main_hook_passes_turn_text_as_asked(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        dc, "decide",
        lambda text, switches, models_dir=None: {
            "action": "research", "args": {"query": "weather"},
            "guess": False, "shortlist": ["research"],
            "decision_prompt": "pick one"})

    def fake_execute(*a, **k):
        seen.update(k)
        return {"ok": True, "action": "research",
                "observation": "Sunny tomorrow.", "refusal": None,
                "error": None, "via_bigger_brain": False,
                "lessons": "", "verification": None}

    monkeypatch.setattr(dc, "execute", fake_execute)
    store, people, profile = _inner_store()
    mainmod._handle_command_turn_inner(
        "zibble the weather fence", store, people, profile,
        "2026-11-17", dict(ON), speaker="owner")
    assert seen.get("asked") == "zibble the weather fence"


def test_stash_is_keyed_by_turn_text():
    dc.stash_observation("look up the weather", "Sunny tomorrow.")
    assert dc.take_observation("look up the weather") == \
        "Sunny tomorrow."
    assert dc.take_observation("look up the weather") is None
    dc.stash_observation("look up the weather", "Sunny tomorrow.")
    assert dc.take_observation("something else") is None
    # A mismatched take drops the stash — never a later turn's.
    assert dc.take_observation("look up the weather") is None


# --- main.py hook --------------------------------------------------------


def _inner_store():
    from tools import forever_memory as fm
    return fm.empty_store(), fm.empty_people(), fm.empty_profile()


def test_main_hook_stashes_observation_for_talk_reply(monkeypatch):
    monkeypatch.setattr(
        dc, "decide",
        lambda text, switches, models_dir=None: {
            "action": "research", "args": {"query": "weather"},
            "guess": True, "shortlist": ["research"],
            "decision_prompt": "pick one"})
    monkeypatch.setattr(
        dc, "execute",
        lambda *a, **k: {"ok": True, "action": "research",
                         "observation": "Sunny tomorrow.",
                         "refusal": None, "error": None,
                         "via_bigger_brain": False})
    store, people, profile = _inner_store()
    reply = mainmod._handle_command_turn_inner(
        "zibble the weather fence", store, people, profile,
        "2026-11-17", dict(ON), speaker="owner")
    # No reply yet: the observation rides into the talk reply.
    assert reply is None
    assert dc.take_observation("zibble the weather fence") == \
        "Sunny tomorrow."


def test_main_hook_refusal_is_the_reply(monkeypatch):
    monkeypatch.setattr(
        dc, "decide",
        lambda text, switches, models_dir=None: {
            "action": "research", "args": {"query": "weather"},
            "guess": False, "shortlist": ["research"],
            "decision_prompt": "pick one"})
    monkeypatch.setattr(
        dc, "execute",
        lambda *a, **k: {"ok": False, "action": "research",
                         "observation": "", "refusal": "The Network "
                         "tools switch is off right now, so I cannot "
                         "do that. Turn it on if you want me to use it.",
                         "error": None, "via_bigger_brain": False})
    store, people, profile = _inner_store()
    reply = mainmod._handle_command_turn_inner(
        "zibble the weather fence", store, people, profile,
        "2026-11-17", dict(ON), speaker="owner")
    assert reply is not None
    assert "Network tools" in reply
    assert "Turn it on" in reply


def test_main_hook_plan_returns_plan_reply(monkeypatch):
    monkeypatch.setattr(
        dc, "decide",
        lambda text, switches, models_dir=None: {
            "action": "plan", "args": {"task": "tidy the desk"},
            "guess": True, "shortlist": ["plan"],
            "decision_prompt": "pick one"})
    monkeypatch.setattr(dc, "run_plan",
                        lambda *a, **k: "Planned it and did it.")
    store, people, profile = _inner_store()
    reply = mainmod._handle_command_turn_inner(
        "zibble wobble fence", store, people, profile,
        "2026-11-17", dict(ON), speaker="owner")
    assert reply == "Planned it and did it."


def test_main_hook_guest_never_drives(monkeypatch):
    calls = []
    monkeypatch.setattr(
        dc, "decide",
        lambda *a, **k: calls.append(1) or {"action": "reply",
                                           "args": {}, "guess": False,
                                           "shortlist": [],
                                           "decision_prompt": ""})
    store, people, profile = _inner_store()
    reply = mainmod._handle_command_turn_inner(
        "zibble the weather fence", store, people, profile,
        "2026-11-17", dict(ON), speaker="Violet")
    assert reply is None
    assert calls == []


# --- Loadability guard (V36) -------------------------------------------

_REAL_LOADABLE = dc._decision_brain_loadable


@pytest.fixture(autouse=True)
def _loadable_decision(monkeypatch):
    """The guard is stubbed loadable by default: the decide tests
    prove the decision, not the machine's free RAM — ambient RAM
    under parallel runs would make them flaky. The guard tests
    below restore the real guard."""
    monkeypatch.setattr(dc, "_decision_brain_loadable",
                        lambda models_dir=None: True)


def test_decide_routes_smallest_first(tmp_path):
    from tools import brain as brainmod
    models = tmp_path / "models"
    models.mkdir()
    # Fake GGUFs, not symlinks to the real brains: the routing
    # logic is what is under test, and the shipped tree has no
    # brain files on disk (near-zero goal, Nov 21).
    for name in ("Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                 "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
                 "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"):
        make_fake_gguf(models / name, FAKE_SIZES[name])
    routed = brainmod.route("decide", models_dir=models)
    assert routed["model"] == "dolphin-1b"
    assert routed["file"] == "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"


def test_decide_skips_when_no_brain_on_disk(monkeypatch, tmp_path):
    monkeypatch.setattr(dc, "_decision_brain_loadable", _REAL_LOADABLE)
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True, "text": _decision_json()}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    empty = tmp_path / "models"
    empty.mkdir()
    assert dc.decide("how much is a train ticket", ON,
                     models_dir=empty)["action"] == "reply"
    assert calls == []


def test_decide_skips_when_brain_wont_fit(monkeypatch):
    from tools import runner as runnermod
    monkeypatch.setattr(dc, "_decision_brain_loadable", _REAL_LOADABLE)
    monkeypatch.setattr(runnermod, "free_ram_gb", lambda: 0.1)
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True, "text": _decision_json()}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    assert dc.decide("how much is a train ticket", ON)["action"] == \
        "reply"
    assert calls == []


def test_decide_proceeds_when_brain_fits(monkeypatch, tmp_path):
    from tools import runner as runnermod
    monkeypatch.setattr(dc, "_decision_brain_loadable", _REAL_LOADABLE)
    monkeypatch.setattr(runnermod, "free_ram_gb", lambda: 8.0)

    def fake_generate(*a, **k):
        return {"ok": True, "text": _decision_json()}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    # A fake 1B on disk (not the real brain): the guard measures
    # the routed file, and the shipped tree has no brain files
    # (near-zero goal, Nov 21).
    models = tmp_path / "models"
    models.mkdir()
    make_fake_gguf(models / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                   FAKE_SIZES["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
    decision = dc.decide("how much is a train ticket", ON,
                         models_dir=models)
    assert decision["action"] == "research"


def test_decide_proceeds_when_free_ram_unknown(monkeypatch, tmp_path):
    from tools import runner as runnermod
    monkeypatch.setattr(dc, "_decision_brain_loadable", _REAL_LOADABLE)
    monkeypatch.setattr(runnermod, "free_ram_gb", lambda: None)

    def fake_generate(*a, **k):
        return {"ok": True, "text": _decision_json()}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    models = tmp_path / "models"
    models.mkdir()
    make_fake_gguf(models / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                   FAKE_SIZES["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
    decision = dc.decide("how much is a train ticket", ON,
                         models_dir=models)
    assert decision["action"] == "research"


def test_decide_proceeds_when_routing_fails(monkeypatch):
    monkeypatch.setattr(dc, "_decision_brain_loadable", _REAL_LOADABLE)
    monkeypatch.setattr(dc._brain, "route",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("scan broke")))

    def fake_generate(*a, **k):
        return {"ok": True, "text": _decision_json()}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    decision = dc.decide("how much is a train ticket", ON)
    assert decision["action"] == "research"


def test_registry_agrees_with_capabilities_summary():
    """Cross-check (V36 integration): the do-channel registry and
    the capabilities summary read the same switched-on set. For
    every registry action, its switch's label is in the summary's
    switches-on list exactly when that switch is on — so the
    brain's "what can you do" answer and its do-decisions can
    never disagree about what is available."""
    from tools import capabilities as capmod
    switches = dict(ON)
    switches.update({"network": True, "memory_recall": False,
                     "ask_my_files": True, "screen": False,
                     "workbench": True, "automation": False})
    summary = capmod.build_capabilities_summary(switches)
    labels = {e["key"]: e["label"]
              for e in capmod._switch_entries()}
    on_segment = summary.split("switches on): ", 1)[1].split(".", 1)[0]
    on_labels = [label.strip() for label in on_segment.split(";")]
    for action in dc.DIRECT_ACTIONS:
        label = labels[action["switch"]]
        if switches[action["switch"]]:
            assert label in on_labels, action["name"]
        else:
            assert label not in on_labels, action["name"]


# --- The day door ------------------------------------------------------


_DAY_WORDINGS = (
    "I left a file of tasks on the desktop labeled tasks — "
    "open it and handle everything on it",
    "take control of my PC and handle all my work for the day",
    "do everything on my tasks file",
    "go through the stuff on my desktop tasks file and get it done",
    "handle my day for me",
)


def test_decide_day_intent_routes_to_day_without_brain(monkeypatch):
    # A day ask, however she phrases it, is a "day" decision —
    # deterministic, no brain call, never a guess. All five
    # golden wordings land on the same door.
    calls = []

    def fake_generate(*a, **k):
        calls.append(1)
        return {"ok": True, "text": _decision_json()}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    for wording in _DAY_WORDINGS:
        decision = dc.decide(wording, ON)
        assert decision["action"] == "day", wording
        assert decision["guess"] is False
    assert calls == []


def test_decide_non_day_turn_is_not_day(monkeypatch):
    monkeypatch.setattr(
        dc._brain, "generate",
        lambda *a, **k: {"ok": True, "text": _decision_json()})
    decision = dc.decide("how much is a train ticket", ON)
    assert decision["action"] == "research"


def test_draft_routes_smallest_first(tmp_path):
    # V36 day door: plan drafting (first draft + re-plans) runs
    # on the smallest brain on disk, like the decision — the 8B
    # first thrashed a small machine just to draft steps.
    from tools import brain as brainmod
    models = tmp_path / "models"
    models.mkdir()
    for name in ("Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                 "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
                 "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"):
        make_fake_gguf(models / name, FAKE_SIZES[name])
    routed = brainmod.route("draft", models_dir=models)
    assert routed["model"] == "dolphin-1b"
    assert routed["file"] == "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"


def test_execute_day_goes_elsewhere():
    result = dc.execute("day", {"task": "handle my day"}, ON,
                        shortlist=["day"])
    assert result["ok"] is False
    assert "run_day" in (result["error"] or "")


def _day_tree(tmp_path, items="Sort the photos\nBuy milk\nCall mum\n"):
    root = tmp_path / "tree"
    desk = root / "desktop"
    desk.mkdir(parents=True)
    (desk / "tasks.txt").write_text(items, encoding="utf-8")
    (root / "self").mkdir(parents=True)
    return root


def _fake_draft_and_run(monkeypatch):
    # Every safe item drafts and runs clean, one plan job.
    from tools import steps_engine as engmod
    ran = []

    def fake(task_text, switches=None, project="plan",
             models_dir=None, draft_fn=None, executor=None,
             verify_fn=None, jobs_dir=None, runs_dir=None,
             projects_dir=None, today=None, max_replans=None,
             min_steps=None):
        ran.append((task_text, max_replans, min_steps))
        job = {"status": "done", "id": "plan-test",
               "report_path": "runs/tasks-2026-11-14.md"}
        return job, "Plan for %r ran clean." % task_text, None

    monkeypatch.setattr(engmod, "draft_and_run", fake)
    return ran


def test_run_day_reads_file_and_reports(monkeypatch, tmp_path):
    root = _day_tree(tmp_path)
    ran = _fake_draft_and_run(monkeypatch)
    reply = dc.run_day("handle my day for me", ON, base=str(root),
                       today="2026-11-14")
    assert reply.startswith("Your day —")
    assert "Done 1, failed 0, skipped 0, needs you 2." in reply
    assert "Sort the photos" in reply
    # The safe item ran once, with one re-plan per item and a
    # one-step plan allowed (min_steps=1 — a one-step item
    # drafts a one-step plan, never padded filler).
    assert ran == [("Sort the photos", 1, 1)]
    # The day-state file is on disk under the tree, and the
    # letter for the waiting items is written for her return.
    state_path = (root / "self" / "day_states"
                  / "day-2026-11-14.json")
    assert state_path.is_file()
    import json as _json
    state = _json.loads(state_path.read_text(encoding="utf-8"))
    assert state["letter_path"]
    assert state["items"][0]["status"] == "done"
    assert state["items"][0]["proof"]


def test_run_day_no_file_says_so(tmp_path):
    root = tmp_path / "tree"
    (root / "desktop").mkdir(parents=True)
    reply = dc.run_day("handle my day for me", ON, base=str(root),
                       today="2026-11-14")
    assert "could not find" in reply.lower()
    assert "tasks" in reply


def test_run_day_automation_off_refuses_naming_switch(tmp_path):
    root = _day_tree(tmp_path)
    off = dict(ON, automation=False)
    # The brain is stubbed here, not the real one: the refusal
    # is brain-reasoned (V37), and with generate_fn=None it
    # would call the REAL brain — with the 8B now on disk that
    # loads a 5 GB server (Phase 2, Nov 21). The stub's own
    # words still prove the reasoned path: they name the switch
    # and the remedy, and carry the must-mention words.
    reply = dc.run_day("handle my day for me", off, base=str(root),
                       today="2026-11-14",
                       generate_fn=lambda *a, **k: {
                           "ok": True,
                           "text": "The Automation switch is off "
                           "— turn it on in Switches and I'll run "
                           "the day."})
    assert "automation" in reply.lower()
    # The refusal is brain-reasoned (V37): the brain says "turn
    # it on", "turn on the Automation switch", or "turns the
    # Automation switch on" — all tell her to turn it on, so the
    # test accepts the verb ("turn"), not one exact phrasing.
    assert "turn" in reply.lower()


def test_handle_day_turn_non_day_is_none(tmp_path):
    root = _day_tree(tmp_path)
    assert dc.handle_day_turn("hello there", ON, base=str(root)) \
        is None
    assert dc.handle_day_turn("what is the weather", ON,
                              base=str(root)) is None

# --- ReAct loop (Nov 21, deeper understanding, direction 2) -----------
# plan → act → observe → reconsider, inside execute(): a failed or
# empty step is observed into the situation model and re-planned
# (reasoning brain first, decide slot fallback), at most
# MAX_REACT_STEPS tries; a re-plan that would run a side-effect
# action, or that picks "ask", stops and asks the owner instead
# of running. Stubbed runners and a stubbed brain throughout —
# no servers, no models.


class _FakeLoopBrain:
    """Stand-in brain for the re-plan: route() says a model is
    there; generate() pops one queued decision per call (or a
    fixed failure), recording the tasks it was asked for."""

    def __init__(self, decisions):
        self.queue = list(decisions)
        self.tasks = []

    def route(self, task, models_dir=None):
        return {"model": "fake", "tier": "small", "on_disk": {}}

    def generate(self, task, prompt, **kw):
        self.tasks.append(task)
        if not self.queue:
            return {"ok": False, "error": "no brain"}
        text = self.queue.pop(0)
        if text is None:
            return {"ok": False, "error": "no brain"}
        return {"ok": True, "text": text}


def _loop_runner(monkeypatch, outcomes):
    """Stub _RUNNERS entries from {action: outcome-or-list}."""
    for name, outcome in outcomes.items():
        queue = list(outcome) if isinstance(outcome, list) else [outcome]

        def _run(args, ctx, _q=queue):
            item = _q.pop(0) if len(_q) > 1 else _q[0]
            return dict(item)

        monkeypatch.setitem(dc._RUNNERS, name, _run)


def test_react_success_first_step_records_observation(monkeypatch,
                                                      tmp_path):
    _loop_runner(monkeypatch, {
        "research": {"ok": True, "observation": "Sunny tomorrow.",
                     "error": None}})
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["research"], asked="weather today",
                        base=str(tmp_path))
    assert result["ok"] is True
    assert "Sunny tomorrow." in result["observation"]
    assert len(result["steps"]) == 1
    assert result["steps"][0]["action"] == "research"
    assert result["question"] is None
    from tools import dialogue_state as _ds
    sit = _ds.situation(base=str(tmp_path))
    assert "research" in sit["just_happened"].lower()
    assert "weather today" in sit["what"]


def test_react_failure_replans_to_second_action(monkeypatch, tmp_path):
    _loop_runner(monkeypatch, {
        "research": {"ok": False, "observation": "",
                     "error": "I could not look that up."},
        "recall": {"ok": True, "observation": "You said it rains.",
                   "error": None}})
    brain = _FakeLoopBrain(
        [_decision_json("recall", {"query": "weather"})])
    monkeypatch.setattr(dc, "_brain", brain)
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["research", "recall"],
                        asked="weather today", base=str(tmp_path))
    assert result["ok"] is True
    assert "You said it rains." in result["observation"]
    assert [s["action"] for s in result["steps"]] == [
        "research", "recall"]
    assert result["steps"][0]["ok"] is False


def test_react_replan_picks_reply_stops_plainly(monkeypatch, tmp_path):
    _loop_runner(monkeypatch, {
        "research": {"ok": False, "observation": "",
                     "error": "I could not look that up."}})
    brain = _FakeLoopBrain([_decision_json("reply", {}, guess=False)])
    monkeypatch.setattr(dc, "_brain", brain)
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["research", "recall"],
                        asked="weather today", base=str(tmp_path))
    assert result["ok"] is False
    assert "could not look that up" in (result["error"] or "")
    assert len(result["steps"]) == 1


def test_react_no_brain_means_no_replan(monkeypatch, tmp_path):
    _loop_runner(monkeypatch, {
        "research": {"ok": False, "observation": "",
                     "error": "I could not look that up."}})
    brain = _FakeLoopBrain([None])
    monkeypatch.setattr(dc, "_brain", brain)
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["research", "recall"],
                        asked="weather today", base=str(tmp_path))
    assert result["ok"] is False
    assert len(result["steps"]) == 1


def test_react_same_action_is_never_retried(monkeypatch, tmp_path):
    _loop_runner(monkeypatch, {
        "research": {"ok": False, "observation": "",
                     "error": "I could not look that up."}})
    brain = _FakeLoopBrain(
        [_decision_json("research", {"query": "weather"})])
    monkeypatch.setattr(dc, "_brain", brain)
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["research", "recall"],
                        asked="weather today", base=str(tmp_path))
    assert len(result["steps"]) == 1
    assert result["steps"][0]["action"] == "research"


def test_react_side_effect_replan_asks_without_pending(monkeypatch,
                                                       tmp_path):
    _loop_runner(monkeypatch, {
        "research": {"ok": False, "observation": "",
                     "error": "I could not look that up."},
        "workbench": {"ok": True, "observation": "ran it",
                      "error": None}})
    brain = _FakeLoopBrain(
        [_decision_json("workbench", {"script": "sort.py"})])
    monkeypatch.setattr(dc, "_brain", brain)
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["research", "workbench"],
                        asked="weather today", base=str(tmp_path))
    assert result["action"] == "ask"
    assert "research" in (result["question"] or "")
    assert "workbench" in (result["question"] or "")
    # The workbench never ran, and no pending record was set —
    # the owner answers the question as a fresh turn, so a
    # "yes" cannot loop back into this turn (audit §3 D4).
    assert len(result["steps"]) == 1
    from tools import dialogue_state as _ds
    assert _ds.pending(base=str(tmp_path)) is None


def test_react_replan_ask_returns_the_brains_question(monkeypatch,
                                                      tmp_path):
    _loop_runner(monkeypatch, {
        "research": {"ok": False, "observation": "",
                     "error": "I could not look that up."}})
    brain = _FakeLoopBrain(
        [_decision_json("ask", {"question": "Which town?"})])
    monkeypatch.setattr(dc, "_brain", brain)
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["research", "recall"],
                        asked="weather today", base=str(tmp_path))
    assert result["action"] == "ask"
    assert result["question"] == "Which town?"
    from tools import dialogue_state as _ds
    assert _ds.pending(base=str(tmp_path)) is None


def test_react_step_budget_stops_the_loop(monkeypatch, tmp_path):
    _loop_runner(monkeypatch, {
        "research": {"ok": False, "observation": "",
                     "error": "down"},
        "recall": {"ok": False, "observation": "",
                   "error": "nothing"},
        "file": {"ok": False, "observation": "",
                 "error": "no file"},
        "ground": {"ok": True, "observation": "screen is empty",
                   "error": None}})
    brain = _FakeLoopBrain([
        _decision_json("recall", {"query": "weather"}),
        _decision_json("file", {"path": "notes.txt"}),
        _decision_json("ground", {}),
        _decision_json("ground", {}),
    ])
    monkeypatch.setattr(dc, "_brain", brain)
    result = dc.execute(
        "research", {"query": "weather"}, ON,
        shortlist=["research", "recall", "file", "ground"],
        asked="weather today", base=str(tmp_path))
    assert len(result["steps"]) == dc.MAX_REACT_STEPS == 3
    assert [s["action"] for s in result["steps"]] == [
        "research", "recall", "file"]
    assert result["ok"] is False


def test_react_reasoner_tried_before_decide(monkeypatch, tmp_path):
    _loop_runner(monkeypatch, {
        "research": {"ok": False, "observation": "",
                     "error": "I could not look that up."},
        "recall": {"ok": True, "observation": "You said it rains.",
                   "error": None}})
    brain = _FakeLoopBrain(
        [None, _decision_json("recall", {"query": "weather"})])
    monkeypatch.setattr(dc, "_brain", brain)
    result = dc.execute("research", {"query": "weather"}, ON,
                        shortlist=["research", "recall"],
                        asked="weather today", base=str(tmp_path))
    assert result["ok"] is True
    assert brain.tasks[:2] == ["reason", "decide"]


def test_reasoner_chain_has_verified_4b_fallback():
    files = [f for _k, f, _s, _t in dc._brain.CHAINS["reasoner"]]
    assert "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf" in files
    assert files.index(
        "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf") > files.index(
            "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf")
    assert files.index(
        "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf") < files.index(
            "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf")


def test_reasoner_chain_prefers_uncensored_7b():
    # The verified uncensored R1 7B goes before the stock R1
    # 7B (uncensored first, per the chain's own rule).
    files = [f for _k, f, _s, _t in dc._brain.CHAINS["reasoner"]]
    assert ("DeepSeek-R1-Distill-Qwen-7B-Uncensored.i1-Q4_K_M.gguf"
            in files)
    assert files.index(
        "DeepSeek-R1-Distill-Qwen-7B-Uncensored.i1-Q4_K_M.gguf") < \
        files.index("DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf")


def test_reasoner_routes_to_verified_7b_when_on_disk():
    # The routing picks the uncensored 7B when the file is
    # there (the live models dir, not a fake).
    import os
    models_dir = os.path.expanduser(
        "~/workspace/v22-live-test/models")
    routed = dc._brain.route("reason", models_dir=models_dir)
    assert routed.get("model") == "r1-7b-uncensored"
    assert routed.get("file") == \
        "DeepSeek-R1-Distill-Qwen-7B-Uncensored.i1-Q4_K_M.gguf"
