"""Tests for the Stage 3 S3-0 safety floor (tools/safety_floor.py
+ the steps engine's dry-run / allowlist / read-back wiring).

Everything here uses tmp dirs: no test writes into the tree's
self/, projects/ or runs/ — the allowlist base, jobs dir, runs
dir and projects dir are all passed in as tmp paths, and the
switches are passed in as dicts.
"""

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import safety_floor as sf
from tools import steps_engine as eng

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": False, "background_jobs": True,
      "unattended": False}
ON_UNATTENDED = dict(ON, unattended=True)


def _dirs(tmp_path):
    jobs = tmp_path / "jobs"
    runs = tmp_path / "runs"
    projs = tmp_path / "projects"
    allow = tmp_path / "self"
    for d in (jobs, runs, projs, allow):
        d.mkdir(parents=True)
    return jobs, runs, projs, allow


def _project(projs, name="safety-test-shelf", lines=None):
    proj = projs / name
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "tasks.md").write_text(
        "\n".join(lines if lines is not None else []) + "\n",
        encoding="utf-8")
    return proj


def _job(steps, project="safety-test-shelf", task_index=0,
         task_text="tidy the desktop", dry_run=False):
    job = eng.new_job(project, task_index, task_text, steps,
                      dry_run=dry_run)
    job["status"] = "approved"
    return job


def _ok_executor(calls):
    """Executor stub that claims every step done and verified."""
    def run(step, project_dir, attempt=1):
        calls.append(step["text"])
        return {"ok": True, "tool": step.get("tool") or "stub",
                "needs_you": False, "verified": True,
                "note": "stub did: %s" % step["text"],
                "read_back": "stub read back: %s" % step["text"]}
    return run


def _run(job, jobs, runs, projs, allow, **kw):
    kw.setdefault("switches", dict(ON))
    kw.setdefault("jobs_dir", jobs)
    kw.setdefault("runs_dir", runs)
    kw.setdefault("projects_dir", projs)
    kw.setdefault("today", "2026-11-12")
    kw.setdefault("permissions_base", jobs.parent)
    kw.setdefault("allowlist_base", allow)
    return eng.run_job(job, **kw)


# --- The seed allowlist ------------------------------------------------

def test_seed_allowlist_holds_the_q46_first_apps(tmp_path):
    apps = sf.list_apps(base=tmp_path)
    ids = [a["id"] for a in apps]
    # Q46 (Bunny, talk-through 2026-11-12): Discord, Facebook,
    # web browser, how to play video games, common stuff.
    for wanted in ("discord", "facebook", "web-browser", "steam",
                   "notepad", "calculator", "file-explorer"):
        assert wanted in ids
    assert len(apps) == len(sf.SEED_APPS)


def test_allowlist_add_and_remove_round_trip(tmp_path):
    ok, msg = sf.add_app("photoshop", "Photoshop", base=tmp_path)
    assert ok and "Added" in msg
    allowed, entry = sf.is_allowed("photoshop", base=tmp_path)
    assert allowed and entry["name"] == "Photoshop"
    ok, msg = sf.add_app("photoshop", base=tmp_path)
    assert not ok and "already" in msg
    ok, msg = sf.remove_app("photoshop", base=tmp_path)
    assert ok and "refused from now on" in msg
    allowed, _entry = sf.is_allowed("photoshop", base=tmp_path)
    assert not allowed
    ok, msg = sf.remove_app("photoshop", base=tmp_path)
    assert not ok and "No app" in msg


def test_allowlist_refusal_is_recorded(tmp_path):
    status, app, reason = sf.check_step_app(
        {"text": "Edit the photo", "tool": "app_control",
         "app": "photoshop"}, base=tmp_path)
    assert status == "refused"
    assert "not on the app allowlist" in reason
    refusals = sf.list_refusals(base=tmp_path)
    assert len(refusals) == 1
    assert refusals[0]["app"] == "photoshop"
    assert "not on the app allowlist" in refusals[0]["reason"]


def test_allowlist_step_naming_no_app_is_unknown_not_refused(tmp_path):
    # An app-control step that does not say which app it means
    # is not a refusal — Wren cannot check a list against a
    # step that names nothing. It waits for the owner instead.
    status, _app, reason = sf.check_step_app(
        {"text": "Click the save button", "tool": "click"},
        base=tmp_path)
    assert status == "unknown"
    assert "which app" in reason
    assert sf.list_refusals(base=tmp_path) == []
    # A step that is not about an app at all passes through.
    status, _app, _reason = sf.check_step_app(
        {"text": "Measure the wall", "tool": "brain"}, base=tmp_path)
    assert status == "ok"


# --- Dry-run -----------------------------------------------------------

def test_five_step_desktop_job_in_dry_run_logs_everything_and_runs_nothing(tmp_path):
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    steps = [
        {"text": "Open Discord", "tool": "app_control", "app": "discord"},
        {"text": "Open the web browser", "tool": "browser"},
        {"text": "Open Steam", "tool": "app_control", "app": "steam"},
        {"text": "Open Notepad", "tool": "app_control", "app": "notepad"},
        {"text": "Open the Calculator", "tool": "app_control",
         "app": "calculator"},
    ]
    job = _job(steps, dry_run=True)
    calls = []
    rep = _run(job, jobs, runs, projs, allow,
               executor=_ok_executor(calls))
    # Nothing executed: the executor was never called.
    assert calls == []
    # Every step logged, in the dry-run log, not on trust.
    log = (runs / "dry-run-2026-11-12.md").read_text(encoding="utf-8")
    for step in steps:
        assert step["text"] in log
        assert "DRY RUN" in log
    assert "nothing was executed" in log
    assert rep["done"] == 5 and rep["failed"] == 0
    assert job["status"] == "done"
    assert all(s.get("dry_run") for s in job["steps"])
    assert all("logged only" in (s.get("note") or "")
               for s in job["steps"])
    # A dry run did nothing — the real task stays open.
    from tools import tasks as tasksmod
    parsed = tasksmod.parse_tasks(projs / "safety-test-shelf"
                                  / "tasks.md")
    assert parsed["tasks"][0]["status"] == "open"


def test_dry_run_job_never_reaches_the_permission_gate(tmp_path,
                                                       monkeypatch):
    # Even with the unattended switch ON — the verdict that
    # would allow a real action — a dry-run job must never be
    # resolved as a real action. The gate is not even asked.
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "Open Discord", "tool": "app_control",
                 "app": "discord"},
                {"text": "Measure the wall", "tool": "brain"}],
               dry_run=True)
    from tools import permissions as perm
    called = []

    def _forbidden(*a, **k):
        called.append(True)
        raise AssertionError("the permission gate must not be "
                             "asked by a dry-run job")

    monkeypatch.setattr(perm, "resolve_step", _forbidden)
    calls = []
    rep = _run(job, jobs, runs, projs, allow,
               executor=_ok_executor(calls),
               switches=dict(ON_UNATTENDED))
    assert called == []
    assert calls == []
    assert rep["done"] == 2 and job["status"] == "done"


def test_dry_run_log_readable_in_plain_words(tmp_path):
    sf.log_dry_run("steps-1", "Open Discord", tool="app_control",
                   runs_dir=tmp_path, today="2026-11-12")
    text = sf.read_dry_run_log(today="2026-11-12", runs_dir=tmp_path)
    assert "Open Discord" in text and "DRY RUN" in text
    assert "No dry-run log" in sf.read_dry_run_log(
        today="2026-11-13", runs_dir=tmp_path)
    assert sf.log_dry_run("steps-1", "   ", runs_dir=tmp_path,
                          today="2026-11-12")["logged"] is False


def test_dry_run_refuses_an_app_not_on_the_allowlist(tmp_path):
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "Open Discord", "tool": "app_control",
                 "app": "discord"},
                {"text": "Edit the photo", "tool": "app_control",
                 "app": "photoshop"},
                {"text": "Open Notepad", "tool": "app_control",
                 "app": "notepad"}],
               dry_run=True)
    calls = []
    rep = _run(job, jobs, runs, projs, allow,
               executor=_ok_executor(calls))
    assert calls == []
    assert rep["failed"] == 1 and rep["refused"] == 1
    assert job["status"] == "failed"
    assert "not on the app allowlist" in job["steps"][1]["note"]
    # The first step ran (as a dry run); the third never ran.
    assert job["steps"][0]["status"] == "done"
    assert job["steps"][2]["status"] == "open"
    refusals = sf.list_refusals(base=allow)
    assert len(refusals) == 1
    assert refusals[0]["app"] == "photoshop"


# --- Allowlist on a real (non-dry) run ---------------------------------

def test_real_run_refuses_an_app_not_on_the_allowlist(tmp_path):
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "Edit the photo", "tool": "app_control",
                 "app": "photoshop"},
                {"text": "Measure the wall", "tool": "brain"}])
    calls = []
    rep = _run(job, jobs, runs, projs, allow,
               executor=_ok_executor(calls),
               switches=dict(ON_UNATTENDED))
    # Refused before any gate or executor saw it — and the
    # refusal is recorded, not left as an absence.
    assert calls == []
    assert rep["refused"] == 1 and job["status"] == "failed"
    assert "not on the app allowlist" in job["steps"][0]["note"]
    assert job["steps"][1]["status"] == "open"
    assert len(sf.list_refusals(base=allow)) == 1


def test_real_run_allowed_app_still_waits_switch_off(tmp_path):
    # An allowed app is not a refusal — but with the app_control
    # switch OFF it still waits for the owner (Stage 3 S3-4:
    # the attended executor is gated on the switch).
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "Open Discord", "tool": "app_control",
                 "app": "discord"},
                {"text": "Measure the wall", "tool": "brain"}])
    calls = []
    rep = _run(job, jobs, runs, projs, allow,
               executor=_ok_executor(calls))
    assert rep["done"] == 1 and rep["needs_you"] == 1
    assert "app-control switch is OFF" in job["steps"][0]["note"]
    assert sf.list_refusals(base=allow) == []


def test_real_run_allowed_app_with_switch_on_reaches_executor(tmp_path):
    # Switch ON + the gate's ask answered (unattended here, so
    # the test can reach the executor): an allowed app-control
    # step runs through the executor instead of waiting.
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "Open Discord", "tool": "app_control",
                 "app": "discord"},
                {"text": "Measure the wall", "tool": "brain"}])
    calls = []
    rep = _run(job, jobs, runs, projs, allow,
               executor=_ok_executor(calls),
               switches=dict(ON_UNATTENDED, app_control=True))
    assert rep["done"] == 2 and rep["needs_you"] == 0
    assert calls == ["Open Discord", "Measure the wall"]
    assert sf.list_refusals(base=allow) == []


# --- Read-back verification --------------------------------------------

def test_step_with_no_verifiable_result_stops_instead_of_guessing(tmp_path):
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "Open the shop page", "tool": "browser"}])
    # The executor claims "ok" but brings nothing back to check
    # it against — no verified flag, no read-back, no note.
    calls = []

    def _unverifiable(step, project_dir, attempt=1):
        calls.append(step["text"])
        return {"ok": True, "tool": "browser", "needs_you": False,
                "verified": False, "note": "", "read_back": ""}

    rep = _run(job, jobs, runs, projs, allow, executor=_unverifiable,
               switches=dict(ON_UNATTENDED),
               draft_fn=lambda prompt: "")
    assert calls == ["Open the shop page"]
    assert job["steps"][0]["status"] == "failed"
    assert "not verified" in job["steps"][0]["note"]
    assert "guessing" in job["steps"][0]["note"]
    assert job["status"] == "failed"


def test_step_with_read_back_verifies_and_finishes(tmp_path):
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "Open the shop page", "tool": "browser"}])
    calls = []
    rep = _run(job, jobs, runs, projs, allow,
               executor=_ok_executor(calls),
               switches=dict(ON_UNATTENDED))
    assert rep["done"] == 1 and job["status"] == "done"
    assert job["steps"][0]["verified"] is True


def test_readback_rule_only_binds_app_and_browser_steps():
    # A reply is its own evidence; a calculation re-run is its
    # own evidence. The rule binds clicks and pages, not words.
    assert sf.check_readback(
        {"text": "Say hello", "tool": "brain"},
        {"ok": True, "tool": "brain", "verified": False,
         "note": "hello"}) is None
    verified, _note = sf.check_readback(
        {"text": "Click save", "tool": "click"},
        {"ok": True, "tool": "click", "verified": True,
         "note": "clicked", "read_back": "Save is now greyed out"})
    assert verified is True
    verified, note = sf.check_readback(
        {"text": "Click save", "tool": "click"},
        {"ok": True, "tool": "click", "verified": True,
         "note": "", "read_back": ""})
    assert verified is False and "nothing came back" in note


# --- GUI: allowlist list + dry-run log view ---------------------------

def test_gui_allowlist_section_lists_apps_and_refusals(tmp_path):
    from gui.app import format_allowlist_section
    entries = sf.list_apps(base=tmp_path)
    text = format_allowlist_section(entries, [])
    assert "App allowlist (10 app(s)" in text
    assert "Discord" in text and "Steam" in text
    assert "Refused and recorded: 0" in text
    sf.check_step_app({"text": "x", "tool": "app_control",
                       "app": "photoshop"}, base=tmp_path)
    text = format_allowlist_section(
        entries, sf.list_refusals(base=tmp_path))
    assert "Refused and recorded: 1" in text
    assert "every app is refused" in format_allowlist_section([], [])


def test_gui_trusted_section_lists_people_and_pending():
    from gui.app import format_trusted_section
    text = format_trusted_section([], [], [])
    assert "People I trust" in text
    assert "no one yet — just the owner" in text
    text = format_trusted_section(["Violet"], ["Sam"], ["Priya"])
    assert "Violet" in text
    assert "Still waiting on an answer for: Sam." in text
    assert "Said no to: Priya." in text


# --- Shadow mode ---------------------------------------------------------

def test_shadow_mode_proposes_live_alongside_and_executes_nothing(tmp_path):
    session, err = sf.start_shadow("tidy the desktop",
                                   runs_dir=tmp_path,
                                   allowlist_base=tmp_path,
                                   today="2026-11-12")
    assert err is None
    first = session.propose("Open Discord", tool="app_control",
                            app="discord")
    assert first["executed"] is False
    assert first["proposal"] == "I would have: Open Discord"
    second = session.propose("Open the web browser",
                             tool="browser")
    assert second["executed"] is False
    assert second["allowed"] is True
    # A proposal naming an app not on the allowlist is a
    # refusal, recorded — not a proposal to do it anyway.
    third = session.propose("Edit the photo in Photoshop",
                            tool="app_control", app="photoshop")
    assert third["executed"] is False
    assert third["allowed"] is False
    assert "would NOT do that" in third["proposal"]
    assert len(sf.list_refusals(base=tmp_path)) == 1
    # The log is written live, proposal by proposal — that is
    # what makes shadow live, unlike a dry-run batch log.
    log = (tmp_path / "shadow-2026-11-12.md").read_text(
        encoding="utf-8")
    assert "I would have: Open Discord" in log
    assert "I would have: Open the web browser" in log
    assert "would NOT do that" in log
    assert "nothing is executed" in log
    summary = session.end()
    assert "3 proposal(s)" in summary and "0 executed" in summary
    assert len(session.proposals) == 3
    assert all(p["executed"] is False for p in session.proposals)
    assert sf.start_shadow("   ", runs_dir=tmp_path)[0] is None


def test_shadow_session_has_no_executor_at_all():
    # There is nothing in the class that could run a step:
    # no executor attribute, no run method, no subprocess.
    assert not hasattr(sf.ShadowSession, "run")
    assert not hasattr(sf.ShadowSession, "execute")
    assert "subprocess" not in open(sf.__file__,
                                    encoding="utf-8").read()
