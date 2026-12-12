"""Tests for tools/ml_dpo.py — DPO pair capture.

A pair starts quarantined and becomes ready only on
repetition or the owner's explicit say-so. The owner's
words are stored as given — no secret-stripping (Bunny's
order, Nov 15 ~04:02 CST) — and other people's words are
refused at the door. All state lives in a tmp base dir —
never the real self/ tree.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools import ml_dpo


def _base():
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, "self"), exist_ok=True)
    return tmp


def test_capture_starts_quarantined():
    base = _base()
    ok, msg, pid = ml_dpo.capture_pair(
        "write it short", "a very long rambling answer",
        "a short answer", base=base)
    assert ok and pid
    rows = ml_dpo.list_pairs(base=base)
    assert len(rows) == 1
    assert rows[0]["status"] == "quarantined"
    assert rows[0]["seen_count"] == 1
    assert ml_dpo.ready_pairs(base=base) == []


def test_second_sighting_promotes_to_ready():
    base = _base()
    ok, _m, pid = ml_dpo.capture_pair(
        "write it short", "a very long rambling answer",
        "a short answer", base=base)
    ok, msg, pid2 = ml_dpo.capture_pair(
        "write it short", "a different long answer",
        "a short answer", base=base)
    assert ok and pid2 == pid
    assert "seen it twice" in msg
    rows = ml_dpo.ready_pairs(base=base)
    assert len(rows) == 1
    assert rows[0]["confirmed_by"] == "repetition"
    assert rows[0]["seen_count"] == 2


def test_owner_confirm_promotes():
    base = _base()
    ok, _m, pid = ml_dpo.capture_pair(
        "use Firefox", "opened Chrome", "opened Firefox",
        base=base)
    assert ml_dpo.ready_pairs(base=base) == []
    ok, msg = ml_dpo.confirm_pair(pid, base=base)
    assert ok and "ready for training" in msg
    rows = ml_dpo.ready_pairs(base=base)
    assert len(rows) == 1
    assert rows[0]["confirmed_by"] == "owner"


def test_confirm_unknown_pair_refused():
    base = _base()
    ok, msg = ml_dpo.confirm_pair("nope", base=base)
    assert not ok


def test_owner_words_stored_as_given():
    # No secret-stripping any more (Bunny's order, Nov 15
    # ~04:02): the owner's words are stored as given.
    base = _base()
    ok, _m, pid = ml_dpo.capture_pair(
        "log in for me", "I asked for the password",
        "password: hunter2 is the login", base=base)
    assert ok
    path = os.path.join(base, "self", "ml_dpo_pairs.jsonl")
    raw = open(path, encoding="utf-8").read()
    assert "hunter2" in raw
    row = ml_dpo.list_pairs(base=base)[0]
    assert "hunter2" in row["corrected_output"]
    assert "[removed]" not in row["corrected_output"]
    assert "scrub_findings" not in row


def test_other_peoples_words_refused():
    base = _base()
    ok, msg, pid = ml_dpo.capture_pair(
        "say hi", "hello", "hi there", source="guest", base=base)
    assert not ok and pid is None
    assert "not from the owner" in msg
    ok, msg, pid = ml_dpo.capture_pair(
        "say hi", "hello", "hi there", speaker="someone else",
        base=base)
    assert not ok and pid is None
    assert ml_dpo.list_pairs(base=base) == []


def test_empty_field_refused():
    base = _base()
    ok, _m, pid = ml_dpo.capture_pair(
        "say hi", "hello", "", base=base)
    assert not ok and pid is None
    ok, _m, pid = ml_dpo.capture_pair(
        "", "hello", "hi there", base=base)
    assert not ok and pid is None


def test_secret_only_correction_kept():
    # A correction that IS only a bare token used to be
    # refused (it scrubbed to nothing). With the scrubber
    # out, the owner's words go in as given.
    base = _base()
    ok, _m, pid = ml_dpo.capture_pair(
        "what is the key", "I do not know",
        "sk-abcdefghij1234567890", base=base)
    assert ok and pid is not None
    row = ml_dpo.list_pairs(base=base)[0]
    assert row["corrected_output"] == "sk-abcdefghij1234567890"


def test_pair_counts():
    base = _base()
    ml_dpo.capture_pair("a", "bad a", "good a", base=base)
    ml_dpo.capture_pair("b", "bad b", "good b", base=base)
    ml_dpo.capture_pair("a", "bad a2", "good a", base=base)
    counts = ml_dpo.pair_counts(base=base)
    assert counts == {"total": 2, "ready": 1, "quarantined": 1}


def test_different_bad_output_same_pair_id():
    # The pair id is (prompt, corrected) — the bad output
    # may differ between sightings and it is still the same
    # correction.
    base = _base()
    _ok, _m, pid1 = ml_dpo.capture_pair(
        "p", "bad one", "good", base=base)
    _ok, _m, pid2 = ml_dpo.capture_pair(
        "p", "bad two", "good", base=base)
    assert pid1 == pid2
    assert len(ml_dpo.list_pairs(base=base)) == 1
