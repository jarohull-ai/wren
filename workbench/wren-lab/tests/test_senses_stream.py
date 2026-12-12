"""Tests for the senses stream (proactive chattiness rework,
Nov 13, 2026).

The stream is the one feed for all three senses — camera,
screen, audio — a rolling window of the last 200 lines or 2
hours. Each line is scored by three cheap rule-tests before
any model is involved: newness, relevance, feeling (a first,
a big jump, a pattern break). The decide is three-way: speak
now / stay quiet / remember for later.
"""

import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import senses_stream as stream

# The stream window is 2 hours from the wall clock, so the
# test times are real times, not a fixed epoch.
NOW = time.time()


def _path(tmp_path):
    return tmp_path / "senses_stream.json"


def _line(text, source="camera", at=NOW):
    return {"source": source, "text": text, "at": at}


def test_record_and_lines(tmp_path):
    stream.record("camera", "A cat walked across the desk.",
                  at=NOW, path=_path(tmp_path))
    stream.record("audio", "Violet said hello.",
                  at=NOW + 10, path=_path(tmp_path))
    got = stream.lines(path=_path(tmp_path))
    assert [l["text"] for l in got] == [
        "A cat walked across the desk.", "Violet said hello."]
    assert [l["source"] for l in got] == ["camera", "audio"]
    # since= reads only the new lines.
    assert [l["text"] for l in stream.lines(
        path=_path(tmp_path), since=NOW + 5)] == ["Violet said hello."]


def test_record_truncates_long_text(tmp_path):
    stream.record("screen", "x" * 900, at=NOW, path=_path(tmp_path))
    got = stream.lines(path=_path(tmp_path))
    assert len(got[0]["text"]) == 500


def test_record_ignores_empty_text(tmp_path):
    assert stream.record("camera", "   ", at=NOW,
                         path=_path(tmp_path)) is None
    assert stream.lines(path=_path(tmp_path)) == []


def test_old_lines_age_out_of_the_window(tmp_path):
    stream.record("camera", "An old sight.", at=NOW - 3 * 3600,
                  path=_path(tmp_path))
    stream.record("camera", "A fresh sight.", at=NOW,
                  path=_path(tmp_path))
    got = stream.lines(path=_path(tmp_path))
    assert [l["text"] for l in got] == ["A fresh sight."]


def test_content_words_lowercase_minus_stopwords():
    assert stream.content_words("The CAT is on the desk") == {
        "cat", "desk"}
    assert stream.content_words("why do owls hoot") == {
        "owls", "hoot"}


def test_content_overlap_is_jaccard():
    assert stream.content_overlap("A cat on the desk.",
                                  "A cat on the desk.") == 1.0
    assert stream.content_overlap("A cat on the desk.",
                                  "A dog asleep on the rug.") == 0.0
    assert stream.content_overlap("A cat on the desk.",
                                  "A cat asleep on the rug.") == 0.25


def test_is_repeat_blocks_the_same_observation():
    assert stream.is_repeat("A cat walked across the desk.",
                            "A cat walked across the desk.")
    assert not stream.is_repeat("A dog asleep on the rug.",
                                "A cat walked across the desk.")
    assert not stream.is_repeat("A cat walked across the desk.", "")


def test_score_line_same_scene_continuing_is_not_worthy():
    first = _line("The cat is on the desk.", at=NOW)
    second = _line("The cat is on the desk still.", at=NOW + 10)
    result = stream.score_line(second, context={},
                               stream=[first, second])
    assert result["worthy"] is False
    assert result["reasons"] == ["same scene continuing"]


def test_score_line_relevance_alone_does_not_rescue_a_scene():
    # Naming Violet in an unchanged scene is not news — the
    # relevance test adds a reason, but it does not rescue a
    # same-scene line on its own.
    first = _line("Violet is in the room.", at=NOW)
    second = _line("Violet is still in the room.", at=NOW + 10)
    result = stream.score_line(
        second, context={"people_names": ["Violet"]},
        stream=[first, second])
    assert result["worthy"] is False
    assert result["reasons"] == ["same scene continuing"]


def test_score_line_first_from_a_source_is_worthy():
    result = stream.score_line(
        _line("Violet just came into the room."),
        context={"people_names": ["Violet"]}, stream=[])
    assert result["worthy"] is True
    assert any("first from this source" in r
               for r in result["reasons"])
    assert any("names Violet" in r for r in result["reasons"])


def test_score_line_newness_needs_three_new_words():
    first = _line("The cat is on the desk.", at=NOW)
    # Two new words: not enough for newness, and both words
    # were seen before, so no FIRST either.
    second = _line("The cat is on the desk chair.", at=NOW + 10)
    result = stream.score_line(second, context={},
                               stream=[first, second])
    assert result["worthy"] is False
    # Three new words: new.
    third = _line("The cat jumped onto the tall bookshelf now.",
                  at=NOW + 20)
    result = stream.score_line(third, context={},
                               stream=[first, second, third])
    assert result["worthy"] is True
    assert any(r.startswith("new —") for r in result["reasons"])


def test_score_line_first_rescues_a_same_scene_line():
    # Two fresh words never seen in the window: a FIRST — the
    # feeling proxy rescues a line newness called same-scene.
    first = _line("The cat is on the desk.", at=NOW)
    second = _line("The cat is on the desk and a dog arrived.",
                   at=NOW + 10)
    result = stream.score_line(second, context={},
                               stream=[first, second])
    assert result["worthy"] is True
    assert any("first time seeing" in r for r in result["reasons"])


def test_score_line_big_jump_rescues_a_same_scene_line():
    first = _line("Score: 100", source="screen", at=NOW)
    second = _line("Score: 250", source="screen", at=NOW + 10)
    result = stream.score_line(second, context={},
                               stream=[first, second])
    assert result["worthy"] is True
    assert any("score jumped by 150" in r for r in result["reasons"])


def test_score_line_pattern_break_rescues_a_same_scene_line():
    first = _line("The music is playing loudly.", source="audio",
                  at=NOW)
    second = _line("The music stopped.", source="audio", at=NOW + 10)
    result = stream.score_line(second, context={},
                               stream=[first, second])
    assert result["worthy"] is True
    assert any("stopped" in r for r in result["reasons"])


def test_score_line_empty_line_is_not_worthy():
    result = stream.score_line(_line("   "), context={}, stream=[])
    assert result["worthy"] is False


def test_event_density_levels(tmp_path):
    # Quiet: nothing in the window.
    count, level = stream.event_density(path=_path(tmp_path),
                                        now=NOW, context={})
    assert (count, level) == (0, "quiet")
    # Lively: three worthy events (each first from its source).
    for i, source in enumerate(("camera", "screen", "audio")):
        stream.record(source, "Something new happened here %d." % i,
                      at=NOW + i, path=_path(tmp_path))
    count, level = stream.event_density(path=_path(tmp_path),
                                        now=NOW + 10, context={})
    assert count == 3
    assert level == "lively"
    # Busy: five or more.
    for i in range(2):
        stream.record("camera-%d" % i,
                      "Another new thing happened %d." % i,
                      at=NOW + 20 + i, path=_path(tmp_path))
    count, level = stream.event_density(path=_path(tmp_path),
                                        now=NOW + 30, context={})
    assert count == 5
    assert level == "busy"


def _candidate(text="Violet just came into the room.", worthy=True,
               return_condition=None):
    return {"text": text, "topic": "violet", "worthy": worthy,
            "reasons": ["names Violet"],
            "return_condition": return_condition}


def _ctx(**over):
    ctx = {"busy": False, "snoozed": False, "brushed_off": False,
           "repeat": False, "pause": True,
           "last_unprompted_at": None,
           "last_owner_activity_at": None,
           "last_scored_event_at": None}
    ctx.update(over)
    return ctx


def test_decide_brushed_off_and_snoozed_stay_quiet():
    assert stream.decide(
        _candidate(), _ctx(brushed_off=True))["action"] == "quiet"
    assert stream.decide(
        _candidate(), _ctx(snoozed=True))["action"] == "quiet"


def test_decide_not_worthy_and_repeat_stay_quiet():
    assert stream.decide(
        _candidate(worthy=False), _ctx())["action"] == "quiet"
    assert stream.decide(
        _candidate(), _ctx(repeat=True))["action"] == "quiet"


def test_decide_busy_remembers_when_there_is_a_later_moment():
    decision = stream.decide(
        _candidate(return_condition={"kind": "topic",
                                     "value": "violet"}),
        _ctx(busy=True))
    assert decision["action"] == "remember"
    assert "wrong moment" in decision["reason"]


def test_decide_busy_without_a_later_moment_stays_quiet():
    decision = stream.decide(_candidate(), _ctx(busy=True))
    assert decision["action"] == "quiet"
    decision = stream.decide(_candidate(), _ctx(pause=False))
    assert decision["action"] == "quiet"


def test_decide_speaks_at_a_real_pause():
    decision = stream.decide(_candidate(), _ctx())
    assert decision["action"] == "speak"
    assert "moment is right" in decision["reason"]


def test_decide_response_window_waits_for_something_new():
    # She did not answer the last unprompted thought and
    # nothing new happened: quiet.
    decision = stream.decide(
        _candidate(),
        _ctx(last_unprompted_at=NOW, last_owner_activity_at=NOW - 100,
             last_scored_event_at=NOW - 100))
    assert decision["action"] == "quiet"
    assert "didn't answer" in decision["reason"]
    # She responded since: speak.
    decision = stream.decide(
        _candidate(),
        _ctx(last_unprompted_at=NOW, last_owner_activity_at=NOW + 50,
             last_scored_event_at=NOW - 100))
    assert decision["action"] == "speak"
    # A new scored event since: speak.
    decision = stream.decide(
        _candidate(),
        _ctx(last_unprompted_at=NOW, last_owner_activity_at=NOW - 100,
             last_scored_event_at=NOW + 50))
    assert decision["action"] == "speak"
