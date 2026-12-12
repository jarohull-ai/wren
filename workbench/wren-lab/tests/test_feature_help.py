"""Feature-help door (Nov 20, V37) — the combined fix Bunny
ordered: a deterministic door catches "how do I use X" /
"teach me how to use X" questions and gathers the true facts
for that feature; the brain explains them in its own words
(no canned reply, no rotating templates). Bunny, ~04:54:
that pattern is the way it should be for EVERYTHING, so the
door covers every feature whose real steps can be verified
from the code (14 here), not just the Tasks screen.

What is proven here (no chat GGUF in this sandbox, so brains
are stubbed; live-brain varied wording is Bunny's T430
device test):

  * detection: every covered feature's help forms route to
    that feature, and the rephrases of the Tasks question all
    land on tasks;
  * the negatives: run-the-tasks asks ("run my tasks for
    today", "what's on my list today", "handle my work for
    the day") never match — the day action is untouched — and
    knowledge questions, greetings and bare actions never
    match either;
  * the door claims the turn: with a stubbed brain the reply
    is the brain's own words carrying the must-mention facts
    (and the prompt carries the facts, task "chat"); with a
    failing brain the plain help text is the fallback;
  * the two turns older doors used to steal ("how do I back
    up" ran a backup; "how do I make music" refused for a
    switched-off action) are claimed by the help door — the
    chain runs it first, before backup, music and the day door;
  * the day door still claims the real day asks and never
    claims a help question;
  * the shortlist gate: a help question shortlists nothing,
    so the decision brain can never route it to "day";
  * every feature's fallback carries its must-mention facts,
    so the facts survive even with no brain.
"""

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import do_channel as dc  # noqa: E402
from tools import feature_help as fh  # noqa: E402
from tools import reasoned  # noqa: E402

ON = {"master": True, "network": False,
      "skill_learning": False, "memory_recall": True}

# (turn, feature key) — every covered feature, Tasks first.
HELP = (
    ("Teach me how to use the Tasks screen", "tasks"),
    ("how do I use the Tasks screen", "tasks"),
    ("show me how to use Tasks", "tasks"),
    ("how does the Tasks screen work", "tasks"),
    ("how do I add a task", "tasks"),
    ("how do I use the Projects tab", "tasks"),
    ("how do I set a reminder", "memory"),
    ("how do I use the Memory tab", "memory"),
    ("how do I use the Switches tab", "switches"),
    ("how do I use the avatar", "avatar"),
    ("how do I make pictures", "pictures"),
    ("how do I make music", "music"),
    ("how do I answer a letter", "letters"),
    ("how do I back up", "backup"),
    ("how do I use voice", "voice"),
    ("how do I turn the voice switch on", "voice"),
    ("how do I use the desk", "desk"),
    ("how do I use the Files", "files"),
    ("how do I research something", "research"),
    ("how do I use the calendar", "calendar"),
    ("how do I use the Review tab", "diagnostics"),
    ("how do I use the Diagnostics tab", "diagnostics"),
)

# Turns that must NEVER match — the day action, knowledge,
# greetings and bare actions are all untouched by this door.
NEVER = (
    "run my tasks for today",
    "what's on my list today",
    "handle my work for the day",
    "run my list",
    "show me my tasks",
    "list my tasks",
    "add a task to my project",
    # Contents questions, not help questions (Phase 2 live
    # test, Nov 21): "What is on my task list?" asks what is
    # IN the list, not how the Tasks screen works — without
    # the exclusion the door answered it with how-to steps
    # instead of the list. These fall through to recall.
    "What is on my task list?",
    "What's on my task list?",
    "What is in my task list?",
    "What is on my calendar?",
    "how to cook eggs",
    "how are you today",
    "how do I change a tire",
    "what is the capital of France",
    "how do I sort my photos",
    "how do I make a website",
    "how does a refrigerator work",
    "what is photosynthesis",
    "don't teach me how to use the Tasks screen",
    "how do I use the chat",
)


@pytest.fixture(autouse=True)
def _no_embedder(monkeypatch):
    # Keyword path only: deterministic, no model load.
    monkeypatch.setattr(dc, "_embed_shortlist", lambda text: None)


def _ok(text):
    def fake(task, prompt, models_dir=None, max_tokens=None,
             temperature=None, grammar=None, force_single=None,
             **kw):
        return {"ok": True, "text": text}
    return fake


def _recording(texts):
    """A fake brain answering each call from ``texts`` in turn,
    recording every prompt it was given."""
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


def test_detection_all_features():
    for text, key in HELP:
        assert fh.match_feature_help(text) == key, text
        assert fh.is_feature_help(text), text


def test_detection_never_matches():
    for text in NEVER:
        assert fh.match_feature_help(text) is None, text
        assert not fh.is_feature_help(text), text


def test_every_feature_has_facts_and_fallback():
    # The door covers exactly the features it can verify: each
    # entry has real facts, a plain fallback, and must-mention
    # words the fallback itself carries (so the facts survive
    # even with no brain to speak).
    assert set(fh.FEATURES) == {
        "tasks", "memory", "switches", "avatar", "pictures",
        "music", "letters", "backup", "voice", "desk", "files",
        "research", "calendar", "diagnostics",
    }
    for key, entry in fh.FEATURES.items():
        assert entry["facts"].strip(), key
        assert entry["fallback"].strip(), key
        assert entry["must_mention"], key
        for phrase in entry["must_mention"]:
            for word in reasoned._words(phrase):
                assert word in entry["fallback"].lower(), (
                    key, phrase, word)
                assert word in entry["facts"].lower(), (
                    key, phrase, word)


def test_brain_explains_in_its_own_words():
    # The brain gets the facts and answers fresh; the reply is
    # the brain's words, not the fallback, and it carries the
    # must-mention facts.
    brain = _recording([
        "Sure — tasks live in the Tasks box on the Projects tab. "
        "Pick a project, type it in and press Add task, and Run "
        "my list works through them in order.",
    ])
    reply = fh.handle_chat_turn(
        "Teach me how to use the Tasks screen", generate_fn=brain)
    assert reply.startswith("Sure"), reply
    assert "Run my list" in reply and "Add task" in reply, reply
    assert len(brain.calls) == 1
    call = brain.calls[0]
    assert call["task"] == "chat"
    assert "Tasks box" in call["prompt"]
    assert "Run my list" in call["prompt"]


def test_two_brains_word_it_differently():
    # Same situation, two brains, different wording — the
    # reply is the brain's own words, never a fixed string.
    one = _ok("Tasks are on the Projects tab — pick a project, "
              "type it in, press Add task, and Run my list does "
              "the rest.")
    two = _ok("The Tasks box sits on the Projects tab. Add task "
              "puts one in, and Run my list works through them.")
    first = fh.handle_chat_turn(
        "how do I use the Tasks screen", generate_fn=one)
    second = fh.handle_chat_turn(
        "how do I use the Tasks screen", generate_fn=two)
    assert first != second
    assert "Run my list" in first and "Run my list" in second


def test_no_brain_is_the_plain_fallback():
    # A brain that fails is the plain help text — the steps,
    # in plain words — never a guess, never silence.
    def failing(task, prompt, **kw):
        return {"ok": False, "error": "no brain"}
    reply = fh.handle_chat_turn(
        "Teach me how to use the Tasks screen",
        generate_fn=failing)
    assert reply == fh.FEATURES["tasks"]["fallback"], reply
    assert "Run my list" in reply and "Add task" in reply


def test_dropped_fact_gets_one_firmer_try_then_fallback():
    # A brain that drops a required fact gets one firmer try;
    # when that still drops it, the fallback is used — the
    # information is never lost.
    brain = _recording([
        "Tasks are on the Projects tab, pick a project first.",
        "Tasks are on the Projects tab, pick a project first.",
    ])
    reply = fh.handle_chat_turn(
        "how do I use the Tasks screen", generate_fn=brain)
    assert reply == fh.FEATURES["tasks"]["fallback"], reply
    assert len(brain.calls) == 2


def test_stolen_turns_claimed_by_help_door():
    # "how do I back up" used to RUN a backup; "how do I make
    # music" used to refuse for a switched-off action. Both are
    # help questions now — claimed here, before the backup and
    # music doors ever see them in the chain.
    def failing(task, prompt, **kw):
        return {"ok": False, "error": "no brain"}
    for text, key in (("how do I back up", "backup"),
                      ("how do I make music", "music")):
        reply = fh.handle_chat_turn(text, generate_fn=failing)
        assert reply == fh.FEATURES[key]["fallback"], text


def test_day_door_claims_day_asks_not_help():
    # The day door still claims the real day asks (the reason
    # string when no tasks file is on disk is still a claim)
    # and never claims a help question — except one known
    # pre-existing overlap (see test_chain_order_covers_overlap
    # below): "how does the Tasks screen work" matches a day
    # paraphrase example ("how does ... work"), so the day door
    # claims it when called directly. The chain order is what
    # protects it — the help door runs first in both chains.
    # The brain is stubbed failing here: the ON dict has no
    # "automation" key, so a claiming call reaches the
    # off-switch refusal, whose brain-reasoned wording would
    # otherwise call the REAL brain — and with the 8B now on
    # disk that loads a 5 GB server (Phase 2, Nov 21: four
    # leaked servers from this file alone). A failing brain
    # still yields the plain refusal, which is a claim.
    def failing(task, prompt, **kw):
        return {"ok": False, "error": "no brain"}
    for text in ("run my tasks for today",
                 "what's on my list today",
                 "handle my work for the day"):
        assert dc.handle_day_turn(
            text, switches=ON, base=".",
            generate_fn=failing) is not None, text
    for text, _key in HELP:
        if text == "how does the Tasks screen work":
            continue  # known overlap, covered by chain order
        assert dc.handle_day_turn(
            text, switches=ON, base=".",
            generate_fn=failing) is None, text


def test_chain_order_covers_overlap():
    # "how does the Tasks screen work" is claimed by the day
    # door when called directly (paraphrase overlap). It can
    # never fire in practice: the help door runs first in BOTH
    # chat chains (gui/chat.py and main.py), and handle_day_turn
    # is called from nowhere else. The help door claims the
    # turn, so the day door never sees it.
    assert dc.handle_day_turn(
        "how does the Tasks screen work",
        switches=ON, base=".",
        generate_fn=lambda *a, **k: {"ok": False}) is not None
    assert fh.handle_chat_turn(
        "how does the Tasks screen work",
        generate_fn=lambda *a, **k: {"ok": False}) is not None
    for path in (BASE / "gui" / "chat.py", BASE / "main.py"):
        src = path.read_text(encoding="utf-8")
        assert src.index("feature_help") < src.index(
            "handle_day_turn"), path


def test_shortlist_gate_help_is_nothing_day_still_reaches():
    # A help question shortlists nothing, so the decision brain
    # can never route it to "day" (or any action door). A real
    # day ask still reaches day on the keyword path.
    for text, _key in HELP:
        assert dc.shortlist_turn(text, ON) == [], text
    for text in ("run my tasks for today",
                 "handle my work for the day"):
        assert "day" in dc.shortlist_turn(text, ON), text


def test_handle_chat_turn_never_raises():
    assert fh.handle_chat_turn(None) is None
    assert fh.handle_chat_turn("") is None
    assert fh.handle_chat_turn("   ") is None
    assert fh.match_feature_help(None) is None
    assert fh.is_feature_help(None) is False


def test_matched_turn_never_falls_through_on_broken_match(monkeypatch):
    """Audit D14: after a match, handle_chat_turn never returns
    None — a matcher that raises is no match (None is right),
    but a match whose entry is broken still gets a plain reply,
    never a fall-through to the backup/music/day doors."""
    def boom(text):
        raise RuntimeError("matcher broke")

    monkeypatch.setattr(fh, "match_feature_help", boom)
    assert fh.handle_chat_turn("how do I use the Tasks screen") is None

    monkeypatch.setattr(fh, "match_feature_help",
                        lambda text: "tasks")
    broken = dict(fh.FEATURES)
    broken["tasks"] = "not a dict"
    monkeypatch.setattr(fh, "FEATURES", broken)

    def failing(task, prompt, **kw):
        return {"ok": False, "error": "no brain"}

    reply = fh.handle_chat_turn("how do I use the Tasks screen",
                                generate_fn=failing)
    assert reply is not None, "a matched turn must not fall through"
    assert "could not answer" in reply
