"""Human-like ideas (V40.10, Bunny Dec 7 ~22:58 CST):
curiosity, playfulness, owning mistakes (kernel permissions),
looking out for Bunny (the care read), shared moments as
stories, and "give me a sec" when the brain is slow. The
qualities are Johnny 5 + Terminator LIVING ON A COMPUTER —
curious, alive, playful, capable, reliable, protective — NOT
their personalities. Wren is its OWN person with its OWN
personality, they/them.

Flat voice (Piper TTS monotone) and tone/face reading are
NOT built here: Wren transcribes speech to text and reasons
about the text — it does not hear tone, and it does not read
expressions or body language. The care read works from her
WORDS, the way Noor does. Those gaps are reported honestly,
not papered over."""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import care as caremod
from tools import forever_memory as fm
from tools import persona as personamod
from tools import shared_moments as smmod


# --- kernel permissions: curiosity, playfulness, owning mistakes --------


def test_kernel_curiosity_playfulness_owning_mistakes():
    kernel = "\n".join(personamod.KERNEL_LINES)
    assert "ask questions because you are curious" in kernel
    assert "not only when you need something for a task" in kernel
    assert "playful and silly when you want to be" in kernel
    assert "never a canned joke" in kernel
    assert "When you are wrong, say so plainly" in kernel
    assert "I thought X but I was wrong, sorry" in kernel


# --- looking out for Bunny: the care read --------------------------------


def test_care_line_tired_upset_confused():
    assert "go slow" in caremod.care_line(
        "I'm so tired today, I can barely keep my eyes open")
    assert "be gentle" in caremod.care_line(
        "I'm really upset, I feel awful")
    assert "re-explain" in caremod.care_line(
        "I don't understand, can you say that again?")
    assert "never make her feel stupid" in caremod.care_line(
        "I'm confused, this doesn't make sense")


def test_care_line_quiet_when_nothing_is_wrong():
    assert caremod.care_line("What's the weather like?") == ""
    assert caremod.care_line("Tell me a joke") == ""
    assert caremod.care_line("") == ""
    # "retired" is not "tired" — whole words only.
    assert caremod.care_line("My neighbour just retired") == ""


def test_care_line_multiple_signals_join_tired_first():
    line = caremod.care_line(
        "I'm tired and I don't understand any of this")
    assert "go slow" in line
    assert "re-explain" in line
    assert line.index("go slow") < line.index("re-explain")
    assert caremod.read_care_signals(
        "I'm tired and upset") == ["tired", "upset"]


# --- shared moments as stories -------------------------------------------


def test_shared_moment_record_and_story_line(tmp_path):
    row = smmod.record_shared_moment(
        "watched a movie and the cat walked across the desk",
        base=tmp_path)
    assert row is not None
    assert row["kind"] == "episodic"
    assert row.get("shared") is True
    stories = smmod.shared_stories(base=tmp_path)
    assert len(stories) == 1
    assert "cat walked across the desk" in stories[0]["text"]
    line = smmod.story_line(base=tmp_path)
    assert line.startswith("Remember when we watched a movie")
    assert "cat walked across the desk" in line
    # No shared moment yet: no line.
    assert smmod.story_line(base=tmp_path / "empty") == ""


def test_shared_moment_door(tmp_path):
    reply = smmod.handle_shared_moment(
        "remember when we watched that movie", base=tmp_path)
    assert reply is not None
    assert "I'll remember that" in reply
    assert len(smmod.shared_stories(base=tmp_path)) == 1
    reply = smmod.handle_shared_moment(
        "we watched a movie together last night", base=tmp_path)
    assert reply is not None
    assert len(smmod.shared_stories(base=tmp_path)) == 2
    # Ordinary chat is not a shared moment.
    assert smmod.handle_shared_moment(
        "what's the weather like?", base=tmp_path) is None
    assert smmod.handle_shared_moment(
        "remember when we", base=tmp_path) is None
