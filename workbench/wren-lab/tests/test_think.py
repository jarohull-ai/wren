"""Tests for the thinker's own decisions (Stage 4 decisions
step): Wren decides for itself whether a thought needs
thinking through step by step (Bunny, Nov 12 ~05:53).

The decision is about the thought's SHAPE, never its topic:
there is no list of task types that always (or never) get
reasoning. A thought needs working through when it asks why,
weighs options, plans steps, works something out, or holds
two things that do not fit together. A plain observation,
greeting, or single fact does not.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import think as thinkmod


def test_why_question_needs_reasoning():
    out = thinkmod.decide_reasoning("Why did the shelf collapse?")
    assert out["task"] == "reason"
    assert "why" in out["reason"]


def test_weighing_options_needs_reasoning():
    out = thinkmod.decide_reasoning(
        "Should I use plywood or pine for the coop walls?")
    assert out["task"] == "reason"
    assert "weighing" in out["reason"]


def test_planning_steps_needs_reasoning():
    out = thinkmod.decide_reasoning(
        "How do I plan the coop build, first the walls, then the roof?")
    assert out["task"] == "reason"


def test_working_it_out_needs_reasoning():
    out = thinkmod.decide_reasoning(
        "How much will the timber cost in total?")
    assert out["task"] == "reason"


def test_contradiction_needs_reasoning():
    out = thinkmod.decide_reasoning(
        "The invoice says paid but that doesn't match the bank.")
    assert out["task"] == "reason"


def test_plain_observation_does_not():
    assert thinkmod.decide_reasoning(
        "Nadia keeps goats.")["task"] is None
    assert thinkmod.decide_reasoning(
        "It is raining today.")["task"] is None
    assert thinkmod.decide_reasoning(
        "Hello, good morning.")["task"] is None


def test_empty_and_garbage_never_raise():
    assert thinkmod.decide_reasoning("")["task"] is None
    assert thinkmod.decide_reasoning(None)["task"] is None
    assert thinkmod.decide_reasoning(12345)["task"] is None


def test_the_decision_is_about_shape_not_topic():
    # The same topic, two shapes: a fact about maths needs no
    # reasoning, a question that works something out does.
    assert thinkmod.decide_reasoning(
        "The maths homework is due Friday.")["task"] is None
    assert thinkmod.decide_reasoning(
        "How much is the maths homework total?")["task"] == "reason"
