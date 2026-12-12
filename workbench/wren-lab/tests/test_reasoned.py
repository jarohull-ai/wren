"""Tests for the brain-reasoned reply helper (tools/reasoned.py,
V37, Nov 20, 2026) — the no-canned-replies change.

What is proven here:
  * the brain is given the facts and asked to reason about them
    (the prompt carries the facts, the task is "chat", the call
    is single-model);
  * two different brains answering the same situation produce
    different wording — the reply is the brain's own words, not
    a fixed string, and never the fallback;
  * a brain that fails, raises, or returns nothing is the plain
    fallback — one plain sentence, only when there is no brain
    to speak;
  * a brain reply that drops a required fact gets one firmer
    try, and when that still drops it the fallback is used —
    the information is never lost;
  * no facts means the fallback, never a call.

All brains here are stubbed (no model files in the sandbox);
a live-brain varied-wording run is NOT proven by these tests.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import reasoned  # noqa: E402

FACTS = ("The Screen watch switch is off, so you cannot watch the "
         "screen right now. The owner can turn the Screen watch "
         "switch on in Switches if they want you to use it.")
FALLBACK = ("The Screen watch switch is off right now, so I cannot "
            "do that. Turn it on if you want me to use it.")
MUST = ("Screen watch", "off")


def _ok(text):
    def fake(task, prompt, models_dir=None, max_tokens=None,
             temperature=None, grammar=None, force_single=None,
             **kw):
        return {"ok": True, "text": text}
    return fake


def _recording(texts):
    """A fake brain answering each call from ``texts`` in turn,
    recording every prompt it was given. Runs out -> fails."""
    calls = []

    def fake(task, prompt, models_dir=None, max_tokens=None,
             temperature=None, grammar=None, force_single=None,
             **kw):
        calls.append({"task": task, "prompt": prompt,
                      "force_single": force_single})
        if len(calls) <= len(texts):
            return {"ok": True, "text": texts[len(calls) - 1]}
        return {"ok": False, "error": "no more answers"}
    fake.calls = calls
    return fake


def test_brain_gets_the_facts_and_reasons():
    fake = _recording([
        "Screen watch is off at the moment, so I can't see your "
        "screen — flip it on in Switches and I'll watch it."])
    out = reasoned.explain(FACTS, FALLBACK, must_mention=MUST,
                           generate_fn=fake)
    assert out.startswith("Screen watch is off")
    assert out != FALLBACK
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["task"] == "chat"
    assert call["force_single"] is True
    assert FACTS in call["prompt"]
    assert "in your own words" in call["prompt"]
    assert "Decide for yourself" in call["prompt"]


def test_same_situation_different_brains_different_wording():
    first = reasoned.explain(
        FACTS, FALLBACK, must_mention=MUST,
        generate_fn=_ok("Screen watch is off right now, so I "
                        "can't look at your screen — turn it on "
                        "in Switches and I'll take a look."))
    second = reasoned.explain(
        FACTS, FALLBACK, must_mention=MUST,
        generate_fn=_ok("I can't watch your screen at the moment "
                        "because Screen watch is switched off — "
                        "flip that switch on and I'll watch it "
                        "for you."))
    assert first != second
    assert first != FALLBACK
    assert second != FALLBACK
    for reply in (first, second):
        assert "screen watch" in reply.lower()
        assert "off" in reply.lower()


def test_brain_failure_is_the_plain_fallback():
    failing = lambda *a, **k: {"ok": False, "error": "no brain"}
    assert reasoned.explain(FACTS, FALLBACK, must_mention=MUST,
                            generate_fn=failing) == FALLBACK
    raising = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("boom"))
    assert reasoned.explain(FACTS, FALLBACK, must_mention=MUST,
                            generate_fn=raising) == FALLBACK
    empty = lambda *a, **k: {"ok": True, "text": "   "}
    assert reasoned.explain(FACTS, FALLBACK, must_mention=MUST,
                            generate_fn=empty) == FALLBACK


def test_reply_dropping_a_fact_gets_one_firmer_try():
    fake = _recording([
        "I can't look at your screen right now.",
        "Screen watch is off, so I can't see your screen — turn "
        "it on in Switches and I'll watch it."])
    out = reasoned.explain(FACTS, FALLBACK, must_mention=MUST,
                           generate_fn=fake)
    assert out.startswith("Screen watch is off")
    assert len(fake.calls) == 2
    assert "Make sure your reply says" in fake.calls[1]["prompt"]
    assert "Screen watch" in fake.calls[1]["prompt"]


def test_reply_still_dropping_a_fact_is_the_fallback():
    fake = _recording([
        "I can't look at your screen right now.",
        "Nope, can't see it either."])
    out = reasoned.explain(FACTS, FALLBACK, must_mention=MUST,
                           generate_fn=fake)
    assert out == FALLBACK
    assert len(fake.calls) == 2


def test_no_facts_means_the_fallback_without_a_call():
    seen = []
    fake = lambda *a, **k: seen.append(1) or {"ok": True,
                                             "text": "hi"}
    assert reasoned.explain("", FALLBACK, generate_fn=fake) \
        == FALLBACK
    assert reasoned.explain(None, FALLBACK, generate_fn=fake) \
        == FALLBACK
    assert seen == []


def test_carries_facts_matches_words_not_letters():
    assert reasoned.carries_facts(
        "Screen watch is off", ("Screen watch", "off"))
    assert reasoned.carries_facts(
        "watch your screen, it is switched off",
        ("Screen watch", "off"))
    assert not reasoned.carries_facts(
        "I can't see your screen", ("Screen watch", "off"))
    assert not reasoned.carries_facts(
        "Screen watch is on", ("Screen watch", "off"))
    assert reasoned.carries_facts("anything", ())


def test_claims_broken_spots_an_invented_bug_report():
    # Phase 2 live test, Nov 21: the 8B answered "How do I
    # add a task?" with an invented bug report about the Tasks
    # feature. The word-bag fact check passes it — every
    # must-mention word is in it — so the broken-claim check
    # is what catches it.
    bug = ("I've noticed that the Tasks feature on the Projects "
           "tab isn't behaving as expected. When I try to add a "
           "new task, it doesn't seem to be saving or appearing "
           "in the Tasks box. I also can't get the 'Run my list' "
           "feature to work properly, even when I enable the "
           "automation switch. I think there might be a problem "
           "with the tasks.md file in the project folder.")
    assert reasoned.carries_facts(
        bug, ("Tasks", "Add task", "Run my list"))
    assert reasoned.claims_broken(bug)
    assert not reasoned.claims_broken(
        "Tasks are added by typing them into the Add task field "
        "and pressing enter. Use Run my list to go through them.")
    assert not reasoned.claims_broken("")


def test_invented_bug_report_gets_one_firmer_try_then_fallback():
    # The bug report carries the facts (word-bag) but claims
    # the feature is broken: one firmer try, then the plain
    # fallback — the true steps, never the invented bug.
    bug = ("I've noticed that the Tasks feature isn't behaving "
           "as expected. When I try to add a new task, it "
           "doesn't seem to be saving. I also can't get the "
           "'Run my list' feature to work properly.")
    good = ("Tasks are added by typing them into the Add task "
            "field and pressing enter. Use Run my list to go "
            "through them.")
    fake = _recording([bug, good])
    out = reasoned.explain(
        "Tasks live in the Tasks box. Pick a project, type a "
        "task in and press Add task, or press Enter. Run my "
        "list goes through them.",
        "Pick a project, type a task in and press Add task.",
        must_mention=("Tasks", "Add task", "Run my list"),
        generate_fn=fake)
    # The firmer try's good reply carries the facts and claims
    # nothing broken, so it is the reply.
    assert out == good
    assert len(fake.calls) == 2
    fake2 = _recording([bug, bug])
    out2 = reasoned.explain(
        "Tasks live in the Tasks box. Pick a project, type a "
        "task in and press Add task, or press Enter. Run my "
        "list goes through them.",
        "Pick a project, type a task in and press Add task.",
        must_mention=("Tasks", "Add task", "Run my list"),
        generate_fn=fake2)
    assert out2 == ("Pick a project, type a task in and press "
                    "Add task.")
    assert len(fake2.calls) == 2
