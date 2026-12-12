# Task-list runner — tests + design note (V5)

## What this is

One plain list per project (`projects/<slug>/tasks.md`, markdown
checkboxes), worked through in order by `tools/tasks.py`, from the
CLI (`tasks list|add|run|report`) and from the GUI Projects tab
("Run my list"). The needs-you gate is the safety core: buying,
posting, sending, logging in, and sending private data out are
NEVER executed — those tasks are marked `[!]` with the plain
reason and wait for the owner. The refusal gate
(`tools/brain.py refusal_check`) runs on every task before it
runs. See the module docstring in `tools/tasks.py` for the full
design.

## Unattended mechanism — what was chosen and why

The helper is invoked-only: no daemon, nothing wakes a sleeping
machine. "While the owner is away" means: a run is started, it
works the whole list in one go, then it stops and reports.

- (a) ONE-SHOT RUN — the core. `tasks run <project>` / GUI
  "Run my list". Bounded (one list), report in
  `runs/tasks-<date>.md`, nothing left running: no microphone is
  ever opened, and any brain server is started and stopped inside
  the one generation that needed it.
- (b) POLL LOOP — `tasks run <project> --loop
  [--interval-min N]` (default 30 min). The same one-shot run,
  repeated: re-reads the list from disk every pass, so tasks added
  while away get picked up. Stops cleanly on Ctrl-C or a stop
  event (finishes the task in progress, writes that pass's
  report). Refuses to start when the list does not exist, and
  stops if the list disappears mid-loop. Kept because it is the
  only mechanism that covers a machine left running with the
  owner away, and it costs almost nothing (same run in a loop).
- (c) OS SCHEDULE — documented only, never installed. The owner
  adds one line by hand if a fixed time is wanted; the line just
  invokes the one-shot run. Linux (`crontab -e`, real path to
  this folder):

      0 9 * * * cd /home/hatch/workspace/wren-avatar-build && python3 main.py tasks run <project-slug> >> runs/tasks-cron.log 2>&1

  Windows (in a terminal, real path to this folder):

      schtasks /create /tn "Wren task list" /tr "python main.py tasks run <project-slug>" /sc daily /st 09:00

  Same limits as the loop: the machine must be awake at that
  time; remove the line to stop it; nothing else is left behind.

## Test results

Run in this sandbox (Python 3.12.3):

- `python3 -m pytest tests/test_tasks.py -q` → **58 passed,
  4 skipped** (the 4 skips are the GUI tests, no display).
- `xvfb-run -a python3 -m pytest tests/test_tasks.py
  tests/test_gui.py tests/test_integration.py -q` → **112 passed,
  1 skipped** (the skip is the pre-existing packaging-gate test
  in test_no_names, which needs WREN_PACKAGE_ROOT).
- Full suite `python3 -m pytest tests/ -q` → **786 passed,
  20 skipped** (230 s; skips are the pre-existing display /
  hardware / packaging-gate skips).

What `tests/test_tasks.py` covers (62 tests):

- Parsing: all three states (`[ ]` / `[x]` / `[!]`) with date+note
  suffixes, malformed lines ignored with a plain note and kept
  verbatim on write, missing file is empty not an error.
- Classification: buy/post/send/login/private-out/booking/contact
  all need-you; benign tasks do not; ambiguous (`maybe`, `if
  possible`, `somehow`, `whatever it takes`) needs-you; and the
  false-positive guards — "build a fence post", "read the text of
  the manual", "read the book on circuits" stay doable.
- Runner end-to-end with a stubbed executor: order preserved,
  done marked with date+note, needs-you NEVER executed (asserted
  the executor was never called for them), failed left open with
  a note, refused (weapon/drug) left open with a refusal note and
  never run, report counts correct, malformed lines reported.
- Loop: repeats to a pass limit, refuses without a list, stops on
  a stop event; run stops cleanly between tasks (task in progress
  finishes).
- Default executor, live (no brain needed): molar-mass rule calc
  (`H2O = 18.015 g/mol`), bad formula fails plainly, schematic
  writes real KiCad/BOM files, needs writes a real needs file,
  remember stores a memory row (monkeypatched store, no disk),
  learn-a-tool never installs, download not run, and with no
  brain loaded a brain task fails plainly instead of a faked
  answer.
- CLI: `tasks list/add/run/report` through `cmd_tasks` against
  tmp project/run dirs; loop refuses without a list; report with
  no report yet is a plain note.
- GUI (Xvfb): "Run my list" + Stop buttons and the report view
  build, existing Projects-tab content still there, `[_refresh
  _tasks]` shows `[!]`, and a stubbed run posts its report back
  from the worker thread.

## Live proof (this sandbox, by hand, then cleaned up)

- `python3 main.py tasks run` on a throwaway project with five
  tasks (molar mass, buy, schematic, bomb, remember) → done 3,
  needs-you 1, refused 1; the schematic files were really written
  under the project, the needs-you task was marked `[!]`, the bomb
  task was refused and left open. The throwaway project, its run
  report, and the one smoke-test memory row were removed
  afterwards (the memory row was hidden, not deleted, per the
  no-delete rule).

## Honestly unproven

- No real brain run: no GGUF model is on disk in this tree, so
  every brain-routed task was proven only as "fails plainly with
  NO BRAIN LOADED". A live brain generation from a task has not
  been shown — that needs a model in models/ and a real run.
- Loop over real wall-clock time: the loop was proven with
  `--interval-min 0` and a pass limit, not by leaving it running
  for hours. The wait is sliced into 1-second steps, so a stop
  is prompt, but a long unattended loop has not been watched.
- OS schedule lines: documented, never installed, never run —
  the cron / schtasks lines above are the exact lines, not a
  tested schedule.
- GUI run on the owner's machine: proven under Xvfb with a
  stubbed runner; a real GUI run (worker thread, real executor,
  Stop button) on the owner's hardware has not been shown.
- The `remember` route writes to the real memory store in
  production; in tests it was proven against a monkeypatched
  store only.
- `render_tasks_text` keeps every line's words but re-flows a
  hand-edited file: notes/headings that were interleaved between
  tasks end up before the task lines. Words are never lost; the
  interleaved order is not promised.
