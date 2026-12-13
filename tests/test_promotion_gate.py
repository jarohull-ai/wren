"""Tests for tools/promotion_gate.py consent flow (no real files touched)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import lessons_memory as lm
from tools import promotion_gate as pg


@pytest.fixture()
def tmp_base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tools" / "ingestion_benchmark.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_memory_indexer_async.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    monkeypatch.setattr(pg, "STATE_PATH", tmp_path / "promotion_state.json")
    monkeypatch.setattr(lm, "STATE_PATH", tmp_path / "lessons.json")
    monkeypatch.setenv("WREN_VAULT_DIR", str(tmp_path / "vault"))
    return tmp_path


class FakeRunner:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __call__(self, cmd, cwd, env, timeout):
        self.calls.append(cmd)
        return self.results.pop(0)


def test_memory_indexer_core_candidate_registered():
    ids = [c["id"] for c in pg.CANDIDATES]
    assert "memory-indexer-core" in ids
    assert "lab-thresholds-tests" in ids


def test_ask_test_hint_when_awaiting_promotion(tmp_base):
    pg.ask_test("ingestion-benchmark", base=tmp_base)
    pg.approve_and_test("ingestion-benchmark", base=tmp_base, runner=FakeRunner([(0, "1 passed")]))
    pg.ask_promote("ingestion-benchmark", base=tmp_base)
    r = pg.ask_test("ingestion-benchmark", base=tmp_base)
    assert r["ok"] is False
    assert "tak, awansuj ingestion-benchmark" in r["error"]


def test_gate_requires_permission_before_test(tmp_base):
    r = pg.approve_and_test("ingestion-benchmark", base=tmp_base, runner=FakeRunner([(0, "1 passed")]))
    assert r["ok"] is False  # no permission asked yet


def test_gate_full_consent_flow_pass(tmp_base):
    found = pg.find_candidate("ingestion-benchmark", base=tmp_base)
    assert found is not None and found["status"] == "detected"
    asked = pg.ask_test("ingestion-benchmark", base=tmp_base)
    assert asked["ok"] and asked["status"] == "awaiting_test_permission"
    tested = pg.approve_and_test("ingestion-benchmark", base=tmp_base,
                                 runner=FakeRunner([(0, "1 passed in 0.1s")]))
    assert tested["passed"] and tested["status"] == "tested_ok"
    asked2 = pg.ask_promote("ingestion-benchmark", base=tmp_base)
    assert asked2["ok"] and asked2["status"] == "awaiting_promotion_permission"
    promoted = pg.approve_promote("ingestion-benchmark", base=tmp_base)
    assert promoted["ok"] and promoted["status"] == "promoted"


def test_gate_fail_then_fix_loop(tmp_base):
    pg.ask_test("ingestion-benchmark", base=tmp_base)
    failed = pg.approve_and_test("ingestion-benchmark", base=tmp_base,
                                 runner=FakeRunner([(1, "FAILED test_x - assert 0")]))
    assert not failed["passed"] and failed["status"] == "tested_failed"
    # Promotion is refused until a passing test exists.
    assert pg.ask_promote("ingestion-benchmark", base=tmp_base)["ok"] is False
    assert pg.ask_fix("ingestion-benchmark", base=tmp_base)["ok"] is True
    fixes = []
    fixed = pg.approve_and_fix("ingestion-benchmark",
                               fix_fn=lambda cid: fixes.append(cid) or "patched",
                               base=tmp_base,
                               runner=FakeRunner([(0, "1 passed")]))
    assert fixes == ["ingestion-benchmark"]
    assert fixed["passed"] and fixed["status"] == "tested_ok"
