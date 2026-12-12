"""Between-steps pause point (Bunny's input queue, Nov 22).

run_steps gains an OPTIONAL between_steps callback — the
heartbeat Q4 shape: pause after each step, answer anything
waiting, continue. Default off: without it the run is exactly
as before. A callback that raises never breaks the run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import task_steps as stepsmod


def test_run_steps_without_callback_is_unchanged():
    result = stepsmod.run_steps(["buy a new kettle", "tidy the desk"])
    assert result["summary"] == (
        "done 0, skipped 1, needs-you 1, failed 0")
    assert [r["status"] for r in result["results"]] == [
        "needs-you", "skipped"]


def test_between_steps_called_after_every_step():
    seen = []

    def _cb(index, step, result):
        seen.append((index, step, result["status"]))

    stepsmod.run_steps(
        ["buy a new kettle", "tidy the desk"], between_steps=_cb)
    assert seen == [
        (0, "buy a new kettle", "needs-you"),
        (1, "tidy the desk", "skipped")]


def test_between_steps_not_called_for_empty_list():
    seen = []
    result = stepsmod.run_steps([], between_steps=seen.append)
    assert seen == []
    assert result["results"] == []


def test_between_steps_exception_never_breaks_the_run():
    def _boom(index, step, result):
        raise RuntimeError("the callback broke")

    result = stepsmod.run_steps(
        ["buy a new kettle", "tidy the desk"], between_steps=_boom)
    assert result["summary"] == (
        "done 0, skipped 1, needs-you 1, failed 0")
    assert [r["status"] for r in result["results"]] == [
        "needs-you", "skipped"]


def test_between_steps_sees_the_step_result():
    details = []

    def _cb(index, step, result):
        details.append(result["detail"])

    stepsmod.run_steps(["buy a new kettle"], between_steps=_cb)
    assert len(details) == 1
    assert "buy a new kettle" in details[0]
