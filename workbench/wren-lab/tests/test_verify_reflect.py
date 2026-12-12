"""Tests for V36 verify-and-reflect (tools/self_guide.py) and the
lesson buffer in tools/corrections.py.

The check uses REAL signals only — a tool error, an empty result,
a refusal, a user correction, a needs-you stop — and never makes
an LLM call for the check itself. On failure it writes a one-line
plain-language lesson to the corrections store (capped at the 3
most recent lessons per procedure kind) and demotes the procedure;
a clean run clears the demotion. Master OFF kills the check:
nothing is checked, nothing is stored.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import corrections as corr
from tools import self_guide as guide

ON = {"master": True}
OFF = {"master": False}


def _tree(tmp_path):
    (tmp_path / "self").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_clean_run_verifies_and_clears_demotion(tmp_path):
    base = _tree(tmp_path)
    corr.record_outcome("remind", False, note="failed once", base=base)
    assert corr.status_for("remind", base=base)["status"] == "demoted"
    out = guide.verify_and_reflect(
        "remind", "remind me in 20 minutes to call mum",
        {"ok": True}, base=base, switches=ON)
    assert out["checked"] is True
    assert out["verified"] is True
    assert out["failed"] is False
    assert out["lesson"] is None
    assert corr.status_for("remind", base=base)["status"] == "ok"
    assert corr.lessons_for("remind", base=base) == []


def test_tool_error_writes_a_lesson_and_demotes(tmp_path):
    base = _tree(tmp_path)
    out = guide.verify_and_reflect(
        "do_channel:research", "look up the weather",
        {"ok": False, "error": "search timed out"}, base=base,
        switches=ON)
    assert out["checked"] is True
    assert out["verified"] is False
    assert out["failed"] is True
    assert out["lesson"] is not None
    assert "tool error" in out["lesson"]
    assert "search timed out" in out["lesson"]
    assert "\n" not in out["lesson"]
    assert len(out["lesson"]) <= 300
    lessons = corr.lessons_for("do_channel:research", base=base)
    assert len(lessons) == 1
    assert lessons[0]["lesson"] is True
    assert corr.status_for("do_channel:research",
                           base=base)["status"] == "demoted"
    # The lesson is shown back next time the same kind runs.
    assert "tool error" in guide.lessons_for("do_channel:research",
                                             base=base)
    assert "tool error" in corr.show_back_action("research", base=base)


def test_empty_result_is_a_failure_even_when_ok(tmp_path):
    base = _tree(tmp_path)
    out = guide.verify_and_reflect(
        "do_channel:recall", "what did Nadia like",
        {"ok": True, "empty": True}, base=base, switches=ON)
    assert out["failed"] is True
    assert out["lesson"] is not None
    assert "empty" in out["lesson"]
    assert "never invent" in out["lesson"]


def test_refusal_is_a_failure_with_the_way_that_works(tmp_path):
    base = _tree(tmp_path)
    out = guide.verify_and_reflect(
        "do_channel:ground", "click element 3",
        {"ok": False, "refusal": True}, base=base, switches=ON)
    assert out["failed"] is True
    assert "refused" in out["lesson"]
    assert "try the way that works" in out["lesson"]


def test_user_correction_is_a_failure_and_the_lesson_quotes_it(
        tmp_path):
    base = _tree(tmp_path)
    out = guide.verify_and_reflect(
        "do_channel:research", "look up the weather",
        {"ok": True, "user_correction": "no — use Firefox"},
        base=base, switches=ON)
    assert out["failed"] is True
    assert "no — use Firefox" in out["lesson"]
    assert "do it that way next time" in out["lesson"]


def test_needs_you_is_not_a_failure(tmp_path):
    base = _tree(tmp_path)
    out = guide.verify_and_reflect(
        "do_channel:workbench", "count my steps",
        {"ok": False, "needs_you": True}, base=base, switches=ON)
    assert out["checked"] is True
    assert out["failed"] is False
    assert out["verified"] is False
    assert out["lesson"] is None
    assert corr.lessons_for("do_channel:workbench", base=base) == []
    assert corr.status_for("do_channel:workbench",
                           base=base)["status"] == "ok"


def test_master_off_kills_the_check(tmp_path):
    base = _tree(tmp_path)
    out = guide.verify_and_reflect(
        "do_channel:research", "look up the weather",
        {"ok": False, "error": "search timed out"}, base=base,
        switches=OFF)
    assert out["checked"] is False
    assert out["failed"] is False
    assert out["lesson"] is None
    assert corr.lessons_for("do_channel:research", base=base) == []
    assert corr.status_for("do_channel:research",
                           base=base)["status"] == "ok"


def test_lesson_buffer_keeps_only_the_3_most_recent(tmp_path):
    base = _tree(tmp_path)
    for i in range(4):
        ok, _msg = corr.add_correction(
            "do_channel:research", "lesson %d" % i, base=base,
            lesson=True)
        assert ok
    lessons = corr.lessons_for("do_channel:research", base=base)
    assert [r["rule"] for r in lessons] == [
        "lesson 1", "lesson 2", "lesson 3"]


def test_lesson_cap_never_prunes_owner_rules(tmp_path):
    base = _tree(tmp_path)
    for i in range(2):
        ok, _msg = corr.add_correction(
            "remind", "owner rule %d" % i, base=base)
        assert ok
    for i in range(4):
        ok, _msg = corr.add_correction(
            "remind", "lesson %d" % i, base=base, lesson=True)
        assert ok
    rules = corr.rules_for("remind", base=base)
    assert [r["rule"] for r in rules] == [
        "owner rule 0", "owner rule 1",
        "lesson 1", "lesson 2", "lesson 3"]
    assert len(corr.lessons_for("remind", base=base)) == 3


def test_show_back_action_maps_to_the_do_channel_kind(tmp_path):
    base = _tree(tmp_path)
    guide.verify_and_reflect(
        "do_channel:recall", "what did Nadia like",
        {"ok": False, "empty": True}, base=base, switches=ON)
    assert "empty" in corr.show_back_action("recall", base=base)
    assert corr.show_back_action("research", base=base) == ""
    assert corr.show_back_action("", base=base) == ""


def test_lesson_text_stays_one_short_line(tmp_path):
    base = _tree(tmp_path)
    out = guide.verify_and_reflect(
        "do_channel:research", "x" * 500,
        {"ok": False, "error": "y" * 500}, base=base, switches=ON)
    assert out["lesson"] is not None
    assert "\n" not in out["lesson"]
    assert len(out["lesson"]) <= 300
