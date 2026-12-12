"""Say it like a person — reasoning-markup stripping (V40.10).

A reasoning brain (Qwen3 and friends) wraps its private thinking in
<think>...</think> blocks. That markup is thinking, never spoken
words and never stored: it must never reach a chat reply, a picture
label, or the forever memory. The live 4B test (Dec 7 ~23:50 CST)
proved the leak is real — the brain's label came back as
"<think>\\n\\n</think>\\n\\nI see the chocolate cake recipe..." and
the raw tags were stored as the label and echoed in the delete
announcement. These tests pin the fix: strip_reasoning_tags drops
the markup, phrase_with_brain returns clean words, and
has_canned_markers flags any line that still carries it.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import say_it as saymod  # noqa: E402


def test_strip_removes_leading_think_block():
    out = saymod.strip_reasoning_tags(
        "<think>\n\n</think>\n\nI see the chocolate cake recipe.")
    assert out == "I see the chocolate cake recipe."
    assert "<think" not in out


def test_strip_removes_think_block_in_the_middle():
    out = saymod.strip_reasoning_tags(
        "I see the cake <think>hmm, flour</think> and I want it.")
    # The block is gone; the gap it leaves is kept as-is.
    assert out == "I see the cake  and I want it."
    assert "<think" not in out


def test_strip_removes_unclosed_think_tag_and_after():
    out = saymod.strip_reasoning_tags("Hello <think>private thoughts")
    assert out == "Hello"


def test_strip_removes_stray_closing_tag():
    out = saymod.strip_reasoning_tags("Hello </think> world")
    assert out == "Hello  world"
    assert "</think" not in out


def test_strip_handles_thinking_variant_and_case():
    out = saymod.strip_reasoning_tags(
        "<THINKING>nope</THINKING>Clean words.")
    assert out == "Clean words."


def test_strip_leaves_plain_text_alone():
    assert saymod.strip_reasoning_tags("Just a plain sentence.") == (
        "Just a plain sentence.")
    assert saymod.strip_reasoning_tags("") == ""
    assert saymod.strip_reasoning_tags(None) == ""


def test_phrase_with_brain_strips_think_tags():
    def _gen(prompt):
        return {"ok": True,
                "text": "<think>\n\n</think>\n\nI see the cake recipe."}
    out = saymod.phrase_with_brain(_gen, "sight", "a cake recipe")
    assert out == "I see the cake recipe."


def test_phrase_with_brain_strips_think_tags_from_plain_string():
    def _gen(prompt):
        return "<think>thinking</think>Short words."
    assert saymod.phrase_with_brain(_gen, "sight", "facts") == (
        "Short words.")


def test_phrase_with_brain_only_think_block_is_silence():
    def _gen(prompt):
        return {"ok": True, "text": "<think>\n\n</think>\n\n"}
    assert saymod.phrase_with_brain(_gen, "sight", "facts") == ""


def test_has_canned_markers_flags_think_tags():
    assert saymod.has_canned_markers(
        "<think>\n\n</think>\n\nHello Bunny.") is True
    assert saymod.has_canned_markers("Hello </think> world") is True
    assert saymod.has_canned_markers("Hello Bunny.") is False
