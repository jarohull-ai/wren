# Patch — Wren V6 features 1 + 2: project tracker with reminders, automatic daily backups

Worker delivery. **Nothing in this patch edits an existing file by
itself** — the two new modules and their tests are complete and
passing (26 tests); everything below is exact wiring for the
coordinator to apply to `main.py`, `gui/app.py`,
`gui/switches_info.py`, and `self/switches.json`. All line numbers
were verified by reading the files in this tree on 2026-11-08.
Do NOT apply this patch to the V5 tree (`wren-avatar-build`) or
to `noor-helper-ai-v4/`.

## What was built (new files only)

| File | What it is |
| --- | --- |
| `tools/tracker.py` | Project tracker. Plain `deadlines.md` per project folder (`- [ ] YYYY-MM-DD: text`, done rows kept, malformed lines kept verbatim, never dropped). `add_deadline`, `list_deadlines`, `list_all_deadlines`, `due_today()`, `due_soon(days)`, `overdue()` (past-due stays listed until marked done), `mark_deadline_done` / `mark_deadline_open`, `reminders()` / `reminder_lines()` / `format_due()`. Reminders are plain one-line rows, never a popup. |
| `tools/work_backup.py` | Daily backups. `backup_now()`, `daily_check()`, `backup_status()` / `status_text()`, `list_backups()`, `prune_backups()` (keep last 7), `restore_plan()` / `restore(name, confirm=True)`. Timestamped folders under `backups/YYYY-MM-DD-HHMMSS/` with a `manifest.json`. |
| `tests/test_tracker.py` | 13 tests, temp dirs only. |
| `tests/test_work_backup.py` | 13 tests, temp dirs only. |

Tests: **26 passed** (`python3 -m pytest tests/test_tracker.py
tests/test_work_backup.py -q`), full suite run at the end — see
"Verification" below.

### Backup scope (exact, so the coordinator can quote it)

Backed up: every plain work file under `projects/` with suffix
`.md .txt .json .csv .svg .kicad_sch .netlist .scad .grc .log`
(notes, tasks, deadlines and everything else Wren writes there),
plus `self/` memory files `memories.json, memory.json, people.json,
corrections.json, curiosities.json, skills.json, selfvoice.json,
importance.json, SELF.md, ALLOWED_TARGETS.txt`. **Never** backed
up: model files, the Vosk model, `wheels/`, the app itself,
binary captures under `projects/` (sound / IQ / pictures — the
manifest counts how many were skipped), and `self/switches.json`
(settings, not work — restoring an old switches file could switch
back on something the owner has since turned off).

### Honest trigger (say this in the docs and in-app text)

Wren is invoked-only: no daemon, no background service, nothing
wakes a sleeping machine. "Once a day" means: **every time Wren
is invoked, the daily check looks at the newest backup's date;
when a day has passed since the last backup, it backs up then.**
`daily_check()` returns `ran=False, reason="Already backed up
today (...)"` when one already exists for today. A manual
`backup now` always exists. The wiring below puts the check at
CLI entry and at GUI launch.

## Proposed new switches (coordinator adds — worker did NOT add them)

Wren's standing pattern is OFF by default. Both proposals below
are **ON by default, as an explicit exception, for the reasons
given** — the coordinator (and the owner) may overrule to OFF;
the modules already behave correctly either way, because a
missing key reads as ON and an explicit `false` is honoured.
If they are added as OFF, the features simply stay silent until
the owner turns them on, and `backup now` / `tracker` commands
still work by hand.

| Key | Default | Plain-language explanation (for `gui/switches_info.py` `SWITCHES`) |
| --- | --- | --- |
| `reminders` | `True` | "Shows a quiet line when a project deadline is due today, due soon, or overdue — in chat and on the Projects tab. Never a popup, never a sound. Off means deadlines are still saved, they are just never brought up." |
| `auto_backup` | `True` | "Copies the owner's work (projects and memory files) to a dated backup folder once a day, keeping the last 7. Everything stays on this machine. Off means no automatic backup — run 'backup now' by hand when one is wanted." |

Justification for ON: both are local-only and do nothing outward —
no network, no microphone, no camera, no sending, no buying. The
harm of ON is one quiet line / one local folder copy; the harm of
OFF is the feature silently not existing (a missed deadline, work
lost with no copy). A switch that defaults OFF would defeat the
two things the owner asked for ("reminds", "automatic").

Wiring for the switches (three places, same pattern as the others):

1. `main.py` `_DEFAULT_SWITCHES` (~line 81–96): add
   `"reminders": True, "auto_backup": True,` with a comment
   `# --- tracker + backups (V6): local-only, on by default ---`.
2. `gui/switches_info.py` `_DEFAULTS` (~line 22–33): add the same
   two keys. `SWITCHES` tuple (~line 35 onwards): add one dict per
   key with the label/explanation above. No special `set_switch`
   branch is needed — both are plain booleans, so the existing
   `if key in _DEFAULTS: return _write_generic(...)` path handles
   them (verify at apply time that the generic path is still there).
3. `self/switches.json`: add the two keys with value `true`
   (packaging adds the rest, per the standing note).

## CLI wiring — `main.py` (verified anchors)

### 1. Imports — after line 33

Line 33 is `from tools import tasks as tasksmod`. Directly after
it (before line 34, `from tools import sdr as sdrmod`), add:

```python
from tools import tracker as trackermod
from tools import work_backup as backupmod
```

### 2. New commands — after `cmd_tasks`, before `cmd_research`

`cmd_tasks` ends at line 1280 (`return 2`, "unknown tasks
operation"); `def cmd_research(a):` is line 1282. Insert the two
functions between them (after the blank lines, line 1281):

```python
def cmd_tracker(a):
    """tracker add|list|due|overdue|reminders — deadlines in
    projects/<slug>/deadlines.md. Listing is read-only; adding
    and marking done are writes, so they are gated by master /
    Private Mode like every other command that writes."""
    if a.op == "list":
        if getattr(a, "project", None):
            items = trackermod.list_deadlines(a.project)
            if not items:
                print(f"No deadlines yet for {a.project}.")
                return 0
            for d in items:
                marker = "[x]" if d["done"] else "[ ]"
                print(f"{marker} {d['date']}: {d['text']}")
            return 0
        items = trackermod.list_all_deadlines()
        if not items:
            print("No deadlines yet in any project.")
            return 0
        print(trackermod.format_due(items))
        return 0
    if a.op == "due":
        print(trackermod.format_due(
            trackermod.due_today(today=getattr(a, "date", None) or None)))
        return 0
    if a.op == "overdue":
        print(trackermod.format_due(
            trackermod.overdue(today=getattr(a, "date", None) or None)))
        return 0
    if a.op == "reminders":
        res = trackermod.reminders(
            today=getattr(a, "date", None) or None)
        if res["blocked"]:
            print(res["blocked"])
            return 1
        print("\n".join(res["lines"]) if res["lines"]
              else "Nothing is due — no deadlines are coming up.")
        return 0
    b = blocked()
    if b:
        print(b)
        return 1
    if a.op == "add":
        if not getattr(a, "project", None) or not getattr(a, "date", None) \
                or not getattr(a, "text", None):
            print("tracker add needs a project, a date and the deadline: "
                  "tracker add <project> <YYYY-MM-DD> <text>")
            return 2
        ok, msg, _p = trackermod.add_deadline(
            a.project, a.date, " ".join(a.text))
        print(msg)
        return 0 if ok else 1
    if a.op == "done":
        if not getattr(a, "project", None) \
                or getattr(a, "index", None) is None:
            print("tracker done needs a project and the deadline number: "
                  "tracker done <project> <number>")
            return 2
        ok, msg, _p = trackermod.mark_deadline_done(
            a.project, a.index, "done by hand")
        print(msg)
        return 0 if ok else 1
    print("unknown tracker operation "
          "(list | add | done | due | overdue | reminders)")
    return 2


def cmd_backup(a):
    """backup now|status|list|restore — dated copies of the
    owner's work under backups/. Listing/status are read-only;
    now/restore write, so they are gated by master / Private
    Mode (the module itself also refuses when blocked)."""
    if a.op == "status":
        print(backupmod.status_text())
        return 0
    if a.op == "list":
        backups = backupmod.list_backups()
        if not backups:
            print("No backups yet — run 'backup now'.")
            return 0
        for b in backups:
            print(f"{b['name']}: {b['files']} file(s), "
                  f"made {b['date']}")
        return 0
    if a.op == "restore":
        if not getattr(a, "name", None):
            print("backup restore needs the backup name: "
                  "backup restore <YYYY-MM-DD-HHMMSS> [--confirm]")
            return 2
        res = backupmod.restore(a.name, confirm=bool(
            getattr(a, "confirm", False)))
        print(res["message"])
        return 0 if res.get("ok") else 1
    if a.op == "now":
        res = backupmod.backup_now()
        print(res["message"])
        return 0 if res.get("ok") else 1
    print("unknown backup operation (now | status | list | restore)")
    return 2
```

Note: `cmd_tracker`'s `due`/`overdue`/`reminders`/`list` are
read-only and run even when blocked would otherwise stop a write
— `reminders()` itself returns the block reason instead of
surfacing anything when Private Mode is on or master is off, so
a blocked `tracker reminders` prints the reason and exits 1.
`tracker add` / `tracker done` go through `blocked()` first, as
`cmd_tasks` does (its `b = blocked()` check is at line ~1212).

### 3. Parsers — after the `tasks` parser, `main()` (~line 2184–2194)

The `tasks` parser block is lines 2184–2194 (`tk2 =
sub.add_parser("tasks")` … `--interval-min`). Directly after it,
before `a = p.parse_args()` (line 2195), add:

```python
    tr = sub.add_parser("tracker")
    tr.add_argument("op", choices=["list", "add", "done", "due",
                                   "overdue", "reminders"])
    tr.add_argument("project", nargs="?", default=None,
                    help="project slug (tracker list | add | done)")
    tr.add_argument("date", nargs="?", default=None,
                    help="date as YYYY-MM-DD (tracker add) or the day "
                         "to check (tracker due | overdue | reminders)")
    tr.add_argument("text", nargs="*", default=None,
                    help="deadline text (tracker add)")
    tr.add_argument("--index", type=int, default=None,
                    help="deadline number (tracker done)")
    bk = sub.add_parser("backup")
    bk.add_argument("op", choices=["now", "status", "list", "restore"])
    bk.add_argument("name", nargs="?", default=None,
                    help="backup name (backup restore)")
    bk.add_argument("--confirm", action="store_true",
                    help="restore for real — without it, restore only "
                         "says what it would do")
```

Caveat, stated plainly: `tracker add <project> <date> <text>`
puts the date in positional slot 2, so the parser above takes
`date` as the second positional and `text` as the rest. If the
coordinator prefers `--date`, change the parser and the
`cmd_tracker` reads (`a.date`) to match — the module function
`add_deadline(project, date_str, text)` does not care which
shape the CLI uses.

### 4. Dispatch — `_dispatch`, after the `tasks` branch (lines 2262–2263)

Lines 2262–2263 are:

```python
    if a.cmd == "tasks":
        return cmd_tasks(a)
```

Directly after them, before `return 2` (line 2264), add:

```python
    if a.cmd == "tracker":
        return cmd_tracker(a)
    if a.cmd == "backup":
        return cmd_backup(a)
```

### 5. Daily check on every invocation — `main()`, after `parse_args`

`a = p.parse_args()` is line 2195; the `try: return _dispatch(a)`
block follows. Insert between them:

```python
    # Daily backup check (V6): Wren is invoked-only, so "once a
    # day" means "on invocation, when a day has passed since the
    # last backup". Never breaks the command that was asked for:
    # a failed check is one plain line, never a traceback.
    try:
        _bk = backupmod.daily_check()
        if _bk.get("ran"):
            print("Backed up the owner's work: %s"
                  % _bk.get("message", ""))
    except Exception as e:
        print(f"I could not check whether a backup was due ({e}) — "
              f"carrying on with the command that was asked for.")
```

This prints nothing on a normal day (already backed up today),
and one plain line on the day a backup is made. It runs for
every command, including `status` — that is deliberate: the
owner invoking Wren at all is the trigger.

### 6. Reminders in CLI chat — `cmd_talk` (lines 682–845)

After the curiosity block (the `if cur:` print, ~lines 837–838),
before `return 0` (~line 845), add:

```python
    # Reminders (V6): one quiet block after the reply, never a
    # popup. reminders() itself returns nothing when Private
    # Mode is on, master is off, or the reminders switch is off.
    try:
        _lines = trackermod.reminder_lines()
    except Exception:
        _lines = []
    if _lines:
        print("Reminders:")
        for _line in _lines:
            print("  " + _line)
```

## GUI wiring — `gui/app.py` (verified anchors)

### 1. Imports — after line 58

Line 58 is `from tools import tasks as tasksmod`. Directly after
it (before line 59, `from tools import voice as voicemod`), add:

```python
from tools import tracker as trackermod
from tools import work_backup as backupmod
```

### 2. Projects tab — `_build_projects` (lines 2206–2272)

Anchor: the task-report box, lines 2267–2269:

```python
        self.task_report = tk.Text(tasks_box, wrap="word", height=6,
                                   state="disabled")
        self.task_report.pack(fill="both", expand=True, pady=2)
```

Directly after line 2269, still inside `_build_projects` and
before `self._project_entries = []` (line 2270), add:

```python
        # Deadlines (V6): plain deadlines.md in the project folder,
        # one per line. The reminders line is quiet text, never a
        # popup; it stays empty when Private Mode is on, master is
        # off, or the reminders switch is off.
        dl_box = ttk.LabelFrame(right, text="Deadlines (saved as "
                                "deadlines.md in the project folder)")
        dl_box.pack(fill="both", expand=True, pady=6)
        self.deadline_list = tk.Listbox(dl_box, width=60, height=4)
        self.deadline_list.pack(fill="both", expand=True)
        dl_row = ttk.Frame(dl_box)
        dl_row.pack(fill="x", pady=2)
        self.deadline_date_entry = ttk.Entry(dl_row, width=12)
        self.deadline_date_entry.pack(side="left")
        self.deadline_date_entry.insert(0, "YYYY-MM-DD")
        self.deadline_entry = ttk.Entry(dl_row, width=40)
        self.deadline_entry.pack(side="left", fill="x", expand=True,
                                 padx=4)
        ttk.Button(dl_row, text="Add deadline",
                   command=self._add_deadline).pack(side="left")
        ttk.Button(dl_row, text="Done",
                   command=self._done_deadline).pack(side="left", padx=4)
        self.reminders_label = ttk.Label(
            dl_box, text="", wraplength=600, justify="left")
        self.reminders_label.pack(anchor="w", pady=2)
        # Backup status (V6): last backup, next due, and a manual
        # button. The daily backup itself happens on launch (see
        # __init__ below) — this panel only shows it and offers
        # "Backup now" by hand.
        bk_box = ttk.LabelFrame(right, text="Backups (copies of the "
                                "owner's work, under backups/)")
        bk_box.pack(fill="x", pady=6)
        self.backup_status_label = ttk.Label(
            bk_box, text="", wraplength=600, justify="left")
        self.backup_status_label.pack(anchor="w")
        ttk.Button(bk_box, text="Backup now",
                   command=self._backup_now).pack(anchor="w", pady=2)
```

### 3. Refresh hooks — `_project_selected` (lines 2285–2310) and `_refresh_tasks` (lines 2311–2325)

`_project_selected` ends with `self._refresh_tasks()` at line
2309. Directly after line 2309, add:

```python
        self._refresh_deadlines()
        self._refresh_reminders()
```

Add the new methods directly after `_refresh_tasks` (which ends
~line 2325, before `_file_selected` at ~line 2327):

```python
    def _refresh_deadlines(self):
        self.deadline_list.delete(0, "end")
        if not self._current_project:
            return
        for d in trackermod.list_deadlines(self._current_project):
            marker = "[x]" if d["done"] else "[ ]"
            self.deadline_list.insert(
                "end", "%s %s: %s" % (marker, d["date"], d["text"]))

    def _refresh_reminders(self):
        # Quiet text only. reminder_lines() already returns []
        # when Private Mode is on, master is off, or the reminders
        # switch is off — nothing is ever surfaced then.
        try:
            lines = trackermod.reminder_lines()
        except Exception:
            lines = []
        self.reminders_label.configure(
            text="\n".join(lines) if lines
            else "Nothing is due — no deadlines are coming up.")

    def _refresh_backup_status(self):
        try:
            text = backupmod.status_text()
        except Exception:
            text = ("I could not check the backup status — the "
                    "backups folder may be missing. Nothing was lost.")
        self.backup_status_label.configure(text=text)

    def _add_deadline(self):
        if not self._current_project:
            self._set_status("Pick a project first.")
            return
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        ok, msg, _p = trackermod.add_deadline(
            self._current_project,
            self.deadline_date_entry.get().strip(),
            self.deadline_entry.get())
        if ok:
            self.deadline_entry.delete(0, "end")
        self._set_status(msg)
        self._refresh_deadlines()
        self._refresh_reminders()

    def _done_deadline(self):
        if not self._current_project:
            self._set_status("Pick a project first.")
            return
        sel = self.deadline_list.curselection()
        if not sel:
            self._set_status("Pick a deadline first.")
            return
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        # list_deadlines() is date-sorted; mark by the same order.
        parsed = trackermod.parse_deadlines(
            trackermod.deadlines_path(self._current_project))
        ordered = sorted(parsed["deadlines"],
                         key=lambda d: (d["date"], d["text"]))
        index = parsed["deadlines"].index(ordered[sel[0]])
        ok, msg, _p = trackermod.mark_deadline_done(
            self._current_project, index, "done by hand")
        self._set_status(msg)
        self._refresh_deadlines()
        self._refresh_reminders()

    def _backup_now(self):
        blocked = switches_info.blocked_reason()
        if blocked:
            self._set_status(blocked)
            return
        self._set_status("Backing up …")

        def _work():
            return backupmod.backup_now()

        def _done(ok, value):
            if not ok:
                self._set_status("I could not make that backup (%s) — "
                                 "nothing was lost." % value)
                return
            self._set_status(value.get("message") or "Backed up.")
            self._refresh_backup_status()

        self._run_in_thread("Backing up", _work, _done)
```

Notes for the coordinator:

- `_done_deadline` maps the date-sorted listbox row back to the
  file-order index. If that indirection is judged too clever,
  the simpler honest alternative is a "Done" that re-reads with
  `trackermod.list_deadlines()` and marks done by matching
  `(date, text)` — either way, verify by hand in the GUI before
  calling it done (the worker could not drive the live GUI).
- `_backup_now` uses the existing `_run_in_thread` helper
  (`gui/app.py` ~lines 305–330) so a big projects folder never
  freezes the window. `backup_now()` itself is synchronous and
  safe to call in the worker thread.
- `_refresh_backup_status()` also needs one call after the tab is
  built: add `self._refresh_backup_status()` at the end of
  `_build_projects` (after `self._refresh_projects()`, line 2272),
  guarded the same way the other refresh calls are.

### 4. Daily check + reminders at GUI launch — `WrenGui.__init__` (~lines 264–296)

After `self._refresh_switches()` (line ~288, right after
`self._build()`), add:

```python
        # Daily backup check (V6): same rule as the CLI — when a
        # day has passed since the last backup, back up now, in a
        # worker thread so launch never waits on it. A failure is
        # one status line, never a crash, never a popup.
        def _launch_backup():
            try:
                result = backupmod.daily_check()
            except Exception as e:
                self.root.after(0, lambda: self._set_status(
                    "I could not check whether a backup was due (%s) — "
                    "carrying on." % e.__class__.__name__))
                return
            self.root.after(0, self._refresh_backup_status)
            if result.get("ran"):
                self.root.after(0, lambda: self._set_status(
                    result.get("message") or "Backed up."))

        threading.Thread(target=_launch_backup, daemon=True).start()
        # Reminders at launch (V6): one quiet line in the chat log,
        # only when something is actually due. reminder_lines()
        # already returns [] when blocked, so nothing is ever
        # surfaced in Private Mode or with master off.
        try:
            _lines = trackermod.reminder_lines()
        except Exception:
            _lines = []
        if _lines:
            self._append_chat("Wren", "Reminders:\n" + "\n".join(_lines))
```

`_append_chat` is defined at line 337 and `threading` is already
imported (line 32). The launch reminder goes in the chat log
once per launch, not once per reply — that is the "surfaced in
chat" the task asked for, without repeating it on every turn.

### 5. (Optional, not required) Reminders after a chat reply

If the coordinator also wants reminders after each GUI reply,
the anchor is `_send_chat`'s `_done` callback (~lines 748–768):
after the curiosity block (`if cur: self._append_chat("Wren",
"Something I am curious about: ...")`, ~lines 760–763), add a
once-per-session guarded append using a flag set in `__init__`
(`self._reminders_shown = False`). The worker recommends the
launch-once version in §4 instead — per-reply reminders would
repeat the same lines all day.

## What the coordinator must NOT do

- Do not add the switches anywhere else, and do not change the
  modules' missing-key-reads-as-on behaviour to compensate for a
  switch that has not been added yet — the modules are already
  correct with or without the keys.
- Do not wire `daily_check()` into any loop, timer, or scheduled
  job inside Wren: there is no daemon, and the honest trigger is
  "on invocation" (§5 CLI, §4 GUI).
- Do not restore automatically, ever: restore is explicit and
  two-step by design (`restore_plan` → `restore(confirm=True)`).

## Verification

- New tests: `python3 -m pytest tests/test_tracker.py
  tests/test_work_backup.py -q` → **26 passed**.
- Full suite: `python3 -m pytest tests/ -q` → see the worker's
  final report for the count (run once at the end; re-run once
  if another worker's in-flight change breaks it).
- Smoke-checked by hand (read-only): `tracker.due_today()` on the
  real tree returns "Nothing is due"; `work_backup.status_text()`
  on the real tree reports "No backup has been made yet" — no
  test or check wrote into the real `projects/`, `self/`, or
  `backups/` (the real tree has no `backups/` dir after this work).
- Honestly unproven / limited (worker states plainly):
  - The CLI and GUI wiring in this patch is **unapplied and
    untested** — the worker was forbidden to edit `main.py` /
    `gui/app.py`. The coordinator must run the CLI commands and
    drive the GUI by hand before calling either feature done.
  - Binary captures under `projects/` are deliberately NOT backed
    up (see scope above). If the owner later wants them, that is
    a size decision for the owner, not a silent change.
  - `due_soon()` includes today by design; `reminders()` covers
    overdue + due today + due soon (7 days). The 7-day window is
    a parameter (`soon_days`), not a setting — say so if the
    owner asks to change it.
  - Restore puts back exactly what the manifest lists; files
    created after the backup are left alone, never deleted.
  - The `_done_deadline` index mapping (§3) needs a live GUI
    check, as noted.
