"""Tests for Stage 4 S2: teach-by-correction
(tools/corrections.py + the replay hook in
tools/watch_learn.py).

A correction is a one-line rule about HOW a procedure is
done — never a fact about the world, so it lives here, not
in memory. The rule is shown back next time the procedure
runs; a failed run demotes the procedure, a clean run
clears the demotion. All paths take a tmp base — no test
touches the real self/procedure_corrections.json.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import corrections as corr
from tools import watch_learn as wl


def _base(tmp_path):
    return tmp_path


def test_add_rule_and_show_back_in_order(tmp_path):
    base = _base(tmp_path)
    ok, msg = corr.add_correction(
        "open the report", "Always check the price before you email the supplier.",
        base=base)
    assert ok, msg
    ok, msg = corr.add_correction(
        "open the report", "Save a copy before you send anything.",
        base=base)
    assert ok
    rules = corr.rules_for("open the report", base=base)
    assert [r["rule"] for r in rules] == [
        "Always check the price before you email the supplier.",
        "Save a copy before you send anything."]
    text = corr.show_back("open the report", base=base)
    assert "Your corrections for this procedure:" in text
    assert "1. Always check the price" in text
    assert "2. Save a copy" in text
    # Another procedure sees none of it.
    assert corr.rules_for("share it", base=base) == []
    assert corr.show_back("share it", base=base) == ""


def test_rule_must_be_one_short_line(tmp_path):
    base = _base(tmp_path)
    assert not corr.add_correction("open the report", "", base=base)[0]
    assert not corr.add_correction("open the report", "   ", base=base)[0]
    assert not corr.add_correction("open the report", "x" * 301,
                                   base=base)[0]
    assert not corr.add_correction("", "Do it this way.", base=base)[0]
    assert corr.rules_for("open the report", base=base) == []


def test_failure_demotes_and_clean_run_clears(tmp_path):
    base = _base(tmp_path)
    assert corr.status_for("open the report", base=base)["status"] == "ok"
    standing = corr.record_outcome("open the report", False,
                                   "Stuck at step 2.", base=base)
    assert standing["status"] == "demoted"
    assert standing["failures"] == 1
    assert "Stuck at step 2" in standing["reason"]
    standing = corr.record_outcome("open the report", False,
                                   "Stuck again.", base=base)
    assert standing["failures"] == 2
    text = corr.show_back("open the report", base=base)
    assert "failed 2 times" in text
    assert "Stuck again" in text
    standing = corr.record_outcome("open the report", True, base=base)
    assert standing["status"] == "ok"
    assert standing["failures"] == 0
    assert corr.show_back("open the report", base=base) == ""


def test_replay_shows_the_rule_back_and_demotes_on_failure(tmp_path):
    base = _base(tmp_path)
    d = base / "procedures"
    d.mkdir()
    proc = {"name": "open the report", "goal": "open the weekly report",
            "steps": [{"action": "click", "x": 400, "y": 300},
                      {"action": "type", "text": "hello"}]}
    ok, msg, _path = wl.save_procedure(proc, d)
    assert ok, msg
    corr.add_correction("open the report",
                        "Always check the price first.", base=base)

    calls = []

    def good(step):
        calls.append(step)
        return True, "fake did it"

    rep = wl.replay_procedure("open the report", d, engine=good)
    assert rep["status"] == "done"
    assert "Always check the price first." in (rep.get("corrections") or "")
    assert "Always check the price first." in wl.format_replay(rep)
    # A clean run leaves the procedure standing ok.
    assert corr.status_for("open the report", base=base)["status"] == "ok"

    def failing(step):
        calls.append(step)
        return False, "the fake engine failed this one on purpose"

    rep = wl.replay_procedure("open the report", d, engine=failing)
    assert rep["status"] == "failed"
    assert "Always check the price first." in (rep.get("corrections") or "")
    standing = corr.status_for("open the report", base=base)
    assert standing["status"] == "demoted"
    assert standing["failures"] == 1
    # The next show-back carries the demotion warning first.
    text = corr.show_back("open the report", base=base)
    assert text.index("failed 1 time") < text.index("Always check the price")
    # And a clean run after the failure clears it.
    rep = wl.replay_procedure("open the report", d, engine=good)
    assert rep["status"] == "done"
    assert corr.status_for("open the report", base=base)["status"] == "ok"


def test_a_stop_is_not_a_failure(tmp_path):
    base = _base(tmp_path)
    d = base / "procedures"
    d.mkdir()
    proc = {"name": "open the report", "goal": "open the weekly report",
            "steps": [{"action": "click", "x": 400, "y": 300},
                      {"action": "type", "text": "hello"},
                      {"action": "type", "text": "send it to the supplier"}]}
    # A needs-you step ("send") stops the replay — that is a
    # stop, not a failure of the procedure, so it must not
    # demote.
    ok, msg, _path = wl.save_procedure(proc, d)
    assert ok, msg
    corr.add_correction("open the report", "Check the price first.",
                        base=base)
    calls = []

    def good(step):
        calls.append(step)
        return True, "fake did it"

    rep = wl.replay_procedure("open the report", d, engine=good)
    assert rep["status"] == "needs_you"
    assert corr.status_for("open the report", base=base)["status"] == "ok"


def test_no_memory_writing_path():
    source = (BASE / "tools" / "corrections.py").read_text()
    assert "forever_memory" not in source
    assert "append_memory_row" not in source
    assert "learn_from_research" not in source
    assert "import memory" not in source
