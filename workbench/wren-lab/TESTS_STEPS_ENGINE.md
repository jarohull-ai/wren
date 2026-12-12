# Steps engine (plan-and-execute, Stage 1) — tests + design note

## What this is

Optional step lists on tasks, plus the plan-and-execute loop.
The brain drafts 3–7 steps, each naming its tool; the plan is
SHOWN to the owner first (edit/delete, or say go — showing
first is mandatory for anything touching another app). Steps
run one at a time and are verified by reading the world back
(page, file, reply). A failed step gets one workaround try,
then a re-plan (at most twice), then the job stops and reports
plainly. Hard budget: 10 steps per task, then stop and ask.
State is written to disk after every step; the run report
lands in `runs/tasks-<date>.md`.

Built on the V5 task system (`tools/tasks.py`, `tools/task_steps.py`),
not a second one: sub-steps are indented lines under a task in
`tasks.md` (` - [] step (tool: search)`), with ` figured out:`
/ ` still to figure out:` notes per task. Core in
`tools/steps_engine.py`; CLI `tasks plan|steps|resume`; GUI
Projects tab (Plan steps / Go / Stop / Carry on + live progress).

## Switches (all default OFF, all connected)

`automation` (master) + `browser_control`, `app_control`,
`background_jobs`. Private Mode kills all of them. App-control
steps are never executed (Stage 3 has not built them): they
come back needs-you. `background_jobs` runs `run_jobs_loop`
(30 min poll). A job's state survives app close, never a
running job: on reopen Wren asks "halfway through X — carry
on?" and waits for yes.

## Unit / integration tests

- `tests/test_steps_engine.py` (28 tests) + `tests/test_tasks.py`:
  **86 passed, 4 skipped**.
- GUI + integration under Xvfb: **144 passed, 1 skipped**.
- Full suite (`xvfb-run -a python3 -m pytest tests/ -q`, 216 s):
  **1379 passed, 12 skipped, 47 subtests passed**.
  Log: `~/workspace/steps-engine-pc-full.log`.
- Covers: plan shown first, step budget, re-plan limits, stop
  saves state, reopen asks to carry on, Private Mode kills
  automation, switches default OFF.

## Live brain smoke test (8B, 2026-11-11 ~08:41–08:46 CST)

`tasks add` + `tasks plan` on throwaway project `steps-smoke-test`:
llama-server loaded Dolphin 8B and drafted a real 7-step plan,
saved awaiting approval, nothing ran until go. Server stopped
afterwards (no `llama-server` left). Throwaway project + job
cleaned up. (Models ARE on disk in this tree, despite the old
note in TESTS_TASKS_V5.md saying none were.)

## Functional end-to-end test (tiny Dolphin 1B, 2026-11-11 ~09:13–09:26 CST)

Harness: `~/workspace/steps-engine-functional-1b.py`,
log `~/workspace/steps-engine-functional-1b.log`,
scratch state `~/workspace/steps-func-test/`.
The 1B does ALL the thinking (draft + brain steps + replans)
via a local llama-server; online steps go through the
production executor. **13/13 checks PASS** (final run):

- Job A — plan shown first (awaiting approval, all open),
  owner edit, approve, run: DONE, steps done+verified, report
  written, job state on disk.
- Job B — a download step that cannot succeed: 1 workaround
  try, 1 re-plan (limit 2), recovered and finished DONE, the
  failed step still recorded with its note.
- Job C — stop after step 1 (between steps, never mid-word):
  job stopped, step 1 done, rest open; state on disk; reopen
  finds it unfinished and asks "Halfway through … — 1 of 4
  steps done. Carry on?"; carrying on finishes DONE.

Three earlier runs are also in the log and are honest evidence,
not hidden: run 1 found a wrong B2 expectation (a job that
recovers via re-plan SHOULD finish DONE — the check was fixed,
not the engine); run 2's 1B draft had no runnable step, so the
stop never triggered and the job ended needs-you (engine
correct: failures + needs-you recorded, 10-step budget held,
`needs_you` is deliberately NOT in UNFINISHED_STATUSES — a
needs-you job is finished-but-waiting-on-the-owner, not
half-finished); run 3's search step failed plainly with "The
network switch is OFF" because the tree's own `self/switches.json`
has network OFF in this sandbox — the passed switches dict does
not reach `tools/research.py`. Live web search steps are therefore
NOT proven here; they need a machine with the network switch on.

The 1B's drafts vary run to run at temperature 0.7 (twice it
hallucinated a fence project for a hammer/saw task) — a
model-capability fact, not an engine defect: the engine
enforces its limits whatever the model drafts.

## Not proven here (needs Bunny / her devices)

- The GUI stop button and carry-on flow on her real PC (the
  mechanics are unit- and functionally tested; the clicks are
  not device-proven).
- Live search/open/download steps against the real web with the
  network switch on.
- Background-jobs poll loop running unattended for hours.
