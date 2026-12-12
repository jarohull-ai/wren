"""Tests for Stage 3 S3-2: the health watch (tools/health_watch.py).

A healthy machine stays silent; a seeded fault fires one line
plus a fix. Repeats are deduped within a day; there is no
daily cap (Bunny, Nov 12 ~05:56 — Wren decides for itself
when enough is enough, so every fresh finding speaks). All
inputs are passed in — no test touches the real machine's
backups, disk, or model files.
"""

import hashlib
import sys
from datetime import date
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import health_watch as hw  # noqa: E402

DAY = date(2026, 11, 12)


def _state(tmp_path):
    return tmp_path / "health_watch.json"


def _healthy(**over):
    kw = dict(today=DAY, last_backup_date="2026-11-11",
              free_bytes=50 * 1024 ** 3, total_bytes=100 * 1024 ** 3,
              model_files=[], failures_in_a_row=0, stuck_tasks=[],
              loops=[], deadlines=[])
    kw.update(over)
    return kw


def test_silent_on_a_healthy_machine(tmp_path):
    found = hw.check_all(state_path=_state(tmp_path), **_healthy())
    assert found == []
    assert hw.format_findings(found) == ""


def test_stale_backup_fires_one_line_plus_fix(tmp_path):
    found = hw.check_all(state_path=_state(tmp_path),
                         **_healthy(last_backup_date="2026-11-01"))
    assert len(found) == 1
    assert found[0]["key"] == "backup_stale"
    assert "2026-11-01" in found[0]["line"]
    assert found[0]["fix"]
    line = hw.format_findings(found)
    assert "Run a backup now" in line


def test_no_backup_at_all_fires(tmp_path):
    found = hw.check_all(state_path=_state(tmp_path),
                         **_healthy(last_backup_date=None))
    assert [f["key"] for f in found] == ["backup_missing"]


def test_corrupt_model_hash_fires_and_missing_file_fires(tmp_path):
    good = tmp_path / "model.gguf"
    good.write_bytes(b"model-bytes")
    digest = hashlib.sha256(b"model-bytes").hexdigest()
    found = hw.check_all(
        state_path=_state(tmp_path),
        **_healthy(model_files=[{"path": str(good), "sha256": digest}]))
    assert found == []
    found = hw.check_all(
        state_path=_state(tmp_path),
        **_healthy(model_files=[{"path": str(good),
                                 "sha256": "0" * 64}]))
    assert [f["key"] for f in found] == ["model_corrupt"]
    assert "do not use it" in found[0]["fix"]
    found = hw.check_all(
        state_path=_state(tmp_path),
        **_healthy(model_files=[{"path": str(tmp_path / "gone.gguf"),
                                 "sha256": None}]))
    assert [f["key"] for f in found] == ["model_missing"]


def test_stuck_task_after_three_failures(tmp_path):
    found = hw.check_all(state_path=_state(tmp_path / "a"),
                         **_healthy(failures_in_a_row=3))
    assert [f["key"] for f in found] == ["task_stuck"]
    found = hw.check_all(state_path=_state(tmp_path / "b"),
                         **_healthy(failures_in_a_row=2))
    assert found == []
    found = hw.check_all(state_path=_state(tmp_path / "c"),
                         **_healthy(stuck_tasks=["polish the shelf"]))
    assert [f["key"] for f in found] == ["task_stuck"]


def test_old_loop_and_deadline_with_no_progress(tmp_path):
    found = hw.check_all(
        state_path=_state(tmp_path),
        **_healthy(loops=[{"person": "Acme", "promise": "pay the invoice",
                           "status": "open", "date": "2026-11-01"}]))
    assert [f["key"] for f in found] == ["loop_old"]
    found = hw.check_all(
        state_path=_state(tmp_path),
        **_healthy(deadlines=[{"text": "finish the shelf",
                               "date": "2026-11-13", "done": False,
                               "note": ""}]))
    assert [f["key"] for f in found] == ["deadline_no_progress"]
    # A deadline with a progress note, or one further out, is fine.
    found = hw.check_all(
        state_path=_state(tmp_path),
        **_healthy(deadlines=[{"text": "finish the shelf",
                               "date": "2026-11-13", "done": False,
                               "note": "hinges fitted"}]))
    assert found == []


def test_repeats_deduped_and_no_cap(tmp_path):
    """Five faults at once all speak (no cap — Bunny, Nov 12
    ~05:56); the same faults stay silent the rest of the day
    (deduped), and speak again on a new day."""
    state = _state(tmp_path)
    kw = _healthy(last_backup_date="2026-11-01",
                  failures_in_a_row=3,
                  loops=[{"person": "Acme", "promise": "pay",
                          "status": "open", "date": "2026-11-01"}],
                  deadlines=[{"text": "finish the shelf",
                              "date": "2026-11-13", "done": False,
                              "note": ""}],
                  free_bytes=100, total_bytes=100 * 1024 ** 3)
    first = hw.check_all(state_path=state, **kw)
    assert len(first) == 5, [f["key"] for f in first]
    assert {f["key"] for f in first} == {
        "backup_stale", "task_stuck", "loop_old",
        "deadline_no_progress", "disk_full"}
    second = hw.check_all(state_path=state, **kw)
    assert second == []  # same faults, same day: deduped, silent
    # A new day speaks again.
    third = hw.check_all(state_path=state, today=date(2026, 11, 13), **{
        k: v for k, v in kw.items() if k != "today"})
    assert len(third) == 5
