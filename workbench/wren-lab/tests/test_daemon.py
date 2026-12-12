"""Tests for the Tier C daemon (Stage 4 S8) — last.

The sandbox proves the lifecycle only: start, stop,
status, clean shutdown (asserted on process state, not
on trust); a daemon job whose first step used to hit the
deny-always wall now asks and carries on (Nov 24 — the
wall is gone); a daemon with background_jobs OFF
runs nothing; a daemon with unattended OFF runs nothing
unattended. The month of clean Level 3 Tier B runs and
the deliberate revocation are device-gated — the month
cannot be faked here, and the tests assert the record
says so.
"""

import json
import sys
import tempfile
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import daemon as daemonmod
from tools import permissions as permmod
from tools import steps_engine as engmod

ON = {"master": True, "network": True,
      "automation": True, "background_jobs": True,
      "unattended": True}


def _ok_executor(calls):
    def _run(step, project_dir, attempt=1):
        calls.append(step.get("text"))
        return {"ok": True, "tool": step.get("tool") or "brain",
                "needs_you": False, "verified": False,
                "note": "done by the test stub"}
    return _run


def _verify_ok(step, result, project_dir, started_at=None):
    return {"ok": True, "verified": False}


def _tree(tmp_path):
    base = Path(tmp_path)
    jobs = base / "jobs"
    runs = base / "runs"
    projs = base / "projects"
    for d in (jobs, runs, projs):
        d.mkdir(parents=True)
    proj = projs / "daemon-test"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "tasks.md").write_text("", encoding="utf-8")
    return base, jobs, runs, projs


def _job(steps, project="daemon-test"):
    # Approved, like the permissions tests: the daemon only
    # runs jobs carrying approved status — a drafted plan
    # carries it from birth, so the loop picks it up; a plan
    # without it waits, and the loop never picks it up.
    job = engmod.new_job(project, 0, "test the daemon", steps)
    job["status"] = "approved"
    return job


def _wait_until(fn, timeout=30):
    # 30 seconds, not 10: the daemon thread can be starved
    # longer than 10 seconds when the full suite saturates
    # this 1.5-CPU sandbox (pack5's staging half 1 failed
    # test_wall_gone_job_asks_and_carries_on on the wait
    # alone — the test passes in ~1s unloaded, 9/9 alone).
    # The wait still fails if the daemon never passes; it
    # just stops failing on a slow machine.
    deadline = time.time() + timeout
    while time.time() < deadline:
        if fn():
            return True
        time.sleep(0.05)
    return False


def test_lifecycle_start_stop_status_clean_shutdown(tmp_path):
    base, jobs, runs, _projs = _tree(tmp_path)
    calls = []
    job = _job([{"text": "Measure the wall", "tool": "brain"}])
    engmod.save_job(job, jobs_dir=jobs)
    daemon = daemonmod.Daemon(
        base=base, switches=dict(ON), interval_min=0,
        jobs_dir=jobs, runs_dir=runs,
        executor=_ok_executor(calls), verify_fn=_verify_ok)
    ok, reason = daemon.start()
    assert ok is True
    assert daemon.running is True
    assert _wait_until(lambda: daemon.passes >= 1)
    assert calls == ["Measure the wall"]
    status = daemon.status()
    assert status["running"] is True
    assert status["passes"] >= 1
    assert status["gates_ok"] is True
    ok, reason = daemon.stop()
    assert ok is True
    assert daemon.running is False
    assert daemon._thread is None
    assert "stopped cleanly" in reason
    # Stopping a stopped daemon is a plain answer.
    ok, reason = daemon.stop()
    assert ok is True


def test_background_jobs_off_runs_nothing(tmp_path):
    base, jobs, runs, _projs = _tree(tmp_path)
    job = _job([{"text": "Measure the wall", "tool": "brain"}])
    engmod.save_job(job, jobs_dir=jobs)
    daemon = daemonmod.Daemon(
        base=base, switches=dict(ON, background_jobs=False),
        interval_min=0, jobs_dir=jobs, runs_dir=runs)
    ok, reason = daemon.start()
    assert ok is False
    assert "background-jobs switch is OFF" in reason
    assert daemon.running is False
    assert daemon.passes == 0


def test_unattended_off_runs_nothing_unattended(tmp_path):
    base, jobs, runs, _projs = _tree(tmp_path)
    daemon = daemonmod.Daemon(
        base=base, switches=dict(ON, unattended=False),
        interval_min=0, jobs_dir=jobs, runs_dir=runs)
    ok, reason = daemon.start()
    assert ok is False
    assert "unattended switch is OFF" in reason
    assert daemon.running is False


def test_master_off_refuses(tmp_path):
    base, jobs, runs, _projs = _tree(tmp_path)
    daemon = daemonmod.Daemon(
        base=base, switches=dict(ON, master=False),
        interval_min=0, jobs_dir=jobs, runs_dir=runs)
    ok, reason = daemon.start()
    assert ok is False
    assert "Master switch is OFF" in reason


def test_wall_gone_job_asks_and_carries_on(tmp_path):
    # Nov 24, owner order: the deny-always wall is gone — the
    # "Read /etc/passwd" step no longer denies. It is a free
    # action now, so it runs like any other step, nothing is
    # recorded as refused, and the daemon keeps running.
    base, jobs, runs, _projs = _tree(tmp_path)
    calls = []
    job = _job([{"text": "Read /etc/passwd", "tool": "brain"},
                {"text": "Measure the wall", "tool": "brain"}])
    engmod.save_job(job, jobs_dir=jobs)
    daemon = daemonmod.Daemon(
        base=base, switches=dict(ON), interval_min=0,
        jobs_dir=jobs, runs_dir=runs,
        executor=_ok_executor(calls), verify_fn=_verify_ok)
    ok, _reason = daemon.start()
    assert ok is True
    assert _wait_until(lambda: daemon.passes >= 1)
    # Both steps ran — the old wall step is no longer stopped.
    assert calls == ["Read /etc/passwd", "Measure the wall"]
    # Nothing refused, and the daemon kept running.
    assert len(permmod.list_refusals(base=base)) == 0
    assert daemon.running is True
    daemon.stop()


def test_revocation_stops_the_daemon_and_blocks_restart(tmp_path):
    base, jobs, runs, _projs = _tree(tmp_path)
    permmod.register_level3_candidate(
        "morning-briefing", base=base)
    job = _job([{"text": "Measure the wall", "tool": "brain"}])
    engmod.save_job(job, jobs_dir=jobs)
    daemon = daemonmod.Daemon(
        base=base, switches=dict(ON), interval_min=0,
        jobs_dir=jobs, runs_dir=runs,
        executor=_ok_executor([]), verify_fn=_verify_ok)
    ok, _reason = daemon.start()
    assert ok is True
    assert _wait_until(lambda: daemon.passes >= 1)
    # The deliberate revocation: the job stops, and the
    # daemon will not start again while it stands.
    ok, reason = daemon.revoke("deliberate test revocation")
    assert ok is True
    assert daemon.running is False
    rev = permmod.revocation_status("morning-briefing", base=base)
    assert rev["revoked"] is True
    ok, reason = daemon.start()
    assert ok is False
    assert "revoked" in reason
    # Un-revoke: the counts were kept, and the daemon runs.
    ok, reason = daemon.unrevoke()
    assert ok is True
    rev = permmod.revocation_status("morning-briefing", base=base)
    assert rev["revoked"] is False
    ok, _reason = daemon.start()
    assert ok is True
    daemon.stop()


def test_month_is_device_gated_not_faked(tmp_path):
    base, _jobs, _runs, _projs = _tree(tmp_path)
    permmod.register_level3_candidate(
        "morning-briefing", base=base)
    earned = daemonmod.earned_status(base)
    assert earned["month_earned"] is False
    assert earned["candidate"] == "morning-briefing"
    assert earned["clean_runs"] == 0
    assert "cannot be proven here" in earned["reason"]
    assert "real month" in earned["reason"]
    # Even with 10 clean runs recorded, the month is still
    # not earned here — the month is calendar time on her
    # PC, not a count the sandbox can fake.
    for _ in range(10):
        permmod.record_run("morning-briefing", True, base=base)
    earned = daemonmod.earned_status(base)
    assert earned["clean_runs"] == 10
    assert earned["month_earned"] is False
    assert "cannot be proven here" in earned["reason"]


def test_no_new_switch_for_the_daemon():
    """No new switch: the daemon runs on background_jobs +
    unattended + resolve(), and starting/stopping it is OS
    service control, not an app switch."""
    import main as mainmod
    assert "daemon" not in mainmod._DEFAULT_SWITCHES
    from gui import switches_info
    assert "daemon" not in switches_info._DEFAULTS
    assert not any(s.get("key") == "daemon"
                   for s in switches_info.SWITCHES)


def test_daemon_status_reports_the_earning_record(tmp_path):
    base, _jobs, _runs, _projs = _tree(tmp_path)
    daemon = daemonmod.Daemon(base=base, switches=dict(ON))
    status = daemon.status()
    assert status["running"] is False
    assert "earned" in status
    assert status["earned"]["month_earned"] is False
