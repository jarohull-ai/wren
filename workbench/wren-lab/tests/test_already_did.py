"""Already-did-it door (V40.10): the count-off test in full.

Turn 1 "everybody count off" -> Wren says "I'm here" and the
ledger records it. Turn 2 "count off again, I need to know if
everybody's here" -> the door matches (same action, same person,
same context, in window, outcome ok) and stashes a 1-3 line fact
for the brain. A different person, a different context, a failed
outcome, or an explicit redo must NOT match as "already did it".
An uncertain match returns the uncertain signal — a question,
never a silent repeat and never a silent skip. All against temp
trees — never the dev self/.
"""

import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import action_ledger as ledger  # noqa: E402
from tools import dialogue_state as ds  # noqa: E402
from tools import last_turn as lt  # noqa: E402

NOW = time.time()


def _count_off(base, at=NOW, for_whom="room",
               context="room:count_off", outcome="ok", said="I'm here"):
    return ledger.record(
        base, action="count_off",
        canonical="say I am here (roll call)", said=said,
        for_whom=for_whom, context=context, source="asked",
        outcome=outcome, at=at)


def _ask(base, **kw):
    kw.setdefault("action", "count_off")
    kw.setdefault("canonical", "say I am here")
    kw.setdefault("for_whom", "room")
    kw.setdefault("context", "room:count_off")
    kw.setdefault("now", NOW)
    return ledger.already_did(base, **kw)


def test_same_action_twice_matches(tmp_path):
    _count_off(tmp_path)
    status, entry = _ask(tmp_path)
    assert status == "match", status
    assert entry is not None and entry["said"] == "I'm here"


def test_same_action_twice_after_intervening_turn(tmp_path):
    # The one-slot situation is overwritten by an intervening
    # turn; the ledger still matches — that is the point.
    _count_off(tmp_path)
    ledger.record(tmp_path, action="tell_time",
                  canonical="what time is it", said="It is 5 o clock",
                  for_whom="owner", context="", outcome="ok")
    status, entry = _ask(tmp_path)
    assert status == "match", status
    assert entry["said"] == "I'm here"


def test_small_wording_difference_still_matches(tmp_path):
    _count_off(tmp_path)
    status, _entry = _ask(tmp_path, canonical="Count off!")
    assert status == "match", status
    status, _entry = _ask(tmp_path,
                          canonical="say that you're here")
    assert status == "match", status


def test_different_person_does_not_match(tmp_path):
    _count_off(tmp_path, for_whom="Violet")
    status, entry = _ask(tmp_path, for_whom="Bunny")
    assert status == "no-match", status
    assert entry is None
    # And the reverse: an entry for Bunny never satisfies a
    # request about someone with no entry of their own.
    _count_off(tmp_path, for_whom="Bunny")
    status, entry = _ask(tmp_path, for_whom="Demian")
    assert status == "no-match", status


def test_room_action_does_not_satisfy_personal_request(tmp_path):
    _count_off(tmp_path, for_whom="room")
    status, _entry = _ask(tmp_path, for_whom="Bunny")
    assert status == "no-match", status


def test_different_context_is_uncertain_not_a_match(tmp_path):
    _count_off(tmp_path, context="room:count_off")
    status, entry = _ask(tmp_path, context="room:other_roll_call")
    assert status == "uncertain", status
    assert entry is not None and entry["said"] == "I'm here"
    # The uncertain fact is phrased as a question.
    fact = ledger.stash_fact(entry, uncertain=True, now=NOW)
    assert fact.endswith("?") or "?" in fact


def test_outside_window_is_uncertain_not_a_match(tmp_path):
    _count_off(tmp_path, at=NOW - 3601)
    status, entry = _ask(tmp_path)
    assert status == "uncertain", status
    assert entry is not None
    # Just inside the window still matches.
    _count_off(tmp_path, at=NOW - 3599)
    status, _entry = _ask(tmp_path)
    assert status == "match", status


def test_failed_outcome_does_not_match(tmp_path):
    _count_off(tmp_path, outcome="failed", said=None)
    ledger.record(tmp_path, action="count_off",
                  canonical="say I am here (roll call)",
                  did="Tried to count off and the mic failed",
                  for_whom="room", context="room:count_off",
                  outcome="failed", at=NOW)
    status, entry = _ask(tmp_path)
    assert status == "no-match", status
    assert entry is None


def test_partial_outcome_does_not_match(tmp_path):
    _count_off(tmp_path, outcome="partial", said="I'm...")
    status, entry = _ask(tmp_path)
    assert status == "no-match", status
    assert entry is None


def test_uncertain_match_is_not_a_match(tmp_path):
    # Same action, different context: the caller must be able
    # to tell match / no-match / uncertain apart.
    _count_off(tmp_path, context="room:count_off")
    status, entry = _ask(tmp_path, context="chat:other")
    assert status == "uncertain"
    assert status != "match" and status != "no-match"
    assert entry is not None


def test_no_entry_is_no_match(tmp_path):
    status, entry = _ask(tmp_path)
    assert (status, entry) == ("no-match", None)
    status, entry = _ask(tmp_path, action="", canonical="")
    assert (status, entry) == ("no-match", None)


def test_explicit_redo_bypasses(tmp_path):
    _count_off(tmp_path)
    for kw in ({"force": True}, {"redo": True}):
        status, entry = _ask(tmp_path, **kw)
        assert (status, entry) == ("no-match", None), kw


def test_stash_fact_lines_and_token_budget(tmp_path):
    entry = _count_off(tmp_path, at=NOW - 120)
    fact = ledger.stash_fact(entry, now=NOW)
    assert 1 <= len(fact.splitlines()) <= 3
    assert len(fact) <= 600  # ~150 tokens at chars/4
    assert len(fact) // 4 <= 150
    assert "I'm here" in fact
    assert "room" in fact
    assert "2 minutes ago" in fact


def test_promotion_picks_old_or_repeated_entries(tmp_path):
    # Old + ok -> promoted.
    _count_off(tmp_path, at=NOW - 2000)
    # Recent, once -> not promoted.
    ledger.record(tmp_path, action="save_picture",
                  canonical="save a picture of the screen",
                  did="Saved a picture of the recipe",
                  outcome="ok", at=NOW - 60)
    # Repeated three times, all recent -> promoted as a pattern.
    for _ in range(3):
        ledger.record(tmp_path, action="tell_time",
                      canonical="what time is it",
                      said="It is 5 o clock", outcome="ok", at=NOW - 60)
    rows = ledger.promote_candidates(tmp_path, now=NOW)
    kinds = [r["kind"] for r in rows]
    assert kinds == ["episodic"] * len(rows), rows
    assert all(r["source"] == "self-action" for r in rows)
    assert all(r["text"].startswith("I ") for r in rows)
    assert any("I'm here" in r["text"] for r in rows)
    assert any("5 o clock" in r["text"] for r in rows)
    assert not any("recipe" in r["text"] for r in rows)
    # Promotion writes nothing to the episodic store — the
    # ledger still holds every entry it started with.
    assert len(ledger.load(tmp_path)) == 5


def test_last_turn_reverse_answers_from_ledger(tmp_path):
    _count_off(tmp_path)
    assert lt.is_wren_said_question("What did you just say?")
    assert lt.is_wren_said_question("What did you just tell me?")
    assert lt.is_wren_said_question("What did you just ask me?")
    assert lt.handle_chat_turn("What did you just say?",
                               base=tmp_path) == "I just said: I'm here"
    assert lt.handle_chat_turn("What did you just tell me?",
                               base=tmp_path) == "I just said: I'm here"
    assert lt.handle_chat_turn("What did you just ask me?",
                               base=tmp_path) == "I just asked: I'm here"
    # A topic object never matches — it falls through to recall.
    assert lt.handle_chat_turn(
        "What did you just say about the shelter?",
        base=tmp_path) is None


def test_last_turn_reverse_falls_back_to_situation(tmp_path):
    # No ledger entry at all: the situation's just_happened
    # (Wren's last reply) still answers.
    state = ds.load_state(base=tmp_path)
    state["situation"]["what"] = "What time is it?"
    state["situation"]["just_happened"] = "It is 5 o clock."
    ds.save_state(state, base=tmp_path)
    assert lt.handle_chat_turn("What did you just say?",
                               base=tmp_path) == \
        "I just said: It is 5 o clock."


def test_last_turn_reverse_falls_through_with_no_reply(tmp_path):
    # Nothing recorded anywhere: clean fall-through, no brain,
    # no made-up reply.
    assert lt.handle_chat_turn("What did you just say?",
                               base=tmp_path) is None
    assert lt.handle_chat_turn("What did you just ask me?",
                               base=tmp_path) is None
    assert lt.is_wren_said_question("What did I just say?") is False
    assert lt.is_wren_said_question("Tell me about the weather.") \
        is False


def test_last_turn_owner_shapes_unchanged(tmp_path):
    # The existing "what did I just ask" shapes still answer
    # from the owner's words, untouched by the reverse shape.
    state = ds.load_state(base=tmp_path)
    state["situation"]["what"] = "How many grains of sand?"
    state["situation"]["just_happened"] = "I don't know."
    ds.save_state(state, base=tmp_path)
    assert lt.handle_chat_turn("What did I just ask you about?",
                               base=tmp_path) == \
        "You just asked: How many grains of sand?"
