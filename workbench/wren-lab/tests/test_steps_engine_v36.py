"""V36 tests for the steps engine (tools/steps_engine.py):
the per-item budget reset, verify-after-every-step, the
fail-small lesson, and the day runner's one re-plan per item.

The main steps-engine suite (tests/test_steps_engine.py)
still owns the engine's core behaviour; this file owns only
what V36 added. Everything here uses tmp dirs, like that
suite. Live proof — real app clicks, real screen grounding —
is device-gated and NOT proven here.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import steps_engine as eng

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": False, "background_jobs": True}


def _dirs(tmp_path):
    jobs = tmp_path / "jobs"
    runs = tmp_path / "runs"
    projs = tmp_path / "projects"
    for d in (jobs, runs, projs):
        d.mkdir(parents=True)
    proj = projs / "steps-test-shelf"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "tasks.md").write_text(
        "- [ ] build the shelf\n", encoding="utf-8")
    return jobs, runs, projs


def _job(steps, project="steps-test-shelf", task_index=0,
         task_text="build the shelf"):
    job = eng.new_job(project, task_index, task_text, steps)
    job["status"] = "approved"
    return job


def _ok_executor(calls):
    def run(step, project_dir, attempt=1):
        calls.append((step["text"], attempt))
        return {"ok": True, "tool": step.get("tool") or "stub",
                "needs_you": False, "verified": True,
                "note": "stub did: %s" % step["text"]}
    return run


def _verify_ok(step, result, project_dir, started_at=None):
    return True, "verified by the test stub"


def _run(job, jobs, runs, projs, **kw):
    kw.setdefault("switches", dict(ON))
    kw.setdefault("verify_fn", _verify_ok)
    kw.setdefault("jobs_dir", jobs)
    kw.setdefault("runs_dir", runs)
    kw.setdefault("projects_dir", projs)
    kw.setdefault("today", "2026-11-11")
    kw.setdefault("permissions_base", jobs.parent)
    return eng.run_job(job, **kw)


# --- Per-item budget reset (the V34 wart) -------------------------------

def test_reset_step_budget_keeps_the_lifetime_total(tmp_path):
    job = _job([{"text": "Step one", "tool": "brain"}])
    job["steps_used"] = 9
    job["steps_used_total"] = 9
    eng.reset_step_budget(job)
    assert job["steps_used"] == 0
    assert job["steps_used_total"] == 9


def test_reset_step_budget_repairs_a_legacy_job(tmp_path):
    job = _job([{"text": "Step one", "tool": "brain"}])
    job["steps_used"] = 9
    del job["steps_used_total"]
    eng.reset_step_budget(job)
    assert job["steps_used"] == 0
    assert job["steps_used_total"] == 9


def test_resumed_job_gets_a_fresh_budget_for_remaining_steps(tmp_path):
    # The V34 wart: a job resumed with steps_used=9 died on
    # arrival. Now the remaining steps run, and the lifetime
    # total still counts everything the job really used.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Step one", "tool": "brain"},
                {"text": "Step two", "tool": "brain"}])
    job["steps_used"] = 9
    job["steps_used_total"] = 9
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls))
    assert rep["done"] == 2
    assert job["status"] == "done"
    assert job["steps_used"] == 2
    assert job["steps_used_total"] == 11


def test_budget_still_stops_a_single_run_at_ten(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Step %d" % i, "tool": "brain"}
                for i in range(12)])
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls))
    assert len(calls) == 10
    assert job["status"] == "needs_you"
    assert "step budget reached" in (job["stop_reason"] or "")


# --- Verify after every step --------------------------------------------

def test_file_write_without_a_file_to_read_back_fails(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    pdir = projs / "steps-test-shelf"
    result = {"ok": True, "tool": "brain",
              "note": "wrote the shopping list"}
    verified, note = eng.default_verify_step(
        {"text": "Write the shopping list to shopping.txt",
         "tool": "brain"}, result, str(pdir))
    assert not verified
    assert "could not read it back" in note


def test_file_write_with_the_file_read_back_passes(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    pdir = projs / "steps-test-shelf"
    (pdir / "shopping.txt").write_text("milk\n", encoding="utf-8")
    result = {"ok": True, "tool": "brain",
              "note": "wrote the shopping list"}
    verified, note = eng.default_verify_step(
        {"text": "Write the shopping list to shopping.txt",
         "tool": "brain"}, result, str(pdir))
    assert verified
    assert "read shopping.txt back" in note


def test_file_write_with_a_carried_read_back_passes(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    pdir = projs / "steps-test-shelf"
    result = {"ok": True, "tool": "brain",
              "note": "wrote the shopping list",
              "read_back": "milk\neggs\n"}
    verified, _note = eng.default_verify_step(
        {"text": "Write the shopping list to shopping.txt",
         "tool": "brain"}, result, str(pdir))
    assert verified


def test_reading_a_file_is_not_a_write_so_it_still_passes(tmp_path):
    # A step that only READS a file must not be failed for
    # not writing one — the read-back rule is for writes.
    jobs, runs, projs = _dirs(tmp_path)
    pdir = projs / "steps-test-shelf"
    result = {"ok": True, "tool": "brain",
              "note": "budget.csv says the fence made the most"}
    verified, _note = eng.default_verify_step(
        {"text": "Read budget.csv and tell me what made the most",
         "tool": "brain"}, result, str(pdir))
    assert verified


def test_app_step_with_no_evidence_is_not_verified(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    pdir = projs / "steps-test-shelf"
    # The executor renamed its tool to "stub" — the step's
    # own tool still names the capability, and an unverified
    # click must not smuggle through on the renamed tool.
    result = {"ok": True, "tool": "stub", "note": "clicked"}
    verified, note = eng.default_verify_step(
        {"text": "Click element 3 in Notepad", "tool": "click"},
        result, str(pdir))
    assert not verified
    assert "not verified" in note


def test_app_step_with_a_read_back_is_verified(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    pdir = projs / "steps-test-shelf"
    result = {"ok": True, "tool": "stub",
              "read_back": "Notepad is now in front"}
    verified, _note = eng.default_verify_step(
        {"text": "Click element 3 in Notepad", "tool": "click"},
        result, str(pdir))
    assert verified


def test_unverified_step_in_a_run_counts_as_failed(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Write the list to list.txt",
                 "tool": "brain"}])
    # The executor says ok but names no file it wrote and
    # carries no read-back: the step ran, but its effect was
    # never verified, so it is failed, not done.
    def executor(step, project_dir, attempt=1):
        return {"ok": True, "tool": "brain", "needs_you": False,
                "verified": False, "note": "wrote it, trust me"}

    # The write step passes the permission gate only with the
    # unattended switch on (a fresh scope has no standing
    # grant for writes) — the verify, not the gate, is what
    # this test proves.
    rep = _run(job, jobs, runs, projs, executor=executor,
               verify_fn=None, draft_fn=lambda t: "",
               switches=dict(ON, unattended=True))
    assert rep["failed"] == 1
    assert job["steps"][0]["status"] == "failed"
    assert "could not verify" in job["steps"][0]["note"]


# --- Fail small: one re-plan per item, one lesson -------------------------

def test_day_runner_gets_one_replan_per_item(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Search for brackets", "tool": "search"}])

    def fail_exec(step, project_dir, attempt=1):
        return {"ok": False, "tool": "stub", "needs_you": False,
                "verified": False, "note": "stub failed"}

    rep = _run(job, jobs, runs, projs, executor=fail_exec,
               draft_fn=lambda t: "1. Try again differently "
                                  "(tool: search)",
               max_replans=1)
    assert job["replans"] == 1
    assert job["status"] == "failed"
    assert "re-planned once" in (job["stop_reason"] or "")


def test_failed_job_writes_one_lesson(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Search for brackets", "tool": "search"}])

    def fail_exec(step, project_dir, attempt=1):
        return {"ok": False, "tool": "stub", "needs_you": False,
                "verified": False, "note": "the browser is missing"}

    _run(job, jobs, runs, projs, executor=fail_exec,
         draft_fn=lambda t: "")
    assert job["status"] == "failed"
    from tools import corrections as corr
    lessons = corr.lessons_for("steps-steps-test-shelf",
                               base=jobs.parent)
    assert len(lessons) == 1
    assert "Search for brackets" in lessons[0]["rule"]
    assert "the browser is missing" in lessons[0]["rule"]


def test_verify_is_the_single_lesson_writer(tmp_path):
    # V36 step 5: the failed job's lesson comes from
    # verify-and-reflect alone — one lesson, one demotion, and
    # the verify dict sits on the job. No second writer.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Search for brackets", "tool": "search"}])

    def fail_exec(step, project_dir, attempt=1):
        return {"ok": False, "tool": "stub", "needs_you": False,
                "verified": False, "note": "the browser is missing"}

    _run(job, jobs, runs, projs, executor=fail_exec,
         draft_fn=lambda t: "")
    assert job["status"] == "failed"
    assert job.get("verify") is not None
    assert job["verify"].get("checked") is True
    assert job["verify"].get("verified") is False
    from tools import corrections as corr
    assert len(corr.lessons_for("steps-steps-test-shelf",
                                base=jobs.parent)) == 1
    standing = corr.status_for("steps-steps-test-shelf",
                               base=jobs.parent)
    assert standing["status"] == "demoted"
    assert standing["failures"] == 1


def test_lessons_shown_before_next_run_and_in_replan(tmp_path):
    # V36 step 5: a lesson from a failed run is shown back
    # before the next run — on the job, and up front in the
    # re-plan prompt when a step fails again.
    jobs, runs, projs = _dirs(tmp_path)
    job1 = _job([{"text": "Search for brackets", "tool": "search"}])

    def fail_exec(step, project_dir, attempt=1):
        return {"ok": False, "tool": "stub", "needs_you": False,
                "verified": False, "note": "the browser is missing"}

    _run(job1, jobs, runs, projs, executor=fail_exec,
         draft_fn=lambda t: "")
    assert job1["status"] == "failed"

    prompts = []
    calls = {"n": 0}

    def flaky_exec(step, project_dir, attempt=1):
        # Fail the first try AND the workaround try, so a re-plan
        # is drafted; the replacement step then runs clean.
        calls["n"] += 1
        if calls["n"] <= 2:
            return {"ok": False, "tool": "stub", "needs_you": False,
                    "verified": False, "note": "the browser is missing"}
        return {"ok": True, "tool": "stub", "needs_you": False,
                "verified": True, "note": "stub did it"}

    def capture_draft(prompt):
        prompts.append(prompt)
        return "1. Try again differently (tool: search)"

    job2 = _job([{"text": "Search for brackets", "tool": "search"}])
    _run(job2, jobs, runs, projs, executor=flaky_exec,
         draft_fn=capture_draft)
    assert job2.get("lessons_shown")
    assert "Search for brackets" in job2["lessons_shown"]
    assert "the browser is missing" in job2["lessons_shown"]
    assert prompts, "a re-plan should have been drafted"
    assert "Lessons from last time" in prompts[0]
    assert "Search for brackets" in prompts[0]


def test_clean_run_clears_demotion(tmp_path):
    # V36 step 5: a clean run clears the demotion the failed
    # run left behind.
    jobs, runs, projs = _dirs(tmp_path)
    job1 = _job([{"text": "Search for brackets", "tool": "search"}])

    def fail_exec(step, project_dir, attempt=1):
        return {"ok": False, "tool": "stub", "needs_you": False,
                "verified": False, "note": "the browser is missing"}

    _run(job1, jobs, runs, projs, executor=fail_exec,
         draft_fn=lambda t: "")
    from tools import corrections as corr
    assert corr.status_for("steps-steps-test-shelf",
                           base=jobs.parent)["status"] == "demoted"

    job2 = _job([{"text": "Build the shelf", "tool": "search"}])
    _run(job2, jobs, runs, projs, executor=_ok_executor([]))
    assert job2["status"] == "done"
    assert job2.get("verify", {}).get("verified") is True
    standing = corr.status_for("steps-steps-test-shelf",
                               base=jobs.parent)
    assert standing["status"] == "ok"
    assert standing["failures"] == 0


def test_needs_you_job_writes_no_lesson(tmp_path):
    # V36 step 5: a job that stops to ask the owner is not a
    # failure — nothing is written, nothing demotes.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Ask which brackets", "tool": "search"}])

    def ask_exec(step, project_dir, attempt=1):
        return {"ok": False, "tool": "stub", "needs_you": True,
                "verified": False, "note": "needs the owner"}

    _run(job, jobs, runs, projs, executor=ask_exec,
         draft_fn=lambda t: "")
    assert job["status"] == "needs_you"
    assert job.get("verify", {}).get("checked") is True
    assert job["verify"].get("verified") is False
    from tools import corrections as corr
    assert corr.lessons_for("steps-steps-test-shelf",
                            base=jobs.parent) == []
    assert corr.status_for("steps-steps-test-shelf",
                           base=jobs.parent)["status"] == "ok"


def test_default_replan_cap_is_still_two(tmp_path):
    # The engine's tested contract is unchanged; the day
    # runner opts into one via max_replans=1.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Search for brackets", "tool": "search"}])

    def fail_exec(step, project_dir, attempt=1):
        return {"ok": False, "tool": "stub", "needs_you": False,
                "verified": False, "note": "stub failed"}

    _run(job, jobs, runs, projs, executor=fail_exec,
         draft_fn=lambda t: "1. Try again differently (tool: search)")
    assert job["replans"] == 2
    assert "re-planned twice" in (job["stop_reason"] or "")
