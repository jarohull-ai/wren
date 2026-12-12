"""Steps engine — plan-and-execute for Wren PC (Stage 1, automation).

A task with a plan is worked as steps, not as one opaque run:

- the brain drafts 3-7 steps, each naming its tool;
- the plan is SHOWN to the owner first — she can read it and
  edit or delete steps before it runs. Wren plans it out on
  its own first, then does it: the plan itself is the
  go-ahead (Bunny, Nov 17 — the owner-approval step was
  revoked; the five protections still hold);
- steps run one at a time, each verified by reading the world
  back (the page, the file, the reply) — a step that ran but
  cannot be verified counts as failed, never as done. Verify
  after EVERY step (V36): after a file write, read it back;
  after an app action, check the app's own confirmation or
  state; after a click/type, the grounding verify
  (grounding.click_picked re-grounds once and retries the
  click). A step with no verified effect is a FAILED step;
- on failure: re-ground once (ground steps), one workaround
  try, then a re-plan (at most twice per job — the day runner
  passes max_replans=1 for one re-plan per item), then stop
  and report plainly, with one plain-language lesson written
  to the corrections store;
- hard step budget: 10 steps per task per run, then stop and
  ask. The budget resets per item (per job run —
  reset_step_budget): a resumed job gets a fresh 10 for its
  remaining steps, or a carry-on dies on arrival (the V34
  wart — steps_used accumulated across resumes and killed a
  job at item two). The lifetime total is kept separately in
  steps_used_total, so the reset never hides how much a job
  really used.

State is written to disk after EVERY step (``self/steps_jobs/
<job-id>.json``) and mirrored into the task's step list in
``tasks.md``. A run report goes to ``runs/tasks-<date>.md`` like
every other task run. What survives app close is job STATE, not
a running job: a job found half-finished on reopen is paused,
and Wren asks "halfway through X — carry on?" and waits for yes.

Switches (all default OFF, The Master switch stops all of them):
master ``automation`` + per-capability ``browser_control``,
``app_control``, ``background_jobs`` — and ``workbench``
(default ON), the switch a script-running step needs. App control, attended
form, IS built (Stage 3 S3-4, tools/desktop.py): a step naming
it runs through the ladder — the app's own API/CLI first, then
COM, then UI Automation, then the browser via CDP, blind input
last — gated on the ``app_control`` switch + the S3-0 allowlist
+ the drafted plan + read-back verification. Unsupervised desktop
control is NOT built and gets no switch. The background-jobs
switch gates the poll loop only (``run_jobs_loop``); a one-shot
job never needs it.

Safety floor (Stage 3 S3-0, tools/safety_floor.py): a job can run
as a dry run (``dry_run=True`` — every write logged, nothing
executed, the permission gate never asked because there is
nothing to allow); every app-control step is checked against
the per-app allowlist before it runs (an app not on it is
refused plainly, the refusal recorded); and after every action
code reads the result back — a step that cannot verify its own
result stops instead of guessing. No new switch: the floor has
none on purpose, like the gate.

Stdlib only. Never raises on a run — a failed step, a failed
plan, or a failed save is a report, never a crash.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
JOBS_DIR = BASE / "self" / "steps_jobs"
RUNS_DIR = BASE / "runs"
SWITCHES_FILE = BASE / "self" / "switches.json"

# The plan shape, from the design pass (Stage 1).
PLAN_MIN_STEPS = 3
PLAN_MAX_STEPS = 7
MAX_STEPS_PER_TASK = 10
MAX_REPLANS = 2
MAX_WORKAROUNDS = 1

# Tools that touch another app, and the switch each one needs.
BROWSER_TOOLS = ("open", "browser")
APP_CONTROL_TOOLS = ("app_control", "app", "click", "type", "control",
                     "ground")
ONLINE_TOOLS = ("search", "open", "download")
# Tools that run a script Wren wrote (audit gap G1): the
# workbench tool, gated on the workbench switch (default ON).
WORKBENCH_TOOLS = ("workbench", "run_script")

# Session-grant tools (V36, day test Nov 18): when an approved
# job starts, run_job grants a session grant for each of these
# — the safe file-work tools — for that job only, and _finish
# ends them when the run ends. The plan itself is the go-ahead
# (Bunny, Nov 17), so the grant is the approval made concrete:
# a drafted plan's file steps run instead of waiting on the
# review list ("No standing scope covers that"). Costly tools
# are NEVER in this list — buy, post, send, log in, delete,
# and app control always ask, grant or no grant (see
# permissions.resolve: costly is checked before any session
# grant). Screen and browser tools are not here either: they
# ride their own switches (app_control, browser_control), and
# the capability gate refuses them plainly when off.
_SESSION_GRANT_TOOLS = ("workbench", "write_and_test", "download",
                        "spreadsheet", "write_file")

JOB_STATUSES = ("draft", "awaiting_approval", "approved", "running",
                "paused", "stopped", "done", "needs_you", "failed")
STEP_STATUSES = ("open", "done", "needs_you", "failed")
# A job found in one of these states on reopen is unfinished:
# Wren asks whether to carry on, and waits for yes. needs_you
# and failed are unfinished too — a job that stopped to ask or
# failed is carried on the same way, never silently dropped.
UNFINISHED_STATUSES = ("approved", "running", "paused", "stopped",
                       "needs_you", "failed")

_SWITCH_DEFAULTS = {
    "master": True, "network": False,
    "automation": False, "browser_control": False,
    "app_control": False, "background_jobs": False,
    "workbench": True,
}

# --- Switches ------------------------------------------------------

def load_switches(switches_path=None):
    """Current switches, merged over the defaults. A missing or
    unreadable file reads as the defaults — never a crash."""
    merged = dict(_SWITCH_DEFAULTS)
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict):
        merged.update(data)
    return merged


def automation_gate(switches=None):
    """The plain reason automation cannot run right now, or None
    when it can. Master OFF, or the automation
    switch OFF all block it — The Master switch stops all of it."""
    s = switches if switches is not None else load_switches()
    if not s.get("master", True):
        return "Master switch is OFF — automation is off. Turn the Master switch on in the Switches tab."
    if not s.get("automation", False):
        return ("the automation switch is OFF — turn it on to run "
                "step plans.")
    return None


def capability_gate(tool, switches=None):
    """Per-step capability gate. Returns (kind, reason) where kind
    is "ok", "needs_you" (switched off — the step waits for the
    owner), or "blocked" (a hard refusal).
    App control, attended form, is built (Stage 3 S3-4,
    tools/desktop.py): with the app_control switch ON the gate
    lets the step through to the allowlist, the permission gate,
    and the executor; with it OFF the step waits, with the
    switch's own plain reason. Unsupervised desktop control is
    not built and has no switch to turn on."""
    tool = (tool or "").strip().lower()
    s = switches if switches is not None else load_switches()
    if tool in WORKBENCH_TOOLS:
        if not s.get("workbench", True):
            return ("needs_you",
                    "the workbench switch is OFF — turn it on to "
                    "run a script.")
        return ("ok", None)
    if tool in APP_CONTROL_TOOLS:
        if not s.get("app_control", False):
            return ("needs_you",
                    "the app-control switch is OFF — turn it on, or "
                    "do this step by hand.")
        return ("ok", None)
    if tool in BROWSER_TOOLS and not s.get("browser_control", False):
        return ("needs_you",
                "the browser-control switch is OFF — turn it on, or "
                "do this step by hand.")
    return ("ok", None)


# --- Job state -----------------------------------------------------

def _new_job_id(project, task_index, today=None):
    """steps-<date>-<time>-<project>-<task index>, unique per run."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", str(project)).strip("-") or "task"
    return "steps-%s-%s-%d" % (stamp, slug, task_index)


def new_job(project, task_index, task_text, steps, today=None,
            dry_run=False):
    """A job awaiting approval. ``steps`` are {"text", "tool"}
    dicts; every step starts open. ``dry_run=True`` makes it a
    dry-run job: every write is logged, nothing is executed,
    and the permission gate is never asked (there is nothing
    to allow)."""
    day = today or date.today().isoformat()
    clean = []
    for s in steps or []:
        text = (s.get("text") or "").strip()
        if not text:
            continue
        clean.append({"text": text,
                      "tool": (s.get("tool") or "").strip().lower() or None,
                      "app": (s.get("app") or "").strip().lower() or None,
                      "status": "open", "note": None,
                      "date": None, "verified": False})
    return {"id": _new_job_id(project, task_index, today=day),
            "project": str(project), "task_index": int(task_index),
            "task_text": (task_text or "").strip(),
            "status": "awaiting_approval", "steps": clean,
            "replans": 0, "steps_used": 0, "steps_used_total": 0,
            "dry_run": bool(dry_run),
            "figured_out": None, "still_to_figure_out": None,
            "created": day, "updated": day,
            "stop_reason": None, "report_path": None}


def reset_step_budget(job):
    """Reset the step budget for one item (one job). The
    per-run count (steps_used) goes back to 0; the lifetime
    total (steps_used_total) is kept, so the reset never
    hides how much the job really used. The day runner calls
    this before running each item's job, and run_job calls it
    at the start of every run — a resumed job gets a fresh 10
    steps for its remaining steps instead of dying on arrival
    with the old count (the V34 wart). Returns the job.
    Never raises."""
    try:
        # The total is incremented per executed step in
        # run_job, so it already holds the old count — adding
        # steps_used again here would count it twice (a job
        # resumed with 9 used and 9 total came back as 20
        # after 2 more steps). Only carry the larger of the
        # two forward, for jobs saved before the total
        # existed, then zero the per-run count.
        total = int(job.get("steps_used_total") or 0)
        used = int(job.get("steps_used") or 0)
        job["steps_used_total"] = max(total, used)
        job["steps_used"] = 0
    except Exception:
        job["steps_used"] = 0
    return job


def save_job(job, jobs_dir=None):
    """Write job state to disk, atomically. Returns (ok, message).
    Called after EVERY step — a crash mid-run loses at most the
    step in progress, never the job."""
    from tools import safe_io
    jdir = Path(jobs_dir) if jobs_dir else JOBS_DIR
    try:
        jdir.mkdir(parents=True, exist_ok=True)
        job["updated"] = date.today().isoformat()
        safe_io.atomic_write_json(jdir / (job["id"] + ".json"), job)
    except OSError as e:
        return False, ("I could not save that job's state (%s) — "
                       "the in-memory job still stands." % e)
    return True, "Job state saved."


def load_job(job_id, jobs_dir=None):
    """Load a job by id. A job found still "running" was cut off
    by the app closing: it comes back "paused", never running —
    what survives app close is job state, not a running job.
    Returns (job, error)."""
    jdir = Path(jobs_dir) if jobs_dir else JOBS_DIR
    path = jdir / (str(job_id) + ".json")
    try:
        job = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, ("I could not read that job (%s)." % e)
    if not isinstance(job, dict) or "steps" not in job:
        return None, "That job file does not hold a job any more."
    if job.get("status") == "running":
        job["status"] = "paused"
        job["stop_reason"] = ("the app closed while this job was "
                              "running — paused, waiting for you.")
        save_job(job, jobs_dir=jdir)
    return job, None


def list_jobs(jobs_dir=None):
    """Every saved job, newest first. Unreadable files are
    skipped with nothing raised."""
    jdir = Path(jobs_dir) if jobs_dir else JOBS_DIR
    jobs = []
    try:
        files = sorted(jdir.glob("steps-*.json"), reverse=True)
    except OSError:
        return jobs
    for path in files:
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(job, dict) and "steps" in job:
            jobs.append(job)
    return jobs


def find_unfinished_jobs(jobs_dir=None, project=None):
    """Jobs that stopped halfway: approved, paused, stopped, or
    found running when the app closed. These are the jobs Wren
    asks about on reopen — "halfway through X — carry on?"."""
    jobs = list_jobs(jobs_dir)
    out = []
    for job in jobs:
        if job.get("status") not in UNFINISHED_STATUSES:
            continue
        if project is not None and job.get("project") != project:
            continue
        # A job whose remaining steps only wait or failed is
        # still unfinished — the carry-on retries them. Only a
        # job with every step done is finished.
        if not any(s.get("status") in ("open", "needs_you", "failed")
                   for s in job.get("steps", [])):
            continue
        out.append(job)
    return out


def resume_facts(job):
    """A half-finished job as FACTS for the brain: what it is,
    how many steps are done, how many there are. The brain
    phrases the carry-on ask in its own words (V40.7) — no
    fixed template. Never raises."""
    try:
        job = job or {}
        steps = job.get("steps") or []
        done = sum(1 for s in steps if s.get("status") == "done")
        return {
            "kind": "resume",
            "task": (job.get("task_text") or job.get("project") or ""),
            "done": done,
            "total": len(steps),
            "project": job.get("project") or "",
        }
    except Exception:
        return {"kind": "resume", "task": "", "done": 0, "total": 0,
                "project": ""}


def resume_prompt(job):
    """The half-finished job as a plain FACT note — what it is
    and how far along it is — never a fixed question. The GUI
    asks the brain whether to carry on, in its own words
    (see resume_facts); the CLI prints these facts and asks
    with its own input() prompt. Asks, then waits for yes —
    never resumes on its own."""
    facts = resume_facts(job)
    task = facts.get("task") or "a job"
    return ("Half-finished job: %s — %d of %d steps done."
            % (task, facts.get("done", 0), facts.get("total", 0)))


# --- The plan: draft, show, run --------------------------------

_PLAN_LINE_RE = re.compile(r"^\s*(?:\d+[.)]|[-*])\s*(.+?)\s*$")
_TOOL_SUFFIX_RE = re.compile(r"\s*\(tool:\s*([^)]+)\)\s*$")


# The plan grammar (audit gap 2, GBNF): the live 1B check proved
# the smallest brain does not follow the "(tool: X)" format on
# its own — 2 of 10 passed, most drafts naming no tool at all.
# The grammar constrains ONLY the plan draft call (like the note
# extraction grammar constrains only its call): 3 to 7 numbered
# lines, each naming one of the tools the engine knows. The
# model still chooses the words and the tool — the grammar only
# fixes the shape, never the content.
PLAN_STEPS_GRAMMAR = (
    # The range is 1–7, not 3–7 (V36, day fix5): the PROMPT
    # carries the count (3–7 by default, 1–7 when the day
    # runner passes min_steps=1), and the grammar only
    # constrains the shape — a 3-step floor here forced every
    # one-step task to pad itself with invented filler. The
    # tool list must name every KNOWN_TOOL (the tool-call
    # verification test pins it): write_file was missing, so
    # the grammar pass could not produce a write step at all.
    'root ::= step{1,7}\n'
    'step ::= num ". " text " (tool: " tool ")" "\\n"\n'
    'num  ::= [1-9] [0-9]?\n'
    'text ::= [^()\\n]{1,200}\n'
    'tool ::= "search" | "open" | "download" | "schematic" '
    '| "wiring" | "blueprint" | "needs" | "memory" | "calculator" '
    '| "brain" | "browser" | "app_control" | "app" | "click" '
    '| "type" | "control" | "ground" | "spreadsheet" | "workbench" '
    '| "run_script" | "write_and_test" | "write_file"\n'
)


# Tools the engine knows how to run. A drafted step naming
# anything else (the brain invents tools like "saw" or
# "hammer") is a brain step in words — the name is not a real
# tool, so it is normalised to "brain" rather than carried as
# if it meant something. App-control names are kept: they hit
# the needs-you path, never an executor. write_file is here
# (V36, day fix5): it was in the executor and the session
# grants but NOT in this list, so a drafted "(tool:
# write_file)" step was silently normalised to "brain" and
# the file was never written — the shopping list failed three
# day runs in a row on exactly that.
KNOWN_TOOLS = ("search", "open", "download", "schematic", "wiring",
               "blueprint", "needs", "memory", "calculator", "brain",
               "browser", "write_and_test", "write_file") + \
    APP_CONTROL_TOOLS + WORKBENCH_TOOLS


# A drafted step that names a placeholder ("<the script the
# task names>", "<the spreadsheet the task names>") names
# nothing — the 3B copies the draft prompt's own example
# shapes, placeholders and all, and the step can only fail.
# Commentary is not a step either ("The Helper thinks ...",
# "Correction: ...", "I think the task was ...", "Plainly
# say: ...", "Explain: \"...\"" — the brain pasting lesson
# text and its own thoughts into the plan). Both are dropped
# at parse time (V36, day fix9, Nov 18): they never run, so
# they can never fail a job whose real work is done. A real
# step never looks like either of these.
_PLACEHOLDER_RE = re.compile(r"<[^<>]+>")
_COMMENTARY_PREFIXES = ("the helper thinks", "correction:",
                        "i think the task was", "plainly say:")


def _is_draft_artifact(body):
    """True when a drafted line is a placeholder or commentary,
    not a step. Never raises."""
    try:
        low = (body or "").strip().lower()
        if _PLACEHOLDER_RE.search(body or ""):
            return True
        if low.startswith(_COMMENTARY_PREFIXES):
            return True
        if low.startswith("explain:") and '"' in (body or ""):
            return True
        return False
    except Exception:
        return False


def parse_plan_text(text):
    """Parse brain-drafted plan lines into {"text", "tool"} steps.

    Each line is one step, optionally naming its tool
    ("do X (tool: search)"). A step with no named tool gets its
    tool from the step classifier (search / open / download, or
    "brain" for the rest); a step the classifier says needs the
    owner is marked needs-you in the plan, with the plain reason.
    Every step also carries "explicit": True only when the draft
    itself named a real tool — a step whose tool came from the
    classifier, or from an invented name normalised to "brain",
    is not explicit. The tool-call verification test reads that
    flag: it proves the model picked the tool, not the
    classifier. Returns (steps, trimmed): ``trimmed`` is True
    when the draft had more than PLAN_MAX_STEPS steps and was cut
    to fit."""
    from tools import task_steps as stepsmod
    steps, trimmed = [], False
    for line in (text or "").splitlines():
        m = _PLAN_LINE_RE.match(line)
        if not m:
            continue
        body = m.group(1).strip()
        if not body:
            continue
        if _is_draft_artifact(body):
            continue
        tool_m = _TOOL_SUFFIX_RE.search(body)
        explicit = False
        if tool_m:
            body = body[:tool_m.start()].strip()
            tool = tool_m.group(1).strip().lower() or None
            if tool is not None and tool not in KNOWN_TOOLS:
                tool = "brain"
            elif tool is not None:
                explicit = True
        else:
            tool = None
        if not body:
            continue
        kind = stepsmod.classify_step(body)
        if kind == "needs-you":
            steps.append({"text": body, "tool": tool or "needs_you",
                          "status": "needs_you",
                          "note": ("needs you: this step needs a login, "
                                   "a purchase, a post, a form, a CAPTCHA, "
                                   "or control of another app"),
                          "date": None, "verified": False,
                          "explicit": explicit})
            continue
        if tool is None:
            tool = {"search": "search", "open": "open",
                    "download": "download"}.get(kind, "brain")
        steps.append({"text": body, "tool": tool, "status": "open",
                      "note": None, "date": None, "verified": False,
                      "explicit": explicit})
    if len(steps) > PLAN_MAX_STEPS:
        steps = steps[:PLAN_MAX_STEPS]
        trimmed = True
    return steps, trimmed


# The address the owner named, when she named exactly one.
# The planner is taught to copy it character for character —
# but the 3B still paraphrases it away ("the program's
# address"), and a step with no literal address cannot run.
# So the draft is repaired, deterministically, before the
# owner ever sees it: an open/download step that names no
# address gets the task's one address, rewritten to the exact
# shape the runner needs ("Open <address>", "Download
# <address>"). The plan already carries the address when it
# runs, so what she reads is what runs. Never a
# guess: zero addresses, or more than one, means no fill —
# the step stays as drafted and fails plainly at run time,
# as before. A step that reads like a local-file step ("Open
# the downloaded files in a spreadsheet") is never filled.
# An open step also has to read like a web step (browser /
# address / website / link / online) — "open" on its own may
# mean a local file. A download step needs no such check: the
# download tool only ever fetches from an address.
_ADDRESS_RE = re.compile(r"(?:https?://|www\.)\S+")
# Trailing punctuation the model appends after an address
# it quotes or parenthesises ("...8765\"", "...8765)") —
# never part of the address itself.
_TRAILING_JUNK = ".,;:!?\"'()[]{}<>`"
_WEB_WORDS = ("browser", "address", "website", "web page", "web site",
              "link", "online", "web ")
_LOCAL_WORDS = ("spreadsheet", "downloaded file", "saved file",
                "local file")


def _fill_step_addresses(steps, task_text):
    """Fill the task's one address into open/download steps
    that name none, and straighten steps that carry an address
    in words the runner cannot run. Returns the steps (edited
    in place). Two repairs, both deterministic, both shown to
    the owner in the plan before anything runs:
    (a) a step with no address gets the task's one address —
    only when the task names exactly one;
    (b) a step that already carries an address, but phrased so
    the runner's exact matching cannot read it ("Download the
    file at the address: <url>"), is rewritten to the exact
    shape ("Download <url>") using the address already in the
    step. Never a guess: no address anywhere means no fill."""
    task_urls = _ADDRESS_RE.findall(task_text or "")
    task_url = task_urls[0].rstrip(_TRAILING_JUNK) if len(task_urls) == 1 else None
    for step in steps:
        if step.get("status") != "open":
            continue
        tool = (step.get("tool") or "").lower()
        text = step.get("text") or ""
        low = text.lower()
        if any(w in low for w in _LOCAL_WORDS):
            continue
        step_urls = _ADDRESS_RE.findall(text)
        if step_urls:
            # (b) The address is already in the step — but only
            # straighten it when the step reads as an open or a
            # download at all; a brain step that merely mentions
            # an address is left alone.
            if tool in ("open", "download") or "download" in low \
                    or ("open" in low
                        and any(w in low for w in _WEB_WORDS)):
                url = step_urls[0].rstrip(_TRAILING_JUNK)
                # Download when the step says download (or was
                # tagged download); otherwise open — "Open the
                # download page" opens a page, it does not fetch
                # a file.
                verb = "download" if (tool == "download"
                                      or low.strip().startswith(
                                          "download")) else "open"
                step["text"] = ("%s %s" % (verb.capitalize(), url))
                step["tool"] = verb
            continue
        # (a) No address in the step: fill the task's one.
        if task_url is None:
            continue
        if tool not in ("open", "download"):
            continue
        if tool == "open" and not any(w in low for w in _WEB_WORDS):
            # "Open" on its own may mean a local file or app —
            # only a step that reads like a web step gets the
            # address. A download step needs no such check: the
            # download tool only ever fetches from an address.
            continue
        step["text"] = ("Open %s" % task_url) if tool == "open" \
            else ("Download %s" % task_url)
    return steps


def draft_plan(task_text, draft_fn=None, switches=None, project="plan",
               task_index=0, models_dir=None, min_steps=None):
    """Draft a plan for a task. Returns (job, error).

    ``draft_fn(task_text)`` is the test hook: it returns plan
    text (numbered lines, each naming its tool) or raises.
    ``models_dir`` is the test hook for the real brain: a
    directory holding only the model the draft must use (the
    tool-call verification runs it against the 1B file alone).
    ``min_steps`` is the smallest plan the prompt asks for —
    None means PLAN_MIN_STEPS (3); the day runner passes 1, so
    a one-step task drafts a one-step plan instead of padding
    itself out with invented steps to reach 3 (V36, day re-run
    #3, Nov 18: every plan was forced to 3–7 steps, so the 3B
    filled the extra slots by copying the prompt's own
    examples verbatim — sort_photos.py, budget.csv,
    example.com/report.pdf, Notepad — and every copied step
    failed the job, even when the real work was done).
    Production drafts with the brain; with no brain loaded the
    draft fails plainly instead of a made-up plan — a plan is
    never guessed at. The job comes back approved and runnable:
    Wren plans it out on its own first, then does it — the plan
    itself is the go-ahead (Bunny, Nov 17: the owner-approval
    step was revoked). The plan is still shown to the owner
    (format_plan) and she can edit it before it runs; the
    switches still gate every step."""
    task_text = (task_text or "").strip()
    if not task_text:
        return None, "Write the task first — there is nothing to plan."
    if draft_fn is not None:
        try:
            text = draft_fn(task_text)
        except Exception as e:
            return None, ("I could not draft a plan for that task "
                          "(%s)." % e.__class__.__name__)
    else:
        from tools import brain
        blocked = brain.switch_block()
        if blocked:
            return None, blocked
        lo = (PLAN_MIN_STEPS if min_steps is None
              else max(1, int(min_steps)))
        prompt = ("Break this task into %d to %d steps, one step per "
                  "line, numbered. Each step names the tool it uses, "
                  "like this: \"Search for <what the task asks about> "
                  "(tool: search)\". "
                  "Tools you may name: search, open, download, "
                  "schematic, wiring, blueprint, needs, memory, "
                  "calculator, brain, workbench, ground, spreadsheet, "
                  "click, type, app_control, control, write_and_test, "
                  "write_file. "
                  "The examples in these instructions are EXAMPLES "
                  "ONLY — never copy them into a plan. Name only "
                  "files, scripts, web addresses, and spreadsheets "
                  "that the task itself names, or that an earlier "
                  "step in this plan just wrote. Never invent a "
                  "file, a script, an address, or a spreadsheet, "
                  "and never add a step for something the task "
                  "never asked for. A plan with one step is fine "
                  "when the task needs only one step — never pad a "
                  "plan to fill it out. "
                  "A step is something to DO — never a comment about "
                  "the task, never 'if the task asked...', never "
                  "'the task is done'. "
                  "Use a direct way first — a file, the workbench, a "
                  "search, the browser — and drive the screen (ground, "
                  "click, type, app_control) only when there is no "
                  "direct way to do it: the screen is the last way in, "
                  "never the first. "
                  "An open step must carry the full address, like "
                  "this: \"Open <the address from the task> "
                  "(tool: open)\". "
                  "A download step must carry the full address of the "
                  "file, like this: \"Download <the address from the "
                  "task> (tool: download)\". If the task names an address, copy "
                  "the full address into the step CHARACTER FOR CHARACTER "
                  "as it appears in the task, starting with http:// — "
                  "never write 'the address', 'the program's address', "
                  "'the website', or any other words in place of the "
                  "address itself. A step that only says \"open in a "
                  "browser\" or \"download the files\" with no literal "
                  "address in it cannot run. "
                  "A step that runs a script you wrote names the script "
                  "file and the workbench tool, like this: \"Run "
                  "workbench/<the script the task names> "
                  "(tool: workbench)\". A step "
                  "that writes a new program and tests it first names "
                  "the program file and what it should do, like this: "
                  "\"Write and test a program that <what the task asks "
                  "it to do>, workbench/<the file the task names> "
                  "(tool: write_and_test)\" — the program is written, run in "
                  "the sandbox, fixed and run again until one clean "
                  "run proves it, and only then used for real. A step "
                  "that writes a plain file — a list, a note — names "
                  "the file and what goes in it, like this: \"Write "
                  "<the file the task names> with <what goes in it> "
                  "(tool: write_file)\" — the file is written under the "
                  "project and read back to prove it. A file that "
                  "does not exist yet is written, never downloaded. "
                  "When the task names no file, make the file name "
                  "from the task's own words — a shopping list goes "
                  "in shopping-list.txt, a note about the garden "
                  "goes in garden-note.txt: short lower-case words "
                  "joined with -, ending in .txt. write_and_test is "
                  "ONLY for a program (a .py file) — never for a "
                  "list or a note; a list or a note is always "
                  "(tool: write_file). "
                  "A step that looks at the screen and picks something names "
                  "the ground tool and the element by NUMBER, like "
                  "this: \"Click element <the number from the screen "
                  "list> in <the app the task names> (tool: ground)\" "
                  "— never coordinates, always a number from the "
                  "screen list. A step that opens an app, types text, "
                  "or presses a key names the app_control tool and "
                  "the app, like this: \"Open <the app the task names> "
                  "(tool: app_control)\". A step that asks a question "
                  "about a spreadsheet names the file and the "
                  "question, like this: \"Ask <the spreadsheet the "
                  "task names> <the question from the task> "
                  "(tool: spreadsheet)\". "
                  "Never name a step that buys, "
                  "posts, sends, or logs in — those need the owner. "
                  "A step that controls another app may press keys "
                  "or control the app the plan names only when App "
                  "control is on — the switch is the gate, not an "
                  "approval: the plan is drafted on its own, then "
                  "runs on its own. The task is: %s"
                  % (lo, PLAN_MAX_STEPS, task_text))
        try:
            g = None
            for _grammar in (PLAN_STEPS_GRAMMAR, None):
                # Temperature 0: a plan draft is a constrained call
                # (like note extraction) — the plan runs on its own
                # once drafted, so the same task drafts the same
                # plan, every time.
                g = brain.generate("draft", prompt, max_tokens=400,
                                   models_dir=models_dir,
                                   grammar=_grammar, temperature=0.0)
                if g.get("ok"):
                    break
                # The first pass is grammar-constrained; if it
                # failed, the second pass is the old ungrammared
                # call — a grammar failure never breaks drafting
                # on its own.
        except Exception as e:
            return None, ("I could not draft a plan for that task "
                          "(%s)." % e.__class__.__name__)
        if not g.get("ok"):
            return None, ("I could not draft a plan for that task "
                          "(%s)."
                          % (g.get("error")
                             or "the brain could not answer"))
        text = g.get("text") or ""
    steps, trimmed = parse_plan_text(text)
    # The model paraphrases the address away ("the program's
    # address") — fill the task's one address in, so the steps
    # the owner sees are the steps the runner can run.
    _fill_step_addresses(steps, task_text)
    if not steps:
        return None, ("I could not draft a plan for that task — the "
                      "draft came back with no steps I could use.")
    if len(steps) < PLAN_MIN_STEPS:
        # A short plan is still a plan — padding it would be a
        # hollow step. The owner sees the real count.
        pass
    job = new_job(project, task_index, task_text, [])
    job["steps"] = steps
    # The plan itself is the go-ahead (Bunny, Nov 17): a drafted
    # plan comes back approved and runnable, no separate grant.
    job["status"] = "approved"
    if trimmed:
        job["still_to_figure_out"] = (
            "the draft had more than %d steps and was cut to fit — "
            "say if the missing steps matter" % PLAN_MAX_STEPS)
    return job, None


def format_plan(job):
    """The plan as shown to the owner: every step, its tool, and
    what she can do with it. Shown before it runs, so she can
    read it first and edit it — the plan runs on its own once
    drafted (Bunny, Nov 17), so a plan still waiting for its
    first draft says so instead."""
    lines = ["Plan for %r (job %s):"
             % (job.get("task_text") or "", job.get("id") or "")]
    if job.get("dry_run"):
        lines.append("DRY RUN — nothing in this plan will execute: "
                     "every step is only logged, so you can read "
                     "what it would have done.")
    for i, step in enumerate(job.get("steps") or [], 1):
        # "failed" is a real step status (STEP_STATUSES) — a job
        # with a failed step used to crash here with KeyError
        # 'failed' when shown or resumed (doer test, Nov 17).
        marker = {"open": "[ ]", "done": "[x]",
                  "needs_you": "[!]",
                  "failed": "[✗]"}[step.get("status", "open")]
        line = "  %d. %s %s" % (i, marker, step.get("text") or "")
        if step.get("tool"):
            line += " (tool: %s)" % step["tool"]
        if step.get("note"):
            line += " — %s" % step["note"]
        lines.append(line)
    if job.get("status") in ("awaiting_approval", "draft"):
        lines.append("Say go to run it, or edit/delete steps first — "
                     "nothing runs until you say go.")
    else:
        lines.append("Wren runs this plan on its own — edit or delete "
                     "steps first if you want it different.")
    return "\n".join(lines)


def apply_plan_edits(job, steps):
    """The owner's edits to a plan: replace the step list (edit /
    delete steps, or add up to the step budget). A drafted plan
    already carries approved status, so a drafted plan can still
    be edited — until a step has run: once a step is done,
    waiting, or failed, the plan is already going and its steps
    cannot be edited any more. Editing is not approving. Returns
    (job, error)."""
    if job.get("status") not in ("awaiting_approval", "draft",
                                 "approved"):
        return job, ("That plan is already %s — it cannot be edited "
                     "any more." % job.get("status"))
    if job.get("status") == "approved" and any(
            s.get("status") != "open" for s in job.get("steps") or []):
        return job, ("That plan is already running — its steps "
                     "cannot be edited any more.")
    clean = []
    for s in steps or []:
        text = (s.get("text") or "").strip()
        if not text:
            continue
        clean.append({"text": text,
                      "tool": (s.get("tool") or "").strip().lower() or None,
                      "app": (s.get("app") or "").strip().lower() or None,
                      "status": s.get("status") or "open",
                      "note": (s.get("note") or "").strip() or None,
                      "date": s.get("date"),
                      "verified": bool(s.get("verified"))})
    if not clean:
        return job, "A plan with no steps is not a plan — add a step first."
    if len(clean) > MAX_STEPS_PER_TASK:
        return job, ("That plan has %d steps — the most a task gets "
                     "is %d." % (len(clean), MAX_STEPS_PER_TASK))
    job["steps"] = clean
    return job, None


def approve_plan(job):
    """Say go. Approving a plan that is already approved changes
    nothing — approving twice is a harmless no-op, so the Review
    tab's Go and the CLI can call it without checking first
    (Bunny, Nov 17: a drafted plan is already approved — the
    plan itself is the go-ahead — so Go lands here on an
    already-approved job). A job that stopped to ask (needs_you)
    or failed can be approved again — that is the carry-on: the
    owner said go, so the waiting/failed steps open again and
    the run retries them. A finished or running job still
    cannot be approved. Returns (job, error)."""
    if job.get("status") == "approved":
        # Already approved — nothing to do, and nothing to undo.
        return job, None
    if job.get("status") not in ("awaiting_approval", "draft",
                                 "needs_you", "failed"):
        return job, ("That plan is already %s — it cannot be "
                     "approved again." % job.get("status"))
    if not job.get("steps"):
        return job, "A plan with no steps cannot run."
    if job.get("status") in ("needs_you", "failed"):
        # Carry-on: the waiting/failed steps open again so
        # run_job retries them. A gate that still waits re-marks
        # the step needs_you instead of running it unapproved,
        # and a step that fails again stops the job plainly — the
        # retry is one fresh try, never a silent loop (the replan
        # budget is not reset).
        for step in job.get("steps") or []:
            if step.get("status") in ("needs_you", "failed"):
                step["status"] = "open"
                step["note"] = None
    job["status"] = "approved"
    return job, None


def draft_and_run(task_text, switches=None, project="plan",
                  models_dir=None, draft_fn=None, executor=None,
                  verify_fn=None, jobs_dir=None, runs_dir=None,
                  projects_dir=None, today=None, max_replans=None,
                  min_steps=None):
    """Draft a plan for a task and run it, in one call — the
    do-channel's "plan" decision (another worker calls this;
    it is the interface contract). Draft, then approve (a
    no-op: a drafted plan is already approved — the plan itself
    is the go-ahead), then run. Returns (job, reply_text,
    error): ``reply_text`` names the task, then the run report
    in plain words,
    ``error`` is the run's own error (None on a clean run — a
    job that stopped to ask still reports its needs_you steps
    in the reply, not as an error). ``draft_fn``,
    ``executor``, ``verify_fn`` and the *_dir hooks are the
    test hooks (same shapes as draft_plan / run_job); a
    production call passes only task_text, switches, project
    and models_dir, and runs with the real brain and the real
    executor. A draft failure returns (None, "", error) and
    nothing runs. ``max_replans`` passes through to run_job —
    the day runner passes 1, one re-plan per item. ``min_steps``
    passes through to draft_plan — the day runner passes 1, so
    a one-step item drafts a one-step plan."""
    from tools import tasks as tasksmod
    job, err = draft_plan(task_text, draft_fn=draft_fn,
                          switches=switches, project=project,
                          models_dir=models_dir, min_steps=min_steps)
    if err:
        return None, "", err
    job, err = approve_plan(job)
    if err:
        return job, "", err
    rep = run_job(job, executor=executor, verify_fn=verify_fn,
                  switches=switches, jobs_dir=jobs_dir,
                  runs_dir=runs_dir, projects_dir=projects_dir,
                  today=today, max_replans=max_replans)
    reply = ("Plan for %r:\n%s"
             % (job.get("task_text") or "",
                tasksmod.format_report(rep)))
    return job, reply, rep.get("error")


def bind_job_to_task(job, project, task_index, task_text):
    """Point a drafted job at the real task it plans (project,
    index, text). A draft starts unbound ("plan", 0); it is
    bound before it is saved or run, so step state mirrors into
    the right tasks.md and file steps land in the right project."""
    job["project"] = str(project)
    job["task_index"] = int(task_index)
    job["task_text"] = (task_text or "").strip()
    return job


def set_job_notes(job, figured_out=None, still_to_figure_out=None):
    """A job's "figured out" / "still to figure out" notes. A None
    value leaves that note as it was; an empty string clears it."""
    if figured_out is not None:
        job["figured_out"] = figured_out.strip() or None
    if still_to_figure_out is not None:
        job["still_to_figure_out"] = still_to_figure_out.strip() or None
    return job


# --- Running one step --------------------------------------------

def _one_line(text, limit=160):
    flat = " ".join(str(text or "").split())
    return flat[:limit] if len(flat) > limit else flat


def _ground_pick_from_text(text, app=None):
    """The element a ground step picks: an int (by number), a
    name (by words), or None (list the screen, pick nothing).
    Never raises. A bare number with no "element" / "pick" /
    "click" word does not count — a step that only mentions a
    number in passing is not a pick. A trailing "in <app>" is
    stripped only when it names the step's app (so "Sign in"
    never loses its "in")."""
    try:
        low = " ".join(str(text or "").split()).lower()
        m = re.search(r"\b(?:element|number)\s+#?(\d+)\b", low)
        if m:
            return int(m.group(1))
        m = re.search(
            r"\b(?:click|pick|press|tap)\s+(?:element\s+)?#?(\d+)\b",
            low)
        if m:
            return int(m.group(1))
        # A name pick needs a pick verb. Without one the step
        # is a LIST request ("What is on the screen?") — the
        # words left after stripping would be a bogus name, so
        # it is None here, never a guessed pick.
        if not re.search(r"\b(?:click|pick|press|tap)\b", low):
            return None
        name = re.sub(r"\(tool:\s*ground\)", " ", low)
        name = re.sub(r"\b(?:click|pick|press|tap|open)\b", " ", name)
        name = re.sub(r"\b(?:element|number)\s+#?\d+\b", " ", name)
        name = re.sub(r"[\"']", " ", name)
        if app:
            name = re.sub(r"\bin\s+" + re.escape(str(app).lower())
                          + r"\s*$", " ", name)
        name = re.sub(r"\b(?:the|a|an)\b", " ", name)
        name = " ".join(name.split()).strip()
        return name or None
    except Exception:
        return None


def default_execute_step(step, project_dir, attempt=1, switches=None,
                         coder=None, writer=None, task_text=None):
    """Run one step through the real capability its tool names.
    Returns {"ok", "tool", "note", "needs_you", "verified"}.

    ``task_text`` is the job's own wording of the task (the day
    runner's item, or the owner's words) — the write-file step
    uses it only as a last resort, to name a file the drafted
    step left unnamed (V36, day fix7, Nov 18). It never invents
    content: without a matching task, the step still fails
    plainly.

    App-control steps run through the attended desktop executor
    (Stage 3 S3-4, tools/desktop.py): the ladder, gated on the
    app_control switch + the S3-0 allowlist + read-back
    verification — an allowed step with the switch OFF, the app
    not allowlisted, or no verifiable result waits for the owner
    or is refused plainly, never run anyway. Online steps run
    through tools/task_steps.py (network + master gated,
    needs-you for login/buy/post/form/CAPTCHA). Everything else
    runs through the task router (tools/tasks.py default_execute).

    ``writer`` is the write-and-test program writer (a callable
    (purpose, failure) -> code); None means the loaded brain
    writes it, and a brain that is not loaded is a plain
    give-up from the place, never a guessed program.

    ``coder`` is the spreadsheet SQL writer (a callable
    (question, columns) -> SQL); None means the loaded brain
    writes it, and a brain that is not loaded is a plain
    refusal from the spreadsheet module, never a guess.
    """
    from tools import task_steps as stepsmod
    from tools import tasks as tasksmod
    text = step.get("text") or ""
    tool = (step.get("tool") or "").strip().lower()
    if tool == "ground":
        # The screen list (Stage 3 S3-5, tools/grounding.py):
        # a plan step asks for the screen's numbered elements
        # and picks one by NUMBER, never coordinates. It rides
        # the same gate as every other app-control step, and
        # the click goes through the same attended executor —
        # so a step that names no app waits for the owner
        # instead of being guessed at.
        from tools import desktop as _desk
        from tools import grounding as _ground
        blocked = _desk._switch_gate(switches)
        if blocked:
            return {"ok": False, "tool": tool, "needs_you": True,
                    "verified": False, "note": _one_line(blocked)}
        built = _ground.ground()
        if not built.get("ok"):
            return {"ok": False, "tool": tool, "needs_you": False,
                    "verified": False,
                    "note": _one_line(built.get("error") or
                                      "the screen list failed")}
        app = (step.get("app") or "").strip().lower() or None
        if app is None:
            app = _desk._app_of(step)
        pick = _ground_pick_from_text(text, app=app)
        if pick is None:
            return {"ok": True, "tool": tool, "needs_you": False,
                    "verified": True,
                    "read_back": _ground.format_list(built),
                    "note": _one_line(
                        "%d elements on screen — pick one by number"
                        % len(built.get("elements") or []))}
        if app is None:
            return {"ok": False, "tool": tool, "needs_you": True,
                    "verified": False,
                    "note": ("I don't know which app that step means "
                             "— name the app so I can check the "
                             "allowlist before it runs.")}
        result = _ground.click_picked(built, pick, app=app,
                                      switches=switches)
        if not result.get("ok"):
            return {"ok": False, "tool": tool, "needs_you": False,
                    "verified": False,
                    "note": _one_line(result.get("note") or
                                      "the click did not run")}
        return {"ok": True, "tool": tool, "needs_you": False,
                "verified": bool(result.get("verified")),
                "read_back": result.get("read_back") or "",
                "note": _one_line(
                    result.get("read_back") or
                    "clicked %s" % (result.get("element") or {}).get(
                        "name", "the element"))}
    if tool == "spreadsheet":
        # Ask a spreadsheet (Stage 3, tools/spreadsheet.py): the
        # step names a CSV/XLSX file and a plain-words question;
        # the answer comes back as SQL + table, the SQL always
        # shown. Read-only by code, never by trust — a query
        # that writes is refused before DuckDB sees it.
        from tools import spreadsheet as _sheet
        parsed = _sheet.parse_step(text)
        if parsed.get("error"):
            return {"ok": False, "tool": tool, "needs_you": False,
                    "verified": False,
                    "note": _one_line(parsed["error"])}
        result = _sheet.ask_spreadsheet(
            parsed["path"], parsed["question"],
            coder=coder or _sheet.brain_coder)
        if not result.get("ok"):
            return {"ok": False, "tool": tool, "needs_you": False,
                    "verified": False,
                    "note": _one_line(result.get("error") or
                                      "the spreadsheet question failed")}
        return {"ok": True, "tool": tool, "needs_you": False,
                "verified": True,
                "read_back": _sheet.render_answer(result),
                "note": _one_line("answered from %s (%d rows)"
                                  % (parsed["path"],
                                     result.get("row_count", 0)))}
    if tool == "write_and_test":
        # V36, day test Nov 18: the 3B drafts the write SHAPE
        # ("Write shopping-list.txt with milk, bread, and eggs")
        # but tags it (tool: write_and_test) — the names are
        # confusable, and a .txt is not a program, so parse_step
        # finds nothing and the step fails. A step naming a plain
        # text file and no program is a plain write, whatever
        # tool tag it carries: write the content and read it
        # back, instead of failing on the tag. And a step naming
        # NO file at all is one too when the task names the
        # file's subject (day fix8, Nov 18 — run #8's step was
        # "Write and test a program that writes a shopping list
        # with milk, bread, and eggs", tagged write_and_test
        # with no program named): the plain-file rescue runs
        # BEFORE the program parse, not only when a file name
        # is already in the step. A real program step still
        # falls through — _parse_write_step never derives for a
        # program subject.
        _wname, _wcontent = _parse_write_step(text, task_text)
        if _wname:
            return _write_plain_file(_wname, _wcontent,
                                    project_dir, tool)
        # The write-and-test place (tools/write_and_test.py):
        # the step names a program file and what it should do;
        # the place writes it, runs it in the sandbox, fixes it
        # and runs it again until ONE clean run proves it — and
        # only then is it used for real. No caps: the loop stops
        # on a clean run, on the writer giving up, or on the
        # writer producing the same program again. The
        # permission gate already ran on this step in run_job
        # (unattended or a once-grant lets it through; otherwise
        # it waits), and the sandbox gate runs inside every test.
        from tools import write_and_test as _wt
        ref, purpose = _wt.parse_step(text)
        if not ref:
            return {"ok": False, "tool": tool, "needs_you": False,
                    "verified": False,
                    "note": ("no program was named in that step — "
                             "name the program file to write and "
                             "test, like workbench/sort_photos.py.")}
        result = _wt.run_place(ref, purpose, writer=writer,
                               switches=switches)
        return {"ok": bool(result.get("ok")), "tool": tool,
                "needs_you": False,
                "verified": bool(result.get("proven")),
                "read_back": result.get("report") or "",
                "note": _one_line(result.get("report") or "")}
    if tool == "write_file":
        # V36, day test Nov 18: a plain file \u2014 a list, a note, a
        # letter \u2014 written under the project and read back to
        # prove it. The draft prompt promised "a direct way \u2014 a
        # file" but no step shape could write one: write_and_test
        # only takes programs, download needs an address, the
        # workbench needs a named script \u2014 so "Write the shopping
        # list" failed instead of writing the file. The name is
        # write_file, not write: the 3B tags the write shape
        # (tool: write_and_test) when the name is just "write".
        # The permission gate already ran on this step in run_job
        # (a session grant lets it through; otherwise it waits).
        name, content = _parse_write_step(text, task_text)
        if not name:
            return {"ok": False, "tool": tool, "needs_you": False,
                    "verified": False,
                    "note": ("no file was named in that step \u2014 "
                             "name the file to write, like "
                             "shopping-list.txt.")}
        return _write_plain_file(name, content, project_dir, tool)
    if tool in APP_CONTROL_TOOLS:
        from tools import desktop as _desk
        try:
            result = _desk.execute_app_step(
                step, switches=switches,
                capture=_desk.screen_witness())
        except Exception as e:
            result = {"ok": False, "tool": tool, "needs_you": False,
                      "verified": False, "read_back": "",
                      "note": ("the app step failed before it could "
                               "run (%s)." % e.__class__.__name__)}
        return {"ok": bool(result.get("ok")), "tool": tool,
                "needs_you": bool(result.get("needs_you")),
                "verified": bool(result.get("verified")),
                "read_back": result.get("read_back") or "",
                "note": _one_line(result.get("note") or "")}
    if tool in WORKBENCH_TOOLS:
        # A step that runs a script Wren wrote (audit gap G1):
        # the script file is named in the step text, and it runs
        # in the sandbox — never with Wren's own permissions,
        # never from its own code tree. The permission gate
        # already ran on this step in run_job (unattended or a
        # once-grant lets it through; otherwise it waits).
        from tools import workbench as _wb
        ref, args = _wb.parse_script_ref(text)
        if not ref:
            return {"ok": False, "tool": tool, "needs_you": False,
                    "verified": False,
                    "note": ("no script was named in that step — "
                             "name the script file to run, like "
                             "workbench/sort_photos.py.")}
        result = _wb.run_chat_script(ref, switches=switches,
                                     args=args)
        if result.get("refused"):
            return {"ok": False, "tool": tool, "needs_you": False,
                    "verified": False,
                    "note": result["refused"]}
        if result.get("error"):
            return {"ok": False, "tool": tool, "needs_you": False,
                    "verified": False,
                    "note": ("the script failed before it could "
                             "finish (%s)." % result["error"])}
        code = result.get("returncode")
        out = (result.get("stdout") or "").strip()
        note = "ran %s, exit code %s" % (ref, code)
        if out:
            note += ": %s" % " ".join(out.split())[:160]
        return {"ok": code == 0, "tool": tool, "needs_you": False,
                "verified": code == 0, "note": _one_line(note)}
    if tool in ONLINE_TOOLS or stepsmod.classify_step(text) in (
            "search", "open", "download", "needs-you"):
        result = stepsmod.run_step(text, switches=switches)
        status = result["status"]
        if status == "done":
            return {"ok": True, "tool": tool or "online",
                    "needs_you": False, "verified": True,
                    "note": result["detail"]}
        if status == "needs-you":
            return {"ok": False, "tool": tool or "online",
                    "needs_you": True, "verified": False,
                    "note": result["detail"]}
        return {"ok": False, "tool": tool or "online",
                "needs_you": False, "verified": False,
                "note": result["detail"]}
    try:
        result = tasksmod.default_execute(text, project_dir)
    except Exception as e:
        return {"ok": False, "tool": tool or "executor",
                "needs_you": False, "verified": False,
                "note": "the step itself failed (%s)"
                        % e.__class__.__name__}
    if not isinstance(result, dict):
        return {"ok": False, "tool": tool or "executor",
                "needs_you": False, "verified": False,
                "note": "the step returned nothing usable"}
    return {"ok": bool(result.get("ok")),
            "tool": result.get("tool") or tool or "executor",
            "needs_you": False, "verified": False,
            "note": _one_line(result.get("note") or "")}


# A file name in a step or a result, and the verbs that say a
# step wrote one — the verify-after-every-step read-back.
_FILE_NAME_RE = re.compile(
    r"[\w\-./\\]+\.(?:txt|md|csv|json|py|text|log|docx|xlsx|pdf)\b",
    re.IGNORECASE)
_WRITE_VERB_RE = re.compile(
    r"\b(write|save|create|update|append|copy|wrote|created|saved)\b",
    re.IGNORECASE)
# File tools whose read-back is the project-mtime check below,
# not the named-file check: they name a folder, not a file.
_MTIME_FILE_TOOLS = ("schematic", "wiring", "blueprint", "needs")


def _named_files(step, result):
    """File paths named in a step or its result, in order.
    Never raises."""
    try:
        hay = "%s %s %s" % (step.get("text") or "",
                            result.get("note") or "",
                            result.get("read_back") or "")
        return _FILE_NAME_RE.findall(hay)
    except Exception:
        return []


_WRITE_STEP_RE = re.compile(
    r"^\s*write\s+(?P<name>[\w\-./\\]+\.(?:txt|md|csv|json|log|text))"
    r"\s+with\s+(?P<content>.+?)\s*$",
    re.IGNORECASE | re.DOTALL)
_WRITE_STEP_TO_RE = re.compile(
    r"^\s*write\s+(?P<content>.+?)\s+to\s+"
    r"(?P<name>[\w\-./\\]+\.(?:txt|md|csv|json|log|text))\s*$",
    re.IGNORECASE | re.DOTALL)
# A plain-text file, as opposed to a program: the write tool
# and the write_and_test tolerance below both key on this.
_TEXT_FILE_EXTS = (".txt", ".md", ".csv", ".json", ".log", ".text")


def _derive_write_from_task(task_text):
    """(name, content) for a "Write a <subject> with <content>"
    task — the file the task itself names ("Write a shopping
    list with milk, bread, and eggs" -> ("shopping-list.txt",
    "milk, bread, and eggs")) — or ("", "") when the task does
    not carry both parts. Never a guess: a program subject
    ("Write a program with ...") derives nothing, and neither
    does a task with no "with". Used by _parse_write_step (the
    executor's last resort) and by the day runner's outcome
    check (the item is done when its file exists). Never
    raises."""
    try:
        mt = re.match(
            r"^\s*write\s+(?:a\s+)?(?:plain\s+)?(.+?)\s+with\s+(.+?)\s*$",
            (task_text or "").strip(), re.IGNORECASE | re.DOTALL)
        if not mt:
            return "", ""
        subject = mt.group(1).strip().strip("\"'").strip()
        content = mt.group(2).strip().strip("\"'").strip()
        if re.search(r"\b(program|script|code|app|tool)\b",
                     subject.lower()):
            return "", ""
        if not subject or not content:
            return "", ""
        name = (re.sub(r"[^A-Za-z0-9]+", "-",
                       subject.lower()).strip("-")
                or "note") + ".txt"
        return name, content
    except Exception:
        return "", ""


def _parse_write_step(text, task_text=None):
    """A plain-file write step: "Write <file> with <content>"
    (or "Write <content> to <file>"). Returns (name, content);
    either is "" when the step does not carry it. The step text
    as stored carries its "(tool: ...)" tag on the end, so that
    is stripped first. Never raises.

    Last resort (V36, day fix7, Nov 18): the 3B drafts a write
    step with no file at all — 'Write a plain file with
    "shopping list"' — while the TASK names both parts ("Write
    a shopping list with milk, bread, and eggs"). When the
    step's subject matches the task's subject, the file name is
    derived from it (shopping-list.txt) and the content is
    taken from the task after "with" — never invented. Without
    a matching task the step still fails plainly."""
    try:
        clean = re.sub(r"\(\s*(?:tool:\s*)?[\w_]+\s*\)\s*$", "",
                       text or "").strip()
        m = _WRITE_STEP_RE.match(clean)
        if m:
            return m.group("name"), m.group("content").strip()
        m = _WRITE_STEP_TO_RE.match(clean)
        if m:
            return m.group("name"), m.group("content").strip()
        # V36, day fix6 (Nov 18): the 3B writes the file name
        # quoted and after "named" — 'Write a plain file named
        # "shopping-list.txt" with "milk, bread, and eggs"' — so
        # neither shape above matches and the step failed
        # claiming no file was named, when it plainly was. Fall
        # back to: the first text-file name anywhere in the
        # step, with the content after "with" (quotes stripped).
        names = [n for n in _FILE_NAME_RE.findall(clean)
                 if n.lower().endswith(_TEXT_FILE_EXTS)]
        if names:
            m2 = re.search(r"\bwith\b\s+(.+)$", clean,
                           re.IGNORECASE | re.DOTALL)
            if m2:
                content = m2.group(1).strip().strip("\"'").strip()
                if content:
                    return names[0], content
        if task_text:
            # The task's own shape: "Write a shopping list
            # with milk, bread, and eggs" — subject + content.
            # The step must name the same subject (its quoted
            # phrase, or its words), or nothing is derived.
            name, content = _derive_write_from_task(task_text)
            if name:
                words = [w for w in re.split(
                    r"\W+", name[:-4].replace("-", " ").lower())
                    if len(w) > 2]
                step_low = clean.lower()
                if words and all(w in step_low for w in words):
                    return name, content
    except Exception:
        pass
    return "", ""


def _write_plain_file(name, content, project_dir, tool):
    """Write a plain file under the project and read it back.
    The file stays under the project: no absolute path, no
    ".." — a name outside it is refused plainly, never written
    elsewhere. Returns the executor result dict."""
    if not content:
        return {"ok": False, "tool": tool, "needs_you": False,
                "verified": False,
                "note": ("nothing to write in that step — say "
                         "what goes in %s." % name)}
    target = Path(name)
    if target.is_absolute() or ".." in target.parts:
        return {"ok": False, "tool": tool, "needs_you": False,
                "verified": False,
                "note": ("I only write files under the project "
                         "— %s would land outside it, so I "
                         "refused it." % name)}
    dest = Path(project_dir) / target
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content.rstrip() + "\n", encoding="utf-8")
        back = dest.read_text(encoding="utf-8")
    except OSError:
        return {"ok": False, "tool": tool, "needs_you": False,
                "verified": False,
                "note": ("I could not write %s — the file "
                         "could not be created." % name)}
    return {"ok": True, "tool": tool, "needs_you": False,
            "verified": True, "read_back": back,
            "note": "wrote %s (%d bytes), read back to prove it"
                    % (name, len(back.encode("utf-8")))}


def default_verify_step(step, result, project_dir, started_at=None):
    """Read the world back after a step ran. Returns
    (verified, note). A step that ran but cannot be verified
    counts as failed — the click is never trusted alone.
    Verify after EVERY step (V36):

    - online steps: the executor already read back (search
      results, a hash-verified download, the browser's answer);
    - app / click / type / ground steps: the executor's own
      confirmation or read-back, or the grounding verify
      (grounding.click_picked re-grounds once and retries) —
      an app step with no verifiable evidence is NOT verified,
      even when the executor's tool name is not one the
      safety-floor rule recognises (a renamed tool must not
      smuggle an unverified click through);
    - file writes: the file is read back — it must exist under
      the project (or at the absolute path named), and a
      read-back the executor carried counts as the read-back;
      a named file that cannot be read back is not verified;
    - file steps (schematic / wiring / blueprint / needs): a file
      under the project changed since the step started;
    - memory: the row is in the store;
    - rule calculations: the same rule, re-run, says the same;
    - anything else (brain, talk): the reply itself is the
      evidence — verified when the generation returned ok."""
    from tools import tasks as tasksmod
    if not result.get("ok"):
        return False, "nothing to verify — the step failed."
    # The read-back rule (Stage 3 S3-0, tools/safety_floor.py):
    # for app and browser steps an "ok" with no verifiable
    # evidence is not verified — the step stops instead of
    # guessing. A None verdict means no rule applies to this
    # step and the checks below stand.
    from tools import safety_floor as _sf
    ruled = _sf.check_readback(step, result)
    if ruled is not None:
        return ruled
    if result.get("verified"):
        return True, "verified: %s" % _one_line(result.get("note") or "")
    tool = (result.get("tool") or step.get("tool") or "").lower()
    step_tool = (step.get("tool") or "").strip().lower()
    pdir = Path(project_dir) if project_dir else BASE
    # App / click / type / ground steps: the step's own tool
    # names the capability, whatever the executor called its
    # result. No verified flag and no read-back means no
    # verified effect — the grounding verify (or the desktop
    # executor's own read-back) is the evidence, and there is
    # none here. The click is never trusted alone.
    if step_tool in APP_CONTROL_TOOLS or step_tool == "ground":
        if result.get("read_back"):
            return True, ("verified: %s"
                          % _one_line(result.get("read_back")))
        return False, ("the app step ran, but nothing came back "
                       "I could check it against — not verified, "
                       "stopping instead of guessing.")
    # File writes: read the named file back. A read-back the
    # executor carried is the read-back; otherwise the file
    # itself must exist and be readable. A step that only
    # mentions a file in passing (a read, a question about
    # one) never reaches here — it needs a write verb in the
    # step or a wrote/created/saved claim in the result.
    if not any(k in tool for k in _MTIME_FILE_TOOLS):
        hay = "%s %s" % (step.get("text") or "",
                         result.get("note") or "")
        if _WRITE_VERB_RE.search(hay):
            names = _named_files(step, result)
            if result.get("read_back"):
                return True, ("verified: read back — %s"
                              % _one_line(result.get("read_back")))
            for name in names:
                cand = Path(name)
                if not cand.is_absolute():
                    cand = pdir / name
                try:
                    if cand.is_file():
                        data = cand.read_bytes()
                        return True, ("verified: read %s back "
                                      "(%d bytes)."
                                      % (cand.name, len(data)))
                except OSError:
                    continue
            if names:
                return False, ("the step said it wrote %s, but I "
                               "could not read it back — not "
                               "verified." % names[0])
    if any(k in tool for k in ("schematic", "wiring", "blueprint", "needs")):
        try:
            since = started_at or 0.0
            newest = None
            for path in pdir.rglob("*"):
                try:
                    if not path.is_file():
                        continue
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                if mtime >= since and (newest is None
                                       or mtime > newest[1]):
                    newest = (path, mtime)
            if newest is not None:
                # The path relative to the project, not just the
                # name — the earning verdict (Stage 5 S2) checks
                # it against the folder the step named, so a step
                # that wrote to the wrong folder is caught by
                # code, not by the owner noticing later.
                try:
                    shown = str(newest[0].relative_to(pdir))
                except ValueError:
                    shown = newest[0].name
                return True, ("verified: %s was written under the "
                              "project." % shown)
        except OSError:
            pass
        return False, ("the step said it wrote a file, but no file "
                       "under the project changed — not verified.")
    if tool == "memory":
        try:
            from tools import forever_memory as fm
            store = fm.load_memories()
            rows = store.get("rows") or store.get("memories") or []
            needle = (step.get("text") or "")[:40].lower()
            for row in rows:
                hay = str(row.get("text") or row.get("content") or "").lower()
                if needle and needle in hay:
                    return True, "verified: that memory is in the store."
        except Exception:
            pass
        return False, ("the step said it remembered that, but the row "
                       "is not in the store — not verified.")
    if tool.startswith("rule:"):
        try:
            again = tasksmod._route_rule_calc(step.get("text") or "")
            if again is not None and again.get("ok"):
                return True, "verified: the same calculation, re-run, agrees."
        except Exception:
            pass
        return False, "the calculation could not be re-run to check it."
    return True, "verified: the reply came back."


# --- Running a job -----------------------------------------------

def status_line(job, app_name="Wren PC"):
    """The visible-while-running indicator, in plain words —
    like a person describing what they are doing, not program
    output (V40.7): no app-name prefix, no step counts as
    labels, no tool names, no quoted task text. One line.
    ``app_name`` is kept for older callers and ignored."""
    steps = job.get("steps") or []
    status = job.get("status")
    task = (job.get("task_text") or "").strip()
    if status == "awaiting_approval":
        line = "That plan is waiting for you"
        if task:
            line += " — %s" % task
        return line + " — %d step(s). Say go, or edit the steps first." % len(steps)
    if status in ("running", "approved", "paused", "stopped"):
        current = next((s for s in steps if s.get("status") == "open"), None)
        done = sum(1 for s in steps if s.get("status") == "done")
        if current is not None:
            idx = steps.index(current) + 1
            return ("Working on step %d of %d — %s."
                    % (idx, len(steps),
                       current.get("text") or ""))
        return ("%d of %d steps done, still going."
                % (done, len(steps)))
    if status == "done":
        line = "Finished"
        if task:
            line += " — %s" % task
        return line + " — %d step(s) done." % len(steps)
    if status == "needs_you":
        needy = sum(1 for s in steps if s.get("status") == "needs_you")
        line = "That one stopped"
        if task:
            line += " — %s" % task
        return line + " — %d step(s) need you." % needy
    line = task or "That job"
    return "%s — %s." % (line, status or "waiting")


def progress_lines(job):
    """The live progress list: one line per step, with its marker
    and its note. The GUI shows this while a job runs."""
    lines = []
    for i, step in enumerate(job.get("steps") or [], 1):
        # Same "failed" key as format_plan above — the live list
        # had the same hole (doer test, Nov 17).
        marker = {"open": "[ ]", "done": "[x]",
                  "needs_you": "[!]",
                  "failed": "[✗]"}[step.get("status", "open")]
        line = "%d. %s %s" % (i, marker, step.get("text") or "")
        if step.get("tool"):
            line += " (tool: %s)" % step["tool"]
        if step.get("note"):
            line += " — %s" % step["note"]
        lines.append(line)
    return lines


# --- The run -------------------------------------------------------

def _mirror_step_to_tasks(job, projects_dir=None):
    """Mirror the job's step statuses into the task's step list in
    tasks.md (best effort — a mirror failure never breaks the run;
    the job JSON is the source of truth)."""
    try:
        from tools import tasks as tasksmod
        if job.get("project") in (None, "", "plan"):
            return
        tpath = tasksmod.tasks_path(job["project"], projects_dir)
        parsed = tasksmod.parse_tasks(tpath)
        idx = job.get("task_index")
        if idx is None or idx < 0 or idx >= len(parsed["tasks"]):
            return
        task = parsed["tasks"][idx]
        if task.get("text") != job.get("task_text"):
            return
        steps = [{"text": s.get("text") or "",
                  "tool": s.get("tool"),
                  "status": s.get("status", "open"),
                  "note": s.get("note"),
                  "date": s.get("date")}
                 for s in job.get("steps") or []]
        parsed["tasks"][idx]["steps"] = steps
        if job.get("figured_out") is not None:
            parsed["tasks"][idx]["figured_out"] = job["figured_out"]
        if job.get("still_to_figure_out") is not None:
            parsed["tasks"][idx]["still_to_figure_out"] = \
                job["still_to_figure_out"]
        tasksmod.write_tasks(tpath, parsed)
    except Exception:
        pass


def _mirror_task_done(job, note, today=None, projects_dir=None):
    """Mark the task itself done in tasks.md when its job
    finishes cleanly (best effort, like the step mirror)."""
    try:
        from tools import tasks as tasksmod
        if job.get("project") in (None, "", "plan"):
            return
        tpath = tasksmod.tasks_path(job["project"], projects_dir)
        parsed = tasksmod.parse_tasks(tpath)
        idx = job.get("task_index")
        if idx is None or idx < 0 or idx >= len(parsed["tasks"]):
            return
        if parsed["tasks"][idx].get("text") != job.get("task_text"):
            return
        tasksmod.mark_done(tpath, idx, note, today=today)
    except Exception:
        pass


def _build_report(job, counts, lines, stopped=False, stop_reason=None,
                  error=None, today=None):
    """A run report in the same shape as tools/tasks.py reports,
    so it lands in runs/tasks-<date>.md the same way."""
    return {"ok": error is None, "project": job.get("project") or "steps",
            "date": today or date.today().isoformat(),
            "started": "%s (job %s: %s)"
                       % (today or date.today().isoformat(),
                          job.get("id") or "?",
                          job.get("task_text") or ""),
            "done": counts["done"], "needs_you": counts["needs_you"],
            "failed": counts["failed"], "refused": counts["refused"],
            "lines": lines, "malformed": [],
            "stopped": stopped, "stop_reason": stop_reason,
            "error": error, "report_path": None}


def _job_kind(job):
    """The corrections-store kind for a job: "steps-<project>".
    One kind per project, so a failed shelf job teaches the
    shelf runs, not every job."""
    return "steps-%s" % (job.get("project") or "plan")


def _verify_base(jobs_dir=None, permissions_base=None):
    """The tree the corrections store lives under for this run:
    the permissions base when given, else the jobs dir's parent,
    else the live tree. Tests pass tmp dirs here so no lesson
    ever lands in the live store."""
    if permissions_base:
        return Path(permissions_base)
    if jobs_dir:
        return Path(jobs_dir).parent
    return BASE


def _lessons_before_run(job, jobs_dir=None, permissions_base=None):
    """The lessons to show back before this job runs — the
    one-line lessons verify-and-reflect wrote after past
    failures, plus any owner-taught rules. "" when there is
    nothing to show. Never raises; a missing guide shows
    nothing instead of breaking the run."""
    try:
        from tools import self_guide as _guide
        return _guide.lessons_for(
            _job_kind(job),
            base=_verify_base(jobs_dir, permissions_base)) or ""
    except Exception:
        return ""


def _verify_job_outcome(job, counts, report_error, switches,
                        jobs_dir=None, permissions_base=None):
    """Verify-and-reflect after a job runs (V36, step 5): the
    guide checks the outcome against what was asked, using real
    signals only. On failure one plain-language lesson is
    written for next time and the procedure demotes; on success
    any demotion clears; a needs-you stop is neither. This is
    the SINGLE lesson writer for jobs — the old direct
    _record_failure_lesson is gone, so a failed job never
    writes two lessons. Returns the verify dict, or None when
    the guide is absent. Never raises."""
    try:
        from tools import self_guide as _guide
        status = job.get("status")
        failed = [s for s in job.get("steps") or []
                  if s.get("status") == "failed"]
        step = failed[0] if failed else None
        if status == "failed" and step is not None:
            # The most specific "asked" is the step that did not
            # get done, and the most specific blocker is its
            # note — that is the lesson the next run needs.
            asked = step.get("text") or job.get("task_text") or ""
            error = (step.get("note") or job.get("stop_reason")
                     or report_error or "")
        else:
            asked = job.get("task_text") or ""
            error = (job.get("stop_reason") or report_error or ""
                     if status == "failed" else "")
        outcome = {
            "ok": status == "done",
            "needs_you": bool(counts.get("needs_you")),
            "error": error,
            "empty": False,
            "refusal": False,
        }
        result = _guide.verify_and_reflect(
            _job_kind(job), asked, outcome,
            base=_verify_base(jobs_dir, permissions_base),
            switches=switches)
        return result if isinstance(result, dict) else None
    except Exception:
        return None


def _wait_for_generation_slot(stop_event=None, poll_seconds=0.5):
    """Wait while a generation holds the slot (Q4, Bunny Nov 22
    — "the task waits while it talks": one brain takes turns).
    The worker sleeps in short slices and watches the stop
    event, so stopping during the wait stops the job with
    state saved. Returns True when the slot is free, False
    when the owner stopped during the wait. A failing busy
    check never breaks the run — the job just carries on,
    which is today's behaviour. The hook itself (on_step /
    between_steps) stays a notification; the wait is a gate
    in the runner loop. If this gate is ever removed, the
    task still runs correctly. `poll_seconds` is a test hook.
    Never raises."""
    try:
        from tools import runner as _runner
        busy = _runner.generation_busy
    except Exception:
        return True
    try:
        while busy():
            if stop_event is not None and stop_event.is_set():
                return False
            time.sleep(poll_seconds)
    except Exception:
        return True
    return True


def run_job(job, executor=None, verify_fn=None, draft_fn=None,
            switches=None, stop_event=None, jobs_dir=None,
            runs_dir=None, projects_dir=None, today=None, on_step=None,
            permissions_base=None, allowlist_base=None,
            max_replans=None):
    """Run an approved job, one step at a time.

    ``executor(step, project_dir, attempt)`` is the test hook;
    production uses default_execute_step. ``verify_fn(step,
    result, project_dir, started_at)`` is the verification hook;
    production uses default_verify_step. ``draft_fn`` drafts
    re-plans. ``on_step(job)`` is called after every step (the
    GUI's live progress update). ``allowlist_base`` is the self
    dir holding ``app_allowlist.json`` (a test hook). Returns
    the report dict, and the job dict itself carries the final
    state (also saved to disk after every step).

    A dry-run job (``job["dry_run"]``) logs every step and
    executes nothing: the executor is never called and the
    permission gate is never asked, because there is nothing
    to allow. A step naming an app not on the allowlist is
    refused plainly (dry-run or real) and the refusal is
    recorded; the job stops there.

    A plan that was never approved does not run. A failed step
    gets one workaround try, then a re-plan (at most twice by
    default — ``max_replans=1`` is the day runner's one
    re-plan per item), then the job stops and reports plainly,
    with one plain-language lesson written to the corrections
    store. The 10-step budget stops the job and asks, never
    silently drops work — and the budget resets per run
    (reset_step_budget), so a resumed job gets a fresh 10 for
    its remaining steps instead of dying on the old count.
    """
    from tools import brain, tasks as tasksmod
    day = today or date.today().isoformat()
    s = switches if switches is not None else load_switches()
    # Counts are for THIS run only — a resumed job's earlier
    # steps live in the job JSON, not in this pass's report.
    counts = {"done": 0, "needs_you": 0, "failed": 0, "refused": 0}
    lines = []
    report_error = None
    stopped = False
    stop_reason = None

    def _save():
        save_job(job, jobs_dir=jobs_dir)
        _mirror_step_to_tasks(job, projects_dir=projects_dir)
        if on_step is not None:
            try:
                on_step(job)
            except Exception:
                pass

    blocked = automation_gate(s)
    if blocked:
        report_error = blocked
        return _finish(job, counts, lines, day, report_error,
                       runs_dir=runs_dir, jobs_dir=jobs_dir,
                       permissions_base=permissions_base)
    if job.get("status") not in ("approved", "running", "paused",
                                 "stopped"):
        report_error = ("that plan was never approved — only a "
                        "drafted plan runs (the plan itself is the "
                        "go-ahead), so draft the task again or "
                        "approve the plan first.")
        return _finish(job, counts, lines, day, report_error,
                       runs_dir=runs_dir, jobs_dir=jobs_dir,
                       permissions_base=permissions_base)
    job["status"] = "running"
    # Per-item budget reset (V36, the V34 wart): a resumed job
    # gets a fresh 10 steps for its remaining steps — the old
    # count never kills a carry-on at item two. The lifetime
    # total moves into steps_used_total, so nothing is hidden.
    reset_step_budget(job)
    # Session grants (V36): the plan itself is the go-ahead, so
    # an approved job's safe file-work steps run instead of
    # waiting on the review list. One grant per safe tool, for
    # this job only; _finish ends them when the run ends. A
    # dry run executes nothing, so it grants nothing. Never
    # raises: a grant failure just leaves the steps waiting as
    # they did before — the run itself never breaks over it.
    if not job.get("dry_run"):
        try:
            from tools import permissions as _perm
            for _tool in _SESSION_GRANT_TOOLS:
                _perm.grant_session(job.get("id"), tool=_tool,
                                    base=permissions_base)
        except Exception:
            pass
    # Lessons shown back before this run (V36, step 5): what past
    # failures taught, read fresh from the corrections store.
    # They ride into every re-plan prompt below, and sit on the
    # job so the run report can show them.
    lessons_shown = _lessons_before_run(
        job, jobs_dir=jobs_dir, permissions_base=permissions_base)
    if lessons_shown:
        job["lessons_shown"] = lessons_shown
    _save()
    if executor is not None:
        execute = executor
    else:
        # The default executor runs with THIS run's switches: the
        # app-control gate inside it (Stage 3 S3-4) must see the
        # same switches the capability gate just saw, not a
        # re-read of the file. A caller-supplied executor keeps
        # its own (step, project_dir, attempt) shape untouched.
        def execute(step, pdir, attempt=1, _s=s):
            return default_execute_step(step, pdir, attempt,
                                        switches=_s,
                                        task_text=job.get("task_text")
                                        or "")
    verify = verify_fn or default_verify_step
    pdir = tasksmod.project_dir_of(job.get("project") or "plan",
                                   projects_dir)
    remaining = [st for st in job.get("steps") or []
                 if st.get("status") == "open"]

    while remaining:
        if stop_event is not None and stop_event.is_set():
            stopped = True
            stop_reason = ("stopped by the owner — the step in "
                           "progress finished first, state saved.")
            job["status"] = "stopped"
            job["stop_reason"] = stop_reason
            _save()
            break
        # Heartbeat pause gate (Q4): before the next step
        # starts, wait while a drained turn holds the
        # generation slot — the task waits while it talks, and
        # resumes when the turn finishes. The record was
        # already saved after the last step, so the resume
        # reads it and continues at the next step. A stop
        # during the wait stops the job here, with state
        # saved, before any step starts.
        if not _wait_for_generation_slot(stop_event):
            stopped = True
            stop_reason = ("stopped by the owner — the step in "
                           "progress finished first, state saved.")
            job["status"] = "stopped"
            job["stop_reason"] = stop_reason
            _save()
            break
        if job.get("steps_used", 0) >= MAX_STEPS_PER_TASK:
            stopped = True
            stop_reason = ("step budget reached (%d steps for one "
                           "task) — stopping to ask, nothing dropped."
                           % MAX_STEPS_PER_TASK)
            job["status"] = "needs_you"
            job["stop_reason"] = stop_reason
            _save()
            break
        step = remaining[0]
        started_at = time.time()
        # --- Safety floor, dry-run (Stage 3 S3-0) ----------------
        # A dry-run job logs every step and executes nothing:
        # the executor is never called and the permission gate
        # is never asked — there is nothing to allow. The
        # allowlist still applies: a step naming an app not on
        # it is refused, dry-run or not.
        if job.get("dry_run"):
            from tools import safety_floor as _sf
            astatus, _aapp, areason = _sf.check_step_app(
                step, base=allowlist_base, job_id=job.get("id"))
            if astatus == "refused":
                step.update({"status": "failed",
                             "note": _one_line(areason), "date": day})
                counts["refused"] += 1
                counts["failed"] += 1
                lines.append({"text": step.get("text") or "",
                              "status": "refused",
                              "tool": "app allowlist",
                              "note": "refused — never run"})
                job["status"] = "failed"
                job["stop_reason"] = ("a step named an app that is "
                                      "not on the allowlist — the job "
                                      "stops here, nothing else ran.")
                _save()
                break
            if astatus == "unknown":
                logged = _sf.log_dry_run(
                    job.get("id"),
                    "%s — would have waited for you to name the app"
                    % (step.get("text") or ""),
                    tool=step.get("tool"), runs_dir=runs_dir, today=day)
                step.update({"status": "needs_you",
                             "note": _one_line(areason), "date": day})
                counts["needs_you"] += 1
                lines.append({"text": step.get("text") or "",
                              "status": "needs-you",
                              "tool": step.get("tool"),
                              "note": step["note"]})
                _save()
                remaining = [st for st in job.get("steps") or []
                             if st.get("status") == "open"]
                continue
            logged = _sf.log_dry_run(job.get("id"), step.get("text") or "",
                                     tool=step.get("tool"),
                                     runs_dir=runs_dir, today=day)
            if not logged["logged"]:
                step.update({"status": "failed",
                             "note": _one_line(logged["detail"]),
                             "date": day})
                counts["failed"] += 1
                lines.append({"text": step.get("text") or "",
                              "status": "failed",
                              "tool": step.get("tool"),
                              "note": step["note"]})
                job["status"] = "failed"
                job["stop_reason"] = ("the dry-run log could not be "
                                      "written — stopping, nothing ran.")
                _save()
                break
            note = ("dry run — would have: %s (logged only, nothing "
                    "executed)" % (step.get("text") or ""))
            step.update({"status": "done", "note": _one_line(note),
                         "date": day, "verified": True, "dry_run": True})
            counts["done"] += 1
            lines.append({"text": step.get("text") or "",
                          "status": "done",
                          "tool": step.get("tool"), "note": note})
            _save()
            remaining = [st for st in job.get("steps") or []
                         if st.get("status") == "open"]
            continue
        # --- Safety floor, allowlist (Stage 3 S3-0) --------------
        # A real step naming an app not on the allowlist is
        # refused before any gate or executor sees it. A step
        # naming no app passes through (the capability gate
        # still waits on it when the app_control switch is off,
        # and the executor checks the allowlist again itself).
        if (step.get("tool") or "").strip().lower() in APP_CONTROL_TOOLS:
            from tools import safety_floor as _sf2
            astatus, _aapp, areason = _sf2.check_step_app(
                step, base=allowlist_base, job_id=job.get("id"))
            if astatus == "refused":
                step.update({"status": "failed",
                             "note": _one_line(areason), "date": day})
                counts["refused"] += 1
                counts["failed"] += 1
                lines.append({"text": step.get("text") or "",
                              "status": "refused",
                              "tool": "app allowlist",
                              "note": "refused — never run"})
                job["status"] = "failed"
                job["stop_reason"] = ("a step named an app that is "
                                      "not on the allowlist — the job "
                                      "stops here, nothing else ran.")
                _save()
                break
        # The capability gate first: a step whose switch is off
        # or whose capability is not built yet waits, with the
        # capability's own plain reason.
        kind, reason = capability_gate(step.get("tool"), s)
        # The permission gate (Stage 2 S1) runs on every step
        # before it runs — deny wins, a costly step asks now,
        # anything unscoped waits on the review list. A gate
        # that cannot be read fails closed: ask, never allow.
        # The job type is the job's project (or "plan") — the
        # same derivation note_job_report uses, so the trust a
        # run earns is recorded under the same name. With the
        # unattended switch ON and a named job type, the gate
        # allows instead of asking, earned or not (Bunny,
        # Nov 11 ~23:57 CST — the earning gate was removed).
        try:
            from tools import permissions as _perm
            verdict = _perm.resolve_step(
                step, job_id=job.get("id"), switches=s,
                base=permissions_base,
                job_type=job.get("project") or "plan")
        except Exception:
            verdict = {"verdict": "ask", "level": "ASK",
                       "reason": ("the permission gate could not be "
                                  "read — asking instead of guessing.")}
        if verdict["verdict"] == "deny":
            step.update({"status": "failed",
                         "note": "refused — " + _one_line(
                             verdict["reason"]),
                         "date": day})
            counts["refused"] += 1
            counts["failed"] += 1
            lines.append({"text": step.get("text") or "",
                          "status": "refused",
                          "tool": "permission gate",
                          "note": "refused — never run"})
            job["status"] = "failed"
            job["stop_reason"] = ("a step was refused by the "
                                  "permission gate — the job stops "
                                  "here, nothing else ran.")
            _save()
            break
        if verdict["verdict"] == "ask" or kind == "needs_you":
            # The question, whichever gate raised it. When the
            # capability gate already waits on this step, its
            # reason stands (it names the switch or the not-built
            # truth) and the job carries on. Only a step the
            # capability gate would have let run stops the job
            # to ask now (SPEAK).
            if kind == "needs_you":
                note = reason
                level = "ASK"
            else:
                note = verdict["reason"]
                level = verdict.get("level") or "ASK"
            step.update({"status": "needs_you",
                         "note": _one_line(note),
                         "date": day})
            counts["needs_you"] += 1
            lines.append({"text": step.get("text") or "",
                          "status": "needs-you",
                          "tool": step.get("tool"),
                          "note": step["note"]})
            try:
                from tools import permissions as _perm2
                _perm2.ensure_review(
                    step.get("text") or "",
                    "Left the step open and moved on to the next "
                    "step — nothing was guessed.",
                    "Your yes for this exact step, or a no and I "
                    "will leave it open.",
                    job_id=job.get("id"), level=level,
                    action={"tool": step.get("tool") or "",
                            "text": step.get("text") or ""},
                    base=permissions_base)
            except Exception:
                pass
            _save()
            if kind != "needs_you" and level == "SPEAK":
                # The highest bar interrupts: the job stops here
                # and the owner is asked now, not later.
                stopped = True
                stop_reason = ("stopped to ask you now — "
                               + _one_line(verdict["reason"]))
                job["status"] = "needs_you"
                job["stop_reason"] = stop_reason
                _save()
                break
            remaining = [st for st in job.get("steps") or []
                         if st.get("status") == "open"]
            continue
        # One step, then one workaround try on failure.
        result = None
        for attempt in (1, 2):
            try:
                result = execute(step, pdir, attempt)
            except Exception as e:
                result = {"ok": False, "tool": step.get("tool") or "executor",
                          "needs_you": False, "verified": False,
                          "note": "the step itself failed (%s)"
                                  % e.__class__.__name__}
            if not isinstance(result, dict):
                result = {"ok": False,
                          "tool": step.get("tool") or "executor",
                          "needs_you": False, "verified": False,
                          "note": "the step returned nothing usable"}
            if result.get("needs_you"):
                break
            if result.get("ok"):
                break
            if attempt == 1:
                # The workaround try: same step, second attempt.
                continue
        job["steps_used"] = job.get("steps_used", 0) + 1
        job["steps_used_total"] = job.get("steps_used_total", 0) + 1
        if result.get("needs_you"):
            step.update({"status": "needs_you",
                         "note": _one_line(result.get("note") or "needs you"),
                         "date": day})
            counts["needs_you"] += 1
            lines.append({"text": step.get("text") or "",
                          "status": "needs-you",
                          "tool": result.get("tool"),
                          "note": step["note"]})
            _save()
            remaining = [st for st in job.get("steps") or []
                         if st.get("status") == "open"]
            continue
        if result.get("ok"):
            try:
                verified, vnote = verify(step, result, pdir,
                                         started_at=started_at)
            except Exception as e:
                verified, vnote = False, ("the verification itself "
                                          "failed (%s)."
                                          % e.__class__.__name__)
            if verified:
                note = _one_line(result.get("note") or "done")
                step.update({"status": "done", "note": note,
                             "date": day, "verified": True})
                counts["done"] += 1
                lines.append({"text": step.get("text") or "",
                              "status": "done",
                              "tool": result.get("tool"),
                              "note": note + " — " + vnote})
                _save()
                remaining = [st for st in job.get("steps") or []
                             if st.get("status") == "open"]
                continue
            result = {"ok": False, "tool": result.get("tool"),
                      "needs_you": False, "verified": False,
                      "note": "ran, but I could not verify the result "
                              "(%s) — counting it as failed." % vnote}
        # Failed, even after the workaround try: re-plan, or stop.
        note = _one_line(result.get("note") or "failed")
        step.update({"status": "failed", "note": note, "date": day})
        counts["failed"] += 1
        lines.append({"text": step.get("text") or "",
                      "status": "failed",
                      "tool": result.get("tool"), "note": note})
        _save()
        replan_cap = MAX_REPLANS if max_replans is None \
            else max(0, int(max_replans))
        if job.get("replans", 0) >= replan_cap:
            job["status"] = "failed"
            if replan_cap == 2:
                # The wording the doer tests read for.
                job["stop_reason"] = ("that step failed twice and "
                                      "the plan has already been "
                                      "re-planned twice — stopping "
                                      "to report, nothing dropped.")
            elif replan_cap == 1:
                job["stop_reason"] = ("that step failed and the "
                                      "plan has already been "
                                      "re-planned once — stopping "
                                      "to report, nothing dropped.")
            else:
                job["stop_reason"] = ("that step failed and the "
                                      "plan has already been "
                                      "re-planned %d times — "
                                      "stopping to report, nothing "
                                      "dropped." % replan_cap)
            _save()
            break
        room = MAX_STEPS_PER_TASK - len(job.get("steps") or [])
        if room <= 0:
            # No room for replacement steps — but the steps still
            # open behind this one can run (a granted download,
            # say). Stopping here would waste the owner's yes:
            # the resume would die on its first failing step
            # without reaching them (doer test, Nov 17 — the job
            # had hit 10 steps through a re-plan, the open step
            # failed again on the missing browser, and the
            # granted download behind it never ran). So record
            # the budget, and carry on to the next open step.
            # The budget still holds: no replacement steps are
            # added, and a failed step never runs twice in one
            # pass without its workaround try.
            job["still_to_figure_out"] = (
                "step %r failed (%s) and the %d-step budget is "
                "used up, so no replacement steps were drafted — "
                "the step stays failed."
                % (step.get("text") or "", note, MAX_STEPS_PER_TASK))
            _save()
            remaining = [st for st in job.get("steps") or []
                         if st.get("status") == "open"]
            continue
        still = [st.get("text") or "" for st in job.get("steps") or []
                 if st.get("status") == "open"]
        replan_prompt = ("The plan for %r failed at this step: %r "
                         "(%s). What is still to do: %s. Draft "
                         "replacement steps for what is still to do, "
                         "numbered, each naming its tool. Draft ONLY "
                         "the steps that do what is still to do — no "
                         "extra steps, no steps for anything else. "
                         "Never name a file, a script, an address, or "
                         "a spreadsheet the task does not name, and "
                         "never invent one. If what is still to do "
                         "is writing a list or a note, the replacement "
                         "step names the file — made from the task's "
                         "words when the task names none, like "
                         "shopping-list.txt for a shopping list — and "
                         "the write_file tool. write_and_test is only "
                         "for a program, never for a list or a note. "
                         "An open step "
                         "must carry the full address (\"Open <address>\"), "
                         "a download step the full address of the file "
                         "(\"Download <address>\") — copy the address "
                         "character for character as it appears in the "
                         "task, never words in place of it. A step with "
                         "no literal address in it cannot run."
                         % (job.get("task_text") or "",
                            step.get("text") or "", note,
                            "; ".join(still) or "nothing left"))
        if lessons_shown:
            # What past failures taught, up front — so the
            # replacement does not repeat the same mistake.
            replan_prompt = ("Lessons from last time: %s\n\n%s"
                             % (lessons_shown, replan_prompt))
        try:
            if draft_fn is not None:
                new_text = draft_fn(replan_prompt)
            else:
                g = brain.generate("draft", replan_prompt, max_tokens=300)
                new_text = g.get("text") if g.get("ok") else ""
        except Exception:
            new_text = ""
        new_steps, _trimmed = parse_plan_text(new_text or "")
        # Same fill as the first draft — a re-planned step that
        # paraphrases the address away gets the task's one
        # address, so the replacement can run too.
        _fill_step_addresses(new_steps, job.get("task_text") or "")
        new_steps = [ns for ns in new_steps
                     if ns.get("status") == "open"][:room]
        if not new_steps:
            job["status"] = "failed"
            job["stop_reason"] = ("that step failed and I could not "
                                  "draft a replacement plan — stopping "
                                  "to report.")
            _save()
            break
        # The failed step stays open with its failure note (never
        # silently dropped); the new steps join the plan after it.
        job["steps"].extend(new_steps)
        job["replans"] = job.get("replans", 0) + 1
        replan_cap = MAX_REPLANS if max_replans is None \
            else max(0, int(max_replans))
        job["still_to_figure_out"] = (
            "step %r failed (%s) — re-planned, try %d of %d"
            % (step.get("text") or "", note, job["replans"],
               replan_cap))
        _save()
        remaining = [st for st in job.get("steps") or []
                     if st.get("status") == "open"]

    if job.get("status") == "running":
        if counts["needs_you"] and not counts["done"]:
            job["status"] = "needs_you"
        elif counts["needs_you"]:
            job["status"] = "needs_you"
            job["stop_reason"] = ("finished with %d step(s) still "
                                  "needing you." % counts["needs_you"])
        else:
            job["status"] = "done"
            if not job.get("dry_run"):
                # A dry-run job did nothing — it never marks the
                # task done. Only a real run earns that.
                _mirror_task_done(job, "done by the steps engine",
                                  today=day, projects_dir=projects_dir)
        _save()
    # Verify-and-reflect (V36, step 5): after the job runs, the
    # guide checks the outcome against what was asked. A failed
    # job writes one plain-language lesson for next time (and
    # demotes); a clean run clears any demotion; a needs-you
    # stop is neither. A dry-run job never ran, so there is
    # nothing to verify. The result sits on the job, and the
    # fail-small rule still holds: the day runner moves to the
    # next item; this job never loops forever.
    if not job.get("dry_run"):
        job["verify"] = _verify_job_outcome(
            job, counts, report_error, s,
            jobs_dir=jobs_dir, permissions_base=permissions_base)
    return _finish(job, counts, lines, day, report_error,
                   stopped=stopped, stop_reason=stop_reason,
                   runs_dir=runs_dir, jobs_dir=jobs_dir,
                   permissions_base=permissions_base)


def _finish(job, counts, lines, day, error=None, stopped=False,
            stop_reason=None, runs_dir=None, jobs_dir=None,
            permissions_base=None):
    """Write the run report and return it. The report lands in
    runs/tasks-<date>.md like every other task run. The run's
    session grants die here too (V36) — a grant never survives
    its run, whichever exit took it here."""
    from tools import tasks as tasksmod
    try:
        from tools import permissions as _perm
        _perm.end_session(job.get("id"), base=permissions_base)
    except Exception:
        pass
    report = _build_report(job, counts, lines, stopped=stopped,
                           stop_reason=stop_reason or job.get("stop_reason"),
                           error=error, today=day)
    report["report_path"] = tasksmod._append_report(report, runs_dir)
    job["report_path"] = report["report_path"]
    try:
        save_job(job, jobs_dir=jobs_dir)
    except Exception:
        pass
    return report


# --- Background jobs (the poll loop) -----------------------------

def _loop_switches(switches, switches_path):
    """The switches for one loop pass. An explicit dict is used
    as-is; otherwise the file is re-read every pass, so turning
    the background-jobs switch off stops
    the loop at the next pass, never at the next restart."""
    if switches is not None:
        return dict(switches)
    return load_switches(switches_path)


def run_jobs_loop(jobs_dir=None, interval_min=30, executor=None,
                  verify_fn=None, draft_fn=None, switches=None,
                  stop_event=None, max_passes=None, today=None,
                  on_step=None, switches_path=None,
                  permissions_base=None, runs_dir=None):
    """Repeat unfinished steps jobs until stopped: one pass, wait
    ``interval_min`` minutes, re-read the jobs from disk, run
    again. Gated by the background_jobs switch — without it the
    loop refuses to start — and the gate is re-checked every
    pass, so the owner stopping it mid-run stops the loop.
    Every finished job is filed through the permission gate:
    needs-you steps become review entries and the run counts
    toward the job type's trust. The wait is sliced into
    one-second steps so a stop ends it promptly, between jobs
    or between steps — never mid-step. Returns {"passes",
    "reports", "stopped_reason"}. Nothing here wakes a sleeping
    machine: the loop only runs while this process runs."""
    stop = stop_event or threading.Event()
    s = _loop_switches(switches, switches_path)
    if not s.get("background_jobs", False):
        return {"passes": 0, "reports": [],
                "stopped_reason":
                    "the background-jobs switch is OFF — the loop "
                    "did not start. Turn it on to run jobs in the "
                    "background."}
    blocked = automation_gate(s)
    if blocked:
        return {"passes": 0, "reports": [],
                "stopped_reason": blocked}
    reports, passes = [], 0
    reason = "stopped"
    try:
        while True:
            if stop.is_set():
                reason = "stopped by the owner."
                break
            if max_passes is not None and passes >= max_passes:
                reason = "pass limit reached."
                break
            # The interrupt gate, every pass: the owner turning
            # the switch off stops the loop
            # here, before another job starts.
            s = _loop_switches(switches, switches_path)
            blocked = automation_gate(s)
            if blocked or not s.get("background_jobs", False):
                reason = (blocked or "the background-jobs switch "
                          "is OFF — the loop stopped.")
                break
            unfinished = find_unfinished_jobs(jobs_dir)
            if not unfinished:
                reason = "no unfinished jobs left."
                break
            for job in unfinished:
                if stop.is_set():
                    break
                rep = run_job(job, executor=executor, verify_fn=verify_fn,
                              draft_fn=draft_fn, switches=s,
                              stop_event=stop, jobs_dir=jobs_dir,
                              today=today, on_step=on_step,
                              permissions_base=permissions_base,
                              runs_dir=runs_dir)
                reports.append(rep)
                try:
                    from tools import permissions as _perm
                    _perm.note_job_report(rep, job,
                                          base=permissions_base)
                except Exception:
                    pass
            passes += 1
            if max_passes is not None and passes >= max_passes:
                reason = "pass limit reached."
                break
            waited = 0.0
            total = max(0.0, float(interval_min) * 60.0)
            while waited < total:
                if stop.is_set():
                    reason = "stopped by the owner."
                    break
                time.sleep(min(1.0, total - waited))
                waited += 1.0
            else:
                continue
            break
    except KeyboardInterrupt:
        stop.set()
        reason = "stopped (Ctrl-C)."
    return {"passes": passes, "reports": reports,
            "stopped_reason": reason}
