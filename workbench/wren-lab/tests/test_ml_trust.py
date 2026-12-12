"""Tests for tools/ml_trust.py — the provenance gate that
training data must pass.

Only the owner's words go into training. This is what is
left of the old secret scrubber after Bunny ordered the
secret-stripping out (Nov 15 ~04:02 CST): the provenance
check stays, the text is passed through as given.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools import ml_trust as trust


def test_owner_passes():
    ok, _r = trust.check_example(
        {"prompt": "x", "completion": "do this", "source": "owner"})
    assert ok
    ok, _r = trust.check_example(
        {"prompt": "x", "completion": "do this"})
    assert ok  # source defaults to owner
    ok, _r = trust.check_example(
        {"prompt": "x", "completion": "do this",
         "source": "owner-confirmed"})
    assert ok


def test_guest_source_refused():
    ok, reason = trust.check_example(
        {"prompt": "x", "completion": "do this", "source": "guest"})
    assert not ok and "not from the owner" in reason


def test_non_owner_speaker_refused():
    ok, reason = trust.check_example(
        {"prompt": "x", "completion": "do this",
         "speaker": "someone else"})
    assert not ok and "someone else" in reason


def test_not_a_dict_refused():
    ok, _r = trust.check_example("just a string")
    assert not ok
    ok, _r = trust.check_example({"source": "owner"})
    assert not ok


def test_empty_field_refused():
    # A field that is empty carries no training signal —
    # a validity check, not secret-stripping.
    ok, _r = trust.check_example(
        {"prompt": "x", "completion": "  ", "source": "owner"})
    assert not ok
    ok, _r = trust.check_example(
        {"prompt": "", "completion": "do this", "source": "owner"})
    assert not ok


def test_owner_words_pass_through_unchanged():
    # No secret-stripping any more: the owner's words,
    # including a password, go into training as given.
    ok, _r = trust.check_example(
        {"prompt": "x", "completion": "password: hunter2",
         "source": "owner"})
    assert ok
