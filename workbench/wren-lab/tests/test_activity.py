"""Tests for Stage 3 S3-2: the activity record half
(tools/longrun.py) and the day review's "what did you do
yesterday?" answer (tools/dayreview.py).

One record per thing Wren does alone, with evidence and a
declared blind spot. Measured facts and interpreted claims are
labelled differently. The journal stays the human-readable log
— the same line lands in both. Retention is a month raw, then
summaries only. Everything uses tmp dirs.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import dayreview  # noqa: E402
from tools import longrun as lr  # noqa: E402


def _paths(tmp_path):
    return (tmp_path / "activity.jsonl", tmp_path / "journal.txt",
            tmp_path / "summaries.jsonl")


def test_record_carries_evidence_and_a_declared_blind_spot(tmp_path):
    act, journal, _ = _paths(tmp_path)
    rec = lr.record_activity(
        "Ran the overnight research on the coop build",
        kind="research", tier="measured",
        evidence=["runs/research-2026-11-11.md, 3 sources checked"],
        blind_spots=["I did not see what happened after the app closed."],
        day="2026-11-11", path=act, journal_path=journal)
    assert rec is not None
    assert rec["tier"] == "measured"
    rows = lr.load_activity("2026-11-11", act)
    assert len(rows) == 1
    assert rows[0]["evidence"] == [
        "runs/research-2026-11-11.md, 3 sources checked"]
    assert rows[0]["blind_spots"] == [
        "I did not see what happened after the app closed."]
    # The journal got the same line, human-readable.
    assert "Ran the overnight research" in journal.read_text()
    assert "[measured]" in journal.read_text()


def test_interpreted_claims_are_marked_as_different(tmp_path):
    act, journal, _ = _paths(tmp_path)
    lr.record_activity("Guessed the owner would like the new hinges",
                       kind="choice", tier="interpreted",
                       evidence=["she liked brass before"],
                       blind_spots=["I did not ask her."],
                       day="2026-11-11", path=act, journal_path=journal)
    text = lr.activity_summary("2026-11-11", act, journal)
    assert "interpreted — my reading, not a measured fact" in text
    assert "I did not ask her." in text


def test_yesterday_answer_is_true_including_one_thing_not_seen(tmp_path):
    act, journal, _ = _paths(tmp_path)
    lr.record_activity("Checked the backups and found them current",
                       kind="health", tier="measured",
                       evidence=["backups/2026-11-11-023618, manifest ok"],
                       blind_spots=["I did not open the backup file itself."],
                       day="2026-11-11", path=act, journal_path=journal)
    lr.record_activity("Drafted a reply to Acme Bakery",
                       kind="draft", tier="measured",
                       evidence=["self/desk/drafts.json, draft-1"],
                       blind_spots=["I did not see whether it was sent."],
                       day="2026-11-11", path=act, journal_path=journal)
    answer = lr.what_did_you_do_yesterday(day="2026-11-12",
                                          path=act, journal_path=journal)
    assert "Checked the backups" in answer
    assert "Drafted a reply" in answer
    assert "backups/2026-11-11-023618, manifest ok" in answer
    # The gate: one thing not seen is IN the answer.
    assert "Things I did not see:" in answer
    assert "I did not see whether it was sent." in answer
    # The day-review wrapper gives the same answer.
    assert dayreview.answer_what_did_you_do_yesterday(
        day="2026-11-12", activity_path=act) == answer


def test_empty_yesterday_says_so_plainly(tmp_path):
    act, journal, _ = _paths(tmp_path)
    answer = lr.what_did_you_do_yesterday(day="2026-11-12",
                                          path=act, journal_path=journal)
    assert "did nothing alone that I recorded" in answer
    assert "did not see anything" in answer


def test_retention_a_month_raw_then_summaries_only(tmp_path):
    act, journal, summaries = _paths(tmp_path)
    lr.record_activity("Old routine check", kind="routine",
                       day="2026-10-01", path=act, journal_path=journal)
    lr.record_activity("Old failure", kind="failure",
                       evidence=["it broke"],
                       day="2026-10-01", path=act, journal_path=journal)
    lr.record_activity("Recent check", kind="routine",
                       day="2026-11-11", path=act, journal_path=journal)
    out = lr.prune_activity(today="2026-11-12", path=act,
                            summary_path=summaries)
    assert out == {"summarised_days": 1, "records_dropped": 2}
    kept = lr.load_activity(path=act)
    assert [r["action"] for r in kept] == ["Recent check"]
    summary = json.loads(summaries.read_text().splitlines()[0])
    assert summary["date"] == "2026-10-01"
    assert summary["count"] == 2
    assert summary["failures"] == ["Old failure"]


def test_health_watch_rides_the_longrun_tick(tmp_path):
    act, journal, _ = _paths(tmp_path)
    state = tmp_path / "longrun.json"
    run = lr.LongRun(state_path=state, activity_path=act,
                     journal_path=journal,
                     switches={"longrun_autonomous": True})
    run.enable()
    result = run.tick(health_check_fn=lambda: [
        {"key": "backup_stale",
         "line": "Last backup was 2026-11-01 (11 days ago).",
         "fix": "Run a backup now."}])
    assert "health: Last backup" in result
    rows = lr.load_activity(path=act)
    assert len(rows) == 1
    assert rows[0]["kind"] == "health"
    # A healthy tick stays silent and records nothing.
    run2 = lr.LongRun(state_path=state, activity_path=act,
                      journal_path=journal,
                      switches={"longrun_autonomous": True})
    result = run2.tick(health_check_fn=lambda: [])
    assert "health" not in result
    assert len(lr.load_activity(path=act)) == 1
