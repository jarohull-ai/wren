"""Routine packs for Wren PC (Stage 4 S2).

A routine pack is DATA, not machinery: a named checklist the
owner can edit, started with one tap, never auto-added. Five
packs ship as templates under self/routine_packs/ (plain JSON
files the owner can edit in any text editor):

- morning routine — the day, started right;
- close-the-shop — the day, closed properly;
- travel pack — what to take, what to check, before going;
- weekly shop — what has run out, what to buy;
- end-of-month business close — the month's money, closed
  with the ledger (Stage 4 S2) and the desk.

Starting a pack opens a dated run (self/routine_runs/) with
every step open, in order — it does NOT run anything by
itself. A step may name a Wren command it maps to (the
morning briefing, a backup, the ledger month summary); that
command runs only when the owner taps it, never on start.
A pack never auto-adds, never auto-starts, and never caps
how often it runs (Bunny, Nov 12 ~05:56 — no caps at all,
Wren and the owner decide for themselves when enough is
enough). An owner edit to a pack file sticks: the next start
uses the edited pack, and ensure_default_packs() never
overwrites an existing file.

Stdlib only. Never raises for a missing or corrupt pack —
a pack that cannot be read is reported plainly, not crashed.
"""

import json
import re
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PACKS_DIR = BASE / "self" / "routine_packs"
RUNS_DIR = BASE / "self" / "routine_runs"

DEFAULT_PACKS = {
    "morning-routine": {
        "name": "Morning routine",
        "description": "The day, started right.",
        "steps": [
            {"text": "Read the morning briefing",
             "command": "briefing brief"},
            {"text": "Check today's deadlines and meetings"},
            {"text": "Check overdue invoices on the desk"},
            {"text": "Review open loops — anything promised today?"},
            {"text": "Check the prep pack for anything due in the next 30 minutes"},
            {"text": "Look at today's calendar"},
        ],
    },
    "close-the-shop": {
        "name": "Close the shop",
        "description": "The day, closed properly.",
        "steps": [
            {"text": "Check the day's receipts on the desk"},
            {"text": "Record any money received today"},
            {"text": "Check open loops — anything promised today that is still open?"},
            {"text": "Close the day's open tasks, or carry them to tomorrow"},
            {"text": "Write tomorrow's first three tasks"},
            {"text": "Run a backup", "command": "manual-backup export"},
        ],
    },
    "travel-pack": {
        "name": "Travel pack",
        "description": "What to take, what to check, before going.",
        "steps": [
            {"text": "Pack: charger and cables"},
            {"text": "Pack: ID, money, and any tickets"},
            {"text": "Pack: medicines, if any"},
            {"text": "Pack: headphones and laptop"},
            {"text": "Check the route and the weather"},
            {"text": "Check the bookings — times, places, confirmations"},
            {"text": "Tell someone where you are going and when you will be back"},
            {"text": "Charge everything"},
        ],
    },
    "weekly-shop": {
        "name": "Weekly shop",
        "description": "What has run out, what to buy.",
        "steps": [
            {"text": "Check what has run out in the kitchen"},
            {"text": "Check the fridge and the cupboards"},
            {"text": "Make the list"},
            {"text": "Check the budget for the week"},
            {"text": "Go, or order it in"},
        ],
    },
    "end-of-month-business-close": {
        "name": "End-of-month business close",
        "description": "The month's money, closed with the ledger and the desk.",
        "steps": [
            {"text": "Run the month summary", "command": "ledger month"},
            {"text": "Check open invoices on the desk — what is still owed?"},
            {"text": "Chase overdue invoices (draft only, never sent without a yes)"},
            {"text": "Check the tax estimate for the month"},
            {"text": "File the month statement", "command": "ledger export"},
            {"text": "Back up the desk and the ledger", "command": "manual-backup export"},
        ],
    },
}


def slugify(name):
    """A pack name as a safe file slug."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower())
    return slug.strip("-")


def _packs_dir(base=None):
    return Path(base) / "self" / "routine_packs" if base else PACKS_DIR


def _runs_dir(base=None):
    return Path(base) / "self" / "routine_runs" if base else RUNS_DIR


def ensure_default_packs(base=None):
    """Write the five default pack templates if they are
    missing. An existing pack file is NEVER overwritten —
    the owner's edits stick. Returns the list of slugs now
    present."""
    d = _packs_dir(base)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []
    present = []
    for slug, pack in DEFAULT_PACKS.items():
        path = d / ("%s.json" % slug)
        if not path.exists():
            try:
                path.write_text(json.dumps(pack, indent=2),
                                encoding="utf-8")
            except OSError:
                continue
        present.append(slug)
    return present


def list_packs(base=None):
    """Every pack template, oldest first: {"slug", "name",
    "description", "steps"} each. Unreadable files are
    skipped, never a crash."""
    d = _packs_dir(base)
    try:
        files = sorted(d.glob("*.json"))
    except OSError:
        return []
    rows = []
    for path in files:
        pack = load_pack(path.stem, base=base)
        if pack is None:
            continue
        rows.append({"slug": path.stem,
                     "name": pack.get("name") or path.stem,
                     "description": pack.get("description") or "",
                     "steps": len(pack.get("steps") or [])})
    return rows


def load_pack(name, base=None):
    """Load one pack by name or slug. Returns the dict, or
    None when there is no such pack or it cannot be read."""
    slug = slugify(name)
    if not slug:
        return None
    path = _packs_dir(base) / ("%s.json" % slug)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError,
            UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or not data.get("steps"):
        return None
    return data


def render_pack(pack):
    """A pack as plain text the owner can read: name,
    description, and every step in order, with the command
    a step maps to when it has one."""
    if not isinstance(pack, dict):
        return "There is no such pack."
    lines = ["Pack: %s" % (pack.get("name") or "?")]
    if pack.get("description"):
        lines.append(pack["description"])
    steps = pack.get("steps") or []
    lines.append("Steps (%d):" % len(steps))
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        line = "  %d. %s" % (i + 1, step.get("text") or "?")
        if step.get("command"):
            line += "  (Wren can do this: %s)" % step["command"]
        lines.append(line)
    return "\n".join(lines)


def start_pack(name, base=None, now=None):
    """Start a pack: open a dated run with every step open,
    in order. Nothing runs by itself — the run is a
    checklist, and a step's command runs only when the owner
    taps it. Returns (ok, run-or-message)."""
    pack = load_pack(name, base=base)
    if pack is None:
        return False, "There is no routine pack called %r." % name
    stamp = (now or datetime.now()).strftime("%Y-%m-%d-%H%M")
    slug = slugify(pack.get("name") or name)
    run_id = "%s-%s" % (slug, stamp)
    run = {"id": run_id, "pack": slug,
           "name": pack.get("name") or slug,
           "started": stamp,
           "steps": [{"text": (s.get("text") or "?") if isinstance(s, dict) else "?",
                      "command": s.get("command") if isinstance(s, dict) else None,
                      "status": "open", "note": ""}
                     for s in (pack.get("steps") or [])]}
    d = _runs_dir(base)
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / ("%s.json" % run_id)).write_text(
            json.dumps(run, indent=2), encoding="utf-8")
    except OSError as e:
        return False, ("I could not start that pack (%s) — "
                       "nothing was written." % e)
    return True, run


def _run_path(run_id, base=None):
    return _runs_dir(base) / ("%s.json" % slugify(run_id))


def load_run(run_id, base=None):
    """Load one run by id. Returns the dict, or None."""
    try:
        data = json.loads(_run_path(run_id, base).read_text(
            encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError,
            UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _save_run(run, base=None):
    try:
        _run_path(run.get("id", ""), base).write_text(
            json.dumps(run, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


def mark_step(run_id, index, status, note="", base=None):
    """Mark one step of a run done / skipped / open. Status
    is one of "done", "skipped", "open" — anything else is
    refused plainly. Returns (ok, message)."""
    if status not in ("done", "skipped", "open"):
        return False, "A step is done, skipped, or open — nothing else."
    run = load_run(run_id, base=base)
    if run is None:
        return False, "There is no run called %r." % run_id
    steps = run.get("steps") or []
    if index < 0 or index >= len(steps):
        return False, ("That run has %d steps — step %d is past the end."
                       % (len(steps), index + 1))
    steps[index]["status"] = status
    steps[index]["note"] = str(note or "")[:200]
    if not _save_run(run, base=base):
        return False, "I could not save that step — it is still open."
    return True, "Step %d is now %s." % (index + 1, status)


def render_run(run):
    """A run as plain text: the pack, the date it started,
    and every step with its state."""
    if not isinstance(run, dict):
        return "There is no such run."
    done = sum(1 for s in run.get("steps") or []
               if s.get("status") == "done")
    total = len(run.get("steps") or [])
    lines = ["Run: %s (%s) — %d of %d steps done"
             % (run.get("name") or "?", run.get("started") or "?",
                done, total)]
    for i, step in enumerate(run.get("steps") or []):
        mark = {"done": "[x]", "skipped": "[-]",
                "open": "[ ]"}.get(step.get("status"), "[ ]")
        line = "  %s %d. %s" % (mark, i + 1, step.get("text") or "?")
        if step.get("note"):
            line += " (%s)" % step["note"]
        lines.append(line)
    return "\n".join(lines)


def list_runs(base=None):
    """Every run, newest first: {"id", "pack", "name",
    "started", "done", "total"} each."""
    d = _runs_dir(base)
    try:
        files = sorted(d.glob("*.json"), reverse=True)
    except OSError:
        return []
    rows = []
    for path in files:
        run = load_run(path.stem, base=base)
        if run is None:
            continue
        steps = run.get("steps") or []
        rows.append({"id": run.get("id") or path.stem,
                     "pack": run.get("pack") or "",
                     "name": run.get("name") or path.stem,
                     "started": run.get("started") or "",
                     "done": sum(1 for s in steps
                                 if s.get("status") == "done"),
                     "total": len(steps)})
    return rows
