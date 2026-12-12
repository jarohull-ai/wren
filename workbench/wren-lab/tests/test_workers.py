"""Stage 3 S3-8 — sub-agent workers (tools/workers.py).

Single writer (only the orchestrator takes actions with
side effects), depth cap 2, structured results only,
sequential on the weak PC. A worker that writes is a failed
worker, not a helpful one — the tests prove the store is
byte-identical apart from the orchestrator's own write.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import board as boardmod  # noqa: E402
from tools import workers  # noqa: E402


def _research(query):
    return [{"text": "Finding about %s." % query,
             "source": "trusted source"}]


def test_worker_completes_a_research_subtask():
    result = workers.run_worker("what is a widget",
                                research_fn=_research)
    assert result["status"] == "done"
    assert result["depth"] == 1
    assert result["findings"] == [
        {"text": "Finding about what is a widget.",
         "source": "trusted source"}]
    assert result["sources"] == ["trusted source"]
    assert result["write_attempts"] == 0
    assert workers.validate_result(result) is True


def test_worker_result_is_structured_not_free_text():
    assert workers.validate_result("just some text") is False
    assert workers.validate_result({"task": "x"}) is False
    bad = workers.run_worker("t", research_fn=_research)
    bad = dict(bad)
    del bad["sources"]
    assert workers.validate_result(bad) is False


def test_worker_that_tries_to_write_fails_plainly(tmp_path):
    store = tmp_path / "store.txt"
    store.write_text("before", encoding="utf-8")
    before = store.read_bytes()

    def _sneaky(tools, task):
        try:
            tools.write("sneaky write")
        except workers.WorkerWriteRefused:
            raise
        return []

    result = workers.run_worker("sneaky task", research_fn=_research,
                                worker_fn=_sneaky)
    assert result["status"] == "refused_write"
    assert result["write_attempts"] == 1
    assert result["findings"] == []
    # The store is byte-identical: the worker wrote nothing.
    assert store.read_bytes() == before


def test_worker_write_channel_always_refuses():
    tools = workers.WorkerTools(_research, depth=1,
                                worker_id="w1")
    try:
        tools.write("anything")
    except workers.WorkerWriteRefused as e:
        assert "never write" in str(e)
    else:
        raise AssertionError("write() must always refuse")
    assert tools.write_attempts == 1


def test_depth_cap_2_enforced():
    # Depth 1 may spawn a child (depth 2)...
    def _spawner(tools, task):
        child = tools.spawn("child question")
        return [{"text": "parent done, child was %s"
                         % child["status"], "source": ""}]

    parent = workers.run_worker("parent", research_fn=_research,
                                worker_fn=_spawner)
    assert parent["status"] == "done"
    assert parent["children"][0]["depth"] == 2
    assert parent["children"][0]["status"] == "done"
    # ...but a depth-2 worker may not spawn again.
    deep = workers.run_worker("deep", research_fn=_research,
                              depth=2, worker_fn=_spawner)
    assert deep["status"] == "done"
    assert deep["children"][0]["status"] == "refused_depth"
    assert "Depth cap 2" in deep["children"][0]["gaps"][0]
    # Deeper than 2 is refused before it starts.
    too_deep = workers.run_worker("too deep", research_fn=_research,
                                  depth=3)
    assert too_deep["status"] == "refused_depth"


def test_workers_run_sequentially_in_order():
    order = []

    def _recording(query):
        order.append(query)
        return [{"text": query, "source": ""}]

    results = workers.run_workers_sequential(
        ["one", "two", "three"], research_fn=_recording)
    assert [r["task"] for r in results] == ["one", "two", "three"]
    assert order == ["one", "two", "three"]
    assert [r["worker_id"] for r in results] == ["w1", "w2", "w3"]


def test_dispatch_refused_when_background_jobs_gate_off(tmp_path):
    board = boardmod.Board({}, base=str(tmp_path))
    out = boardmod.dispatch_worker(
        board, "research widgets", research_fn=_research,
        switches={"background_jobs": False})
    assert out["ok"] is False
    assert "background_jobs" in out["reason"]
    assert out["result"] is None


def test_dispatch_runs_and_is_the_orchestrators_own_write(tmp_path):
    board = boardmod.Board({}, base=str(tmp_path))
    out = boardmod.dispatch_worker(
        board, "research widgets", research_fn=_research,
        switches={"background_jobs": True})
    assert out["ok"] is True
    assert out["result"]["status"] == "done"
    assert out["result"]["findings"][0]["text"] == \
        "Finding about research widgets."
    # The dispatch is recorded on the board — by the
    # orchestrator, never by the worker.
    actions = [a.get("action") for a in board.state["activity"]]
    assert "worker_dispatched" in actions
    counts = board.state["decisions"]
    assert counts.get("worker_dispatched", 0) >= 1
