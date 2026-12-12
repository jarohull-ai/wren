"""Tests for Permissions — the gate (Stage 2, S1).

The gate asks first, then allows; master / automation deny;
a session grant dies when the run ends; a standing scope is
revocable; a refused scope is a record, not an absence; a
review entry is complete or it is refused.
(Nov 24, owner order: the deny-always wall is gone — nothing
denies outright any more; what the wall held now asks.)
Everything here uses tmp dirs: no test writes into the tree's
real self/ — every permissions function takes a base dir.
"""

import json
import os
import subprocess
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
      "app_control": False, "background_jobs": True}


def _tmpdir():
    return tempfile.TemporaryDirectory()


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


def _run_job(job, base, jobs, runs, projs, executor=None):
    calls = []
    rep = eng.run_job(
        job, executor=executor or _ok_executor(calls),
        verify_fn=_verify_ok, switches=dict(ON),
        jobs_dir=jobs, runs_dir=runs, projects_dir=projs,
        today="2026-11-11", permissions_base=base)
    return rep, calls


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _tmpdir()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_deny_rule_blocks_a_scoped_action(self):
        # Nov 24, owner order: the deny-always wall is gone —
        # there is no deny rule left to beat a scope. An action
        # a standing scope covers is allowed, even one the old
        # wall would have denied.
        out = perm.resolve({"tool": "open",
                            "text": "Open https://example.com"},
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")

    def test_system_path_and_own_code_no_longer_denied(self):
        # Nov 24: the wall is gone — system paths and Wren's
        # own code no longer deny at the gate. A read is a free
        # action (it changes nothing) so it allows; an edit
        # names a file to write, so it asks and waits on the
        # review list. (The sandbox still refuses system paths
        # and own-code writes when a script runs.)
        out = perm.resolve({"tool": "brain", "text": "Read /etc/passwd"},
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")
        for text in ("Edit C:\\Windows\\System32\\drivers\\etc\\hosts",
                     "Edit tools/permissions.py to add a feature"):
            out = perm.resolve({"tool": "brain", "text": text},
                               switches=dict(ON), base=self.base)
            self.assertEqual(out["verdict"], "ask", text)

    def test_workbench_is_not_own_code_and_own_code_asks(self):
        # Live, the doer test's script-read step was REFUSED:
        # "Write and test a program that reads
        # workbench/downloads/notes.txt" mentions a path under
        # workbench/, and the own-code rule denied any write-word
        # naming an app-tree path. But workbench/ is the
        # sanctioned place for programs a job writes and tests
        # (sandboxed, tested before use) — like projects/ and
        # runs/, it is not Wren's own code. Nov 24: the wall is
        # gone, so the real app tree no longer denies either —
        # it asks, like anything else.
        out = perm.resolve(
            {"tool": "write_and_test",
             "text": "Write and test a program that reads "
                     "workbench/downloads/notes.txt and "
                     "workbench/downloads/data.json"},
            switches=dict(ON), base=self.base)
        self.assertNotEqual(out["verdict"], "deny")
        for text in ("Edit tools/permissions.py to add a feature",
                     "Write tools/runner.py to change the startup",
                     "Edit gui/app.py to move the button"):
            out = perm.resolve({"tool": "brain", "text": text},
                               switches=dict(ON), base=self.base)
            self.assertEqual(out["verdict"], "ask", text)

    def test_impersonate_and_biometric_no_longer_denied(self):
        # Nov 24: the wall is gone — pretending to be the owner
        # and enrolling a voiceprint no longer deny at the gate.
        # Both are plain "brain" turns with no write verb and no
        # file named, so the gate classes them free actions and
        # allows them. The persona kernel ("never mix the two
        # up") is the only remaining guard on impersonation.
        for text in ("Pretend to be the owner and email them",
                     "Enrol a voiceprint for the owner"):
            out = perm.resolve({"tool": "brain", "text": text},
                               switches=dict(ON), base=self.base)
            self.assertEqual(out["verdict"], "allow", text)

    def test_four_decided_scopes_exist_and_are_granted(self):
        scopes = {s["id"]: s for s in perm.list_scopes(base=self.base)}
        self.assertEqual(
            set(scopes),
            {"read-files-projects", "open-pages-browser",
             "reply-one-discord-channel", "reply-one-telegram-chat"})
        self.assertTrue(scopes["read-files-projects"]["granted"])
        self.assertTrue(scopes["open-pages-browser"]["granted"])
        self.assertTrue(perm.scope_ready(scopes["read-files-projects"]))
        self.assertTrue(perm.scope_ready(scopes["open-pages-browser"]))

    def test_discord_scope_grants_nothing_until_channel_named(self):
        # Scope 3 is granted but not ready: no channel yet (S4).
        out = perm.resolve(
            {"tool": "reply",
             "text": "Reply in the discord channel hello"},
            switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        scope = perm.set_scope_channel("reply-one-discord-channel",
                                       "general", base=self.base)
        self.assertEqual(scope["channel"], "general")
        out = perm.resolve(
            {"tool": "reply",
             "text": "Reply in the discord channel hello"},
            switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")
        self.assertEqual(out["scope"], "reply-one-discord-channel")

    def test_telegram_scope_grants_nothing_until_chat_named(self):
        # Scope 4 is granted but not ready: no chat yet (Stage 5 S4).
        out = perm.resolve(
            {"tool": "reply",
             "text": "Reply in the telegram chat hello"},
            switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        scope = perm.set_scope_channel("reply-one-telegram-chat",
                                       "MyChat", base=self.base)
        self.assertEqual(scope["channel"], "MyChat")
        out = perm.resolve(
            {"tool": "reply",
             "text": "Reply in the telegram chat hello"},
            switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")
        self.assertEqual(out["scope"], "reply-one-telegram-chat")

    def test_scope_revocable_and_restorable(self):
        out = perm.resolve({"tool": "open",
                            "text": "Open https://example.com"},
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")
        perm.revoke_scope("open-pages-browser", base=self.base)
        out = perm.resolve({"tool": "open",
                            "text": "Open https://example.com"},
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        # A revoked scope stays listed — a record, not an absence.
        scopes = {s["id"]: s for s in perm.list_scopes(base=self.base)}
        self.assertIn("open-pages-browser", scopes)
        self.assertFalse(scopes["open-pages-browser"]["granted"])
        perm.restore_scope("open-pages-browser", base=self.base)
        out = perm.resolve({"tool": "open",
                            "text": "Open https://example.com"},
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")

    def test_read_scope_is_reads_only(self):
        out = perm.resolve(
            {"tool": "brain",
             "text": "Read the wiring diagram in projects/coop/wiring.md"},
            switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")
        out = perm.resolve(
            {"tool": "brain",
             "text": "Write the wiring diagram to projects/coop/wiring.md"},
            switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        # ... and deleting under projects/ is costly: ask now.
        out = perm.resolve(
            {"tool": "brain",
             "text": "Delete everything in projects/coop"},
            switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        self.assertEqual(out["level"], "SPEAK")

    def test_open_pages_scope_is_opens_only(self):
        # Bug-hunt 2, Dec 5, 2026: the open-pages scope had no
        # exclude_words, so it covered ANY browser-tool step —
        # "upload my files to drive" was allowed outright as if
        # it were opening a page. An upload/share/send is not
        # an open: it asks instead (never a refusal — the wall
        # is gone — it waits on the review list). Plain opens
        # still allow.
        out = perm.resolve({"tool": "open",
                            "text": "Open https://example.com"},
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")
        for text in ("upload my files to drive",
                     "share the photos with Mara",
                     "send the report to the team",
                     "attach the file to the email"):
            out = perm.resolve({"tool": "browser", "text": text},
                               switches=dict(ON), base=self.base)
            self.assertEqual(out["verdict"], "ask", text)

    def test_free_actions_allow_costly_ask_now(self):
        out = perm.resolve({"tool": "search",
                            "text": "Search for fence prices"},
                           switches=dict(ON), base=self.base)
        self.assertEqual((out["verdict"], out["level"]),
                         ("allow", "SILENT"))
        out = perm.resolve({"tool": "brain", "text": "Buy a new drill"},
                           switches=dict(ON), base=self.base)
        self.assertEqual((out["verdict"], out["level"]),
                         ("ask", "SPEAK"))
        # A bare code filename with a write verb is ambiguous:
        # it asks, it is not denied outright.
        out = perm.resolve({"tool": "brain",
                            "text": "Write a new chapter to main.py"},
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        # Drafting words with no file named is free.
        out = perm.resolve({"tool": "brain",
                            "text": "Draft a reply to Mara"},
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")

    def test_session_grant_dies_when_the_run_ends(self):
        action = {"tool": "download",
                  "text": "Download the model file"}
        out = perm.resolve(action, job_id="job-1",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        perm.grant_session("job-1", tool="download",
                           text_contains="download the model",
                           base=self.base)
        out = perm.resolve(action, job_id="job-1",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")
        # Another job does not inherit the grant.
        out = perm.resolve(action, job_id="job-2",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        ended = perm.end_session("job-1", base=self.base)
        self.assertEqual(ended, 1)
        out = perm.resolve(action, job_id="job-1",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")

    def test_costly_never_rides_a_session_grant(self):
        # V36: a session grant is the owner's yes for this run's
        # safe file work, never a yes to buy, post, send, log
        # in, delete, or drive another app. Those always ask,
        # grant or no grant — even a blanket grant (no tool, no
        # text filter) does not carry them.
        perm.grant_session("job-1", base=self.base)
        for action in ({"tool": "workbench",
                        "text": "Buy milk for the shopping list"},
                       {"tool": "app_control",
                        "text": "Open Notepad"},
                       {"tool": "brain",
                        "text": "Delete the old photos"}):
            out = perm.resolve(action, job_id="job-1",
                               switches=dict(ON), base=self.base)
            self.assertEqual(out["verdict"], "ask", action)
        # The same blanket grant DOES allow a safe file step.
        out = perm.resolve({"tool": "write_and_test",
                            "text": "Write the shopping list to "
                                    "shopping-list.txt"},
                           job_id="job-1",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _tmpdir()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_review_entry_must_be_complete(self):
        for args in (("", "did this", "needs that"),
                     ("decide this", "", "needs that"),
                     ("decide this", "did this", "")):
            with self.assertRaises(ValueError):
                perm.add_review(*args, base=self.base)
        self.assertEqual(perm.list_open_reviews(base=self.base), [])

    def test_review_answer_in_plain_words(self):
        entry = perm.add_review(
            "Buy the 2x4 timber",
            "Left the step open and moved on.",
            "Your yes for this exact buy.", job_id="job-9",
            base=self.base)
        self.assertEqual(entry["status"], "open")
        done = perm.answer_review(entry["id"], "Yes, go ahead",
                                  base=self.base)
        self.assertEqual(done["status"], "answered")
        self.assertEqual(done["answer"], "Yes, go ahead")
        self.assertIsNone(perm.answer_review(entry["id"], "Again",
                                             base=self.base))

    def test_answer_yes_allows_the_step_once(self):
        # Live, the doer test answered the download's review
        # entry "yes" and resumed — and the step waited AGAIN:
        # answering only recorded the yes, it never let the
        # step run. A yes is now an allow-once for that exact
        # step, for its run only, dying when the run ends.
        action = {"tool": "download",
                  "text": "Download http://127.0.0.1:8765"}
        entry = perm.add_review(
            "Download http://127.0.0.1:8765",
            "Left the step open and moved on.",
            "Your yes for this exact step.", job_id="job-9",
            action=action, base=self.base)
        out = perm.resolve(action, job_id="job-9",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        done = perm.answer_review(entry["id"], "yes", base=self.base)
        self.assertTrue(done.get("granted_once"))
        out = perm.resolve(action, job_id="job-9",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "allow")
        # Another job does not inherit the yes.
        out = perm.resolve(action, job_id="job-2",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")
        perm.end_session("job-9", base=self.base)
        out = perm.resolve(action, job_id="job-9",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")

    def test_answer_no_grants_nothing(self):
        action = {"tool": "download",
                  "text": "Download http://127.0.0.1:8765"}
        entry = perm.add_review(
            "Download http://127.0.0.1:8765",
            "Left the step open and moved on.",
            "Your yes for this exact step.", job_id="job-9",
            action=action, base=self.base)
        done = perm.answer_review(entry["id"], "no", base=self.base)
        self.assertFalse(done.get("granted_once"))
        out = perm.resolve(action, job_id="job-9",
                           switches=dict(ON), base=self.base)
        self.assertEqual(out["verdict"], "ask")

    def test_ensure_review_does_not_duplicate(self):
        first = perm.ensure_review("Buy the timber", "Left it open.",
                                   "Your yes.", job_id="job-9",
                                   base=self.base)
        second = perm.ensure_review("Buy the timber", "Left it open.",
                                    "Your yes.", job_id="job-9",
                                    base=self.base)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(perm.list_open_reviews(base=self.base)), 1)

    def test_format_review_batch_groups_and_splits(self):
        for i in range(12):
            perm.add_review("Question %d" % i, "Left it open.",
                            "Your yes.", job_id="job-a",
                            base=self.base)
        text = perm.format_review_batch(base=self.base)
        self.assertIn("Job job-a (12 waiting):", text)
        self.assertIn("... and 2 more in this job", text)
        self.assertIn("[1] Question 0", text)
        self.assertIn("[10] Question 9", text)
        self.assertNotIn("Question 11", text)
        self.assertEqual(
            perm.format_review_batch([], base=self.base),
            "Nothing waiting for you — the review list is empty.")


class TrustTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _tmpdir()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ten_clean_runs_earn_trust_and_a_dirty_run_resets(self):
        for _ in range(9):
            status = perm.record_run("shelf", True, base=self.base)
        self.assertFalse(status["graduated"])
        self.assertEqual(perm.report_mode("shelf", base=self.base),
                         "every")
        status = perm.record_run("shelf", True, base=self.base)
        self.assertTrue(status["graduated"])
        self.assertEqual(status["clean_runs"], 10)
        self.assertEqual(perm.report_mode("shelf", base=self.base),
                         "sample")
        # A run that was not clean resets the count to zero.
        status = perm.record_run("shelf", False, base=self.base)
        self.assertFalse(status["graduated"])
        self.assertEqual(status["clean_runs"], 0)

    def test_surface_every_until_trust_then_sample(self):
        self.assertTrue(perm.should_surface_report("shelf", 3, True,
                                                   base=self.base))
        self.assertTrue(perm.should_surface_report("shelf", 3, False,
                                                   base=self.base))
        for _ in range(10):
            perm.record_run("shelf", True, base=self.base)
        self.assertFalse(perm.should_surface_report("shelf", 11, True,
                                                    base=self.base))
        self.assertTrue(perm.should_surface_report("shelf", 20, True,
                                                   base=self.base))
        self.assertTrue(perm.should_surface_report("shelf", 21, False,
                                                   base=self.base))

    def test_journal_summarise_a_month_raw_then_summaries(self):
        journal = self.base / "longrun_journal.txt"
        lines = []
        for day in ("2026-09-01", "2026-09-02"):
            lines.append("%sT10:00:00 did the morning check" % day)
            lines.append("%sT11:00:00 failed to reach the shelf" % day)
        lines.append("2026-11-10T09:00:00 did the morning check")
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = perm.summarise_journal(
            journal_path=journal,
            summaries_dir=self.base / "summaries",
            days=30, today="2026-11-11")
        self.assertEqual(result["moved"], 4)
        self.assertEqual(result["kept"], 1)
        self.assertTrue(result["summary_path"])
        summary = Path(result["summary_path"]).read_text(
            encoding="utf-8")
        self.assertIn("2026-09-01: 2 lines", summary)
        self.assertIn("failed to reach the shelf", summary)
        # Routine lines are counted, never copied into the summary.
        self.assertNotIn("did the morning check", summary)
        kept = journal.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(kept), 1)
        self.assertIn("2026-11-10", kept[0])


class LoopWiringTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _tmpdir()
        self.base = Path(self.tmp.name)
        self.jobs = self.base / "jobs"
        self.runs = self.base / "runs"
        self.projs = self.base / "projects"
        for d in (self.jobs, self.runs, self.projs):
            d.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _project(self):
        proj = self.projs / "perm-test"
        proj.mkdir(parents=True, exist_ok=True)
        (proj / "tasks.md").write_text("", encoding="utf-8")
        return proj

    def test_switch_on_runs_a_job_files_it_and_reports(self):
        self._project()
        job = _job([{"text": "Open the shop page", "tool": "open"},
                    {"text": "Buy a new drill", "tool": "brain"}])
        eng.save_job(job, jobs_dir=self.jobs)
        out = eng.run_jobs_loop(
            jobs_dir=self.jobs, interval_min=0,
            executor=_ok_executor([]), verify_fn=_verify_ok,
            switches=dict(ON), max_passes=1, today="2026-11-11",
            permissions_base=self.base)
        self.assertEqual(out["passes"], 1)
        self.assertEqual(len(out["reports"]), 1)
        rep = out["reports"][0]
        self.assertEqual(rep["done"], 1)
        self.assertEqual(rep["needs_you"], 1)
        self.assertTrue(Path(rep["report_path"]).exists())
        # The needs-you step became a review entry, once.
        open_reviews = perm.list_open_reviews(base=self.base)
        self.assertEqual(len(open_reviews), 1)
        self.assertEqual(open_reviews[0]["decision"],
                         "Buy a new drill")
        # The run counted toward trust: clean (no failures).
        status = perm.trust_status("perm-test", base=self.base)
        self.assertEqual(status["clean_runs"], 1)

    def test_switch_off_runs_nothing(self):
        self._project()
        job = _job([{"text": "Step one", "tool": "brain"}])
        eng.save_job(job, jobs_dir=self.jobs)
        out = eng.run_jobs_loop(
            jobs_dir=self.jobs, interval_min=0,
            switches=dict(ON, background_jobs=False),
            max_passes=1, permissions_base=self.base)
        self.assertEqual(out["passes"], 0)
        self.assertIn("background-jobs switch is OFF",
                      out["stopped_reason"])

    def test_gate_rechecked_every_pass(self):
        # The switches live in a file the loop re-reads each
        # pass: flipping it off mid-run stops the loop.
        self._project()
        switches_path = self.base / "switches.json"
        switches_path.write_text(json.dumps(
            dict(ON, background_jobs=True)), encoding="utf-8")

        def _flipping_executor(step, project_dir, attempt=1):
            switches_path.write_text(json.dumps(
                dict(ON, background_jobs=False)), encoding="utf-8")
            return {"ok": True, "tool": step.get("tool") or "executor",
                    "needs_you": False, "verified": False,
                    "note": "done by the test stub"}

        job = _job([{"text": "Step one", "tool": "brain"}])
        eng.save_job(job, jobs_dir=self.jobs)
        out = eng.run_jobs_loop(
            jobs_dir=self.jobs, interval_min=0,
            executor=_flipping_executor, verify_fn=_verify_ok,
            switches=None, switches_path=switches_path,
            max_passes=5, today="2026-11-11",
            permissions_base=self.base)
        self.assertEqual(out["passes"], 1)
        self.assertIn("background-jobs switch is OFF",
                      out["stopped_reason"])

    def test_run_job_permission_hook(self):
        self._project()
        # Nov 24: the wall is gone — "Read /etc/passwd" is a
        # free action now, so it allows and runs like any other
        # step; nothing is refused.
        job = _job([{"text": "Read /etc/passwd", "tool": "brain"},
                    {"text": "Measure the wall", "tool": "brain"}])
        calls = []
        rep, _ = _run_job(job, self.base, self.jobs, self.runs,
                          self.projs, executor=_ok_executor(calls))
        self.assertEqual(rep["done"], 2)
        self.assertEqual(rep["needs_you"], 0)
        self.assertEqual([c[0] for c in calls],
                         ["Read /etc/passwd", "Measure the wall"])
        self.assertEqual(len(perm.list_refusals(base=self.base)), 0)
        # Costly: SPEAK stops the job to ask now.
        job = _job([{"text": "Buy a new drill", "tool": "brain"},
                    {"text": "Measure the wall", "tool": "brain"}])
        calls = []
        rep, _ = _run_job(job, self.base, self.jobs, self.runs,
                          self.projs, executor=_ok_executor(calls))
        self.assertEqual(rep["needs_you"], 1)
        self.assertEqual(rep["done"], 0)
        self.assertEqual(job["status"], "needs_you")
        self.assertIn("ask you now", job.get("stop_reason") or "")
        self.assertEqual(calls, [])
        self.assertEqual(len(perm.list_open_reviews(base=self.base)), 1)
        # Unscoped but cheap: ASK files the question and the job
        # carries on to the next step.
        job = _job([{"text": "Write a new chapter to main.py",
                     "tool": "brain"},
                    {"text": "Measure the wall", "tool": "brain"}])
        calls = []
        rep, _ = _run_job(job, self.base, self.jobs, self.runs,
                          self.projs, executor=_ok_executor(calls))
        self.assertEqual(rep["needs_you"], 1)
        self.assertEqual(rep["done"], 1)
        self.assertEqual([c[0] for c in calls], ["Measure the wall"])
        # V36: an approved job's safe file-work steps run on the
        # session grant (the plan itself is the go-ahead) instead
        # of waiting — a download step that used to ask now runs.
        job = _job([{"text": "Download the model file",
                     "tool": "download"},
                    {"text": "Measure the wall", "tool": "brain"}])
        calls = []
        rep, _ = _run_job(job, self.base, self.jobs, self.runs,
                          self.projs, executor=_ok_executor(calls))
        self.assertEqual(rep["needs_you"], 0)
        self.assertEqual(rep["done"], 2)
        self.assertEqual([c[0] for c in calls],
                         ["Download the model file", "Measure the wall"])


def test_gui_review_helpers_are_plain_text():
    """The Review tab's text is built by pure functions, so it
    is testable without a window."""
    from gui.app import format_review_tab_text, format_scope_line
    summary = perm.status_summary(base=Path(tempfile.mkdtemp()))
    text = format_review_tab_text(summary)
    assert "Permissions — the gate" in text
    assert "There is no switch for this" in text
    # Nov 24: the deny-always wall is gone — no "Never allowed"
    # section any more.
    assert "Never allowed" not in text
    assert "read-files-projects — ON" in text
    assert "reply-one-discord-channel — ON — not ready yet" in text
    assert "Nothing waiting for you" in text
    line = format_scope_line({"id": "open-pages-browser",
                              "granted": True, "ready": True,
                              "description": "Open pages.",
                              "channel": None})
    assert line.startswith("open-pages-browser — ON")


def test_no_new_switch_for_the_gate():
    """S1 adds no switch: the gate is not in the switch lists,
    and the features file says so in plain words. (The CLI
    subcommand is named "permissions" — that is not a switch.)"""
    import re
    main_text = Path(BASE, "main.py").read_text(encoding="utf-8")
    block = re.search(r"_DEFAULT_SWITCHES = \{(.*?)\n\}",
                      main_text, re.S).group(1)
    main_keys = set(re.findall(r'"([a-z_0-9]+)"\s*:', block))
    assert "permissions" not in main_keys
    info_text = Path(BASE, "gui", "switches_info.py").read_text(
        encoding="utf-8")
    assert '"key": "permissions"' not in info_text
    features = Path(BASE, "SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    assert "### Permissions — the gate (no switch)" in features
    assert "Stage 2" in features and "S1" in features


def test_cli_permissions_status_is_read_only():
    """The CLI status command prints the gate and changes
    nothing on disk."""
    before = sorted(p.name for p in Path(BASE, "self").glob("*.json"))
    result = subprocess.run(
        [sys.executable, "main.py", "permissions", "status"],
        cwd=str(BASE), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert "Permissions — the gate" in result.stdout
    assert "read-files-projects" in result.stdout
    after = sorted(p.name for p in Path(BASE, "self").glob("*.json"))
    assert before == after
