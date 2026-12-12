"""Tests for tools/lessons_memory.py (tmp state + tmp Vault only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import lessons_memory as lm


@pytest.fixture()
def tmp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(lm, "STATE_PATH", tmp_path / "lessons.json")
    monkeypatch.setenv("WREN_VAULT_DIR", str(tmp_path / "vault"))
    return tmp_path


def test_record_and_summarize_groups(tmp_store):
    lm.record_from_outcome("DO: Create tests/test_memory_indexer_edge_cases.py for MemoryIndexer", False, "REJECT", "fail1")
    lm.record_from_outcome("DO: Write complete pytest tests for MemoryIndexer edge cases file", False, "REJECT", "fail2")
    lm.record_from_outcome("DO: Create tests/test_memory_indexer_edge_cases.py for MemoryIndexer", False, "REJECT", "fail1 dup")
    lm.record_user_correction("jestem Jaro")
    summary = lm.summarize_for_planner()
    assert "task_failure/memory-indexer x2" in summary
    assert "user_correction/user x1" in summary
    assert lm.counts() == {"task_failure": 2, "user_correction": 1}  # exact dup deduped
    note = tmp_store / "vault" / "Wren-Knowledge" / "lessons.md"
    assert note.is_file() and "jestem Jaro" in note.read_text(encoding="utf-8")


def test_backfill_idempotent(tmp_store):
    eps = tmp_store / "episodes.jsonl"
    eps.write_text("\n".join([
        json.dumps({"ts": 1, "action": "DO: pytest tests/test_x.py", "ok": False, "audit": "REJECT", "summary": "boom"}),
        json.dumps({"ts": 2, "action": "DO: write docs", "ok": True, "audit": "PASS", "summary": "done"}),
    ]) + "\n", encoding="utf-8")
    assert lm.backfill_from_episodes(eps) == 2
    assert lm.backfill_from_episodes(eps) == 0
    assert lm.counts() == {"task_failure": 1, "task_success": 1}
