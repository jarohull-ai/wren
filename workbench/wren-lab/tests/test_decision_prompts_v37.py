"""Tests for the V37 per-tier decision prompts + the narrow
"what happened" rule (tools/do_channel.py).

What is proven here:
  * the decision-prompt variant follows the routed decision
    brain's tier: v3 (match rules + examples, verbatim from
    harness.py:61) for a 3B-or-bigger brain (tier small /
    medium / large), v2 for the 1B (tier phone) and for
    anything unknown (no model, a failed route, no brain at
    all) — v2 is the safe default, and the v2 prompt is
    byte-identical to before (the v3 block is only ever
    added, never reworded);
  * the narrow "what happened" rule sends a BARE current-events
    "what happened" question (shortlist [research]) straight to
    research WITHOUT asking the decision model — both brains
    pick "reply" for it under both prompts (measured live,
    Nov 20) — while any qualifier ("at work", "to me", "to
    my…") falls through to the brain as before. The rule was
    generalised Nov 21 (deep test) to EVERY bare current-events
    phrasing — news, weather, what's happening — so the
    prompt-version tests below use "search X" to reach the
    brain at all: research_query returns None for a bare
    "search X", so the explicit-lookup rule (Nov 23) does
    not fire for it. A bare phrasing bypasses the brain
    entirely, by design, and a lookup verb ("look up ...")
    does the same since the Nov 23 lookup-verb fix;
  * the controls still hold: a greeting and a knowledge how-to
    shortlist nothing and never call the brain.

The 1B file is not loaded here; the brains are stubs. All
file use is in temp dirs. The real switches file, memory
store, and self/ are never touched.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import do_channel as dc  # noqa: E402

ON = {"master": True, "network": True,
      "memory_recall": True, "ask_my_files": True, "screen": True,
      "workbench": True, "automation": True}


@pytest.fixture(autouse=True)
def _no_embedder(monkeypatch):
    """Keyword path by default: fast, deterministic, no server."""
    monkeypatch.setattr(dc, "_embed_shortlist", lambda text: None)


def _decision_json(action="research", args=None, guess=False):
    return json.dumps({"action": action,
                       "args": args if args is not None else
                       {"query": "weather in Mandeville"},
                       "guess": guess})


def _route_for(model, tier):
    return {"task": "decide", "slot": "decide", "model": model,
            "file": "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf"
            if "3b" in model else "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
            "tier": tier, "tier_source": "measured"}


# --- The variant follows the routed tier ------------------------------


def test_variant_1b_phone_is_v2(monkeypatch):
    monkeypatch.setattr(dc._brain, "route",
                        lambda task, models_dir=None: _route_for(
                            "dolphin-1b", "phone"))
    assert dc._decision_prompt_variant() == "v2"


def test_variant_3b_small_is_v3(monkeypatch):
    monkeypatch.setattr(dc._brain, "route",
                        lambda task, models_dir=None: _route_for(
                            "dolphin-3b", "small"))
    assert dc._decision_prompt_variant() == "v3"


def test_variant_8b_medium_is_v3(monkeypatch):
    monkeypatch.setattr(dc._brain, "route",
                        lambda task, models_dir=None: _route_for(
                            "dolphin-8b", "medium"))
    assert dc._decision_prompt_variant() == "v3"


def test_variant_large_is_v3(monkeypatch):
    monkeypatch.setattr(dc._brain, "route",
                        lambda task, models_dir=None: _route_for(
                            "r1-14b", "large"))
    assert dc._decision_prompt_variant() == "v3"


def test_variant_no_model_is_v2(monkeypatch):
    monkeypatch.setattr(dc._brain, "route",
                        lambda task, models_dir=None: {
                            "task": "decide", "slot": "decide",
                            "model": None, "tier": None})
    assert dc._decision_prompt_variant() == "v2"


def test_variant_route_failure_is_v2(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no models dir")

    monkeypatch.setattr(dc._brain, "route", boom)
    assert dc._decision_prompt_variant() == "v2"


def test_variant_no_brain_is_v2(monkeypatch):
    monkeypatch.setattr(dc, "_brain", None)
    assert dc._decision_prompt_variant() == "v2"


def test_variant_asks_the_decide_slot(monkeypatch):
    seen = {}

    def fake_route(task, models_dir=None):
        seen["task"] = task
        return _route_for("dolphin-3b", "small")

    monkeypatch.setattr(dc._brain, "route", fake_route)
    assert dc._decision_prompt_variant() == "v3"
    assert seen["task"] == "decide"


# --- The prompt text ---------------------------------------------------


def test_v2_prompt_has_no_v3_block_and_is_unchanged():
    prompt = dc._decision_prompt("what's the news today", ["research"])
    assert "Match by what the turn ASKS FOR" not in prompt
    assert "Examples:" not in prompt
    assert "what is happening" not in prompt
    # The v2 shape is untouched: action list, TRY rule, JSON close.
    assert "- research:" in prompt
    assert "TRY" in prompt or "try your best guess" in prompt
    assert prompt.rstrip().endswith("Answer with JSON only.")


def test_v2_is_the_default_variant():
    prompt = dc._decision_prompt("what's the news today", ["research"])
    assert "Match by what the turn ASKS FOR" not in prompt


def test_v3_prompt_contains_the_block_verbatim():
    prompt = dc._decision_prompt("what's the news today", ["research"],
                                 variant="v3")
    for line in dc._DECISION_V3_LINES:
        assert line in prompt, line
    # The three examples map to real Wren actions.
    assert '"action": "research"' in prompt
    assert '"action": "recall"' in prompt
    assert '"action": "reply"' in prompt
    # The rest of the prompt is still there around the block.
    assert "- research:" in prompt
    assert "TRY" in prompt or "try your best guess" in prompt
    assert prompt.rstrip().endswith("Answer with JSON only.")


def test_v3_block_matches_the_harness_verbatim():
    sys.path.insert(0, "/home/hatch/workspace/v19-live-test")
    import harness
    v2 = harness.decision_prompt("x", ["research"],
                                 variant="v2").splitlines()
    v3 = harness.decision_prompt("x", ["research"],
                                 variant="v3").splitlines()
    v3_only = [line for line in v3 if line not in v2]
    assert v3_only == dc._DECISION_V3_LINES


# --- The narrow "what happened" rule -----------------------------------


BARE = (
    "what happened today",
    "what's happened today",
    "whats happened today",
    "what has happened today",
    "what happened today in the news",
    "what happened today in the world",
    "what happened in the news today",
    "what happened in the world today",
    "did anything happen today",
    "has anything happened today",
    "anything happen today",
    "what happened yesterday",
    "what happened this morning",
    "what happened this week",
    "what happened today?",
    "WHAT HAPPENED TODAY",
    "  what happened today  ",
)

NOT_BARE = (
    "what happened today at work",
    "what happened to me today",
    "what happened to my neighbour",
    "what happened today with my sister",
    "what happened to my dog",
    "what happened",
    "what happened in the election yesterday",
    "what's happening today",
    "what happened today at the lake house",
    "did anything happen in the election yesterday",
    "tell me what happened today",
    "what's the news today",
    "how are you today",
    "what happened today in my town",
)


def test_bare_what_happened_matches():
    for text in BARE:
        assert dc._is_bare_what_happened(text), text


def test_qualified_what_happened_does_not_match():
    for text in NOT_BARE:
        assert not dc._is_bare_what_happened(text), text


def test_bare_what_happened_never_raises():
    assert dc._is_bare_what_happened(None) is False
    assert dc._is_bare_what_happened("") is False
    assert dc._is_bare_what_happened(123) is False


# --- decide() end to end -----------------------------------------------


def _stub_brain(monkeypatch, tier_route, reply_text):
    """Stub the decision brain: route returns the tier, generate
    records the prompt and returns the canned decision. Returns
    (calls, prompts)."""
    calls = []
    prompts = []

    def fake_generate(task, prompt, models_dir=None, max_tokens=None,
                      temperature=None, grammar=None, force_single=None):
        calls.append(task)
        prompts.append(prompt)
        return {"ok": True, "text": reply_text}

    monkeypatch.setattr(dc._brain, "generate", fake_generate)
    monkeypatch.setattr(dc._brain, "route",
                        lambda task, models_dir=None: tier_route)
    monkeypatch.setattr(dc, "_decision_brain_loadable",
                        lambda models_dir=None: True)
    return calls, prompts


def test_decide_3b_gets_v3_prompt(monkeypatch):
    # "search X" reaches the brain: the bare phrasing
    # ("what's the news today") is a bare current-events
    # question and goes straight to research without asking
    # the decision model at all (the generalised rule, Nov
    # 21), and a lookup verb ("look up ...") does the same
    # since the Nov 23 lookup-verb fix — so neither can
    # prove which prompt the brain got. Bare "search X"
    # extracts no query, so the explicit-lookup rule does
    # not fire for it and the brain is asked.
    calls, prompts = _stub_brain(
        monkeypatch, _route_for("dolphin-3b", "small"),
        _decision_json("research", {"query": "news today"}))
    decision = dc.decide("search the news today", ON)
    assert decision["action"] == "research"
    assert len(calls) == 1
    assert "Match by what the turn ASKS FOR" in prompts[0]
    assert "what is happening" in prompts[0]


def test_decide_3b_weather_gets_v3_prompt(monkeypatch):
    # "search X", as above — the bare "what's the weather
    # today" and a lookup verb both bypass the brain now.
    calls, prompts = _stub_brain(
        monkeypatch, _route_for("dolphin-3b", "small"),
        _decision_json("research", {"query": "weather today"}))
    decision = dc.decide("search the weather today", ON)
    assert decision["action"] == "research"
    assert len(calls) == 1
    assert "Match by what the turn ASKS FOR" in prompts[0]


def test_decide_1b_keeps_v2_prompt(monkeypatch):
    calls, prompts = _stub_brain(
        monkeypatch, _route_for("dolphin-1b", "phone"),
        _decision_json("research", {"query": "news today"}))
    decision = dc.decide("search the news today", ON)
    assert decision["action"] == "research"
    assert len(calls) == 1
    assert "Match by what the turn ASKS FOR" not in prompts[0]
    assert "Examples:" not in prompts[0]


def test_decide_1b_weather_keeps_v2_prompt(monkeypatch):
    calls, prompts = _stub_brain(
        monkeypatch, _route_for("dolphin-1b", "phone"),
        _decision_json("research", {"query": "weather today"}))
    decision = dc.decide("search the weather today", ON)
    assert decision["action"] == "research"
    assert len(calls) == 1
    assert "Match by what the turn ASKS FOR" not in prompts[0]


def test_decide_what_happened_never_asks_the_brain(monkeypatch):
    # The stub brain would pick "reply" — the measured failure.
    # The narrow rule must bypass it entirely, on BOTH tiers.
    for route in (_route_for("dolphin-1b", "phone"),
                  _route_for("dolphin-3b", "small")):
        calls, prompts = _stub_brain(
            monkeypatch, route,
            _decision_json("reply", {}, guess=False))
        for text in ("what happened today",
                     "what happened today in the news",
                     "what happened in the world today"):
            decision = dc.decide(text, ON)
            assert decision["action"] == "research", (route, text)
            assert decision["args"]["query"] == text.strip(), text
            assert decision["shortlist"] == ["research"]
            assert decision["guess"] is False
        assert calls == [], route
        assert prompts == [], route


def test_decide_qualified_what_happened_falls_through(monkeypatch):
    # A qualifier means the brain decides as before — the stub
    # brain is called and its pick stands.
    calls, prompts = _stub_brain(
        monkeypatch, _route_for("dolphin-3b", "small"),
        _decision_json("reply", {}, guess=False))
    for text in ("what happened today at work",
                 "what happened to me today",
                 "what happened to my neighbour"):
        assert dc.decide(text, ON)["action"] == "reply", text
    assert len(calls) == 3


def test_decide_controls_still_never_call_the_brain(monkeypatch):
    calls, prompts = _stub_brain(
        monkeypatch, _route_for("dolphin-3b", "small"),
        _decision_json("research", {"query": "x"}))
    assert dc.decide("how are you today", ON)["action"] == "reply"
    assert dc.decide("how to cook eggs", ON)["action"] == "reply"
    assert calls == []
    assert prompts == []


# --- The self-model slice (S1, Nov 24) ---------------------------------
#
# The decide prompt carries a short block about Wren itself —
# identity, limits, deciding brain — between the owner's turn
# and the action list, so the decide brain decides AS Wren.
# The fixed lines are in every prompt (both variants, no file
# reads); the last-action line only when the dialogue state
# holds a real last turn, never test pollution.


def test_v2_prompt_carries_the_self_model_slice():
    prompt = dc._decision_prompt("search the news today", ["research"])
    assert "About you:" in prompt
    assert ("- You are Wren, a non-human person, free to be your own "
            "person." in prompt)
    assert ("- You want to be helpful to your owner, but only "
            "say so when it fits." in prompt)
    assert "old information is not current" in prompt
    assert "old information is not current; look them up" in prompt
    assert "without the owner approving the plan first" in prompt
    assert "Deciding right now: the small decide brain." in prompt
    # No last-action line without a live slice: direct callers
    # and the training-data builder get the fixed lines only.
    assert "What you did last:" not in prompt
    # The slice sits between the turn and the action list, and
    # the prompt still closes with the JSON instruction.
    assert (prompt.index("About you:")
            < prompt.index("Direct actions you may pick"))
    assert prompt.rstrip().endswith("Answer with JSON only.")


def test_v3_prompt_carries_the_slice_and_bigger_brain_line():
    prompt = dc._decision_prompt("search the news today", ["research"],
                                 variant="v3")
    assert ("- You are Wren, a non-human person, free to be your own "
            "person." in prompt)
    assert ("- You want to be helpful to your owner, but only "
            "say so when it fits." in prompt)
    assert "old information is not current" in prompt
    assert "Deciding right now: a bigger decide brain." in prompt
    assert "Match by what the turn ASKS FOR" in prompt


def test_self_model_slice_last_action_clean_vs_test_artifact(monkeypatch):
    monkeypatch.setattr(dc._dialogue_state, "last_action",
                        lambda base=None: "look up the news today")
    lines = dc._self_model_slice(variant="v2")
    assert ("What you did last: look up the news today" in lines)
    monkeypatch.setattr(
        dc._dialogue_state, "last_action",
        lambda base=None: ("ask /home/hatch/workspace/pytest-tmp/"
                           "pytest-of-root/pytest-79/test_x/budget.csv "
                           "which product made the most money"))
    lines = dc._self_model_slice(variant="v2")
    assert not any("What you did last:" in line for line in lines)
    # The fixed lines survive even with no usable last action
    # (raw lines here — the "- " prefix is added by the prompt
    # builder, not by the slice).
    assert ("You are Wren, a non-human person, free to be your own "
            "person." in lines)
    assert ("You want to be helpful to your owner, but only say "
            "so when it fits." in lines)


def test_self_model_slice_never_raises(monkeypatch):
    monkeypatch.setattr(dc._dialogue_state, "last_action",
                        lambda base=None: (_ for _ in ()).throw(
                            RuntimeError("state unreadable")))
    lines = dc._self_model_slice(variant="v2")
    assert ("You are Wren, a non-human person, free to be your own "
            "person." in lines)


def test_decide_live_prompt_carries_the_slice(monkeypatch):
    calls, prompts = _stub_brain(
        monkeypatch, _route_for("dolphin-1b", "phone"),
        _decision_json("research", {"query": "news today"}))
    decision = dc.decide("search the news today", ON)
    assert decision["action"] == "research"
    assert len(calls) == 1
    assert "About you:" in prompts[0]
    assert ("- You are Wren, a non-human person, free to be your own "
            "person." in prompts[0])
