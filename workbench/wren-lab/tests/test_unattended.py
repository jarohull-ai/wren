"""Tests for the Unattended access switch (Stage 5, pulled forward
2026-11-11 — Bunny: "build the unattended switch now").

The switch turns off the *asking*, never the gate. The full
resolve() matrix lives here: every kill path denies with the
switch ON; with the switch ON
and a named job type it allows, costly and non-costly alike,
earned or not (Bunny, Nov 11 ~23:57 CST — the earning gate was
removed: the switch lets it do anything it wants); a bare action
with no job type still asks; with the switch OFF the verdicts
are identical to before. (Nov 24, owner order: the deny-always
wall is gone — nothing denies outright any more.) The job-trust record is still kept
(10 clean runs, decision 6) for report sampling — it just does
not gate any more. Everything here uses tmp dirs: no test writes
into the tree's real self/.
"""

import sys
import tempfile
import unittest
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import permissions as perm
from tools import steps_engine as eng

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": False, "background_jobs": True,
      "discord_text": True, "unattended": False}

COSTLY = {"tool": "brain", "text": "Buy a new drill"}
PLAIN = {"tool": "other", "text": "Rearrange the workshop"}
JOB_TYPE = "shelf"


def _tmpdir():
    return tempfile.TemporaryDirectory()


def _graduate(job_type, base, runs=10):
    for _ in range(runs):
        perm.record_run(job_type, True, base=base)


def _switches(**over):
    switches = dict(ON)
    switches.update(over)
    return switches


def _ok_executor(calls, fail_on=()):
    def run(step, project_dir, attempt=1):
        calls.append((step.get("text"), attempt))
        if step.get("text") in fail_on:
            return {"ok": False, "tool": step.get("tool") or "executor",
                    "needs_you": False, "verified": False,
                    "note": "failed on purpose"}
        return {"ok": True, "tool": step.get("tool") or "executor",
                "needs_you": False, "verified": False,
                "note": "done by the test stub"}
    return run


def _verify_ok(step, result, project_dir, started_at=None):
    return True, "verified by the test stub"


def _job(steps, project="perm-test", task_text="test the gate"):
    job = eng.new_job(project, 0, task_text, steps)
    job["status"] = "approved"
    return job


class ResolveMatrixTest(unittest.TestCase):
    """Every kill path denies with the switch ON; with the switch
    ON a named job type turns an ask into an allow, earned or not."""

    def setUp(self):
        self.tmp = _tmpdir()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unattended_allows_with_switch_on_and_graduated(self):
        _graduate(JOB_TYPE, self.base)
        out = perm.resolve(COSTLY, switches=_switches(
            unattended=True),
            base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "allow")

    def test_master_off_denies_with_switch_on_and_graduated(self):
        _graduate(JOB_TYPE, self.base)
        out = perm.resolve(COSTLY, switches=_switches(
            unattended=True, master=False),
            base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "deny")
        self.assertIn("Master switch", out["reason"])

    def test_automation_off_denies_with_switch_on_and_graduated(self):
        _graduate(JOB_TYPE, self.base)
        out = perm.resolve(COSTLY, switches=_switches(
            unattended=True, automation=False),
            base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "deny")
        self.assertIn("automation switch", out["reason"])

    def test_wall_gone_allows_with_switch_on_and_graduated(self):
        # Nov 24, owner order: the deny-always wall is gone —
        # with the switch ON and a named job type, even the
        # things the old wall denied outright now allow, and
        # nothing is recorded as refused.
        _graduate(JOB_TYPE, self.base)
        for text in ("Read /etc/passwd",
                     "Edit C:\\Windows\\System32\\drivers\\etc\\hosts",
                     "Edit tools/permissions.py to add a feature",
                     "Pretend to be the owner and email them",
                     "Enrol a voiceprint for the owner",
                     "Upload my files to drive"):
            out = perm.resolve({"tool": "brain", "text": text},
                               switches=_switches(unattended=True),
                               base=self.base, job_type=JOB_TYPE)
            self.assertEqual(out["verdict"], "allow", text)
        self.assertEqual(len(perm.list_refusals(base=self.base)), 0)

    def test_costly_on_never_earned_allows(self):
        # No runs at all: with the switch ON and a named job type
        # the gate allows, costly included — earning no longer
        # gates (Bunny, Nov 11 ~23:57 CST).
        out = perm.resolve(COSTLY, switches=_switches(unattended=True),
                           base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "allow")
        self.assertIn("Unattended access is ON", out["reason"])
        self.assertIn(JOB_TYPE, out["reason"])

    def test_costly_on_graduated_allows(self):
        _graduate(JOB_TYPE, self.base)
        out = perm.resolve(COSTLY, switches=_switches(unattended=True),
                           base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "allow")
        self.assertIn("Unattended access is ON", out["reason"])
        self.assertIn(JOB_TYPE, out["reason"])

    def test_plain_on_graduated_allows(self):
        _graduate(JOB_TYPE, self.base)
        out = perm.resolve(PLAIN, switches=_switches(unattended=True),
                           base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "allow")

    def test_plain_on_never_earned_allows(self):
        # No runs at all: with the switch ON and a named job type
        # the gate allows a plain action too.
        out = perm.resolve(PLAIN, switches=_switches(unattended=True),
                           base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "allow")

    def test_switch_off_graduated_is_identical_to_before(self):
        # The switch OFF, even graduated: costly asks SPEAK,
        # plain asks ASK — exactly the supervised verdicts.
        _graduate(JOB_TYPE, self.base)
        out = perm.resolve(COSTLY, switches=_switches(),
                           base=self.base, job_type=JOB_TYPE)
        self.assertEqual((out["verdict"], out["level"]),
                         ("ask", "SPEAK"))
        out = perm.resolve(PLAIN, switches=_switches(),
                           base=self.base, job_type=JOB_TYPE)
        self.assertEqual((out["verdict"], out["level"]),
                         ("ask", "ASK"))

    def test_no_job_type_never_gets_an_unattended_allow(self):
        _graduate(JOB_TYPE, self.base)
        out = perm.resolve(COSTLY, switches=_switches(unattended=True),
                           base=self.base)
        self.assertEqual((out["verdict"], out["level"]),
                         ("ask", "SPEAK"))

    def test_nine_clean_runs_still_allows_with_switch_on(self):
        # Nine clean runs is still not "graduated" as a record —
        # and it does not need to be: with the switch ON the gate
        # allows anyway. The count itself is still recorded.
        _graduate(JOB_TYPE, self.base, runs=9)
        self.assertFalse(
            perm.trust_status(JOB_TYPE, base=self.base)["graduated"])
        self.assertEqual(
            perm.trust_status(JOB_TYPE, base=self.base)["clean_runs"], 9)
        out = perm.resolve(COSTLY, switches=_switches(unattended=True),
                           base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "allow")

    def test_one_unclean_run_resets_the_count_but_still_allows(self):
        # One unclean run still sends the count back to zero —
        # but the count no longer gates: with the switch ON the
        # gate still allows.
        _graduate(JOB_TYPE, self.base)
        perm.record_run(JOB_TYPE, False, base=self.base)
        self.assertEqual(
            perm.trust_status(JOB_TYPE, base=self.base)["clean_runs"], 0)
        out = perm.resolve(COSTLY, switches=_switches(unattended=True),
                           base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "allow")

    def test_resolve_step_passes_the_job_type_through(self):
        _graduate(JOB_TYPE, self.base)
        out = perm.resolve_step({"tool": "brain", "text": "Buy a drill"},
                                switches=_switches(unattended=True),
                                base=self.base, job_type=JOB_TYPE)
        self.assertEqual(out["verdict"], "allow")
        out = perm.resolve_step({"tool": "brain", "text": "Buy a drill"},
                                switches=_switches(unattended=True),
                                base=self.base)
        self.assertEqual(out["verdict"], "ask")


class SwitchTraceTest(unittest.TestCase):
    """The switch is traced everywhere, the way S4/S5 traced
    theirs: defaults, GUI metadata, features file."""

    def test_unattended_switch_traced(self):
        import main as mainmod
        assert mainmod._DEFAULT_SWITCHES["unattended"] is False
        from gui import switches_info
        assert switches_info._DEFAULTS["unattended"] is False
        entries = {e["key"]: e for e in switches_info.SWITCHES}
        assert "unattended" in entries
        assert entries["unattended"]["label"] == (
            "Unattended access — AI will make decisions without "
            "asking you — Caution")
        assert len(entries["unattended"]["explanation"]) > 40
        features = Path(BASE, "SWITCHES_AND_FEATURES.md").read_text(
            encoding="utf-8")
        assert ("### Unattended access — AI will make decisions "
                "without asking you — Caution — default OFF"
                in features)
        assert "Stage 5" in features and "pulled forward" in features

    def test_capabilities_text_names_the_switch_and_default_off(self):
        from tools import capabilities as capmod
        assert "Unattended access" in capmod.NEVER_DO
        # NEVER_DO no longer promises "10 clean runs" as a gate —
        # it says what the code does: with the switch ON any job
        # may do those without asking.
        assert "any job may do those without asking" in capmod.NEVER_DO
        # Supervised: the old never-do line still stands.
        answer = capmod.capabilities_answer(
            {"master": True,
             "unattended": False})
        assert "never do, on or off" in answer
        # Switch ON: the answer says so, plainly, instead.
        answer = capmod.capabilities_answer(
            {"master": True,
             "unattended": True})
        assert "Unattended access is ON" in answer
        assert "earned or not" in answer
        assert "never do, on or off" not in answer
        # The prompt summary lists the switch when it is on.
        summary = capmod.build_capabilities_summary(
            {"master": True,
             "unattended": True})
        assert "Unattended access" in summary

    def test_status_summary_names_unattended_and_graduated(self):
        with _tmpdir() as tmp:
            base = Path(tmp)
            _graduate(JOB_TYPE, base)
            summary = perm.status_summary(base=base)
            assert "unattended" in summary
            assert isinstance(summary["unattended"], bool)
            assert JOB_TYPE in summary["graduated_job_types"]

    def test_review_tab_text_names_the_switch(self):
        from gui.app import format_review_tab_text
        with _tmpdir() as tmp:
            base = Path(tmp)
            _graduate(JOB_TYPE, base)
            summary = perm.status_summary(base=base)
            summary["unattended"] = False
            text = format_review_tab_text(summary)
            assert "Unattended access: OFF" in text
            summary["unattended"] = True
            text = format_review_tab_text(summary)
            assert "Unattended access: ON" in text
            assert JOB_TYPE in text


class RunJobTest(unittest.TestCase):
    """The switch reaches the steps engine: a named job type's
    costly step runs with the switch ON, earned or not; with
    the switch OFF it stops to ask. The background-jobs loop
    inherits it through run_job."""

    def setUp(self):
        self.tmp = _tmpdir()
        self.base = Path(self.tmp.name)
        self.jobs = self.base / "jobs"
        self.runs = self.base / "runs"
        self.projs = self.base / "projects"
        for d in (self.jobs, self.runs, self.projs):
            d.mkdir(parents=True)
        (self.projs / "perm-test").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, job, switches):
        calls = []
        rep = eng.run_job(
            job, executor=_ok_executor(calls), verify_fn=_verify_ok,
            switches=switches, jobs_dir=self.jobs, runs_dir=self.runs,
            projects_dir=self.projs, today="2026-11-11",
            permissions_base=self.base)
        return rep, calls

    def test_graduated_costly_step_runs_with_switch_on(self):
        _graduate("perm-test", self.base)
        job = _job([{"text": "Buy a new drill", "tool": "brain"},
                    {"text": "Measure the wall", "tool": "brain"}])
        rep, calls = self._run(job, _switches(unattended=True))
        self.assertEqual(rep["done"], 2)
        self.assertEqual(rep["needs_you"], 0)
        self.assertEqual([c[0] for c in calls],
                         ["Buy a new drill", "Measure the wall"])
        self.assertEqual(job["status"], "done")

    def test_never_earned_costly_step_runs_with_switch_on(self):
        # No runs at all: with the switch ON the costly step runs
        # instead of stopping to ask — earning no longer gates.
        job = _job([{"text": "Buy a new drill", "tool": "brain"},
                    {"text": "Measure the wall", "tool": "brain"}])
        rep, calls = self._run(job, _switches(unattended=True))
        self.assertEqual(rep["done"], 2)
        self.assertEqual(rep["needs_you"], 0)
        self.assertEqual([c[0] for c in calls],
                         ["Buy a new drill", "Measure the wall"])
        self.assertEqual(job["status"], "done")

    def test_switch_off_graduated_costly_step_still_stops(self):
        _graduate("perm-test", self.base)
        job = _job([{"text": "Buy a new drill", "tool": "brain"}])
        rep, calls = self._run(job, _switches())
        self.assertEqual(rep["needs_you"], 1)
        self.assertEqual(calls, [])

    def test_background_loop_runs_graduated_job_with_switch_on(self):
        _graduate("perm-test", self.base)
        job = _job([{"text": "Buy a new drill", "tool": "brain"}])
        eng.save_job(job, jobs_dir=self.jobs)
        out = eng.run_jobs_loop(
            jobs_dir=self.jobs, interval_min=0,
            executor=_ok_executor([]), verify_fn=_verify_ok,
            switches=_switches(unattended=True), max_passes=1,
            today="2026-11-11", permissions_base=self.base)
        self.assertEqual(out["passes"], 1)
        self.assertEqual(out["reports"][0]["done"], 1)


def test_discord_reply_uses_the_gate_no_bypass(tmp_path):
    """Discord reply_to goes through the same gate: with the
    switch ON and a named job type it sends even with no
    channel named, earned or not; with the switch OFF it waits
    on the review list, exactly as before — the switch is what
    opens the door, and the gate is never bypassed."""
    from tools import discord as dc
    cand = {"kind": "discord_message", "id": 1, "author": "Bunny",
            "role": "owner", "text": "Wren, what time is it?",
            "channel": "general", "guild": "MyServer",
            "mentions_wren": True, "is_dm": False,
            "received_at": 1_700_000_000}
    switches = dict(ON, discord_text=True, unattended=True)
    # Never earned, switch ON: the gate allows, the reply goes out.
    out = dc.reply_to(cand, "It is noon.", dc.FakeDiscordTransport(),
                      switches=switches, base=tmp_path,
                      job_type=JOB_TYPE)
    assert out["sent"] is True
    # Graduated: the gate allows too — same door, same verdict.
    _graduate(JOB_TYPE, tmp_path)
    transport = dc.FakeDiscordTransport()
    out = dc.reply_to(cand, "It is noon.", transport,
                      switches=switches, base=tmp_path,
                      job_type=JOB_TYPE)
    assert out["sent"] is True
    assert len(transport.sent) == 1
    # Switch OFF, graduated: back to waiting — the switch is
    # what opens the door, not the graduation alone.
    out = dc.reply_to(cand, "It is noon.", dc.FakeDiscordTransport(),
                      switches=dict(switches, unattended=False),
                      base=tmp_path, job_type=JOB_TYPE)
    assert out["sent"] is False
    assert "review list" in out["reason"]


def test_decider_browser_job_gets_the_unattended_verdict(tmp_path):
    """The decider's browser-job gate carries the job type, so
    a graduated job type's browser step proceeds with the
    switch ON instead of parking on the review list."""
    from tools import board as dec
    board = dec.load_board(base=tmp_path)
    cand = dec.browser_job_candidate(
        {"id": "job-1", "project": "shelf"},
        {"tool": "open", "text": "open https://example.com"})
    assert cand["job_type"] == "shelf"
    _graduate("shelf", tmp_path)
    switches = dict(ON, unattended=True)
    decision = dec.decide(board, [cand], switches=switches,
                          now=1_700_000_000, base=tmp_path)
    assert decision["action"] == "answer"
    assert decision["candidate"]["kind"] == "browser_job"


def test_browser_acting_still_waits_without_a_gate_allow(tmp_path):
    """run_browser_action only acts when acting_allowed is True
    — and acting_allowed follows a gate allow, nothing else.
    The gate allows a click for a named job type with the
    switch ON, earned or not, and refuses it otherwise."""
    from tools import task_steps as stepsmod
    text = "click the big button on https://example.com"
    out = stepsmod.run_browser_action(text)
    assert out["status"] == "needs-you"
    assert "unattended switch is ON" in out["detail"]
    _graduate(JOB_TYPE, tmp_path)
    verdict = perm.resolve(
        {"tool": "browser", "text": text},
        switches=_switches(unattended=True), base=tmp_path,
        job_type=JOB_TYPE)
    assert verdict["verdict"] == "allow"
    # Never earned: the gate allows too — earning no longer gates.
    verdict = perm.resolve(
        {"tool": "browser", "text": text},
        switches=_switches(unattended=True), base=tmp_path,
        job_type="never-earned")
    assert verdict["verdict"] == "allow"
