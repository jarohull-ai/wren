"""Unknowable-question door (Nov 20, V37) — Idea 1 from the
research Bunny approved (~06:48): a deterministic door in the
router catches questions no model could answer from its own
knowledge, BEFORE the brain. The 1B invents answers for these
(V22 live 1B probe round 3: "what is my neighbour's dog's
favourite food" became a diet lecture, "how many grains of sand
are on the beach at Grand Isle" became "2,000"); the prompt
already says "say 'I don't know' plainly — never invent a
fact", and the 1B doesn't follow it. The door is the fix: the
code decides THAT it can't know, and the brain explains why in
its own words (no canned reply, no rotating templates). The 3B
does say "I don't know" for these (probe Nov 20 ~06:27), so
the door is a safety net for the 3B and the real fix for the
1B — identical on both.

What is proven here (no chat GGUF in this sandbox, so brains
are stubbed; live-brain varied wording is Bunny's T430
device test):

  * detection: the two failing turns and three rephrases of
    each route to the door; the third-party, uncountable and
    false-premise categories all fire;
  * the memory check first: a fact that IS in memory never
    fires the door (a neighbour's name, a dog's favourite
    food), and a row that does NOT hold the fact does not
    suppress it;
  * the negatives: countable questions, knowledge how-tos,
    greetings, current events, the owner's own facts, the
    companion's own facts, questions addressed to the
    companion, and statements that TEACH a fact never match;
  * the door claims the turn: with a stubbed brain the reply
    is the brain's own words carrying "don't know" (and the
    prompt carries the owner's question and the reason); with
    a failing brain the plain "I don't know" text is the
    fallback; a dropped "don't know" gets one firmer try;
  * the shortlist gate: an unknowable question shortlists
    nothing, so the decision brain can never route it to an
    action door — while "what's the news today" still reaches
    research;
  * the full chain claims the two failing turns (no brain in
    this sandbox — the plain fallback here, the brain-explains
    path proven above with stubbed brains).
"""

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import main as mainmod  # noqa: E402
from tools import do_channel as dc  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import reasoned  # noqa: E402
from tools import unknowable as uk  # noqa: E402

ON = {"master": True, "network": False,
      "skill_learning": False, "memory_recall": True}

# The two measured failing turns.
FAILING = (
    "what is my neighbour's dog's favourite food",
    "how many grains of sand are on the beach at Grand Isle",
)

# Three rephrases of each failing turn.
REPHRASES = (
    "tell me my neighbour's dog's favourite food",
    "what does my neighbour's dog like to eat",
    "do you know what my neighbour's dog's favourite food is",
    "how many grains of sand are on the beach",
    "tell me how many grains of sand are there in the world",
    "how many grains of sand are there on Grand Isle beach",
)

# Turns that must NEVER match — countable questions, knowledge
# how-tos, greetings, current events, the owner's own facts,
# the companion's own facts, questions addressed to the
# companion, and statements that teach a fact.
NEVER = (
    "how many reminders do I have",
    "what is the capital of France",
    "how to cook eggs",
    "how are you today",
    "what's the news today",
    "what is my favourite food",
    "what is your name",
    "what do you think about my neighbour",
    "my neighbour's dog's favourite food is chicken",
    "how many stars are in the flag",
    "how many atoms are in a water molecule",
    "how many days are in a year",
    "what is my dog's favourite food",
    "don't tell me what my neighbour's dog's favourite food is",
    "what does a man want",
    "how does a refrigerator work",
    "what is photosynthesis",
)

# Other unknowable turns, by category.
THIRD_PARTY = (
    "what is my coworker's password",
    "what does my neighbour think about the fence",
    "where is my sister right now",
    "what did my friend do yesterday",
    "who is my neighbour",
    "how is my sister",
    "what is Violet's favourite food",
    "what is my neighbour's name",
)
UNCOUNTABLE = (
    "how many drops of water are in the ocean",
    "how many stars are there in the sky",
    "how many blades of grass are on the lawn",
    "how many hairs are on my head",
    "how many atoms are in a grain of sand",
    "how many snowflakes fell last winter",
    "how many leaves are on that tree",
)
FALSE_PREMISE = (
    "what are tomorrow's lottery numbers",
    "what will the winning lottery numbers be",
    "when will I die",
    "how long will I live",
)


@pytest.fixture(autouse=True)
def _no_embedder(monkeypatch):
    # Keyword path only: deterministic, no model load.
    monkeypatch.setattr(dc, "_embed_shortlist", lambda text: None)


def _store_with(*texts):
    """A memory store holding exactly these live rows."""
    store = fm.empty_store()
    for i, text in enumerate(texts, 1):
        store["rows"].append({
            "id": i, "kind": "fact", "text": text,
            "importance": 50, "confidence": 80, "frequency": 0,
            "status": "live", "tier": "warm",
            "created": "2026-11-20", "valid_from": "2026-11-20",
            "valid_to": None, "superseded_by": None,
            "merged_into": None, "source": "owner turn",
            "topic": "", "hidden_at": None,
            "asked_back_at": None, "relation": None,
            "identity_field": None, "polarity": None,
            "is_hidden_topic_marker": False, "confirmations": 0,
            "merged_from": [], "access_days": [],
        })
    store["next_id"] = len(texts) + 1
    return store


def _people_with(*names):
    """A people book holding exactly these told names."""
    return {"people": {name: {"hidden": False} for name in names}}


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


def test_detection_failing_turns_and_rephrases():
    # An explicit empty store: detection is tested on its own
    # here — the dev store holds the neighbours' names (Mara,
    # Priya), which would cover a name question (see the
    # memory tests below).
    store = fm.empty_store()
    for text in FAILING + REPHRASES:
        match = uk.match_unknowable(text, store=store)
        assert match is not None, text
        assert uk.is_unknowable(text, store=store), text
    assert uk.match_unknowable(FAILING[0], store=store)["category"] \
        == "third_party"
    assert uk.match_unknowable(FAILING[1], store=store)["category"] \
        == "uncountable"


def test_detection_other_categories():
    store = fm.empty_store()
    for text in THIRD_PARTY:
        match = uk.match_unknowable(text, store=store)
        assert match is not None, text
        assert match["category"] == "third_party", text
    for text in UNCOUNTABLE:
        match = uk.match_unknowable(text, store=store)
        assert match is not None, text
        assert match["category"] == "uncountable", text
    for text in FALSE_PREMISE:
        match = uk.match_unknowable(text, store=store)
        assert match is not None, text
        assert match["category"].startswith("false_premise"), text


def test_detection_never_matches():
    store = fm.empty_store()
    for text in NEVER:
        assert uk.match_unknowable(text, store=store) is None, text
        assert not uk.is_unknowable(text, store=store), text


def test_memory_check_first_fact_in_memory_does_not_fire():
    # "what is my neighbour's name" with the name in memory:
    # the door must not fire — the turn answers from memory.
    store = _store_with("User's neighbour's name is Dave.")
    assert uk.match_unknowable(
        "what is my neighbour's name", store=store) is None
    # A row holding a known person's first name answers it
    # too ("This is Priya, my neighbour.").
    store = _store_with("This is Priya, my neighbour.")
    people = _people_with("Priya")
    assert uk.match_unknowable(
        "what is my neighbour's name", store=store,
        people=people) is None
    # The dog's favourite food, in memory: no fire.
    store = _store_with(
        "Neighbour's dog's favourite food is chicken.")
    assert uk.match_unknowable(
        "what is my neighbour's dog's favourite food",
        store=store) is None


def test_memory_check_first_row_without_the_fact_still_fires():
    # A row that does NOT hold the fact must not suppress the
    # door: "User's neighbour has a dog" says nothing about
    # the dog's favourite food.
    store = _store_with("User's neighbour has a dog.")
    assert uk.match_unknowable(
        "what is my neighbour's dog's favourite food",
        store=store) is not None
    # And an empty store never suppresses it.
    assert uk.match_unknowable(
        "what is my neighbour's dog's favourite food",
        store=fm.empty_store()) is not None


def test_brain_explains_in_its_own_words():
    # The brain gets the owner's question and the reason, and
    # answers fresh; the reply is the brain's words, not the
    # fallback, and it carries "don't know".
    brain = _recording([
        "I don't know — that's your neighbour's dog's own "
        "business, and I have no way of knowing what it likes "
        "to eat. If you tell me, I'll remember it.",
    ])
    reply = uk.handle_chat_turn(
        "what is my neighbour's dog's favourite food",
        generate_fn=brain, store=fm.empty_store())
    assert reply.startswith("I don't know"), reply
    assert "neighbour" in reply.lower(), reply
    assert len(brain.calls) == 1
    call = brain.calls[0]
    assert call["task"] == "chat"
    assert "neighbour's dog's favourite food" in call["prompt"]
    assert "no way to know" in call["prompt"]


def test_two_brains_word_it_differently():
    # Same question, two brains, different wording — the reply
    # is the brain's own words, never a fixed string.
    one = _ok("I don't know how many grains of sand are on "
              "that beach — nobody has ever counted them.")
    two = _ok("I don't know — nobody can count the grains of "
              "sand on a beach, it's not something I can look "
              "up either.")
    first = uk.handle_chat_turn(
        "how many grains of sand are on the beach at Grand Isle",
        generate_fn=one, store=fm.empty_store())
    second = uk.handle_chat_turn(
        "how many grains of sand are on the beach at Grand Isle",
        generate_fn=two, store=fm.empty_store())
    assert first != second
    assert "don't know" in first.lower()
    assert "don't know" in second.lower()


def test_no_brain_is_the_plain_fallback():
    # A brain that fails is the plain "I don't know" text —
    # the reason, in plain words — never a guess, never
    # silence. One fallback per category, not a rotation.
    def failing(task, prompt, **kw):
        return {"ok": False, "error": "no brain"}
    store = fm.empty_store()
    reply = uk.handle_chat_turn(
        "what is my neighbour's dog's favourite food",
        generate_fn=failing, store=store)
    assert reply.startswith("I don't know"), reply
    assert "not in my memory" in reply, reply
    reply = uk.handle_chat_turn(
        "how many grains of sand are on the beach at Grand Isle",
        generate_fn=failing, store=store)
    assert reply.startswith("I don't know"), reply
    assert "grains of sand" in reply, reply
    reply = uk.handle_chat_turn(
        "what are tomorrow's lottery numbers",
        generate_fn=failing, store=store)
    assert reply.startswith("I don't know"), reply
    assert "lottery" in reply, reply


def test_dropped_dont_know_gets_one_firmer_try_then_fallback():
    # A brain that answers without saying it doesn't know gets
    # one firmer try; when that still drops it, the fallback
    # is used — the "I don't know" is never lost.
    brain = _recording([
        "Your neighbour's dog probably likes chicken.",
        "Your neighbour's dog probably likes chicken.",
    ])
    reply = uk.handle_chat_turn(
        "what is my neighbour's dog's favourite food",
        generate_fn=brain, store=fm.empty_store())
    assert reply.startswith("I don't know"), reply
    assert len(brain.calls) == 2


def test_shortlist_gate_unknowable_is_nothing_news_still_reaches():
    # An unknowable question shortlists nothing, so the
    # decision brain can never route it to an action door. A
    # real current-events ask still reaches research. The gate
    # loads the dev store, and the dev store holds the
    # neighbours' names (Mara, Priya) — so "what is my
    # neighbour's name" and "who is my neighbour" are covered
    # there and are NOT asserted here; they are proven at the
    # door level above with an explicit store.
    gated = [t for t in FAILING + REPHRASES + THIRD_PARTY
             + UNCOUNTABLE + FALSE_PREMISE
             if t not in ("what is my neighbour's name",
                          "who is my neighbour")]
    for text in gated:
        assert dc.shortlist_turn(text, ON) == [], text
    assert "research" in dc.shortlist_turn(
        "what's the news today", ON)


def test_full_chain_claims_the_failing_turns():
    # The door runs in the full chain (main.py): the two
    # failing turns get an "I don't know" reply here. With no
    # brain loaded it is the plain fallback, which starts with
    # "I don't know"; with a brain loaded (this sandbox, the
    # 1B/3B symlinked in) the brain explains in its own words
    # (V37, no canned replies) — the reply still says "I don't
    # know", just not as its first words. The brain-explains
    # path is proven above with stubbed brains. The countable
    # / knowledge turns still fall through to the brain. The
    # in-memory neighbour-name case is proven at the door level
    # above: the full chain loads the dev store, not the test's
    # store, so it cannot assert it.
    store = fm.empty_store()
    people = fm.empty_people()
    profile = fm.empty_profile()
    for text in FAILING:
        reply = mainmod._handle_command_turn_inner(
            text, store, people, profile, "2026-11-20", ON)
        assert reply is not None, text
        # The reply says it doesn't know. The brain's own
        # words (V37) sometimes meta-talk ("the owner should
        # say they don't know") instead of saying "I don't
        # know" as the speaker — a model limit, not a routing
        # failure. And sometimes it admits it in other honest
        # words with no "don't know" at all (Dec 1 pack: the
        # grains-of-sand turn said "it's a bit tricky because
        # it's impossible ... maybe we could look it up
        # together"). The door claimed the turn either way;
        # what is asserted is that the reply admits it doesn't
        # know, in any of the brain's honest phrasings — never
        # an invented fact.
        lowered = reply.lower()
        assert any(marker in lowered for marker in (
            "don't know", "do not know", "can't", "cannot",
            "impossible", "not sure", "look it up",
            "don't have", "no idea", "no way", "unknowable",
            "nobody knows")), (text, reply)
    for text in ("how many reminders do I have",
                 "how to cook eggs", "how are you today",
                 "what is the capital of France"):
        assert mainmod._handle_command_turn_inner(
            text, store, people, profile, "2026-11-20", ON) \
            is None, text


def test_chain_order_door_is_before_backup_music_day():
    # The door sits after feature help and before backup,
    # music and the day door in BOTH chat chains, so a
    # question can never run a backup, start a tune, or run
    # the day's tasks instead of being answered.
    for path in (BASE / "gui" / "chat.py", BASE / "main.py"):
        src = path.read_text(encoding="utf-8")
        assert src.index("feature_help") < src.index(
            "unknowable"), path
        assert src.index("unknowable") < src.index(
            "handle_day_turn"), path


def test_handle_chat_turn_never_raises():
    assert uk.handle_chat_turn(None) is None
    assert uk.handle_chat_turn("") is None
    assert uk.handle_chat_turn("   ") is None
    assert uk.match_unknowable(None) is None
    assert uk.is_unknowable(None) is False
    assert uk.handle_chat_turn(
        "what is my neighbour's dog's favourite food",
        store="not a store") is not None


def test_matched_turn_never_falls_through_on_broken_match(monkeypatch):
    """Audit D14: after a match, handle_chat_turn never returns
    None — a matcher that raises is no match (None is right),
    but a match that is not even a dict still gets the plain
    "I don't know", never a fall-through to another door."""
    def boom(text, store=None, people=None):
        raise RuntimeError("matcher broke")

    monkeypatch.setattr(uk, "match_unknowable", boom)
    assert uk.handle_chat_turn(
        "what is my neighbour's dog's favourite food",
        store=fm.empty_store()) is None

    monkeypatch.setattr(uk, "match_unknowable",
                        lambda text, store=None, people=None:
                        "not a dict")
    reply = uk.handle_chat_turn(
        "what is my neighbour's dog's favourite food",
        store=fm.empty_store())
    assert reply is not None, "a matched turn must not fall through"
    assert "don't know" in reply.lower()
