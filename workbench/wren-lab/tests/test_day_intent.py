"""Tests for the V36 canonical day intent (tools/paraphrase.py):
every way she phrases a day of work lands on the same
canonical intent, and the object words bind to real observed
names before any planning starts. Never plans from raw words.

The existing paraphrase suite (tests/test_stage2_doors.py)
still owns score_paraphrase; this file owns only the day
intent. Live proof — the embedder path with a real model
file — is device-gated (no embedder model in the sandbox);
these tests prove the forgiving-match binding and the
embedder interface with a stub.
"""

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import paraphrase as para

OBSERVED = ["tasks.txt", "notes.txt"]


def _canon(text, observed=None, embedder=None):
    got = para.canonical_day_intent(
        text, observed_names=observed if observed is not None
        else OBSERVED, embedder=embedder)
    return got[0] if got else None


# --- Every phrasing lands on the same canonical ------------------------

@pytest.mark.parametrize("text", [
    "handle my work",
    "handle my work for the day",
    "do my work for the day",
    "do the stuff on my list",
    "do everything on my list",
    "handle everything on my list",
    "take care of everything on the desktop file",
    "take care of everything on the file",
    "handle everything on it",
    "take control of my PC and handle all my work for the day",
    "take control of my pc and handle my work",
    "take over my pc and do my work for the day",
    "open the tasks file on the desktop and handle everything on it",
    "open the tasks file and handle everything on it",
    "do all my tasks for today",
    "handle all my tasks",
    "work through my tasks for the day",
    "do the work on my list",
])
def test_day_phrasings_share_one_canonical(text):
    assert _canon(text) == "handle my work for the day"


def test_non_day_turns_are_not_a_day():
    assert para.canonical_day_intent("what is the weather today") is None
    assert para.canonical_day_intent("talk more") is None
    assert para.canonical_day_intent("what do i have today") is None
    assert para.canonical_day_intent("") is None
    assert para.canonical_day_intent("handle it") is None


def test_negated_day_is_not_a_day():
    assert para.canonical_day_intent("don't handle my work") is None
    assert para.canonical_day_intent("never handle my work") is None


def test_talking_about_the_day_is_not_doing_it():
    assert para.canonical_day_intent(
        "talk more about my work") is None


# --- Object binding ------------------------------------------------------

def test_tasks_file_binds_to_the_real_file():
    _canon, bindings = para.canonical_day_intent(
        "open the tasks file on the desktop and handle everything "
        "on it", observed_names=["tasks.txt"])
    assert bindings["task_file"] == "tasks.txt"
    assert bindings["unbound"] == []


def test_my_work_binds_to_the_only_file():
    _canon, bindings = para.canonical_day_intent(
        "handle my work", observed_names=["tasks.txt"])
    assert bindings["task_file"] == "tasks.txt"


def test_garbled_file_name_still_binds():
    # "taskes" binds to "tasks.txt" — the forgiving match.
    _canon, bindings = para.canonical_day_intent(
        "handle everything on the taskes file",
        observed_names=["tasks.txt"])
    assert bindings["task_file"] == "tasks.txt"


def test_two_files_and_a_generic_phrase_is_unbound_not_guessed():
    _canon, bindings = para.canonical_day_intent(
        "handle everything on it",
        observed_names=["tasks.txt", "notes.txt"])
    assert bindings["task_file"] is None
    assert bindings["unbound"]


def test_no_observed_names_means_unbound_not_invented():
    _canon, bindings = para.canonical_day_intent(
        "take care of everything on the desktop file",
        observed_names=[])
    assert bindings["task_file"] is None
    assert "desktop file" in bindings["unbound"]


def test_embedder_binds_by_similarity():
    # A stub embedder: "tasks file" and "tasks.txt" share a
    # vector, "notes.txt" does not. The interface is the
    # vector_search shape — a callable(text) -> vec.
    def fake_embed(text):
        low = text.lower()
        if "task" in low:
            return [1.0, 0.0, 0.0]
        return [0.0, 1.0, 0.0]

    _canon, bindings = para.canonical_day_intent(
        "open the tasks file and handle everything on it",
        observed_names=["tasks.txt", "notes.txt"],
        embedder=fake_embed)
    assert bindings["task_file"] == "tasks.txt"


def test_broken_embedder_falls_back_to_keywords():
    def bad_embed(text):
        raise RuntimeError("the embedder is down")

    _canon, bindings = para.canonical_day_intent(
        "open the tasks file and handle everything on it",
        observed_names=["tasks.txt"], embedder=bad_embed)
    assert bindings["task_file"] == "tasks.txt"


def test_bind_object_words_directly():
    bindings = para.bind_object_words(
        "do the stuff on my list", ["tasks.txt"])
    assert bindings["task_file"] == "tasks.txt"
    bindings = para.bind_object_words("hello there", ["tasks.txt"])
    assert bindings["task_file"] is None
    assert bindings["unbound"] == []
