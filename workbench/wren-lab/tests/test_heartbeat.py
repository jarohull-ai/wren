"""Tests for the heartbeat (tools/heartbeat.py, Bunny Nov 22).

Wren looks at its own lists at random times, about every 10
minutes, checks what it needs to do and makes sure it is
actually doing it, and tells her right away. Pure functions,
no brain, no servers — fakes for the filesystem and the
process list. The delivery store and the reflection pick are
tested here; the GUI tick composes them (see test_gui.py for
the tick leg).
"""

import copy
import json
import random
import sys
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import heartbeat as hb  # noqa: E402
from tools import memory_tiers  # noqa: E402

DAY = date(2026, 11, 22)
DAY_S = "2026-11-22"


# ---------------------------------------------------------------------------
# Cadence
# ---------------------------------------------------------------------------

def test_interval_draw_uniform_7_to_13_minutes_mean_10():
    rng = random.Random(42)
    draws = [hb.draw_next_due(1000.0, rng=rng) - 1000.0
             for _ in range(2000)]
    assert min(draws) >= 7 * 60
    assert max(draws) <= 13 * 60
    assert 570 <= sum(draws) / len(draws) <= 630


def test_is_due_before_and_after():
    state = hb.default_state()
    assert hb.is_due(state, now=1000.0)  # never checked: due now
    state["next_check_at"] = 2000.0
    assert not hb.is_due(state, now=1999.0)
    assert hb.is_due(state, now=2000.0)


def test_advance_after_check_stamps_and_redraws():
    state = hb.default_state()
    rng = random.Random(7)
    hb.advance_after_check(state, now=1000.0, rng=rng)
    assert state["last_check_at"] == 1000.0
    assert state["check_count"] == 1
    assert 1000.0 + 7 * 60 <= state["next_check_at"] \
        <= 1000.0 + 13 * 60


def test_due_check_while_busy_waits_not_skips():
    # A due check that waits because Wren is busy is late, not
    # lost: the caller does not advance until the check runs,
    # so the interval is never re-drawn and the check is never
    # skipped. At the module level that means is_due stays True
    # and next_check_at is unchanged until advance_after_check.
    state = hb.default_state()
    state["next_check_at"] = 1000.0
    assert hb.is_due(state, now=1500.0)
    assert state["next_check_at"] == 1000.0
    assert state["check_count"] == 0


def test_reflection_due_about_one_in_four():
    state = hb.default_state()
    assert hb.reflection_due(state)  # count 0: first check reflects
    state["check_count"] = 1
    assert not hb.reflection_due(state)
    state["check_count"] = 4
    assert hb.reflection_due(state)
    state["check_count"] = 5
    assert not hb.reflection_due(state)


# ---------------------------------------------------------------------------
# List checkers
# ---------------------------------------------------------------------------

def _task(text, status="open", note="", date_s=None, steps=None,
          project="personal"):
    return {"project": project, "text": text, "status": status,
            "note": note, "date": date_s, "steps": steps or []}


def test_tasks_needs_you_is_a_finding():
    found = hb.check_tasks([
        _task("Buy milk", status="needs_you", note="which shop?")])
    assert len(found) == 1
    assert found[0]["key"].startswith("task_needs_you:")
    assert "Buy milk" in found[0]["line"]
    assert "which shop?" in found[0]["line"]
    assert set(found[0]) >= {"key", "line", "fix", "subject"}


def test_tasks_stale_open_task_is_stuck():
    # Relative to today, not a fixed date: a task with no
    # update in 12 days is stuck however late this runs.
    stale_date = (date.today() - timedelta(days=12)).isoformat()
    found = hb.check_tasks([
        _task("Fix the fence", date_s=stale_date)])
    assert len(found) == 1
    assert found[0]["key"].startswith("task_stuck:")
    assert "12 days" in found[0]["line"]


def test_tasks_fresh_open_task_is_not_a_finding():
    fresh_date = (date.today() - timedelta(days=1)).isoformat()
    assert hb.check_tasks([_task("Buy milk", date_s=fresh_date)]) == []
    assert hb.check_tasks([_task("Buy milk")]) == []
    old_done = (date.today() - timedelta(days=12)).isoformat()
    assert hb.check_tasks([
        _task("Buy milk", status="done", date_s=old_done)]) == []


def test_tasks_step_needs_you_rolls_up():
    found = hb.check_tasks([
        _task("Write the paper", steps=[
            {"text": "Draft it", "status": "needs_you",
             "note": "which length?", "date": None}])])
    assert len(found) == 1
    assert found[0]["key"].startswith("task_needs_you:")
    assert "which length?" in found[0]["line"]


def _day_state(items, missed=False, kind="day", routine_name=None,
               date_s="2026-11-22"):
    return (date_s, {"kind": kind, "routine_name": routine_name,
                     "date": date_s, "missed": missed,
                     "items": items})


def test_day_failed_item_reports_its_blocker():
    found = hb.check_day_states([
        _day_state([{"text": "Call the plumber", "status": "failed",
                     "reason": "no answer, line busy"}])])
    assert len(found) == 1
    assert found[0]["key"].startswith("day_failed:")
    assert "no answer" in found[0]["line"]


def test_day_needs_you_reports_what_it_waits_for():
    found = hb.check_day_states([
        _day_state([{"text": "Pick the paint", "status": "needs-you",
                     "reason": "which colour?"}])])
    assert len(found) == 1
    assert found[0]["key"].startswith("day_needs_you:")
    assert "which colour?" in found[0]["line"]


def test_day_missed_surfaced_once():
    found = hb.check_day_states([
        _day_state([{"text": "Water the plants", "status": "todo"},
                    {"text": "Call mum", "status": "doing"},
                    {"text": "Buy milk", "status": "done"}],
                   missed=True)])
    assert len(found) == 1
    assert found[0]["key"].startswith("day_missed:")
    assert "2 item(s)" in found[0]["line"]


def test_day_clean_is_silent():
    assert hb.check_day_states([
        _day_state([{"text": "Buy milk", "status": "done"}])]) == []


def test_routine_missed_heuristic():
    runs = [("morning", "2026-11-15"), ("morning", "2026-11-18"),
            ("morning", "2026-11-20"), ("evening", "2026-11-21")]
    found = hb.check_routine_missed(runs, today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("routine_missed:morning:")
    # The evening routine ran yesterday: not missed.
    assert not any("evening" in f["key"] for f in found)


def test_routine_ran_once_in_the_week_is_not_missed():
    assert hb.check_routine_missed(
        [("morning", "2026-11-18")], today=DAY) == []


def test_reminders_missed():
    missed = [{"text": "Call mum", "date": "2026-11-19",
               "days_overdue": 3}]
    found = hb.check_reminders_missed(missed, today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("reminder_missed:")
    assert "Call mum" in found[0]["line"]
    assert hb.check_reminders_missed(
        [{"text": "Call mum", "date": "2026-11-21",
          "days_overdue": 1}], today=DAY) == []
    assert hb.check_reminders_missed(
        [{"text": "Call mum"}], today=DAY) == []


def test_longrun_paused_reports_its_reason():
    found = hb.check_longrun(
        {"paused": True,
         "pause_reason": "3 failures in a row — paused instead of spinning.",
         "queue": []})
    assert len(found) == 1
    assert found[0]["key"] == "longrun_paused"
    assert "3 failures" in found[0]["line"]


def test_longrun_failures_without_pause_still_reports():
    found = hb.check_longrun({"paused": False, "failures_in_a_row": 3,
                              "queue": []})
    assert len(found) == 1
    assert found[0]["key"] == "longrun_paused"


def test_longrun_old_queued_task():
    found = hb.check_longrun(
        {"paused": False, "failures_in_a_row": 0,
         "queue": [{"text": "Sort the photos", "done": False,
                    "failed": False, "added": "2026-11-10"},
                   {"text": "Done one", "done": True,
                    "failed": False, "added": "2026-11-01"}]})
    assert len(found) == 1
    assert found[0]["key"].startswith("longrun_waiting:")
    assert "Sort the photos" in found[0]["line"]
    assert hb.check_longrun({"paused": False, "failures_in_a_row": 0,
                             "queue": []}) == []


def _loop_row(row_id, loop, created):
    return {"id": row_id, "kind": "semantic", "status": "live",
            "text": "Open loop: " + loop, "topic": "loop",
            "created": created, "access_days": []}


def test_open_loop_old_is_a_finding_young_is_not():
    found = hb.check_open_loops(
        [_loop_row(1, "fix the fence", "2026-11-14"),
         _loop_row(2, "call the plumber", "2026-11-20")], today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("loop_old:")
    assert "fix the fence" in found[0]["line"]
    assert "8 days" in found[0]["line"]


def test_open_loop_past_row_is_not_a_finding():
    row = _loop_row(1, "fix the fence", "2026-11-01")
    row["status"] = "past"
    assert hb.check_open_loops([row], today=DAY) == []


def test_deadline_no_progress():
    found = hb.check_deadlines(
        [{"text": "Pay the rent", "date": "2026-11-23",
          "done": False, "note": ""},
         {"text": "Pay the bill", "date": "2026-11-23",
          "done": False, "note": "paid half"},
         {"text": "Old one", "date": "2026-11-20",
          "done": True, "note": ""},
         {"text": "Far one", "date": "2026-11-30",
          "done": False, "note": ""}],
        today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("deadline_no_progress:")
    assert "Pay the rent" in found[0]["line"]


# ---------------------------------------------------------------------------
# Real-state checks
# ---------------------------------------------------------------------------

def test_file_state_cases(tmp_path):
    missing = tmp_path / "gone.txt"
    assert hb.check_file_state(missing) == "missing"
    empty = tmp_path / "empty.txt"
    empty.write_text("")
    assert hb.check_file_state(empty) == "empty"
    full = tmp_path / "full.txt"
    full.write_text("hello")
    assert hb.check_file_state(full) == "ok"
    # Relative to today, not a fixed date: a "since" of
    # tomorrow is always in the future (stale), a "since" of
    # a month ago is always past (ok).
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    long_ago = (date.today() - timedelta(days=30)).isoformat()
    assert hb.check_file_state(full, since=tomorrow) == "stale"
    assert hb.check_file_state(full, since=long_ago) == "ok"


def test_extract_file_proof():
    assert hb.extract_file_proof("runs/report-2026-11-22.json") == \
        "runs/report-2026-11-22.json"
    assert hb.extract_file_proof("notes.txt (written and read back)") == \
        "notes.txt"
    assert hb.extract_file_proof("the plan ran clean (job 12)") is None
    assert hb.extract_file_proof("") is None
    assert hb.extract_file_proof(None) is None


def test_proof_missing_is_a_finding(tmp_path):
    base = tmp_path
    states = [_day_state(
        [{"text": "Write a note", "status": "done",
          "proof": "note.txt (written and read back)",
          "last_verified_success": "2026-11-22"}], date_s="2026-11-22")]
    found = hb.check_day_item_proofs(states, base=base, today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("proof_missing:")
    assert "file" in found[0]["line"] and "gone" in found[0]["line"]


def test_proof_present_when_file_is_there(tmp_path):
    base = tmp_path
    (base / "workbench").mkdir()
    (base / "workbench" / "shopping-list.txt").write_text("milk\n")
    states = [_day_state(
        [{"text": "Write a shopping list with milk",
          "status": "todo"}], date_s="2026-11-22")]
    found = hb.check_day_item_proofs(states, base=base, today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("proof_present:")
    assert "looks done already" in found[0]["line"]


def test_proof_stale_failure(tmp_path):
    base = tmp_path
    (base / "workbench").mkdir()
    (base / "workbench" / "shopping-list.txt").write_text("milk\n")
    states = [_day_state(
        [{"text": "Write a shopping list with milk",
          "status": "failed", "reason": "could not verify"}],
        date_s="2026-11-22")]
    found = hb.check_day_item_proofs(states, base=base, today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("proof_stale_fail:")


def test_proof_done_with_file_present_is_silent(tmp_path):
    base = tmp_path
    (base / "workbench").mkdir()
    (base / "workbench" / "note.txt").write_text("hello\n")
    states = [_day_state(
        [{"text": "Write a note", "status": "done",
          "proof": "note.txt (written and read back)",
          "last_verified_success": "2026-11-22"}], date_s="2026-11-22")]
    assert hb.check_day_item_proofs(states, base=base, today=DAY) == []


def test_process_alive():
    assert hb.check_process_alive("llama-server",
                                  ["python3", "llama-server", "bash"])
    assert not hb.check_process_alive("llama-server", ["python3"])
    assert hb.check_process_alive("missing", None) is None


def test_steps_job_done_with_open_step_is_a_finding():
    jobs = [{"id": "job-1", "status": "done", "task_text": "Write a note",
             "steps": [{"text": "Write it", "status": "done",
                        "verified": True},
                       {"text": "Read it back", "status": "open"}]}]
    found = hb.check_steps_jobs(jobs, today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("job_open_steps:")


def test_steps_job_done_step_never_verified_is_a_finding():
    jobs = [{"id": "job-2", "status": "done", "task_text": "Write a note",
             "steps": [{"text": "Write it", "status": "done"}]}]
    found = hb.check_steps_jobs(jobs, today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("job_unverified:")


def test_steps_job_clean_is_silent():
    jobs = [{"id": "job-3", "status": "done", "task_text": "Write a note",
             "steps": [{"text": "Write it", "status": "done",
                        "verified": True}]}]
    assert hb.check_steps_jobs(jobs, today=DAY) == []
    assert hb.check_steps_jobs(
        [{"id": "job-4", "status": "failed", "task_text": "x",
          "steps": []}], today=DAY) == []


class _FakeProc:
    def __init__(self, alive):
        self._alive = alive

    def poll(self):
        return None if self._alive else 1


def test_server_alive():
    found = hb.check_server_alive(
        [{"model": "Dolphin3.0-8B.gguf", "proc": _FakeProc(False)}])
    assert len(found) == 1
    assert found[0]["key"].startswith("server_dead:")
    assert hb.check_server_alive(
        [{"model": "Dolphin3.0-8B.gguf", "proc": _FakeProc(True)}]) == []
    assert hb.check_server_alive([{"model": "x"}]) == []


def test_check_never_marks_anything_done():
    tasks = [_task("Fix the fence", date_s="2026-11-10")]
    day_states = [_day_state(
        [{"text": "Write a note", "status": "done",
          "proof": "note.txt (written and read back)"}])]
    before_tasks = copy.deepcopy(tasks)
    before_states = copy.deepcopy(day_states)
    hb.check(inputs={"tasks": tasks, "day_states": day_states,
                     "routine_runs": [], "reminders": [],
                     "deadlines": [], "longrun": {}, "rows": [],
                     "jobs": [], "server_handles": []},
             today=DAY)
    assert tasks == before_tasks
    assert day_states == before_states


def test_check_throwing_reader_skips_that_leg():
    # A garbage input in one leg never stops the check.
    found = hb.check(inputs={"tasks": "not a list",
                             "day_states": None,
                             "routine_runs": None,
                             "reminders": None,
                             "deadlines": None,
                             "longrun": None,
                             "rows": [_loop_row(1, "fix the fence",
                                               "2026-11-14")],
                             "jobs": None,
                             "server_handles": None},
                     today=DAY)
    assert len(found) == 1
    assert found[0]["key"].startswith("loop_old:")


# ---------------------------------------------------------------------------
# Delivery store
# ---------------------------------------------------------------------------

def test_state_round_trip(tmp_path):
    path = tmp_path / "heartbeat.json"
    state = hb.default_state()
    hb.mark_told(state, "task_stuck:abc", today=DAY, at=1000.0)
    assert hb.save_state(state, path=path)
    loaded = hb.load_state(path=path)
    assert loaded["told"]["task_stuck:abc"]["date"] == DAY_S
    assert loaded["check_count"] == 0


def test_state_corrupt_reads_blank(tmp_path):
    path = tmp_path / "heartbeat.json"
    path.write_text("{not json")
    assert hb.load_state(path=path) == hb.default_state()


def test_should_tell_rules():
    state = hb.default_state()
    key = "task_stuck:abc"
    assert hb.should_tell(state, key, today=DAY) == (True, False)
    hb.mark_told(state, key, today=DAY, at=1000.0)
    assert hb.should_tell(state, key, today=DAY) == (False, False)
    # Next day, still true, never replied: one short re-surface.
    assert hb.should_tell(state, key, today=date(2026, 11, 23),
                          last_owner_at=None) == (True, True)
    hb.mark_told(state, key, today=date(2026, 11, 23), at=2000.0,
                 resurfaced=True)
    assert hb.should_tell(state, key, today=date(2026, 11, 23),
                          last_owner_at=None) == (False, False)
    # Replied after it was told: seen, no re-surface.
    state2 = hb.default_state()
    hb.mark_told(state2, key, today=DAY, at=1000.0)
    assert hb.should_tell(state2, key, today=date(2026, 11, 23),
                          last_owner_at=1500.0) == (False, False)
    # Told more than a day ago: fresh telling again.
    assert hb.should_tell(state2, key, today=date(2026, 11, 25),
                          last_owner_at=None) == (True, False)
    # Muted: never told again.
    hb.mark_muted(state2, key, today=DAY)
    assert hb.should_tell(state2, key, today=date(2026, 11, 25),
                          last_owner_at=None) == (False, False)
    assert hb.is_muted(state2, key)


def test_park_and_take_unseen():
    state = hb.default_state()
    findings = [{"key": "a", "line": "A", "fix": "F", "subject": "A"},
                {"key": "b", "line": "B", "fix": "F", "subject": "B"}]
    hb.park_unseen(state, findings)
    hb.park_unseen(state, findings)  # no duplicates
    assert len(state["unseen"]) == 2
    taken = hb.take_unseen(state)
    assert [f["key"] for f in taken] == ["a", "b"]
    assert state["unseen"] == []
    assert hb.take_unseen(state) == []


def test_filter_fresh_splits_tell_and_short():
    state = hb.default_state()
    hb.mark_told(state, "old", today=date(2026, 11, 21), at=1000.0)
    findings = [{"key": "new", "line": "N", "fix": "F", "subject": "N"},
                {"key": "old", "line": "O", "fix": "F", "subject": "O"}]
    tell, short = hb.filter_fresh(findings, state, today=DAY)
    assert [f["key"] for f in tell] == ["new"]
    assert [f["key"] for f in short] == ["old"]
    assert hb.short_line(short[0]).startswith("Still stuck on O")


# ---------------------------------------------------------------------------
# Pause / resume
# ---------------------------------------------------------------------------

def test_run_steps_calls_between_steps_after_every_step():
    from tools import task_steps
    calls = []

    def between(index, step, result):
        calls.append(index)

    out = task_steps.run_steps(
        ["one", "two", "three"], between_steps=between)
    assert calls == [0, 1, 2]
    assert len(out["results"]) == 3


_ON = {"master": True, "network": True,
       "automation": True, "browser_control": True,
       "app_control": False, "background_jobs": True}


def _job(tmp_path, steps):
    from tools import steps_engine as se
    base = tmp_path / "base"
    jobs_dir = base / "jobs"
    runs_dir = base / "runs"
    projs_dir = base / "projects"
    for d in (jobs_dir, runs_dir, projs_dir):
        d.mkdir(parents=True)
    job = se.new_job("plan", 0, "Do the things",
                     [{"text": t, "tool": "write_file"} for t in steps])
    job["status"] = "approved"
    se.save_job(job, jobs_dir=jobs_dir)
    return job, base


def _run(job, base, **kw):
    from tools import steps_engine as se
    kw.setdefault("switches", dict(_ON))
    kw.setdefault("verify_fn",
                  lambda s, r, p, started_at=None: (True, "ok"))
    kw.setdefault("jobs_dir", base / "jobs")
    kw.setdefault("runs_dir", base / "runs")
    kw.setdefault("projects_dir", base / "projects")
    kw.setdefault("permissions_base", base)
    kw.setdefault("today", "2026-11-22")
    return se.run_job(job, **kw)


def _fake_executor(calls):
    def execute(step, pdir, attempt=1):
        calls.append(step.get("text"))
        return {"ok": True, "tool": "test",
                "note": "did %s" % step.get("text")}
    return execute


def test_run_job_saves_after_every_step_and_resumes(tmp_path):
    from tools import steps_engine as se
    job, base = _job(tmp_path, ["Step one", "Step two"])
    calls = []
    report = _run(job, base, executor=_fake_executor(calls))
    assert report.get("done") == 2
    assert calls == ["Step one", "Step two"]
    saved = json.loads((base / "jobs" / (job["id"] + ".json"))
                       .read_text())
    assert [s["status"] for s in saved["steps"]] == ["done", "done"]
    # Resume: add one more open step and re-approve the
    # extended plan. The completed steps are never re-run.
    saved["steps"].append({"text": "Step three", "status": "open",
                           "tool": "write_file"})
    saved["status"] = "approved"
    calls.clear()
    report2 = _run(saved, base, executor=_fake_executor(calls))
    assert calls == ["Step three"]
    assert report2.get("done") == 1


def test_run_job_waits_while_generation_holds_the_slot(tmp_path, monkeypatch):
    from tools import runner, steps_engine as se
    job, base = _job(tmp_path, ["Step one"])
    polls = {"n": 0}

    def busy():
        polls["n"] += 1
        return polls["n"] <= 2

    monkeypatch.setattr(runner, "generation_busy", busy)
    calls = []
    t0 = time.time()
    report = _run(job, base, executor=_fake_executor(calls))
    assert report.get("done") == 1
    assert calls == ["Step one"]
    # Two 0.5s slices of waiting before the step ran.
    assert time.time() - t0 >= 0.9
    assert polls["n"] >= 3


def test_run_job_stop_during_wait_saves_state(tmp_path, monkeypatch):
    from tools import runner, steps_engine as se
    job, base = _job(tmp_path, ["Step one"])
    stop_event = threading.Event()
    polls = {"n": 0}

    def busy():
        polls["n"] += 1
        if polls["n"] == 2:
            stop_event.set()
        return True

    monkeypatch.setattr(runner, "generation_busy", busy)
    calls = []
    report = _run(job, base, executor=_fake_executor(calls),
                  stop_event=stop_event)
    assert calls == []  # the step never started
    assert report.get("stopped") or job.get("status") == "stopped"
    saved = json.loads((base / "jobs" / (job["id"] + ".json"))
                       .read_text())
    assert saved["status"] == "stopped"


# ---------------------------------------------------------------------------
# Reflection
# ---------------------------------------------------------------------------

def _row(row_id, text, kind="semantic", topic="fence", created="2026-11-20",
         access_days=None, identity_field=None, hidden_at=None,
         ref_kind=None, provenance=None, status="live"):
    row = {"id": row_id, "kind": kind, "status": status, "text": text,
           "topic": topic, "created": created,
           "access_days": access_days or [], "frequency": 0,
           "identity_field": identity_field, "hidden_at": hidden_at,
           "ref_kind": ref_kind, "provenance": provenance or []}
    return row


def _store_with_rows(rows):
    return {"next_id": 100, "rows": list(rows)}


def test_is_self_row_names_wren():
    assert hb.is_self_row(_row(1, "Wren likes the colour green",
                               topic="wren"))
    assert hb.is_self_row(_row(2, "Something about Wren",
                               topic="other"))
    assert not hb.is_self_row(_row(3, "I like green", topic="colour"))
    assert not hb.is_self_row(None)
    assert not hb.is_self_row({})


def test_split_delivery_say_think_and_none():
    assert hb.split_delivery(
        "SAY: I think green suits the garden.") == (
            "I think green suits the garden.", True)
    assert hb.split_delivery(
        "THINK: I think green suits the garden.") == (
            "I think green suits the garden.", False)
    assert hb.split_delivery("I think green suits the garden.") == (
        "I think green suits the garden.", False)
    # Case is forgiven; whitespace around the prefix too.
    assert hb.split_delivery("say: I think so.") == (
        "I think so.", True)
    assert hb.split_delivery("  SAY:  I think so.  ") == (
        "I think so.", True)
    # A bare prefix is a wish to speak with nothing to say.
    assert hb.split_delivery("SAY:") == ("", True)
    assert hb.split_delivery("") == ("", False)
    assert hb.split_delivery(None) == ("", False)
    # A prefix anywhere but the start is ordinary words.
    assert hb.split_delivery("I say: tell her.") == (
        "I say: tell her.", False)


def test_pick_skips_hidden_identity_reflection_and_reflected():
    rows = [
        _row(1, "I like green", created="2026-11-20",
             access_days=["2026-11-22"]),
        _row(2, "Hidden fact", hidden_at="2026-11-21"),
        _row(3, "My name is Bunny", identity_field="name"),
        _row(4, "An old opinion", kind="reflection", ref_kind="opinion",
             provenance=[1]),
    ]
    # Row 1 is the only candidate, but it already carries an
    # opinion (row 4's provenance) — so nothing is picked.
    assert hb.pick_reflection_row(rows) is None
    rows = rows[:3]
    picked = hb.pick_reflection_row(rows)
    assert picked is not None and picked["id"] == 1


def test_pick_prefers_recently_accessed():
    rows = [
        _row(1, "Old fact", created="2026-11-10",
             access_days=["2026-11-11"]),
        _row(2, "Recent fact", created="2026-11-12",
             access_days=["2026-11-22"]),
        _row(3, "Newest fact", created="2026-11-21"),
    ]
    assert hb.pick_reflection_row(rows)["id"] == 2


def test_pick_honours_the_watermark():
    rows = [_row(1, "First", created="2026-11-20"),
            _row(2, "Second", created="2026-11-20")]
    wm = {"last_row_id": 1, "last_at": 0}
    assert hb.pick_reflection_row(rows, wm)["id"] == 2
    wm = {"last_row_id": 5, "last_at": 0}
    # Nothing above the watermark: falls back to the best row.
    assert hb.pick_reflection_row(rows, wm)["id"] == 2


def test_store_opinion_shape_and_idempotence():
    store = _store_with_rows([_row(1, "I like green", topic="colour")])
    row = hb.store_opinion(store, store["rows"][0],
                           "I think green suits the garden best.",
                           date=DAY)
    assert row is not None
    assert row["kind"] == "reflection"
    assert row["ref_kind"] == "opinion"
    assert row["provenance"] == [1]
    assert row["confidence"] == 40
    assert row["source"] == "heartbeat reflection"
    assert row["topic"] == "colour"
    # Same topic + same text is not stored twice.
    assert hb.store_opinion(store, store["rows"][0],
                            "I think green suits the garden best.",
                            date=DAY) is None
    # The source row is untouched.
    assert store["rows"][0]["text"] == "I like green"
    assert store["rows"][0]["status"] == "live"


def test_store_opinion_cap_eight():
    store = _store_with_rows([])
    for i in range(8):
        row = hb.store_opinion(
            store, _row(100 + i, "Fact %d" % i, topic="t%d" % i),
            "Opinion %d." % i, date=DAY)
        assert row is not None
    assert hb.store_opinion(store, _row(200, "One more", topic="t9"),
                            "Opinion 9.", date=DAY) is None


def test_opinion_does_not_change_user_model_block():
    people = {"people": {}}
    corrections = []
    store = _store_with_rows([
        _row(1, "You used to feel differently about tea — this may "
                "have changed.", kind="reflection",
             ref_kind="uncertain", topic="tea")])
    before = memory_tiers.build_user_model_block(
        people, corrections, store=store)
    store["rows"].append(
        _row(2, "I think green suits the garden best.",
             kind="reflection", ref_kind="opinion", topic="colour",
             provenance=[1]))
    after = memory_tiers.build_user_model_block(
        people, corrections, store=store)
    assert before == after
    # And the opinion row is not in the block at all.
    assert "green suits the garden" not in after


def test_heartbeat_module_never_touches_chat_directly():
    src = (BASE / "tools" / "heartbeat.py").read_text()
    assert "_append_chat" not in src
    assert "from gui" not in src
    assert "import gui" not in src


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------

def test_gate():
    assert not hb.gate_ok({"master": False,
                           "proactive_think_speak": True})
    assert not hb.gate_ok({"master": True,
                           "proactive_think_speak": False,
                           "alive_mode": False})
    assert hb.gate_ok({"master": True,
                       "proactive_think_speak": True})
    assert hb.gate_ok({"master": True,
                       "proactive_think_speak": False,
                       "alive_mode": True})
