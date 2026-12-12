"""Tests for Stage 5 S1: the relationship record
(tools/relationship.py) — Wren's own feeling about the
owner, judged by Wren itself, changeable over time.

Stance -10..+10 from 0; kind/patient/apologizing +1,
unkind/impatient/ignoring -1, one event never more than 1;
warm at +4, wary at -4. Every module takes base= (tmp_path)
so tests never touch the real self/relationship.json.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import relationship as rel
from tools import forever_memory as fm


def _record_many(base, text, n, today="2026-11-12"):
    for _ in range(n):
        r = rel.record_turn(text, "owner turn (test)", base=base,
                            today=today)
        assert r["recorded"], r
    return rel._load(base)


def test_kind_moves_stance_and_warm_at_four(tmp_path):
    base = tmp_path
    r = rel.record_turn("Thank you, that was wonderful.",
                        "owner turn (test)", base=base)
    assert r["recorded"] and r["label"] == "kind"
    assert r["stance"] == 1
    assert rel.stance_word(1) == "neutral"
    _record_many(base, "Thank you, that was wonderful.", 3)
    data = rel._load(base)
    assert data["stance"] == 4
    assert rel.stance_word(4) == "warm"
    line = rel.summary_line(base, today="2026-11-12")
    assert line.startswith("Relationship: warm, 4 kind turns, 0 unkind")


def test_one_event_never_moves_more_than_one(tmp_path):
    # A turn stacked with kind cues still moves the stance by 1.
    base = tmp_path
    r = rel.record_turn(
        "Thank you thank you, you are amazing, I love this, "
        "wonderful, brilliant, great job!",
        "owner turn (test)", base=base)
    assert r["recorded"] and r["stance"] == 1


def test_unkind_moves_down_and_wary_at_minus_four(tmp_path):
    base = tmp_path
    _record_many(base, "You are stupid and useless.", 4)
    data = rel._load(base)
    assert data["stance"] == -4
    assert rel.stance_word(-4) == "wary"
    line = rel.summary_line(base, today="2026-11-15")
    assert "last unkind 3 days ago" in line


def test_one_bad_day_cannot_nuke_a_good_history(tmp_path):
    base = tmp_path
    _record_many(base, "Thank you, that was wonderful.", 10)
    assert rel._load(base)["stance"] == 10  # clamped at the ceiling
    r = rel.record_turn("You are stupid and useless.",
                        "owner turn (test)", base=base)
    assert r["stance"] == 9
    assert rel.stance_word(9) == "warm"


def test_floor_holds(tmp_path):
    base = tmp_path
    _record_many(base, "You are stupid and useless.", 15)
    assert rel._load(base)["stance"] == -10
    r = rel.record_turn("You are stupid and useless.",
                        "owner turn (test)", base=base)
    assert r["stance"] == -10


def test_patient_apologizing_up_impatient_down(tmp_path):
    base = tmp_path
    r = rel.record_turn("Take your time, no rush at all.",
                        "owner turn (test)", base=base)
    assert r["label"] == "patient" and r["stance"] == 1
    r = rel.record_turn("I'm sorry, that was my fault.",
                        "owner turn (test)", base=base)
    assert r["label"] == "apologizing" and r["stance"] == 2
    r = rel.record_turn("Hurry up, why haven't you finished?",
                        "owner turn (test)", base=base)
    assert r["label"] == "impatient" and r["stance"] == 1


def test_ignoring_is_caller_observed_not_judged(tmp_path):
    base = tmp_path
    # judge_turn never emits "ignoring" from one turn alone.
    assert rel.judge_turn("hello there")["label"] == "unclear"
    # A caller that saw Wren ignored files it directly.
    r = rel.record_event("ignoring", "Wren asked and got no answer.",
                         "room watch (test)", base=base)
    assert r["ok"] and r["stance"] == -1


def test_unclear_turn_is_never_stored_as_a_feeling(tmp_path):
    base = tmp_path
    # Contentful but stance-neutral: judged unclear, not filed.
    r = rel.record_turn("We fixed the fence together on Tuesday.",
                        "owner turn (test)", base=base)
    assert r["recorded"] is False and r["label"] == "unclear"
    assert rel._load(base)["events"] == []
    assert rel._load(base)["stance"] == 0
    # Kind and unkind cues both firing: unclear too, not a guess.
    r = rel.record_turn("Thank you, you are stupid.",
                        "owner turn (test)", base=base)
    assert r["recorded"] is False and r["label"] == "unclear"
    assert rel._load(base)["events"] == []


def test_no_record_on_content_free_turns(tmp_path):
    base = tmp_path
    for text in ("ok", "yeah", "hmm", "yes", "okay thanks"):
        r = rel.record_turn(text, "owner turn (test)", base=base)
        assert r["recorded"] is False, text
    assert rel._load(base)["events"] == []
    r = rel.record_event("kind", "ok", "owner turn (test)", base=base)
    assert not r["ok"]


def test_correction_relabels_and_recomputes(tmp_path):
    base = tmp_path
    rel.record_turn("Thank you, that was wonderful.",
                    "owner turn (test)", base=base)
    assert rel._load(base)["stance"] == 1
    r = rel.correct_last("unkind", base=base)
    assert r["ok"] and r["stance"] == -1
    event = r["event"]
    assert event["label"] == "unkind"
    assert event["corrected_from"] == "kind"  # history stays visible
    assert event["reasons"]  # the original reasons stay on the event
    # Correcting nothing: a plain refusal, never invented.
    assert not rel.correct_last("kind", base=tmp_path / "empty")["ok"]
    assert not rel.correct_event(99, "kind", base=base)["ok"]


def test_ceiling_replay_not_naive_sum(tmp_path):
    # 12 kind turns clamp at 10; correcting the LAST one to
    # unkind replays the history (climbs to 10, then -1) = 9
    # — not the naive sum of the deltas (11 - 1 = 10).
    # (Correcting the FIRST one would refill to 10 instead:
    # -1 first, then the climb — the replay, not the total,
    # is what the stance is.)
    base = tmp_path
    _record_many(base, "Thank you, that was wonderful.", 12)
    assert rel._load(base)["stance"] == 10
    r = rel.correct_event(12, "unkind", base=base)
    assert r["ok"] and r["stance"] == 9


def test_hidden_topic_consult_before_recording(tmp_path):
    base = tmp_path
    store = fm.empty_store()
    log = fm.empty_corrections()
    # A live row about the topic first — forgetting a topic
    # with nothing stored about it changes nothing.
    fm.store_row(store, "Remember The Neon Owls tickets",
                 importance=60, confidence=70, source="seed",
                 topic="The Neon Owls", date="2026-01-05")
    res = fm.correct(store, "forget everything about The Neon Owls",
                     date="2026-11-12", log=log)
    assert res["changed"]
    assert fm.is_topic_hidden(store, "The Neon Owls")
    # A kind turn about the forgotten topic is refused, never filed.
    r = rel.record_turn("Thank you for the Neon Owls tickets.",
                        "owner turn (test)", base=base,
                        memory_store=store)
    assert r["recorded"] is False
    assert "forgotten topic" in (r.get("reason") or "")
    assert rel._load(base)["events"] == []
    # An unrelated kind turn still records fine.
    r = rel.record_turn("Thank you, that was wonderful.",
                        "owner turn (test)", base=base,
                        memory_store=store)
    assert r["recorded"] is True


def test_brushed_off_topics_never_resurface(tmp_path):
    base = tmp_path
    _record_many(base, "Thank you, that was wonderful.", 4)
    assert rel.summary_line(base) != ""
    rel.note_brushed_off("feelings", base=base)
    # The summary line stops, the feeling answer drops it, and
    # no new feeling event is filed.
    assert rel.summary_line(base) == ""
    assert "dropped it" in (
        rel.handle_feeling_question("how do you feel about me?",
                                    base=base) or "")
    r = rel.record_turn("Thank you, that was wonderful.",
                        "owner turn (test)", base=base)
    assert r["recorded"] is False
    assert rel._load(base)["stance"] == 4  # history kept, frozen


def test_feeling_question_answers_from_the_record(tmp_path):
    base = tmp_path
    # Nothing recorded yet: plainly doesn't know yet.
    reply = rel.handle_feeling_question("how do you feel about me?",
                                        base=base)
    assert reply is not None and "don't know yet" in reply
    # Not a feeling question: None, falls through to the brain.
    assert rel.handle_feeling_question(
        "what did we do on Tuesday?", base=base) is None
    _record_many(base, "Thank you, that was wonderful.", 5)
    rel.record_turn("You are stupid and useless.",
                    "owner turn (test)", base=base,
                    today="2026-11-09")
    reply = rel.handle_feeling_question(
        "how do you feel about me?", base=base, today="2026-11-12")
    assert reply is not None
    assert "warm" in reply  # 5 kind - 1 unkind = 4, still warm
    assert "5 kind turns, 1 unkind" in reply
    assert "3 days ago" in reply
    assert "if I've got it wrong" in reply


def test_prompt_line_is_the_summary_line(tmp_path):
    base = tmp_path
    assert rel.prompt_line(base) == ""
    _record_many(base, "Thank you, that was wonderful.", 2)
    assert rel.prompt_line(base) == rel.summary_line(base)
    assert rel.prompt_line(base).startswith("Relationship: neutral, ")


def test_reasons_ride_on_the_saved_event(tmp_path):
    base = tmp_path
    r = rel.record_turn("Thank you, that was wonderful.",
                        "owner turn (test)", base=base)
    assert r["recorded"]
    saved = rel._load(base)["events"][0]
    assert saved["reasons"]
    assert any("thank" in reason for reason in saved["reasons"])
