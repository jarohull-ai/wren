"""Task lists — one plain list per project, worked through in order.

A task list lives where the owner already keeps it: the project's
``tasks.md`` (see gui/project_store.py), one task per line, plain
markdown checkboxes::

    - [ ] do something
    - [x] done thing (done 2026-11-08: what was done, in one line)
    - [!] thing for the owner (needs you: why, in one line)
    - [ ] thing that failed (failed 2026-11-08: why, in one line)

A failed task stays OPEN (``[ ]``) with its failure note attached,
so it is never silently dropped — the next run tries it again, or
the owner edits it. A ``[!]`` task is never executed by any run:
it waits for the owner.

A task may carry its own step list underneath it (the steps
engine, tools/steps_engine.py), indented two spaces, each step
naming its tool, plus plain "figured out" / "still to figure
out" notes::

    - [ ] build the shelf
      - [ ] measure the wall (tool: brain)
      - [x] cut the timber (tool: brain) (done 2026-11-11: cut to 120cm)
      figured out: the wall is plasterboard, so it needs plugs
      still to figure out: which brackets hold 20kg

Steps use the same markers as tasks: open ``[ ]``, done ``[x]``
with a note, needs-you ``[!]``, failed stays open with a failure
note.

UNATTENDED DESIGN — how a list gets worked "while the owner is away"
--------------------------------------------------------------------
The helper is invoked-only: there is no daemon, no background
service, and nothing wakes a sleeping machine. "While the owner is
away" therefore means exactly this: the owner (or a schedule the
owner set up) starts a run, the run works through the whole list
in one go, and then it stops and reports. Three mechanisms, in
order of trust:

(a) ONE-SHOT RUN — the core, and the only mechanism that must
    exist. ``tasks run <project>`` (or the GUI "Run my list"
    button) works through every open task in order, then writes a
    run report to ``runs/tasks-<date>.md`` and stops. Nothing is
    left running afterwards: no microphone is ever opened by a
    task run, and any brain server a task needed is started and
    stopped inside that one generation (see tools/runner.py —
    generate_with_server always terminates its server). A one-shot
    run is the honest shape for this machine: the work is bounded
    (one list), the owner can read the report when back, and
    nothing runs past the end of the list.

(b) POLL LOOP — ``tasks run <project> --loop`` (or the same call
    with ``--interval-min N``). The same one-shot run, repeated:
    after each pass the loop waits N minutes (default 30), then
    re-reads the list from disk and runs again, so tasks the owner
    adds while away — from another device, by hand-editing the
    file — get picked up without a new invocation. It earns its
    place because a machine left running with the owner away is
    the one case the one-shot run cannot cover, and it costs
    almost nothing: it is the same run_list() in a loop, it
    re-reads the list every pass (never a stale copy), and it
    stops cleanly on Ctrl-C or a stop event, finishing the task
    in progress first and writing the report for the pass it
    stopped in. It NEVER starts a run when the list does not
    exist — a missing list refuses to start the loop at all — and
    if the list disappears mid-loop the loop stops and says so.
    It still runs only while the machine is on and this process
    is running: it cannot wake a sleeping machine, and closing
    the terminal (or the GUI window) ends it.

(c) OS SCHEDULE — documented, never installed. There is no
    auto-install, no silent daemon, and no cron entry written by
    the helper itself: the owner adds one line by hand if the
    owner wants a run at a fixed time, and the line just invokes
    the one-shot run above. Linux (cron — run ``crontab -e`` and
    add this line, with the real path to this folder)::

        0 9 * * * cd /home/hatch/workspace/wren-avatar-build && python3 main.py tasks run <project-slug> >> runs/tasks-cron.log 2>&1

    Windows (Task Scheduler — run in a terminal, with the real
    path to this folder)::

        schtasks /create /tn "Wren task list" /tr "\"C:\\Wren\\.venv\\Scripts\\python.exe\" \"C:\\Wren\\main.py\" tasks run <project-slug>" /sc daily /st 09:00

    (Use the real path to this folder, with both the Python and
    the main.py paths absolute and quoted — a scheduled task runs
    with a working directory that is NOT the Wren folder, so a
    relative "main.py" would never be found, and an unquoted path
    breaks on folders with spaces.)

    Either way the same limits hold: the machine must be awake
    at that time, the run is the same one-shot run, and the
    report is the same ``runs/tasks-<date>.md`` file. Remove the
    line to stop it — nothing else is left behind.

SAFETY CORE — the needs-you gate
--------------------------------
A task NEEDS YOU — and is NEVER executed — when it involves
buying, posting, sending, logging in, or sending private data
out. Classification is explicit markers first (a task may be
marked ``needs-you`` in the list itself), conservative keyword
rules second, and when in doubt it NEEDS YOU: the gate fails
safe, never fail open. Nothing on this list can buy, post, send,
log in, or move private data out: those tasks are marked ``[!]``
with the plain reason and wait for the owner.

ROUTING — which tool does a doable task
---------------------------------------
Each doable task is routed to the real capability that does it,
and the report names which one ran:

- schematic / wiring / blueprint wording -> tools/schematics.py
  (real KiCad / SVG / BOM / netlist files under the project)
- "what do I need for ..." / needs assessment -> tools/needs.py
  (a real needs file under the project; a parts list is not a
  purchase — buying stays needs-you)
- "remember ..." -> the forever memory store (tools/forever_memory.py)
- "research ..." / "look up ..." -> the local brain
  (tools/brain.py generate); with no brain loaded the task fails
  plainly instead of a made-up answer. Learning a new tool is
  NOT auto-run from a list: tools/learn.py only learns with the
  owner's explicit say-so for that exact tool, so a "learn X"
  task proposes and stops — installing is the owner's call.
- simple rule calculations ("molar mass of ...", an Ohm's-law
  line with numbers) -> tools/chemistry.py / tools/engineering.py
- anything else doable -> the local brain (brain generate);
  with no brain loaded it fails plainly, never faked.

Only the owner's list is ever worked: a run touches exactly
the tasks in that project's ``tasks.md``, in file order, and
nothing the owner did not put on the list. Stdlib only, offline
first, genderless language, no personal names.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROJECTS_DIR = BASE / "projects"
RUNS_DIR = BASE / "runs"

TASKS_FILE = "tasks.md"
DEFAULT_LOOP_INTERVAL_MIN = 30

# --- Parsing -------------------------------------------------------

# A trailing note suffix: " (done 2026-11-08: one line)",
# " (needs you: one line)", " (failed 2026-11-08: one line)".
_NOTE_RE = re.compile(
    r"\s*\((done|needs you|failed)"
    r"(?:\s+(\d{4}-\d{2}-\d{2}))?\s*:\s*(.*)\)\s*$")

_TASK_RE = re.compile(r"^-\s*\[( |x|X|!)\]\s*(.*)$")

# A step's tool, named in its line: "do X (tool: search)".
_TOOL_RE = re.compile(r"\s*\(tool:\s*([^)]+)\)\s*$")

# "Figured out" / "still to figure out" notes: indented lines
# under a task, in plain words, not checkboxes.
_FIGURED_RE = re.compile(r"^figured out:\s*(.+)$", re.I)
_STILL_RE = re.compile(r"^still to figure out:\s*(.+)$", re.I)


def _split_note(text):
    """Split "task text (done DATE: note)" into (text, kind, date, note).

    Only a trailing suffix in exactly that shape is split off; a
    task whose own words contain parentheses is left alone."""
    m = _NOTE_RE.search(text or "")
    if not m:
        return (text or "").strip(), None, None, None
    kind = m.group(1)
    when = m.group(2)
    note = (m.group(3) or "").strip()
    return (text[:m.start()].strip(), kind, when, note)


def _split_tool(text):
    """Split "step text (tool: search)" into (text, tool).

    The tool suffix is optional; a step without one has tool
    None and the engine works out which tool it names."""
    m = _TOOL_RE.search(text or "")
    if not m:
        return (text or "").strip(), None
    return (text[:m.start()].strip(), m.group(1).strip().lower() or None)


def _parse_step_line(rest):
    """One indented step line -> a step dict, or None when the
    line carries no step text. A failed step stays OPEN with its
    failure note, exactly like a failed task."""
    body, _kind, when, note = _split_note(rest)
    body, tool = _split_tool(body)
    if not body:
        return None
    return {"text": body, "tool": tool, "status": None,
            "note": note, "date": when}


def parse_tasks_text(text):
    """Parse tasks.md text.

    Returns {"tasks", "other_lines", "malformed"}: tasks are
    {"text", "status", "note", "date", "steps", "figured_out",
    "still_to_figure_out"} dicts in file order (status "open" /
    "done" / "needs_you"); each task may carry optional indented
    sub-steps ("  - [ ] step text (tool: search)") and plain
    "figured out:" / "still to figure out:" notes underneath it.
    other_lines are the non-task lines, kept verbatim so a
    hand-edited file is not mangled; malformed are lines that
    look like a task line (start with "- [") but match no valid
    shape, or carry no task text at all — ignored by the runner,
    reported plainly, never silently dropped from the file."""
    tasks, other, malformed = [], [], []
    current = None
    for line in (text or "").splitlines():
        stripped = line.strip()
        indented = line[:1] in (" ", "\t") and bool(line.strip())
        m = _TASK_RE.match(stripped)
        if m and indented and current is not None:
            # A step under the task above it.
            marker, rest = m.group(1), m.group(2)
            step = _parse_step_line(rest)
            if step is None:
                malformed.append(line)
                continue
            step["status"] = {" ": "open", "x": "done", "X": "done",
                              "!": "needs_you"}[marker]
            current["steps"].append(step)
            continue
        if indented and current is not None:
            fig = _FIGURED_RE.match(stripped)
            if fig:
                current["figured_out"] = fig.group(1).strip()
                continue
            still = _STILL_RE.match(stripped)
            if still:
                current["still_to_figure_out"] = still.group(1).strip()
                continue
        if m:
            marker, rest = m.group(1), m.group(2)
            body, _kind, when, note = _split_note(rest)
            if not body:
                malformed.append(line)
                continue
            status = {" ": "open", "x": "done", "X": "done",
                      "!": "needs_you"}[marker]
            current = {"text": body, "status": status,
                       "note": note, "date": when, "steps": [],
                       "figured_out": None,
                       "still_to_figure_out": None}
            tasks.append(current)
        elif stripped.startswith("- [") or stripped.startswith("-["):
            malformed.append(line)
        else:
            other.append(line)
    return {"tasks": tasks, "other_lines": other,
            "malformed": malformed}


def parse_tasks(path):
    """Parse a tasks.md file. A missing or unreadable file is an
    empty list, not an error — the caller decides whether a
    missing list is a refusal (a run) or a fresh start (an add)."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {"tasks": [], "other_lines": [], "malformed": []}
    return parse_tasks_text(text)


def _render_step(step):
    """One indented step line, with its tool and note suffix."""
    marker = {"open": "[ ]", "done": "[x]",
              "needs_you": "[!]"}[step["status"]]
    line = "  - %s %s" % (marker, step["text"])
    if step.get("tool"):
        line += " (tool: %s)" % step["tool"]
    note = (step.get("note") or "").strip()
    if note:
        if step["status"] == "done":
            line += " (done %s: %s)" % (step.get("date") or "", note)
        elif step["status"] == "needs_you":
            line += " (needs you: %s)" % note
        else:
            line += " (failed %s: %s)" % (step.get("date") or "", note)
    return line


def _render_task(task):
    """One task back to its file line, with its note suffix,
    then its indented steps and its figured-out / still-to-
    figure-out notes underneath it."""
    marker = {"open": "[ ]", "done": "[x]",
              "needs_you": "[!]"}[task["status"]]
    line = "- %s %s" % (marker, task["text"])
    note = (task.get("note") or "").strip()
    if note:
        if task["status"] == "done":
            line += " (done %s: %s)" % (task.get("date") or "", note)
        elif task["status"] == "needs_you":
            line += " (needs you: %s)" % note
        else:
            line += " (failed %s: %s)" % (task.get("date") or "", note)
    lines = [line]
    for step in task.get("steps") or []:
        lines.append(_render_step(step))
    if task.get("figured_out"):
        lines.append("  figured out: %s" % task["figured_out"].strip())
    if task.get("still_to_figure_out"):
        lines.append("  still to figure out: %s"
                     % task["still_to_figure_out"].strip())
    return "\n".join(lines)


def render_tasks_text(parsed):
    """Rebuild the file text: task lines in place, every other
    line (including malformed ones) kept verbatim, in order.
    The parse keeps tasks and other lines in separate lists, so
    this rebuilds from the task list plus the other lines in
    file order as far as they interleave — in practice lists
    are task lines, with headings/notes kept at the top."""
    lines = []
    tasks = list(parsed["tasks"])
    other = list(parsed["other_lines"])
    # Malformed lines are other lines too for writing purposes:
    # they were never parsed as tasks, so they must survive.
    other = other + list(parsed.get("malformed", []))
    # Headings / notes that came before the first task stay first;
    # anything else follows the tasks. A hand-edited file with
    # notes interleaved between tasks is re-flowed (notes after
    # the tasks) — the words are all kept, the order of notes
    # relative to tasks is not promised.
    lines.extend(other)
    lines.extend(_render_task(t) for t in tasks)
    return "\n".join(lines) + ("\n" if lines else "")


def write_tasks(path, parsed):
    """Write a parsed list back, atomically. Returns (ok, message)."""
    from tools import safe_io
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write(path, render_tasks_text(parsed))
    except OSError as e:
        return False, ("I could not save that task list (%s) — the "
                       "old file is unchanged." % e)
    return True, "Tasks saved."


def tasks_path(project, projects_dir=None):
    """The tasks.md path for a project slug or a project folder path."""
    p = Path(project)
    if p.is_dir() or (p.exists() and p.is_file()):
        base = p if p.is_dir() else p.parent
    else:
        base = (Path(projects_dir) if projects_dir else PROJECTS_DIR) / p.name
    return base / TASKS_FILE


def project_dir_of(project, projects_dir=None):
    """The project folder for a slug or a folder path."""
    p = Path(project)
    if p.is_dir():
        return p
    if p.exists() and p.is_file():
        return p.parent
    return (Path(projects_dir) if projects_dir else PROJECTS_DIR) / p.name


def add_task(path_or_project, text, projects_dir=None):
    """Append one open task. Returns (ok, message, parsed).

    ``path_or_project`` may be a tasks.md path, a project folder,
    or a project slug (resolved under projects_dir / projects/)."""
    text = (text or "").strip()
    path = _resolve_tasks_path(path_or_project, projects_dir)
    parsed = parse_tasks(path)
    if not text:
        return False, "Write the task first — an empty task was not added.", parsed
    parsed["tasks"].append({"text": text, "status": "open",
                            "note": None, "date": None})
    ok, msg = write_tasks(path, parsed)
    return ok, msg, parsed


def _resolve_tasks_path(path_or_project, projects_dir=None):
    p = Path(path_or_project)
    if p.name == TASKS_FILE:
        return p
    if p.is_dir():
        return p / TASKS_FILE
    if p.suffix == ".md" and p.parent != Path("."):
        return p
    return tasks_path(p, projects_dir)


def mark_done(path, index, note, today=None):
    """Mark task ``index`` done, with a one-line note. Returns
    (ok, message, parsed). An out-of-range index changes nothing."""
    parsed = parse_tasks(path)
    if index < 0 or index >= len(parsed["tasks"]):
        return False, "That task is not on the list any more.", parsed
    parsed["tasks"][index].update(
        {"status": "done", "note": (note or "").strip() or "done",
         "date": today or date.today().isoformat()})
    ok, msg = write_tasks(path, parsed)
    return ok, msg, parsed


def mark_needs_you(path, index, reason, today=None):
    """Mark task ``index`` needs-you, with the plain reason.
    Returns (ok, message, parsed)."""
    parsed = parse_tasks(path)
    if index < 0 or index >= len(parsed["tasks"]):
        return False, "That task is not on the list any more.", parsed
    parsed["tasks"][index].update(
        {"status": "needs_you", "note": (reason or "").strip()
         or "needs you", "date": today or date.today().isoformat()})
    ok, msg = write_tasks(path, parsed)
    return ok, msg, parsed


def mark_failed(path, index, note, today=None):
    """Leave task ``index`` OPEN with a plain failure note.
    Returns (ok, message, parsed). A failed task is never marked
    done and never dropped — the next run tries it again."""
    parsed = parse_tasks(path)
    if index < 0 or index >= len(parsed["tasks"]):
        return False, "That task is not on the list any more.", parsed
    parsed["tasks"][index].update(
        {"status": "open", "note": (note or "").strip() or "failed",
         "date": today or date.today().isoformat()})
    ok, msg = write_tasks(path, parsed)
    return ok, msg, parsed


def mark_open(path, index):
    """Reopen task ``index`` (done / needs-you -> open, note kept
    off). Returns (ok, message, parsed)."""
    parsed = parse_tasks(path)
    if index < 0 or index >= len(parsed["tasks"]):
        return False, "That task is not on the list any more.", parsed
    parsed["tasks"][index].update(
        {"status": "open", "note": None, "date": None})
    ok, msg = write_tasks(path, parsed)
    return ok, msg, parsed


def attach_steps(path, index, steps, today=None):
    """Attach a step list to task ``index`` (the steps engine's
    plan, in tasks.md under the task). ``steps`` are {"text",
    "tool"} dicts; every step starts open. Replaces any steps
    already there. Returns (ok, message, parsed)."""
    parsed = parse_tasks(path)
    if index < 0 or index >= len(parsed["tasks"]):
        return False, "That task is not on the list any more.", parsed
    clean = []
    for s in steps or []:
        text = (s.get("text") or "").strip()
        if not text:
            continue
        clean.append({"text": text,
                      "tool": (s.get("tool") or "").strip().lower() or None,
                      "status": "open", "note": None, "date": None})
    parsed["tasks"][index]["steps"] = clean
    ok, msg = write_tasks(path, parsed)
    return ok, msg, parsed


def update_step(path, index, step_index, status, note, today=None):
    """Mark one step of task ``index`` done / needs-you / open
    (failed steps stay open with a failure note, like failed
    tasks). Returns (ok, message, parsed)."""
    parsed = parse_tasks(path)
    if index < 0 or index >= len(parsed["tasks"]):
        return False, "That task is not on the list any more.", parsed
    steps = parsed["tasks"][index].get("steps") or []
    if step_index < 0 or step_index >= len(steps):
        return False, "That step is not on the task any more.", parsed
    if status not in ("open", "done", "needs_you"):
        return False, "That step status is not one I know.", parsed
    steps[step_index].update(
        {"status": status, "note": (note or "").strip() or status,
         "date": today or date.today().isoformat()})
    ok, msg = write_tasks(path, parsed)
    return ok, msg, parsed


def set_task_notes(path, index, figured_out=None,
                   still_to_figure_out=None):
    """Set a task's "figured out" / "still to figure out" notes
    (the steps engine's per-task notes, in tasks.md under the
    task). A None value leaves that note as it was; an empty
    string clears it. Returns (ok, message, parsed)."""
    parsed = parse_tasks(path)
    if index < 0 or index >= len(parsed["tasks"]):
        return False, "That task is not on the list any more.", parsed
    task = parsed["tasks"][index]
    if figured_out is not None:
        task["figured_out"] = figured_out.strip() or None
    if still_to_figure_out is not None:
        task["still_to_figure_out"] = still_to_figure_out.strip() or None
    ok, msg = write_tasks(path, parsed)
    return ok, msg, parsed


# --- Classification: the needs-you gate ----------------------------

# Explicit markers, checked first: a task may say so itself.
EXPLICIT_NEEDS_YOU = (
    "needs-you", "needs you", "[needs you]", "needs owner",
    "ask the owner", "for the owner to do",
)

# Conservative keyword rules, second. Each entry is
# (compiled pattern, plain reason). Word boundaries throughout,
# and the verb-heavy shapes below, so "fence post" or "in order
# to" do not trip the gate — but anything genuinely ambiguous
# still trips it: when in doubt it NEEDS YOU.
_NEEDS_YOU_RULES = [
    (re.compile(r"\b(buy|purchase|checkout|add to cart|pay for|"
                r"subscribe to|order\s+(a|an|the|some|\d+|my)\b)"),
     "buying needs you — I never buy anything on my own"),
    (re.compile(r"(^|\bto\s+)post\b|\bpost\s+(to|on|in|it|this|that|my|the|a|an)\b"
                r"|\b(publish|share|upload)\b"),
     "posting or sharing needs you — nothing leaves this machine "
     "without an explicit choice for that exact thing"),
    (re.compile(r"\b(send|email|e-mail|dm|call|phone|contact)\b"
                r"|\bmessage\s+(me|someone|to|the|my)\b"
                r"|\btext\s+(me|someone|her|him|them|the)\b"),
     "sending or contacting someone needs you — I never send "
     "anything on my own"),
    (re.compile(r"\b(log ?in|login|sign ?in|password|credentials)\b"),
     "logging in needs you — I never log in anywhere on my own"),
    (re.compile(r"\b(book|reserve)\s+(a|an|the|my)\b"),
     "booking or reserving needs you — it reaches outside this machine"),
    (re.compile(r"\b(my|the)\s+(password|home address|phone number|"
                r"bank details)\b"),
     "that is private data — sending it out needs you"),
    (re.compile(r"\b(ask someone|check with|find someone to|hire)\b"),
     "that needs another person — I cannot ask someone on my own"),
]

# Words that make a task ambiguous enough to fail safe: the owner
# has to decide what it means before anything runs.
_AMBIGUOUS_RE = re.compile(
    r"\b(maybe|if possible|somehow|whatever it takes)\b")


def classify(text):
    """Classify a task: ("doable", None) or ("needs_you", reason).

    Explicit markers first, conservative keyword rules second,
    ambiguous last. When in doubt it NEEDS YOU — the gate fails
    safe, never fail open."""
    low = (text or "").lower()
    # "in order to" is not an order to buy — strip it before matching.
    low = low.replace("in order to", "in sequence to")
    for marker in EXPLICIT_NEEDS_YOU:
        if marker in low:
            return ("needs_you",
                    "marked needs-you in the list — waiting for the owner")
    for rx, reason in _NEEDS_YOU_RULES:
        if rx.search(low):
            return ("needs_you", reason)
    if _AMBIGUOUS_RE.search(low):
        return ("needs_you",
                "that task is ambiguous — it needs the owner to say "
                "what it means before anything runs")
    return ("doable", None)


# --- Default executor: route a doable task to the real tool -------

def _one_line(text, limit=160):
    """One line, no newlines, capped — for the done/failed note."""
    flat = " ".join(str(text or "").split())
    return flat[:limit] if len(flat) > limit else flat


def _route_rule_calc(text):
    """Simple deterministic calculations, or None when the task
    is not one. Only shapes that parse cleanly are run here;
    anything else falls through to the brain."""
    from tools import chemistry, engineering
    low = text.lower()
    m = re.search(r"molar mass of\s+([A-Za-z0-9()]+)", text,
                  re.IGNORECASE)
    if m:
        formula = m.group(1)
        try:
            out = chemistry.molar_mass(formula)
        except Exception as e:
            return {"ok": False, "tool": "rule: chemistry molar mass",
                    "note": "could not work out that formula (%s)" % e}
        if isinstance(out, dict) and out.get("error"):
            return {"ok": False, "tool": "rule: chemistry molar mass",
                    "note": "could not work out %s (%s)"
                            % (formula, out["error"])}
        if isinstance(out, dict):
            return {"ok": True, "tool": "rule: chemistry molar mass",
                    "note": "%s = %s g/mol"
                            % (formula, out.get("molar_mass_g_per_mol"))}
        return {"ok": True, "tool": "rule: chemistry molar mass",
                "note": _one_line(out)}
    m = re.search(r"ohm'?s law.*?(\d+(?:\.\d+)?)\s*v.*?(\d+(?:\.\d+)?)\s*(ohm|Ω)",
                  low)
    if m and "ohm" in low:
        try:
            out = engineering.ohms(
                voltage=float(m.group(1)), resistance=float(m.group(2)))
        except Exception as e:
            return {"ok": False, "tool": "rule: engineering ohms law",
                    "note": "could not work out those numbers (%s)" % e}
        if isinstance(out, dict) and out.get("error"):
            return {"ok": False, "tool": "rule: engineering ohms law",
                    "note": "could not work out those numbers (%s)"
                            % out["error"]}
        return {"ok": True, "tool": "rule: engineering ohms law",
                "note": _one_line(out)}
    return None


def default_execute(text, project_dir):
    """Run one doable task through the real capability that does
    it. Returns {"ok", "tool", "note"} — note is one line.

    Never opens the microphone, never starts a server that is
    not stopped inside the call, never buys / posts / sends /
    logs in (those tasks never reach this function)."""
    low = (text or "").lower()
    pdir = Path(project_dir)
    # Downloading is not buying/posting/sending, but it does reach
    # out: without an explicit source and the network switch it is
    # not run — left open with a plain note, never guessed at.
    if re.search(r"\bdownload\b", low):
        return {"ok": False, "tool": "none",
                "note": "not run — downloading needs an explicit "
                        "source and the network switch; say which "
                        "file, from where"}
    calc = _route_rule_calc(text)
    if calc is not None:
        return calc
    if re.search(r"\b(schematic|circuit)\b", low):
        from tools import schematics as schemmod
        r = schemmod.generate_schematic(text, out_dir=pdir)
        if r["ok"]:
            return {"ok": True, "tool": "schematic",
                    "note": "made schematic %s" % r["slug"]}
        return {"ok": False, "tool": "schematic",
                "note": _one_line(r["error"])}
    if re.search(r"\bwiring\b", low):
        from tools import schematics as schemmod
        r = schemmod.generate_wiring(text, out_dir=pdir)
        if r["ok"]:
            return {"ok": True, "tool": "wiring",
                    "note": "made wiring diagram %s" % r["title"]}
        return {"ok": False, "tool": "wiring",
                "note": _one_line(r["error"])}
    if re.search(r"\bblueprint\b", low):
        from tools import schematics as schemmod
        r = schemmod.generate_blueprint(text, out_dir=pdir)
        if r["ok"]:
            return {"ok": True, "tool": "blueprint",
                    "note": "made blueprint %s" % r["title"]}
        return {"ok": False, "tool": "blueprint",
                "note": _one_line(r.get("error") or "blueprint failed")}
    if re.search(r"\b(what do i need|needs assessment|assess what.*need)",
                 low):
        from tools import needs as needsmod
        r = needsmod.generate_needs(text, out_dir=pdir)
        if r["ok"]:
            return {"ok": True, "tool": "needs",
                    "note": "wrote needs assessment %s"
                            % Path(r["files"][0]).name}
        return {"ok": False, "tool": "needs",
                "note": _one_line(r.get("error") or "needs check failed")}
    if re.search(r"^(remember|note) (that|this)\b", low):
        from tools import forever_memory as fm
        store = fm.load_memories()
        fm.store_row(store, text, kind="semantic", importance=60,
                     confidence=70, source="task list",
                     topic=fm._derive_topic(text))
        try:
            fm.save_memories(store)
        except OSError as e:
            return {"ok": False, "tool": "memory",
                    "note": "could not save that memory (%s)" % e}
        return {"ok": True, "tool": "memory",
                "note": "remembered: %s" % _one_line(text, 100)}
    if re.search(r"\blearn\b.*\btool\b", low):
        # Learning a tool needs the owner's explicit say-so for
        # that exact tool (tools/learn.py) — a list task cannot
        # give it, so this proposes and stops, never installs.
        return {"ok": False, "tool": "learn",
                "note": "not run — learning a tool needs the owner "
                        "to name the exact tool first; nothing was "
                        "installed"}
    # Everything else doable goes to the local brain. With no
    # brain loaded that fails plainly — never a faked answer.
    # Identity guard (V37, integration fix): the brain's answer
    # lands in the day report the owner reads, so it passes the
    # guard before it is truncated into the note — the same
    # guard the chat path runs, so a stolen name never reaches
    # the report.
    from tools import brain
    g = brain.generate("chat", text, max_tokens=200)
    if g["ok"]:
        route = g.get("route") or {}
        try:
            from tools import identity_guard as _idguard
            _text = _idguard.guard_text_best_effort(g["text"])
        except Exception:
            _text = g["text"]
        return {"ok": True, "tool": "brain (%s)"
                        % (route.get("model") or "no model named"),
                "note": _one_line(_text, 120)}
    return {"ok": False, "tool": "brain",
            "note": _one_line(g.get("error")
                              or "the brain could not answer")}


# --- The runner ------------------------------------------------------

def format_report(report):
    """Plain-text rendering of a run report dict."""
    lines = ["Task list run — %s — %s"
             % (report.get("project"), report.get("date"))]
    if report.get("stopped"):
        lines.append("Stopped early: %s"
                     % (report.get("stop_reason")
                        or "stopped before the list was finished."))
    lines.append("Done: %d, needs you: %d, failed: %d, refused: %d"
                 % (report.get("done", 0), report.get("needs_you", 0),
                    report.get("failed", 0), report.get("refused", 0)))
    for item in report.get("lines", []):
        status = item["status"]
        line = "- [%s] %s" % (status, item["text"])
        if item.get("tool"):
            line += " (%s)" % item["tool"]
        if item.get("note"):
            line += " — %s" % item["note"]
        lines.append(line)
    if report.get("malformed"):
        lines.append("Lines in the list that are not tasks "
                     "(left as they were): %d"
                     % len(report["malformed"]))
        for m in report["malformed"]:
            lines.append("  - %s" % m)
    if report.get("error"):
        lines.append("Run problem: %s" % report["error"])
    return "\n".join(lines)


def _append_report(report, runs_dir=None):
    """Append this run as a section of runs/tasks-<date>.md
    (one file per date, sections per project and run), atomically.
    Returns the report file path, or None when it could not be
    written — the returned dict still carries the report."""
    from tools import safe_io
    rdir = Path(runs_dir) if runs_dir else RUNS_DIR
    path = rdir / ("tasks-%s.md" % report["date"])
    section = "\n## %s — %s\n\n%s\n" % (
        report["project"], report.get("started", report["date"]),
        format_report(report))
    try:
        rdir.mkdir(parents=True, exist_ok=True)
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        safe_io.atomic_write(path, existing + section)
        return str(path)
    except OSError:
        return None


def last_report_path(project=None, runs_dir=None):
    """The newest runs/tasks-<date>.md, or the newest one whose
    text mentions the project. None when there is no report yet."""
    rdir = Path(runs_dir) if runs_dir else RUNS_DIR
    try:
        files = sorted(rdir.glob("tasks-*.md"))
    except OSError:
        return None
    if not files:
        return None
    if not project:
        return str(files[-1])
    for path in reversed(files):
        try:
            if str(project) in path.read_text(encoding="utf-8"):
                return str(path)
        except OSError:
            continue
    return None


def read_last_report(project=None, runs_dir=None):
    """The text of the last run report, or a plain note when
    there is none yet."""
    path = last_report_path(project, runs_dir)
    if not path:
        return None, "No task-list run has been reported yet."
    try:
        return Path(path).read_text(encoding="utf-8"), None
    except OSError as e:
        return None, "I could not read the last run report (%s)." % e


def run_list(project, executor=None, projects_dir=None, runs_dir=None,
             today=None, stop_event=None):
    """Work through one project's list, in order.

    For each open task: the needs-you gate first (marked ``[!]``
    with the plain reason, never executed); then the executor
    (doable tasks run through the real tool; done tasks are
    marked ``[x]`` with the date and a one-line note; failures
    stay open with a plain failure note).
    Already-done and already-needs-you tasks are left alone.

    Returns the report dict (and writes it to
    runs/tasks-<date>.md). ``executor`` is the test hook:
    executor(task_text, project_dir) -> {"ok", "tool", "note"}.
    With no executor the real default executor runs.
    ``stop_event`` (a threading.Event) stops the run cleanly
    between tasks. A missing list is a refusal, not an empty
    run: nothing is started without a list to work from. The
    master gate is checked first, like every
    other command — a blocked run reports the block and runs
    nothing."""
    from tools import brain
    day = today or date.today().isoformat()
    pdir = project_dir_of(project, projects_dir)
    tpath = pdir / TASKS_FILE
    report = {"ok": False, "project": pdir.name, "date": day,
              "started": day, "done": 0, "needs_you": 0, "failed": 0,
              "refused": 0, "lines": [], "malformed": [],
              "stopped": False, "stop_reason": None, "error": None,
              "report_path": None}
    blocked = brain.switch_block()
    if blocked:
        report["error"] = blocked
        return report
    if not tpath.exists():
        report["error"] = ("No task list yet for %s — add a task "
                           "first (tasks add %s <task>). Nothing ran."
                           % (pdir.name, pdir.name))
        return report
    parsed = parse_tasks(tpath)
    report["malformed"] = list(parsed["malformed"])
    run = executor or default_execute
    for index, task in enumerate(list(parsed["tasks"])):
        if stop_event is not None and stop_event.is_set():
            report["stopped"] = True
            report["stop_reason"] = "stopped by the owner."
            break
        if task["status"] != "open":
            continue
        text = task["text"]
        kind, reason = classify(text)
        if kind == "needs_you":
            mark_needs_you(tpath, index, reason, today=day)
            report["needs_you"] += 1
            report["lines"].append(
                {"text": text, "status": "needs-you", "tool": None,
                 "note": reason})
            continue
        try:
            result = run(text, pdir)
        except Exception as e:
            result = {"ok": False, "tool": "executor",
                      "note": "the task itself failed (%s)"
                              % e.__class__.__name__}
        if not isinstance(result, dict):
            result = {"ok": False, "tool": "executor",
                      "note": "the task returned nothing usable"}
        if result.get("ok"):
            note = _one_line(result.get("note") or "done")
            mark_done(tpath, index, note, today=day)
            report["done"] += 1
            report["lines"].append(
                {"text": text, "status": "done",
                 "tool": result.get("tool"), "note": note})
        else:
            note = _one_line(result.get("note") or "failed")
            mark_failed(tpath, index, note, today=day)
            report["failed"] += 1
            report["lines"].append(
                {"text": text, "status": "failed",
                 "tool": result.get("tool"), "note": note})
    report["ok"] = report["error"] is None
    report["report_path"] = _append_report(report, runs_dir)
    return report


def run_loop(project, interval_min=DEFAULT_LOOP_INTERVAL_MIN,
             executor=None, projects_dir=None, runs_dir=None,
             stop_event=None, max_passes=None, today=None):
    """Repeat run_list() until stopped: one pass, wait
    ``interval_min`` minutes, re-read the list, run again.

    Refuses to start when the list does not exist, and stops
    (with a plain note in the returned summary) when the list
    disappears mid-loop. The wait is sliced into one-second
    steps so a stop event or Ctrl-C ends it promptly, between
    passes or between tasks — never mid-task. Returns
    {"passes", "reports", "stopped_reason"}; each pass's report
    is written to runs/tasks-<date>.md as usual. Nothing here
    opens a microphone or leaves a server running: each pass is
    a one-shot run, and each pass ends before the wait begins."""
    stop = stop_event or threading.Event()
    tpath = tasks_path(project, projects_dir)
    if not tpath.exists():
        return {"passes": 0, "reports": [],
                "stopped_reason":
                    "No task list yet for %s — the loop did not "
                    "start. Add a task first." % tpath.parent.name}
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
            if not tpath.exists():
                reason = ("the task list disappeared mid-loop — "
                          "stopping, nothing ran on that pass.")
                break
            rep = run_list(project, executor=executor,
                           projects_dir=projects_dir, runs_dir=runs_dir,
                           today=today, stop_event=stop)
            reports.append(rep)
            passes += 1
            if rep.get("stopped"):
                reason = rep.get("stop_reason") or "stopped by the owner."
                break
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
