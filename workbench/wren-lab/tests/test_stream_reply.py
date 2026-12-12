"""Tests for tools/stream_reply.py — think filter + sentence buffer.

The streaming path must never let a reasoning model's private
thinking reach the speaker or the chat log, must never speak a
half sentence, and must never speak a fragment from a reply
that ran out of room.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import stream_reply as sr
from tools import voice as voicemod


def test_filter_no_think_passes_through():
    f = sr.ThinkFilter()
    assert f.feed("Hello world. How are you?") == "Hello world. How are you?"
    tail, unclosed = f.finish()
    assert tail == ""
    assert unclosed is False


def test_filter_paired_think_dropped():
    f = sr.ThinkFilter()
    out = f.feed("Hello <think>I should be careful here</think> world.")
    assert out == "Hello  world."
    assert "<think>" not in out
    assert "careful" not in out


def test_filter_split_tag_across_deltas():
    f = sr.ThinkFilter()
    assert f.feed("Hello <thi") == "Hello "
    assert f.feed("nk>secret</th") == ""
    assert f.feed("ink> world.") == " world."
    tail, unclosed = f.finish()
    assert tail == ""
    assert unclosed is False


def test_filter_split_closer_across_deltas():
    f = sr.ThinkFilter()
    assert f.feed("Say <think>private") == "Say "
    assert f.feed(" thoughts</t") == ""
    assert f.feed("hink> hello.") == " hello."
    tail, _ = f.finish()
    assert tail == ""


def test_filter_unclosed_think_swallows_rest():
    f = sr.ThinkFilter()
    assert f.feed("Hello <think>never closed") == "Hello "
    assert f.feed(" more thinking, no end.") == ""
    tail, unclosed = f.finish()
    assert tail == ""
    assert unclosed is True


def test_filter_think_only_reply_is_empty():
    f = sr.ThinkFilter()
    assert f.feed("<think>all thinking</think>") == ""
    tail, unclosed = f.finish()
    assert tail == ""
    assert unclosed is False
    assert f.saw_think is True


def test_filter_think_at_end():
    f = sr.ThinkFilter()
    assert f.feed("The answer is 42.<think>check: 6*7=42</think>") == \
        "The answer is 42."
    tail, _ = f.finish()
    assert tail == ""


def test_filter_thinking_spelling_and_case():
    f = sr.ThinkFilter()
    out = f.feed("A <THINKING>loud thought</THINKING> B.")
    assert out == "A  B."
    assert "loud" not in out


def test_filter_stray_closer_dropped():
    f = sr.ThinkFilter()
    assert f.feed("Hello </think> world.") == "Hello  world."


def test_filter_less_than_is_not_a_tag():
    f = sr.ThinkFilter()
    assert f.feed("5 < 7 and 9 > 3.") == "5 < 7 and 9 > 3."
    tail, _ = f.finish()
    assert tail == ""


def test_filter_partial_tag_then_not_a_tag():
    # "<th" held, next delta proves it was ordinary text — the
    # held "<th" is re-emitted with the rest, so the words come
    # out exactly as the brain wrote them.
    f = sr.ThinkFilter()
    assert f.feed("I said <th") == "I said "
    assert f.feed("at's the thing.") == "<that's the thing."
    tail, _ = f.finish()
    assert tail == ""


def test_buffer_slow_deltas_one_word_at_a_time():
    b = sr.SentenceBuffer()
    got = []
    for word in "Hello world. How are you today?".split(" "):
        got.extend(b.feed(word + " "))
    assert got == ["Hello world.", "How are you today?"]
    assert b.flush(True) == []


def test_buffer_partial_held_across_deltas():
    b = sr.SentenceBuffer()
    assert b.feed("Hello wo") == []
    assert b.feed("rld. How") == ["Hello world."]
    assert b.feed(" are you?") == ["How are you?"]
    assert b.flush(True) == []


def test_buffer_flush_complete_speaks_remainder():
    b = sr.SentenceBuffer()
    assert b.feed("I am here") == []
    assert b.flush(True) == ["I am here"]


def test_buffer_flush_ran_out_drops_fragment():
    b = sr.SentenceBuffer()
    assert b.feed("First sentence. Second half") == ["First sentence."]
    assert b.flush(False) == []
    assert b.dropped_fragment == "Second half"


def test_buffer_leg_seam_partial_carries():
    # Leg 1 ends mid-sentence; leg 2 completes it. The sentence
    # is spoken once, whole — never split across the seam.
    b = sr.SentenceBuffer()
    assert b.feed("The meeting is at thr") == []
    assert b.feed("ee o'clock. See you there.") == [
        "The meeting is at three o'clock.", "See you there."]
    assert b.flush(True) == []


def test_buffer_matches_voice_split():
    cases = [
        "Hello world. How are you? I am fine!",
        "One. Two! Three? Four",
        "No terminator here",
        "Dr. Smith is here. Really.",
    ]
    for text in cases:
        b = sr.SentenceBuffer()
        got = b.feed(text)
        tail = b.flush(True)
        assert got + tail == voicemod.split_sentences(text), text


def test_filter_then_buffer_end_to_end():
    f = sr.ThinkFilter()
    b = sr.SentenceBuffer()
    deltas = ["Hello <thi", "nk>private</think> world. ",
              "I am here", " to help."]
    spoken = []
    for d in deltas:
        spoken.extend(b.feed(f.feed(d)))
    tail, unclosed = f.finish()
    spoken.extend(b.feed(tail))
    spoken.extend(b.flush(not unclosed))
    assert spoken == ["Hello  world.", "I am here to help."]
    assert not any("<think>" in s for s in spoken)


def test_seam_holds_opening_words_then_releases():
    s = sr.ContinuationSeam()
    words = ("one two three four five six seven eight nine ten "
             "eleven twelve thirteen fourteen. Fifteen.")
    assert s.feed(words) == words
    assert s.is_done is False


def test_seam_short_leg_released_at_finish():
    s = sr.ContinuationSeam()
    assert s.feed("the quick brown fox") == ""
    assert s.finish() == "the quick brown fox"
    assert s.is_done is False


def test_seam_done_sentinel_swallowed():
    s = sr.ContinuationSeam()
    assert s.feed("DONE") == ""
    assert s.finish() == ""
    assert s.is_done is True


def test_seam_done_with_period_swallowed():
    s = sr.ContinuationSeam()
    assert s.feed("DONE. ") == ""
    assert s.finish() == ""
    assert s.is_done is True


def test_seam_done_opening_swallowed_even_when_long():
    s = sr.ContinuationSeam()
    long_done = ("DONE. And then the model kept going with more "
                 "words here to fill the hold and more words.")
    assert s.feed(long_done) == ""
    assert s.is_done is True
    assert s.finish() == ""


def test_seam_ordinary_leg_not_done():
    s = sr.ContinuationSeam()
    text = ("Done with that part, here is the rest of the answer "
            "which keeps going past the hold.")
    assert s.feed(text) == text
    assert s.is_done is False
