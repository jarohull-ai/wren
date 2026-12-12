"""Tests for Stage 4 S0 — the first Level 3 candidate and its
supervised clean-run record.

The wiring itself (loop gated on background_jobs, stop finishing
the step in progress, gated tasks refused and never executed,
dry-run logging everything and running nothing) is proven by
tests/test_steps_engine.py, tests/test_permissions.py,
tests/test_unattended.py and tests/test_dryrun.py — this file
adds only what S0 adds: the candidate pick, the record it
starts, and the loop filing a run into that record on the
post-Stage-3 tree.

Everything here uses tmp dirs: no test writes into the tree's
real self/ — every permissions function takes a base dir, and
every steps-engine call takes its dirs.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import permissions as perm
from tools import steps_engine as eng

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": False, "background_jobs": True,
      "unattended": False}

CANDIDATE = "morning-briefing"
NOTE = ("smallest, most repeated, most reversible: reads memory "
        "and projects, writes one briefing file")


def _ok_executor(calls):
    def run(step, project_dir, attempt=1):
        calls.append(step.get("text"))
        return {"ok": True, "tool": step.get("tool") or "executor",
                "needs_you": False, "verified": False,
                "note": "done by the test stub"}
    return run


def _verify_ok(step, result, project_dir, started_at=None):
    return True, "verified by the test stub"


class CandidateRegistrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_candidate_before_registration(self):
        self.assertIsNone(perm.level3_candidate(base=self.base))

    def test_register_starts_the_record_at_zero(self):
        out = perm.register_level3_candidate(CANDIDATE, base=self.base,
                                             note=NOTE)
        self.assertTrue(out["ok"])
        cand = perm.level3_candidate(base=self.base)
        self.assertEqual(cand["job_type"], CANDIDATE)
        self.assertTrue(cand["dry_run_first"])
        self.assertEqual(cand["note"], NOTE)
        self.assertTrue(cand["registered"])
        status = perm.trust_status(CANDIDATE, base=self.base)
        self.assertEqual(status, {"clean_runs": 0, "runs": 0,
                                  "graduated": False, "threshold": 10,
                                  "level": 0})
        # The file on disk holds the candidate and the empty counts.
        data = json.loads(
            (self.base / "self" / "job_trust.json").read_text())
        self.assertEqual(data["level3_candidate"]["job_type"],
                         CANDIDATE)
        self.assertEqual(data["job_types"], {})

    def test_register_empty_name_refused_plainly(self):
        out = perm.register_level3_candidate("  ", base=self.base)
        self.assertFalse(out["ok"])
        self.assertIn("no job type named", out["error"])
        self.assertIsNone(perm.level3_candidate(base=self.base))

    def test_reregister_same_type_keeps_counts(self):
        perm.register_level3_candidate(CANDIDATE, base=self.base,
                                       note=NOTE)
        for _ in range(3):
            perm.record_run(CANDIDATE, clean=True, base=self.base)
        out = perm.register_level3_candidate(CANDIDATE, base=self.base,
                                             note=NOTE)
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"]["clean_runs"], 3)
        self.assertEqual(out["status"]["runs"], 3)
        self.assertFalse(out["status"]["graduated"])

    def test_naming_another_type_replaces_candidate_keeps_counts(self):
        perm.register_level3_candidate(CANDIDATE, base=self.base)
        perm.record_run(CANDIDATE, clean=True, base=self.base)
        out = perm.register_level3_candidate("weekly-shop",
                                             base=self.base)
        self.assertTrue(out["ok"])
        self.assertEqual(perm.level3_candidate(base=self.base)["job_type"],
                         "weekly-shop")
        # The first type's counts are still in the record.
        self.assertEqual(
            perm.trust_status(CANDIDATE, base=self.base)["runs"], 1)

    def test_nine_clean_not_graduated_tenth_is(self):
        perm.register_level3_candidate(CANDIDATE, base=self.base)
        for _ in range(9):
            perm.record_run(CANDIDATE, clean=True, base=self.base)
        self.assertFalse(
            perm.trust_status(CANDIDATE, base=self.base)["graduated"])
        perm.record_run(CANDIDATE, clean=True, base=self.base)
        self.assertTrue(
            perm.trust_status(CANDIDATE, base=self.base)["graduated"])

    def test_a_dirty_run_resets_the_clean_count(self):
        perm.register_level3_candidate(CANDIDATE, base=self.base)
        for _ in range(10):
            perm.record_run(CANDIDATE, clean=True, base=self.base)
        self.assertTrue(
            perm.trust_status(CANDIDATE, base=self.base)["graduated"])
        perm.record_run(CANDIDATE, clean=False, base=self.base)
        status = perm.trust_status(CANDIDATE, base=self.base)
        self.assertEqual(status["clean_runs"], 0)
        self.assertEqual(status["runs"], 11)
        self.assertFalse(status["graduated"])

    def test_the_record_is_not_a_gate(self):
        # The count is a trust record, not a gate (Bunny,
        # Nov 11 ~23:57 CST): with the unattended switch ON a
        # named job type is allowed at zero clean runs.
        perm.register_level3_candidate(CANDIDATE, base=self.base)
        verdict = perm.resolve(
            {"tool": "brain", "text": "Buy a new drill"},
            switches=dict(ON, unattended=True),
            base=self.base, job_type=CANDIDATE)
        self.assertEqual(verdict["verdict"], "allow")


class LoopFilesTheRecordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # ``base`` is a tree root for the permissions functions
        # (_self_dir appends "self"); the loop takes its dirs
        # separately, including runs_dir so no report ever lands
        # in the real tree's runs/.
        self.base = self.root
        self.jobs = self.root / "jobs"
        self.runs = self.root / "runs"
        self.projs = self.root / "projects"
        for d in (self.jobs, self.runs, self.projs):
            d.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_loop_runs_candidate_job_and_files_the_record(self):
        perm.register_level3_candidate(CANDIDATE, base=self.base,
                                       note=NOTE)
        job = eng.new_job(CANDIDATE, 0, "morning briefing",
                          [{"text": "Read the followed topics",
                            "tool": "brain"}])
        job["status"] = "approved"
        eng.save_job(job, jobs_dir=self.jobs)
        calls = []
        out = eng.run_jobs_loop(
            jobs_dir=self.jobs, interval_min=0,
            executor=_ok_executor(calls), verify_fn=_verify_ok,
            switches=dict(ON), max_passes=1, today="2026-11-12",
            permissions_base=self.base, runs_dir=self.runs)
        self.assertEqual(out["passes"], 1)
        self.assertEqual(len(out["reports"]), 1)
        self.assertEqual(out["reports"][0]["done"], 1)
        self.assertEqual(calls, ["Read the followed topics"])
        # The run is filed under the candidate's name.
        status = perm.trust_status(CANDIDATE, base=self.base)
        self.assertEqual(status["runs"], 1)
        self.assertEqual(status["clean_runs"], 1)
        # The report was written to runs/ either way.
        self.assertTrue(any(self.runs.iterdir()))

    def test_loop_with_switch_off_runs_nothing_and_files_nothing(self):
        perm.register_level3_candidate(CANDIDATE, base=self.base)
        job = eng.new_job(CANDIDATE, 0, "morning briefing",
                          [{"text": "Read the followed topics",
                            "tool": "brain"}])
        job["status"] = "approved"
        eng.save_job(job, jobs_dir=self.jobs)
        out = eng.run_jobs_loop(
            jobs_dir=self.jobs, interval_min=0,
            switches=dict(ON, background_jobs=False),
            max_passes=1, today="2026-11-12",
            permissions_base=self.base, runs_dir=self.runs)
        self.assertEqual(out["passes"], 0)
        self.assertEqual(
            perm.trust_status(CANDIDATE, base=self.base)["runs"], 0)


if __name__ == "__main__":
    unittest.main()
