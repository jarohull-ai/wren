"""Tests for tools/workflow_memory.py (synthetic episodes, tmp only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import workflow_memory as wm


def _write_eps(tmp_path: Path) -> Path:
    eps = tmp_path / "episodes.jsonl"
    rows = [
        {"ts": 1, "action": "DO: fix MemoryIndexer thresholds test", "ok": False,
         "audit": "REJECT", "summary": "[Goose finished in 30.0s] failed"},
        {"ts": 2, "action": "DO: create MemoryIndexer edge cases test", "ok": False,
         "audit": "REJECT", "summary": "[Goose finished in 10.0s] failed"},
        {"ts": 3, "action": "DO: verify MemoryIndexer with targeted pytest", "ok": True,
         "audit": "Deterministic PASS", "summary": "[Goose finished in 20.0s] ok"},
        {"ts": 4, "action": "DO: run pytest tests/test_slots.py", "ok": True,
         "audit": "Deterministic PASS", "summary": "[Hermes finished in 12.0s] ok"},
        {"ts": 5, "action": "DO: skipped thing", "ok": False,
         "audit": "SKIP (autonomy brake)", "summary": "[Goose finished in 1.0s] skipped"},
    ]
    eps.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return eps


def test_workflow_stats_grouping(tmp_path):
    stats = wm.workflow_stats(_write_eps(tmp_path))
    goose_mem = stats[("goose", "memory-indexer")]
    assert goose_mem["ok"] == 1 and goose_mem["fail"] == 2 and goose_mem["n"] == 3
    assert goose_mem["avg_duration_s"] == 20.0
    assert stats[("hermes", "tests")]["ok"] == 1


def test_summarize_workflows_tags(tmp_path):
    text = wm.summarize_workflows(episodes_path=_write_eps(tmp_path))
    assert "goose/memory-indexer: 1 ok / 2 fail" in text
    assert "hermes/tests: 1 ok / 0 fail" in text
