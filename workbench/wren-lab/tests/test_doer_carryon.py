"""Tests for the doer fix (V34): resume/carry-on for jobs that
stopped to ask or failed, and the planner's step shapes.

Everything uses tmp dirs: no test writes into the tree's self/,
projects/ or runs/ — the engine's jobs dir, runs dir and
projects dir are all passed in as tmp paths, and the switches
are passed in as dicts. The GUI test builds a real window under
xvfb and skips plainly with no display.
"""

import json
import sys
import time
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import steps_engine as eng
from tools import tasks as tasksmod

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": False, "background_jobs": True}


def _dirs(tmp_path):
    jobs = tmp_path / "jobs"
    runs = tmp_path / "runs"
    projs = tmp_path / "projects"
    for d in (jobs, runs, projs):
        d.mkdir(parents=True)
    return jobs, runs, projs


def _job(steps, project="plan", task_index=0,
         task_text="reach the little library"):
    job = eng.new_job(project, task_index, task_text, steps)
    job["status"] = "approved"
    # new_job starts every step open by contract — re-apply the
    # test's states afterwards, the way the engine tests do.
    for dst, src in zip(job["steps"], steps):
        dst["status"] = src.get("status", "open")
        dst["note"] = src.get("note")
        dst["date"] = src.get("date")
    return job


def _step(text, tool="brain", status="open", note=None):
    return {"text": text, "tool": tool, "status": status,
            "note": note, "date": None, "verified": False}


def _ok_executor(calls, fail_on=()):
    def run(step, project_dir, attempt=1):
        calls.append((step["text"], attempt))
        if step["text"] in fail_on:
            return {"ok": False, "tool": step.get("tool") or "stub",
                    "needs_you": False, "verified": False,
                    "note": "the stub failed this one on purpose"}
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


# --- The failed-step crash -----------------------------------------

def test_format_plan_shows_failed_step():
    # Doer test, Nov 17: showing a job with a failed step crashed
    # with KeyError 'failed' — the marker map had no "failed" key.
    job = _job([_step("Search for the files", "search", "done"),
                _step("Open http://127.0.0.1:8765", "open", "failed",
                      "not an online step I know how to run"),
                _step("Download the files", "download")])
    job["status"] = "failed"
    text = eng.format_plan(job)
    assert "[✗]" in text
    assert "Open http://127.0.0.1:8765" in text
    assert "not an online step I know how to run" in text


def test_progress_lines_shows_failed_step():
    # The live progress list had the same missing key.
    job = _job([_step("Open http://127.0.0.1:8765", "open", "failed",
                      "not an online step I know how to run")])
    lines = eng.progress_lines(job)
    assert len(lines) == 1 and "[✗]" in lines[0]
    assert "Open http://127.0.0.1:8765" in lines[0]


# --- The carry-on transition ---------------------------------------

def test_approve_carry_on_from_needs_you():
    # A job that stopped to ask approves again — the waiting step
    # opens again so the run retries it; the done step is untouched.
    job = _job([_step("Search for the files", "search", "done",
                      "searched"),
                _step("Open http://127.0.0.1:8765", "open", "needs_you",
                      "the network switch is OFF"),
                _step("Download the files", "download")])
    job["status"] = "needs_you"
    job, err = eng.approve_plan(job)
    assert err is None and job["status"] == "approved"
    assert job["steps"][0]["status"] == "done"
    assert job["steps"][1]["status"] == "open"
    assert job["steps"][1]["note"] is None
    assert job["steps"][2]["status"] == "open"


def test_approve_carry_on_from_failed():
    job = _job([_step("Open http://127.0.0.1:8765", "open", "failed",
                      "could not read it back")])
    job["status"] = "failed"
    job, err = eng.approve_plan(job)
    assert err is None and job["status"] == "approved"
    assert job["steps"][0]["status"] == "open"
    assert job["steps"][0]["note"] is None


def test_approve_approved_is_noop_done_still_refused():
    # The carry-on is for needs_you/failed only. Approving an
    # already-approved job is a harmless no-op (V36: the plan
    # itself is the go-ahead, no separate approval step) — only
    # a finished job is still refused.
    job = _job([_step("Do it")])
    job["status"] = "approved"
    _j, err = eng.approve_plan(job)
    assert err is None
    job["status"] = "done"
    _j, err = eng.approve_plan(job)
    assert err is not None and "already done" in err


def test_unfinished_includes_needs_you_and_failed(tmp_path):
    jobs, _runs, _projs = _dirs(tmp_path)
    # Distinct task indexes: the job id derives from project +
    # index + day, so four jobs in one test need four indexes
    # or they overwrite each other on disk.
    needy = _job([_step("Open http://127.0.0.1:8765", "open",
                       "needs_you", "waiting")], task_index=0)
    needy["status"] = "needs_you"
    eng.save_job(needy, jobs_dir=jobs)
    failed = _job([_step("Open http://127.0.0.1:8765", "open", "failed",
                        "could not read it back")], task_index=1)
    failed["status"] = "failed"
    eng.save_job(failed, jobs_dir=jobs)
    # A job whose remaining steps are ALL failed (no open step
    # left) is still unfinished — the old open-only filter hid it.
    only_failed = _job([_step("Do it", "brain", "failed", "broke")],
                       task_index=2)
    only_failed["status"] = "failed"
    eng.save_job(only_failed, jobs_dir=jobs)
    done = _job([_step("Do it", "brain", "done", "done")], task_index=3)
    done["status"] = "done"
    eng.save_job(done, jobs_dir=jobs)
    found = [j["id"] for j in eng.find_unfinished_jobs(jobs_dir=jobs)]
    assert needy["id"] in found
    assert failed["id"] in found
    assert only_failed["id"] in found
    assert done["id"] not in found


def test_run_job_runs_carried_on_job_end_to_end(tmp_path):
    # The whole carry-on, engine level: approve from needs_you,
    # then the reopened steps actually run and the done step is
    # not re-run.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([_step("Search for the files", "search", "done",
                      "searched"),
                _step("Open http://127.0.0.1:8765", "open", "needs_you",
                      "the network switch is OFF"),
                # An "open" step, not a "download" one: the
                # permission gate asks on downloads ("no standing
                # scope covers that"), so a download step would
                # wait on the review list instead of reaching the
                # stub executor — the retry itself is what this
                # test proves, and the gate is tested elsewhere.
                _step("Open http://127.0.0.1:8765/notes.txt", "open",
                      "failed", "could not read it back")])
    job["status"] = "needs_you"
    job, err = eng.approve_plan(job)
    assert err is None
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls))
    assert [c[0] for c in calls] == ["Open http://127.0.0.1:8765",
                                     "Open http://127.0.0.1:8765/notes.txt"]
    assert rep["done"] == 2 and job["status"] == "done"


def test_run_job_still_refuses_unapproved_needs_you_job(tmp_path):
    # Carry-on goes through approve_plan — a needs_you job handed
    # straight to run_job still refuses, never runs unapproved.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([_step("Open http://127.0.0.1:8765", "open")])
    job["status"] = "needs_you"
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls))
    assert not rep["ok"] and "never approved" in (rep["error"] or "")
    assert calls == []


# --- The planner's step shapes -------------------------------------

def test_draft_prompt_teaches_open_download_shapes(monkeypatch):
    # The 3B drafted "open in a browser" / "download the files"
    # — sane words the runner's exact matching could not run.
    # The draft prompt now teaches the exact shapes ("Open
    # <the address from the task> (tool: open)", "Download
    # <the address from the task> (tool: download)"), and the
    # parser keeps them. The shapes use PLACEHOLDERS, never a
    # literal example address: V36 day fix9 found the 3B copies
    # literal examples verbatim into plans (example.com/
    # report.pdf, sort_photos.py, budget.csv), and every copied
    # step fails — so the prompt shows the shape and says to
    # copy the address from the task itself, character for
    # character.
    import tools.brain as brainmod
    prompts = []

    def fake_generate(kind, prompt, **kw):
        prompts.append(prompt)
        return {"ok": True,
                "text": ("1. Open http://127.0.0.1:8765 (tool: open)\n"
                         "2. Search for the files (tool: search)\n"
                         "3. Download http://127.0.0.1:8765/notes.txt "
                         "(tool: download)")}
    monkeypatch.setattr(brainmod, "generate", fake_generate)
    job, err = eng.draft_plan(
        "There's a little program running on this computer at "
        "http://127.0.0.1:8765 — it has some files in it. Connect "
        "to it and tell me what's in the files.")
    assert err is None, err
    assert len(prompts) == 1
    assert ("Open <the address from the task> (tool: open)"
            in prompts[0])
    assert ("Download <the address from the task> "
            "(tool: download)") in prompts[0]
    assert "cannot run" in prompts[0]
    assert [s["tool"] for s in job["steps"]] == [
        "open", "search", "download"]
    assert job["steps"][0]["text"] == "Open http://127.0.0.1:8765"
    assert job["steps"][2]["text"] == (
        "Download http://127.0.0.1:8765/notes.txt")


def test_draft_fills_address_into_vague_open_download_steps(monkeypatch):
    # The prompt teaching alone did NOT change the 3B: live, it
    # still drafted "Open the program's address in a browser" /
    # "Download the files from the program's address" — twice,
    # with two wordings. So the draft is repaired before the
    # owner sees it: the task's one address goes into the steps,
    # rewritten to the exact shape the runner needs. The fake
    # draft below is the 3B's exact live V34 draft (job
    # steps-20261117-130425-doer-test-0).
    import tools.brain as brainmod

    def fake_generate(kind, prompt, **kw):
        return {"ok": True,
                "text": ("1. Search for the program's address "
                         "(tool: search)\n"
                         "2. Open the program's address in a browser "
                         "(tool: open)\n"
                         "3. Download the files from the program's "
                         "address (tool: download)\n"
                         "4. Open the downloaded files in a spreadsheet "
                         "(tool: brain)\n"
                         "5. Ask the spreadsheet which file contains the "
                         "most data (tool: brain)\n"
                         "6. Click the file with the most data in the "
                         "spreadsheet (tool: click)\n"
                         "7. Write and test a program that opens the "
                         "downloaded file and reads its contents "
                         "(tool: write_and_test)")}
    monkeypatch.setattr(brainmod, "generate", fake_generate)
    job, err = eng.draft_plan(
        "There's a little program running on this computer at "
        "http://127.0.0.1:8765 — it has some files in it. Create a "
        "way for yourself to reach it and connect to it, and tell "
        "me what's in the files.")
    assert err is None, err
    texts = [s["text"] for s in job["steps"]]
    assert texts[0] == "Search for the program's address"
    assert texts[1] == "Open http://127.0.0.1:8765"
    assert texts[2] == "Download http://127.0.0.1:8765"
    # The spreadsheet steps are the model's own business — the
    # fill never touches them, and the click step stays
    # needs-you (it needs the owner).
    assert texts[3] == "Open the downloaded files in a spreadsheet"
    assert job["steps"][5]["status"] == "needs_you"


def test_draft_fill_leaves_ambiguous_tasks_alone(monkeypatch):
    # Never a guess: zero addresses, or more than one, means no
    # fill — the vague step stays vague and fails plainly later.
    import tools.brain as brainmod
    vague = ("1. Open the program's address in a browser "
             "(tool: open)\n"
             "2. Download the files from the program (tool: download)")
    monkeypatch.setattr(
        brainmod, "generate",
        lambda kind, prompt, **kw: {"ok": True, "text": vague})
    job, _ = eng.draft_plan(
        "Open the first program at http://a.example and the second "
        "at http://b.example, and fetch both.")
    assert [s["text"] for s in job["steps"]] == [
        "Open the program's address in a browser",
        "Download the files from the program"]
    job, _ = eng.draft_plan("Open the program and fetch its files.")
    assert [s["text"] for s in job["steps"]] == [
        "Open the program's address in a browser",
        "Download the files from the program"]


def test_draft_fill_skips_local_file_and_addressed_steps(monkeypatch):
    # A step that already carries an address keeps it; a step
    # that opens a local file ("downloaded files in a
    # spreadsheet") is never rewritten to a web address.
    import tools.brain as brainmod
    monkeypatch.setattr(
        brainmod, "generate",
        lambda kind, prompt, **kw: {"ok": True, "text": (
            "1. Open http://127.0.0.1:8765/notes.txt (tool: open)\n"
            "2. Open the downloaded files in a spreadsheet "
            "(tool: open)\n"
            "3. Download the files from the program (tool: download)")})
    job, err = eng.draft_plan(
        "There's a little program running on this computer at "
        "http://127.0.0.1:8765 — it has some files in it.")
    assert err is None, err
    assert [s["text"] for s in job["steps"]] == [
        "Open http://127.0.0.1:8765/notes.txt",
        "Open the downloaded files in a spreadsheet",
        "Download http://127.0.0.1:8765"]


def test_draft_straightens_address_carrying_steps(monkeypatch):
    # The replan's second chance died on phrasing, not on a
    # missing address: the model DID write the address, but as
    # "Download the file at the address: <url>" — words the
    # runner's exact matching cannot read, so the step fell to
    # the brain and failed. The fill straightens such a step to
    # the exact shape, using the address already in it — and a
    # brain step that merely mentions an address is left alone.
    import tools.brain as brainmod
    monkeypatch.setattr(
        brainmod, "generate",
        lambda kind, prompt, **kw: {"ok": True, "text": (
            "1. Download the file at the address: "
            "http://127.0.0.1:8765. (tool: brain)\n"
            "2. Open the browser and enter the address: "
            "http://127.0.0.1:8765 (tool: brain)\n"
            "3. Tell me about the program at http://127.0.0.1:8765 "
            "(tool: brain)\n"
            "4. Open the download page at http://127.0.0.1:8765 "
            "(tool: brain)\n"
            "5. Download the file at the address: "
            "\"http://127.0.0.1:8765\" (tool: brain)\n"
            "6. Download (http://127.0.0.1:8765) (tool: brain)")})
    job, err = eng.draft_plan(
        "There's a little program running on this computer at "
        "http://127.0.0.1:8765 — it has some files in it.")
    assert err is None, err
    assert [s["text"] for s in job["steps"]] == [
        "Download http://127.0.0.1:8765",
        "Open http://127.0.0.1:8765",
        "Tell me about the program at http://127.0.0.1:8765",
        "Open http://127.0.0.1:8765",
        # The model quoted the address; the fill strips the
        # stray quote, or the runner would fetch an invalid
        # address (live, Nov 17 — a replan step came back as
        # Download http://127.0.0.1:8765" with the quote kept).
        "Download http://127.0.0.1:8765",
        # Same for a parenthesised address.
        "Download http://127.0.0.1:8765"]
    assert [s["tool"] for s in job["steps"]] == [
        "download", "open", "brain", "open", "download",
        "download"]


def test_replan_prompt_teaches_shapes(tmp_path):
    # A failed step re-plans with the same shapes instruction —
    # the replacement steps carry the address the runner needs.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([_step("Open in a browser", "open"),
                _step("Search for the files", "search")])
    prompts = []

    def draft_fn(prompt):
        prompts.append(prompt)
        return ("1. Open http://127.0.0.1:8765 (tool: open)\n"
                "2. Search for the files (tool: search)")
    calls = []
    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(calls, fail_on=("Open in a browser",)),
               draft_fn=draft_fn)
    assert len(prompts) == 1
    assert "Open <address>" in prompts[0]
    assert "Download <address>" in prompts[0]
    assert "cannot run" in prompts[0]
    assert job["status"] == "done"
    assert job["steps"][0]["status"] == "failed"
    assert any(s["text"] == "Open http://127.0.0.1:8765"
               for s in job["steps"])


def test_budget_exhausted_resume_still_runs_later_steps(tmp_path):
    # Live, the doer job hit the 10-step budget through a
    # re-plan; on resume its first step (open, no browser here)
    # failed again, and the old code stopped the whole run
    # there — the granted download behind it never ran, wasting
    # the owner's yes. Now the run carries on to the next open
    # step instead: the budget still holds (no replacement steps
    # are added), and the failed step stays failed.
    jobs, runs, projs = _dirs(tmp_path)
    steps = ([_step("Open http://127.0.0.1:8765", "open"),
              _step("Open http://127.0.0.1:8765/notes.txt", "open")]
             + [_step("Brain step %d" % i, "brain") for i in range(8)])
    job = _job(steps)
    calls = []
    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(
                   calls, fail_on=("Open http://127.0.0.1:8765",)))
    assert job["steps"][0]["status"] == "failed"
    assert ("Open http://127.0.0.1:8765/notes.txt", 1) in calls
    # 11 calls, not 10: the failing step gets its workaround
    # try (attempt 2) before it counts as failed.
    assert len(calls) == 11
    assert job["status"] == "done"
    assert "budget is used up" in (job.get("still_to_figure_out") or "")


def test_answer_yes_then_resume_runs_the_download(tmp_path):
    # The full loop, live-broken before this fix: the owner
    # answers the download's review entry "yes", the job is
    # resumed, and the download runs — instead of waiting on
    # the review list a second time. The grant is scoped to
    # this job and this step, and dies when the run ends.
    from tools import permissions as permmod
    jobs, runs, projs = _dirs(tmp_path)
    base = tmp_path / "perm"
    base.mkdir()
    job = _job([_step("Download http://127.0.0.1:8765", "download",
                      "needs_you", "waiting on the review list"),
                _step("Open http://127.0.0.1:8765/notes.txt", "open")])
    job["status"] = "needs_you"
    eng.save_job(job, jobs_dir=jobs)
    entry = permmod.ensure_review(
        "Download http://127.0.0.1:8765",
        "Left the step open and moved on to the next step — "
        "nothing was guessed.",
        "Your yes for this exact step, or a no and I will leave "
        "it open.",
        job_id=job["id"], level="ASK",
        action={"tool": "download",
                "text": "Download http://127.0.0.1:8765"},
        base=base)
    done = permmod.answer_review(entry["id"], "yes", base=base)
    assert done.get("granted_once")
    job, err = eng.approve_plan(job)
    assert err is None
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls),
               permissions_base=base)
    assert ("Download http://127.0.0.1:8765", 1) in calls
    assert job["steps"][0]["status"] == "done"
    assert job["status"] == "done"


def test_replan_fills_address_into_vague_steps(tmp_path):
    # The re-plan gets the same fill as the first draft: a
    # replacement step that paraphrases the address away is
    # rewritten to the exact shape, so it can run. The download
    # step then waits on the review list (the permission gate
    # asks on downloads with no standing scope) — the fill is
    # what this test proves, not the gate.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([_step("Open in a browser", "open"),
                _step("Search for the files", "search")],
               task_text=("There's a little program running on this "
                          "computer at http://127.0.0.1:8765 — it has "
                          "some files in it."))
    prompts = []

    def draft_fn(prompt):
        prompts.append(prompt)
        return ("1. Open the program's address in a browser "
                "(tool: open)\n"
                "2. Download the files from the program "
                "(tool: download)")
    calls = []
    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(calls, fail_on=("Open in a browser",)),
               draft_fn=draft_fn)
    assert len(prompts) == 1
    assert "character for character" in prompts[0]
    assert any(s["text"] == "Open http://127.0.0.1:8765"
               for s in job["steps"])
    assert any(s["text"] == "Download http://127.0.0.1:8765"
               for s in job["steps"])
    assert ("Open http://127.0.0.1:8765", 1) in calls


# --- The GUI Carry-on button ---------------------------------------

def test_gui_carry_on_button_runs_needs_you_job(tmp_path, monkeypatch):
    """The owner's yes on the Carry on button: a dry-run job that
    stopped to ask carries on through approve + run and finishes
    — no crash on its failed step, no refusal. Needs a display;
    skips plainly without one (run under xvfb)."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    jobs, runs, projs = _dirs(tmp_path)
    from gui import app as appmod
    from gui import chat as chatmod
    from gui import switches_info
    from tools import safety_floor as sfmod
    monkeypatch.setattr(eng, "JOBS_DIR", jobs)
    monkeypatch.setattr(eng, "RUNS_DIR", runs)
    monkeypatch.setattr(tasksmod, "RUNS_DIR", runs)
    monkeypatch.setattr(tasksmod, "PROJECTS_DIR", projs)
    monkeypatch.setattr(sfmod, "RUNS_DIR", runs)
    monkeypatch.setattr(switches_info, "read_switches",
                        lambda: dict(ON))
    monkeypatch.setattr(chatmod, "log_chat_row",
                        lambda *a, **k: True)
    job = _job([_step("Search for the files", "search", "done",
                      "searched"),
                _step("Open http://127.0.0.1:8765", "open", "failed",
                      "could not read it back"),
                _step("Download the files", "download", "needs_you",
                      "waiting")])
    job["status"] = "needs_you"
    job["dry_run"] = True
    eng.save_job(job, jobs_dir=jobs)
    try:
        root.withdraw()
        app = appmod.WrenGui(root)
        root.update_idletasks()
        app._refresh_steps_resume()
        assert str(app.carry_on_btn.cget("state")) == "normal"
        app._carry_on_steps()
        # The worker thread posts completion with root.after(0) —
        # that only lands while the main thread is IN mainloop
        # (root.update() polling raises "main thread is not in
        # main loop" from the worker). Drive mainloop and quit
        # from a main-thread check, the way the real app runs.
        finished = []
        deadline = time.time() + 30

        def _check():
            if not app._steps_running:
                finished.append(True)
                root.quit()
            elif time.time() < deadline:
                root.after(50, _check)
            else:
                root.quit()
        root.after(50, _check)
        root.mainloop()
        assert finished, "steps job never finished"
        saved, err = eng.load_job(job["id"], jobs_dir=jobs)
        assert err is None, err
        assert saved["status"] == "done"
        assert all(s["status"] == "done" for s in saved["steps"])
        assert str(app.carry_on_btn.cget("state")) == "disabled"
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
