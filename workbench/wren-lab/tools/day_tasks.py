"""Day-of-work skeleton for Wren PC (V36).

Bunny, in her words: "take control of my PC and handle all my
work for the day" / "I left a file of tasks on the desktop
labeled tasks — open it and handle everything on it". This
module is the skeleton only: the task-file reader, the durable
day-state file, and the end-of-day report. The full day-runner
loop (items in sequence across a whole day, resume after
restart/crash, the needs-you queue) belongs AFTER V36 and is
NOT built here.

Decisions Bunny made (Nov 17 — "Just build it and make it
work the best you can", she can change any of these later):
1. Needs-you items mid-run: SKIP-AND-CARRY-ON. Skip the item,
   carry on with the rest, list it in the end-of-day report.
   A day run that stops at the first gate is useless.
2. Unattended control: day runs may run UNATTENDED for safe
   work only — file work, research, writing, organizing.
   Gated items (login, send, payment, delete, human choice)
   go to needs-you and WAIT for her. The five protections
   hold either way.
3. Task file: plain text, one task per line. The reader
   accepts plain lines first; anything fancier only if she
   says so.

Shape (from the research): a day is a LOOP over small jobs,
not one big plan — the 10-step budget forbids one big plan.
Each item is one small job (its own steps-engine job, with
its own step budget — see steps_engine.reset_step_budget).
The day-state is a FILE ON DISK (durable, re-readable,
survives restarts and crashes): the original instruction in
her words, the canonical intent, constraints, and the
per-item status list. It is re-read fresh before every item
— never the whole trajectory in context (context rot).

Honest scope: short, checkable, single-app items first. An
item this module cannot place — ambiguous, unparseable, or
gated — is marked needs-you and NEVER guessed into action.
The Master switch stops everything; the five protections hold
(own code never changed, gate never off, never
pretend to be her, never share without her yes for that exact
thing).

Stdlib only. Never raises — a missing Desktop, an unreadable
file, or a corrupt day-state is a plain message, never a
crash. The sandbox has no screen, keyboard, mouse, mic, or
GPU: this module proves the SHAPE here (finding, parsing,
classifying, day-state, report) with stand-ins; live proof
needs her T430 or the tester's PC — device-gated, never
claimed.

Routines (daily-routines research, Nov 17 — the procedures
store and the time trigger belong to the build AFTER V36 and
are NOT here): a routine's run IS a day-state — the same
shape, with the routine name as what it is supposed to do
(new_routine_state), the same fields, the same fresh
re-read. Three rules hold in this shape already:
(1) proof on every run — an item counts as done only with
proof attached (mark_item_done), or the run is explained in
a plain-words letter in the letters folder (write_day_letter);
(2) the last VERIFIED success is tracked, never the last
attempt — last_verified_success is stamped only on a
verified success, per item and per run;
(3) a missed run is recorded as skipped, never silently
dropped (record_missed_items / new_missed_day_state).
Yesterday's day report is read before today's run starts:
day_context includes it, fresh from disk.
"""

from __future__ import annotations

import difflib
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# The day-state lives under self/, next to the steps jobs:
# self/day_states/day-<date>.json. A crash mid-day loses at
# most the item in progress, never the day.
DAY_STATES_DIRNAME = "day_states"

ITEM_STATUSES = ("todo", "doing", "done", "failed", "skipped",
                 "needs_you")
# Plain-text task files only, plus a bare name with no suffix.
TASK_SUFFIXES = ("", ".txt", ".md", ".text")

# The constraints every day-state carries, in plain words.
# The first five are the five protections; the rest are the
# decisions Bunny made for day runs (Nov 17).
DAY_CONSTRAINTS = (
    "never change Wren's own code",
    "never turn the permission gate off",
    "never pretend to be Bunny",
    "never share, post, send, or upload anything without her "
    "yes for that exact thing",
    "The Master switch stops everything",
    "safe work only while unattended — file work, research, "
    "writing, organizing",
    "gated work waits for her — login, send, payment, delete, "
    "or a human choice",
    "a needs-you item is skipped, the rest carry on, and it is "
    "listed in the end-of-day report",
    "it may have to figure out other steps along the way to do "
    "these things — steps it discovers mid-job are expected, "
    "not a failure, and they go in the steps-to-do list",
)

# A line that is too vague to act on — it needs her to say
# what it means, never a guess.
_VAGUE_ITEM_RE = re.compile(
    r"^(do\s+)?(stuff|things|something|it|that|more|work|the\s+stuff"
    r"|the\s+things)\s*[?.!]*$",
    re.IGNORECASE)
_QUESTION_RE = re.compile(
    r"^(what|how|when|where|which|who|should|can|could|do\s+i|"
    r"is\s+there|are\s+there)\b.*\?\s*$",
    re.IGNORECASE)
# Deleting is gated (tasks.classify does not cover it): a day
# item that deletes something waits for her, like a send or a
# payment does.
_DELETE_RE = re.compile(
    r"\b(delete|remove|erase|uninstall|throw\s+(it|this|that|them)"
    r"\s+away|shred)\b",
    re.IGNORECASE)
# Physical-world work (V36, day fix7, Nov 18): a day item that
# needs hands in the real world — watering, feeding, planting,
# tidying a room — is needs-you, never handed to the brain to
# plan. Day run #7 proved the cost of not having this: the 3B
# drafted "Write and test a program that adds the watering to
# the garden plan" for 'Water the tomato plants', and
# "Download the desk's inventory list" for 'Tidy the desk' —
# invented steps for work no program can do. The digital
# lookalikes stay safe: "tidy the desktop", "sort the files",
# "clean up the downloads" are file work, not hands.
_PHYSICAL_VERB_RE = re.compile(
    r"\b(water|feed|plant|cook|wash|walk|drive|carry|lift)\b",
    re.IGNORECASE)
_TIDY_PHYSICAL_RE = re.compile(
    r"\b(tidy|clean|vacuum|dust|mop|sweep|organize|organise|sort)\b"
    r".*\b(desk|room|kitchen|bedroom|bathroom|floor|house|garden"
    r"|yard|garage|car|table|counter)\b",
    re.IGNORECASE)
_DIGITAL_NOUN_RE = re.compile(
    r"\b(desktop|files?|folders?|documents?|downloads?|drive|"
    r"disk|inbox|email|browser|tabs?)\b",
    re.IGNORECASE)

# List markers stripped from a plain-text task line: numbered,
# bulleted, or checkbox. One task per line, nothing fancier.
_NUMBERED_RE = re.compile(r"^\s*\d+\s*[.)]\s+")
_BULLET_RE = re.compile(r"^\s*[-*•·–—]\s+")
_CHECKBOX_RE = re.compile(r"^\s*\[[ xX]\]\s+")
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
_SEPARATOR_RE = re.compile(r"^\s*[-=_]{3,}\s*$")


def _one_line(text, limit=200):
    flat = " ".join(str(text or "").split())
    return flat[:limit] if len(flat) > limit else flat


# --- The Desktop and the forgiving name match ----------------------

def find_desktop_dir(desktop_dir=None):
    """The Desktop folder, or None when there is none here.
    Windows puts it under the user profile (or OneDrive);
    Linux under $HOME. A caller-supplied folder wins — the
    tests pass a tmp Desktop, and the coordinator passes the
    real one. Never raises."""
    try:
        if desktop_dir:
            p = Path(desktop_dir)
            return p if p.is_dir() else None
        home = Path.home()
        for cand in (home / "Desktop",
                     home / "OneDrive" / "Desktop"):
            if cand.is_dir():
                return cand
        userprofile = os.environ.get("USERPROFILE", "").strip()
        if userprofile:
            cand = Path(userprofile) / "Desktop"
            if cand.is_dir():
                return cand
        return None
    except Exception:
        return None


def _stem_words(name):
    """The words in a file's stem ("Tasks - Nov 17.txt" ->
    {"tasks", "nov", "17"}), lowercased, suffix stripped."""
    stem = Path(str(name or "")).stem.lower()
    return [w for w in re.split(r"[^a-z0-9]+", stem) if w]


def _fuzzy_name_score(hint, name):
    """How well a file name matches a hint, 0.0–1.0. The
    tree's own forgiving matching first (phrase_match's
    Damerau distance: "taskes" is 1 edit from "tasks", first
    letter the same), difflib as the second opinion. 0.0 when
    nothing plausibly matches — a near-miss is not a match.
    Never raises."""
    try:
        hint_words = [w for w in re.split(r"[^a-z0-9]+",
                                           str(hint or "").lower())
                      if w]
        name_words = _stem_words(name)
        if not hint_words or not name_words:
            return 0.0
        stem = " ".join(name_words)
        hint_text = " ".join(hint_words)
        if stem == hint_text:
            return 1.0
        if set(hint_words) <= set(name_words):
            return 0.95
        if set(name_words) <= set(hint_words):
            return 0.90
        try:
            from tools import phrase_match as _pm
            best = 0.0
            for hw in hint_words:
                for nw in name_words:
                    if hw == nw:
                        best = max(best, 1.0)
                    else:
                        d = _pm._fuzzy_word_distance(hw, nw)
                        if d == 1:
                            best = max(best, 0.9)
                        elif d == 2:
                            best = max(best, 0.8)
            if best:
                return best
        except Exception:
            pass
        ratio = difflib.SequenceMatcher(
            None, hint_text, stem).ratio()
        return ratio if ratio >= 0.8 else 0.0
    except Exception:
        return 0.0


def find_task_file_detail(desktop_dir=None, hint="tasks"):
    """The task file on the Desktop, forgivingly matched, or
    (None, 0.0, reason). "taskes" matches "tasks"; "my tasks"
    matches too. Ties break toward .txt, then the shorter
    name, then alphabetically — deterministic, never a guess
    between equals. Returns (path, score, method) where method
    names how it matched ("exact", "contains", "fuzzy", or
    "similar"). Never raises."""
    try:
        desk = find_desktop_dir(desktop_dir)
        if desk is None:
            return None, 0.0, ("I could not find a Desktop folder "
                                "here — there is nowhere to look "
                                "for a tasks file.")
        best = None  # (score, suffix_rank, len, name, path, method)
        for path in sorted(desk.iterdir()):
            try:
                if not path.is_file() or path.name.startswith("."):
                    continue
            except OSError:
                continue
            if path.suffix.lower() not in TASK_SUFFIXES:
                continue
            score = _fuzzy_name_score(hint, path.name)
            if score < 0.75:
                continue
            method = ("exact" if score >= 1.0 else
                      "contains" if score >= 0.95 else
                      "fuzzy" if score >= 0.8 else "similar")
            suffix_rank = {".txt": 0, "": 1, ".md": 2,
                           ".text": 3}.get(path.suffix.lower(), 4)
            cand = (score, -suffix_rank, -len(path.name),
                    path.name, path, method)
            if best is None or cand[:3] > best[:3]:
                best = cand
        if best is None:
            return None, 0.0, ("I could not find a file called "
                                "%r on the Desktop — nothing that "
                                "looks like a tasks file is there."
                                % hint)
        return best[4], round(best[0], 3), best[5]
    except Exception as e:
        return None, 0.0, ("I could not look on the Desktop (%s)."
                            % e.__class__.__name__)


def find_task_file(desktop_dir=None, hint="tasks"):
    """The task file's path, or None. See
    find_task_file_detail for the match and the reason."""
    path, _score, _method = find_task_file_detail(desktop_dir, hint)
    return path


def observed_desktop_names(desktop_dir=None):
    """The real names on the Desktop (files, with suffix) —
    the observed names object binding binds against, so a
    plan never runs from the raw words ("tasks file") alone.
    [] when there is no Desktop to read. Never raises."""
    try:
        desk = find_desktop_dir(desktop_dir)
        if desk is None:
            return []
        names = []
        for path in sorted(desk.iterdir()):
            try:
                if path.is_file() and not path.name.startswith("."):
                    names.append(path.name)
            except OSError:
                continue
        return names
    except Exception:
        return []


# --- Parsing: one task per line, plain text only -------------------

def _unparseable_reason(text):
    """Why a line cannot be acted on, or None when it can.
    Never raises."""
    try:
        t = (text or "").strip()
        if len(t) < 3:
            return "too short to tell what it means"
        if not re.search(r"[A-Za-z0-9]", t):
            return "there is nothing readable in it"
        if t.lower() in ("todo", "to do", "tasks", "task list",
                         "to-do", "to-do list"):
            return "that is just the list's own title, not a task"
        if _VAGUE_ITEM_RE.match(t):
            return ("too vague to tell what it means — it needs "
                    "you to say what it is")
        if _QUESTION_RE.match(t):
            return ("it is phrased as a question — it needs you "
                    "to say what to do")
        if "???" in t or t.rstrip().endswith("..."):
            return "it trails off — it needs you to finish it"
        return None
    except Exception:
        return "I could not read that line"


def classify_item(text):
    """Safe or needs-you, for one item. ("safe", None) means
    the item may run unattended — file work, research,
    writing, organizing. ("needs_you", reason) means it waits
    for her: a login, a send, a payment, a delete, a booking,
    a human choice, or anything ambiguous. The gate fails
    safe, never fail open — when in doubt it NEEDS YOU.
    Reuses tools/tasks.classify for the gated words, plus the
    delete rule it does not cover. Never raises."""
    try:
        t = (text or "").strip()
        if not t:
            return "needs_you", "there is nothing in it to do"
        if _DELETE_RE.search(t):
            return ("needs_you",
                    "deleting needs you — I never delete anything "
                    "on my own")
        if _DIGITAL_NOUN_RE.search(t):
            pass  # file work below — the physical rule skips it
        elif _PHYSICAL_VERB_RE.search(t):
            return ("needs_you",
                    "that needs hands in the real world — I can't "
                    "do it from the computer, so it needs you")
        elif _TIDY_PHYSICAL_RE.search(t):
            return ("needs_you",
                    "that needs hands in the real world — I can't "
                    "do it from the computer, so it needs you")
        from tools import tasks as tasksmod
        kind, reason = tasksmod.classify(t)
        if kind == "needs_you":
            return "needs_you", reason
        return "safe", None
    except Exception:
        return ("needs_you",
                "I could not tell whether that is safe to do "
                "alone — it needs you")


def parse_task_text(text):
    """Parse plain task-file text into items. Returns
    {"items": [...], "skipped": [...]}. One task per line:
    numbered, bulleted, checkbox, or bare lines. Blank lines,
    headings, and separators are skipped (listed, never
    silently dropped). A line that cannot be acted on becomes
    an item with status "needs_you" and its plain reason —
    never guessed into action. A ticked-off "[x]" line is
    already done. Never raises."""
    items, skipped = [], []
    try:
        lines = (text or "").splitlines()
    except Exception:
        return {"items": items, "skipped": skipped}
    for lineno, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line:
            continue
        if _SEPARATOR_RE.match(line):
            skipped.append({"line": lineno, "text": raw.strip(),
                            "reason": "a separator line, not a task"})
            continue
        if _HEADING_RE.match(line):
            skipped.append({"line": lineno, "text": raw.strip(),
                            "reason": "a heading, not a task"})
            continue
        done_tick = False
        work = line
        # A checkbox may follow a bullet ("- [ ] ...") or stand
        # alone ("[ ] ..."); a number may precede it too.
        work = _NUMBERED_RE.sub("", work)
        work = _BULLET_RE.sub("", work)
        m = _CHECKBOX_RE.match(work)
        if m:
            done_tick = work[m.start():m.end()].strip().lower() \
                in ("[x]",)
            work = _CHECKBOX_RE.sub("", work)
        work = work.strip()
        if not work:
            skipped.append({"line": lineno, "text": raw.strip(),
                            "reason": "a marker with nothing after it"})
            continue
        reason = _unparseable_reason(work)
        if reason:
            items.append({"text": work, "line": lineno,
                          "status": "needs_you", "reason": reason,
                          "kind": "needs_you"})
            continue
        if done_tick:
            # The tick in the file IS the proof: it was done
            # before this run, and the file says so.
            items.append({"text": work, "line": lineno,
                          "status": "done",
                          "reason": "already ticked off in the file",
                          "kind": "safe",
                          "proof": "ticked off in the tasks file"})
            continue
        kind, gate_reason = classify_item(work)
        items.append({"text": work, "line": lineno,
                      "status": ("needs_you" if kind == "needs_you"
                                 else "todo"),
                      "reason": gate_reason, "kind": kind})
    return {"items": items, "skipped": skipped}


def read_task_file(path):
    """Read a task file into items. Returns (parsed, error):
    parsed is parse_task_text's dict plus "source", error is
    None on success. An empty file, or one with no items at
    all, is an error in plain words — there is nothing to do,
    and saying so beats an empty day. Never raises."""
    try:
        p = Path(path)
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return None, ("I could not read that tasks file (%s)."
                      % e.__class__.__name__)
    parsed = parse_task_text(text)
    parsed["source"] = str(path)
    if not parsed["items"]:
        return None, ("that tasks file has no tasks in it — "
                      "nothing to do.")
    return parsed, None


# --- Day-state: a file on disk, re-read fresh ----------------------

def _slug(text):
    """A name as a safe slug for a file name. Never raises."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower())
    return slug.strip("-") or "routine"


def _day_state_path(base, day, kind="day", routine_name=None):
    """The day-state file: day-<date>.json for a day run,
    routine-<slug>-<date>.json for a routine run — a day and
    a routine on the same date never share a file. The file
    existing is the idempotency record ("did this slot already
    run?") the later trigger reads. Never raises."""
    root = Path(base) if base else BASE
    if kind == "routine":
        name = "routine-%s-%s.json" % (_slug(routine_name), day)
    else:
        name = "day-%s.json" % day
    return root / "self" / DAY_STATES_DIRNAME / name


def already_ran(day, base=None, routine_name=None):
    """True when a day-state file already exists for that date
    (and routine, when named) — the idempotency check: a slot
    that already ran is not run twice. A missing file is not
    a run. Never raises."""
    try:
        kind = "routine" if routine_name else "day"
        return _day_state_path(base, day, kind=kind,
                               routine_name=routine_name).is_file()
    except Exception:
        return False


def new_day_state(instruction, canonical_intent, items,
                  bindings=None, source_file=None, today=None,
                  kind="day", routine_name=None, finish_line=None,
                  slot=None):
    """A fresh day-state dict. ``items`` are parse_task_text
    items; each keeps its text, line, status, reason, and
    kind (safe / needs_you). The original instruction stays
    in her words, untouched, next to the canonical intent —
    the state is the record, not a summary of it.

    ``kind`` is "day" or "routine": a routine's run IS a
    day-state — the same shape, with the routine name as what
    it is supposed to do (see new_routine_state). ``finish_line``
    is what "done" means for this run, in observable words
    (a routine's finish line; for a day, every item done,
    failed, skipped, or needs-you). ``slot`` names the time
    slot this run is for ("2026-11-17 08:00") — the
    idempotency hook the later trigger reads ("did this slot
    already run?"), stored here, never fired here: there is
    no time trigger in V36."""
    day = today or date.today().isoformat()
    clean = []
    for it in items or []:
        # What it was doing, what it is supposed to do, the
        # steps it has done, the steps it still needs to do,
        # and the steps it is likely to need — all in the
        # state from the start (Bunny, Nov 17). The steps
        # lists start empty for a fresh item and fill in as
        # the item's job plans and runs; steps_to_do also has
        # room for steps figured out along the way
        # (add_emergent_step) — emergent steps are expected,
        # not a failure.
        clean.append({"text": (it.get("text") or "").strip(),
                      "line": int(it.get("line") or 0),
                      "status": (it.get("status") or "todo")
                      if (it.get("status") or "todo") in ITEM_STATUSES
                      else "todo",
                      "reason": it.get("reason"),
                      "kind": it.get("kind") or "safe",
                      "note": it.get("note"),
                      "job_id": it.get("job_id"),
                      "proof": it.get("proof"),
                      # The last VERIFIED success stamp, per
                      # item: stamped ONLY by mark_item_done,
                      # with proof attached — never on an
                      # attempt, a failure, or a skip. A stamp
                      # that recorded attempts would teach the
                      # next run that trying is finishing.
                      "last_verified_success": it.get(
                          "last_verified_success"),
                      "steps_done": list(it.get("steps_done") or []),
                      "steps_to_do": list(it.get("steps_to_do") or []),
                      "steps_likely": list(it.get("steps_likely")
                                           or [])})
    if kind == "routine":
        ident = "routine-%s-%s" % (_slug(routine_name), day)
    else:
        ident = "day-%s" % day
    return {"id": ident,
            "date": day,
            "kind": kind,
            "routine_name": (routine_name or "").strip() or None,
            "instruction": (instruction or "").strip(),
            "canonical_intent": canonical_intent,
            "finish_line": (finish_line or "").strip() or (
                "every item done, failed, skipped, or needs-you — "
                "nothing left todo" if kind == "day" else None),
            "slot": (slot or "").strip() or None,
            "bindings": dict(bindings or {}),
            "constraints": list(DAY_CONSTRAINTS),
            "source_file": (str(source_file) if source_file else None),
            # Missed-run record: False for a run that happened.
            # A run that never happened gets missed=True via
            # new_missed_day_state / record_missed_items —
            # recorded as skipped, never silently dropped.
            "missed": False,
            "missed_reason": None,
            # The run's own last VERIFIED success stamp: set
            # only by record_verified_success, on a verified
            # finish — never on an attempt. The next run is
            # driven from this stamp, not from when something
            # was last tried.
            "last_verified_success": None,
            # What it was doing when the state was last
            # written: the item and the step in progress, so a
            # restart picks up knowing where it left off
            # instead of guessing. None when nothing is in
            # progress.
            "current": {"item_index": None, "item_text": None,
                        "step": None},
            # The understanding, as a field the brain reads
            # with the state: it may have to figure out other
            # steps along the way, and those steps belong in
            # steps_to_do.
            "may_figure_out_more_steps": True,
            "letter_path": None,
            "items": clean,
            "created": day, "updated": day}


def save_day_state(state, base=None):
    """Write the day-state to disk, atomically. Returns
    (ok, path_or_message). Called after every item — a crash
    loses at most the item in progress. Never raises."""
    try:
        from tools import safe_io
        path = _day_state_path(base, state.get("date")
                               or date.today().isoformat(),
                               kind=state.get("kind") or "day",
                               routine_name=state.get("routine_name"))
        path.parent.mkdir(parents=True, exist_ok=True)
        state["updated"] = date.today().isoformat()
        safe_io.atomic_write_json(path, state)
        return True, str(path)
    except (OSError, ValueError) as e:
        return False, ("I could not save the day's state (%s) — "
                       "the in-memory day still stands."
                       % e.__class__.__name__)


def load_day_state(day, base=None, routine_name=None):
    """Re-read a day-state fresh from disk — the shape the
    runner reads before every item, never the whole
    trajectory. ``routine_name`` loads a routine run's state
    instead of the day's. Returns (state, error). Old states
    written before the kind field existed load as kind "day".
    Never raises."""
    try:
        import json
        path = _day_state_path(
            base, day,
            kind="routine" if routine_name else "day",
            routine_name=routine_name)
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, ("I could not read the day's state for %s "
                      "(%s)." % (day, e.__class__.__name__))
    if not isinstance(state, dict) or "items" not in state:
        return None, "That day file does not hold a day any more."
    state.setdefault("kind", "routine" if routine_name else "day")
    state.setdefault("routine_name", routine_name)
    state.setdefault("missed", False)
    state.setdefault("last_verified_success", None)
    for item in state.get("items") or []:
        item.setdefault("proof", None)
        item.setdefault("last_verified_success", None)
        item.setdefault("steps_done", [])
        item.setdefault("steps_to_do", [])
        item.setdefault("steps_likely", [])
    return state, None


def new_routine_state(routine_name, items, instruction=None,
                      canonical_intent=None, finish_line=None,
                      slot=None, today=None, bindings=None):
    """A routine's run as a day-state — the SAME shape as a
    day run, so nothing about routines needs a second state
    design. The routine name IS what it is supposed to do:
    when no instruction is given, the instruction is the
    routine name in her words, and the canonical intent is
    "run routine <name>". ``finish_line`` is what "done"
    means for this routine, in observable words; ``slot`` is
    the time slot this run is for. The procedures store and
    the time trigger that will drive this belong to the build
    AFTER V36 — this only shapes the run's state so that
    build does not have to reshape it. Never raises."""
    try:
        name = (routine_name or "").strip()
        return new_day_state(
            instruction or name,
            canonical_intent or ("run routine %s" % name),
            items, bindings=bindings, today=today, kind="routine",
            routine_name=name or None, finish_line=finish_line,
            slot=slot)
    except Exception:
        return new_day_state(routine_name or "routine",
                             canonical_intent or "run routine",
                             items or [], today=today)


def yesterday_context(day, base=None, routine_name=None):
    """Yesterday's day report, fresh from disk: the report
    text, the counts, and what failed or needed her. The next
    day's run reads this before it starts (day_context
    includes it) — the end-of-day report IS the reflection
    the next day learns from. Returns (report_dict, error):
    no yesterday state is an error in plain words, never an
    invented report. Never raises."""
    try:
        today_d = date.fromisoformat(str(day)[:10])
        yday = (today_d - timedelta(days=1)).isoformat()
    except (ValueError, TypeError):
        return None, "that date does not parse — no yesterday to read."
    state, err = load_day_state(yday, base=base,
                                routine_name=routine_name)
    if err:
        return None, err
    items = state.get("items") or []
    return {"date": yday,
            "report": format_day_report(state),
            "counts": counts(state),
            "failed": [(i.get("text"), i.get("reason") or "blocked")
                       for i in items
                       if i.get("status") == "failed"],
            "needs_you": [(i.get("text"),
                           i.get("reason") or "needs you")
                          for i in items
                          if i.get("status") == "needs_you"],
            "missed": bool(state.get("missed")),
            "last_verified_success": state.get(
                "last_verified_success")}, None


def day_context(state, base=None):
    """The fresh context for the NEXT item only: the canonical
    goal, the constraints, what is done, what failed, what
    needs her, and what is next. Raw tool outputs and
    screenshots never accumulate here — this is the whole
    context a per-item job gets, and it is re-read from disk
    before every item. With ``base`` given it also includes
    yesterday's day report, read fresh from disk before the
    run starts — the next day learns from the last day's
    report, not from a summary carried in context. Never
    raises."""
    try:
        items = state.get("items") or []
        done = [i.get("text") for i in items
                if i.get("status") == "done"]
        failed = [(i.get("text"), i.get("reason") or "blocked")
                  for i in items if i.get("status") == "failed"]
        needs_you = [(i.get("text"), i.get("reason") or "needs you")
                     for i in items
                     if i.get("status") == "needs_you"]
        skipped = [i.get("text") for i in items
                   if i.get("status") == "skipped"]
        nxt = next((i for i in items
                    if i.get("status") == "todo"), None)
        # What it was doing, and the next item's steps — done,
        # still to do, and likely to need — so the brain
        # re-reads the state fresh before each item and knows
        # where it left off, what is next, and that it may
        # have to figure out more steps along the way.
        current = state.get("current") or {}
        yesterday = None
        if base is not None:
            try:
                yesterday, _err = yesterday_context(
                    state.get("date") or date.today().isoformat(),
                    base=base,
                    routine_name=state.get("routine_name"))
            except Exception:
                yesterday = None
        return {"instruction": state.get("instruction") or "",
                "canonical_intent": state.get("canonical_intent"),
                "kind": state.get("kind") or "day",
                "routine_name": state.get("routine_name"),
                "finish_line": state.get("finish_line"),
                "last_verified_success": state.get(
                    "last_verified_success"),
                "yesterday": yesterday,
                "constraints": list(state.get("constraints") or []),
                "done": done, "failed": failed,
                "needs_you": needs_you, "skipped": skipped,
                "next": (nxt or {}).get("text"),
                "doing": {"item_index": current.get("item_index"),
                          "item_text": current.get("item_text"),
                          "step": current.get("step")},
                "next_steps_done": list((nxt or {}).get("steps_done")
                                        or []),
                "next_steps_to_do": list((nxt or {}).get("steps_to_do")
                                         or []),
                "next_steps_likely": list(
                    (nxt or {}).get("steps_likely") or []),
                "may_figure_out_more_steps": bool(
                    state.get("may_figure_out_more_steps", True)),
                "counts": counts(state)}
    except Exception:
        return {"instruction": "", "canonical_intent": None,
                "kind": "day", "routine_name": None,
                "finish_line": None, "last_verified_success": None,
                "yesterday": None,
                "constraints": [], "done": [], "failed": [],
                "needs_you": [], "skipped": [], "next": None,
                "doing": {"item_index": None, "item_text": None,
                          "step": None},
                "next_steps_done": [], "next_steps_to_do": [],
                "next_steps_likely": [],
                "may_figure_out_more_steps": True,
                "counts": {}}


def update_item(state, index, status, reason=None, note=None):
    """Set one item's status (and its plain reason / note).
    Returns (state, error): an unknown status or an index
    out of range is an error, never a silent change. The
    caller saves the state after — this only edits it."""
    try:
        if status not in ITEM_STATUSES:
            return state, ("there is no item status %r — use one "
                           "of %s." % (status, ", ".join(ITEM_STATUSES)))
        items = state.get("items") or []
        if index is None or index < 0 or index >= len(items):
            return state, "there is no item %s in this day." % index
        items[index]["status"] = status
        if reason is not None:
            items[index]["reason"] = reason
        if note is not None:
            items[index]["note"] = note
        return state, None
    except Exception as e:
        return state, ("I could not update that item (%s)."
                       % e.__class__.__name__)


def _verified_stamp(when=None):
    """A last-verified-success stamp: an ISO date-time, or
    today's date when none is given. Never raises."""
    try:
        if when:
            return str(when)[:19]
        return datetime.now().isoformat(timespec="seconds")
    except Exception:
        return date.today().isoformat()


def mark_item_done(state, index, proof, note=None):
    """Mark an item done — the ONLY way the runner does it.
    Proof is required: the verified evidence (the verify
    note, the read-back, the file that was read back). An
    item with no proof is NOT done — it stays todo, failed,
    or needs-you, and the run says so in plain words or in a
    letter instead. Proof on every run: done only with proof
    attached, or a plain-words letter in the letters folder.
    Stamps the item's last_verified_success — the stamp
    records a VERIFIED success, never an attempt. Returns
    (state, error). The caller saves the state after. Never
    raises."""
    try:
        item, err = _item_at(state, index)
        if err:
            return state, err
        text = " ".join(str(proof or "").split())
        if not text:
            return state, ("that item has no proof — done needs "
                           "the verified evidence attached, or it "
                           "is not done.")
        item["status"] = "done"
        item["proof"] = text
        item["last_verified_success"] = _verified_stamp()
        if note is not None:
            item["note"] = note
        return state, None
    except Exception as e:
        return state, ("I could not mark that item done (%s)."
                       % e.__class__.__name__)


def record_verified_success(state, index=None, when=None):
    """Stamp a last VERIFIED success — per item (index given)
    or for the whole run (index None: the day's / routine's
    own stamp, the one the next run is driven from). Only
    call this on a verified finish: a failed run, a skipped
    run, or an attempt never stamps anything, and nothing in
    this module stamps on those paths. Returns (state, error).
    Never raises."""
    try:
        stamp = _verified_stamp(when)
        if index is None:
            state["last_verified_success"] = stamp
            return state, None
        item, err = _item_at(state, index)
        if err:
            return state, err
        item["last_verified_success"] = stamp
        return state, None
    except Exception as e:
        return state, ("I could not stamp that success (%s)."
                       % e.__class__.__name__)


def record_missed_items(state, reason):
    """A run that never happened, or a day that passed while
    the machine was off or asleep: every item still todo or
    doing is recorded as SKIPPED, with the plain reason —
    never silently dropped. The state gains missed=True so
    the day reads as missed, not as finished. Failed,
    done, and needs-you items are left as they are. Returns
    (state, error). The caller saves the state after. Never
    raises."""
    try:
        why = "missed — %s" % _one_line(reason or
                                        "the run never happened")
        missed_any = False
        for item in state.get("items") or []:
            if item.get("status") in ("todo", "doing"):
                item["status"] = "skipped"
                item["reason"] = why
                missed_any = True
        state["missed"] = True
        state["missed_reason"] = why
        return state, None
    except Exception as e:
        return state, ("I could not record that missed run (%s)."
                       % e.__class__.__name__)


def new_missed_day_state(day, base=None, reason=None,
                         routine_name=None, instruction=None,
                         canonical_intent=None):
    """A day-state for a date whose run never happened at all
    — the machine was asleep, off, or the app was closed:
    the missed slot exists on disk as a record, with no
    items and missed=True, instead of vanishing silently.
    The later trigger's catch-up reads this ("one catch-up
    for the most recent missed slot; older missed runs are
    discarded, not replayed") — this only writes the record,
    it never runs the catch-up. Returns (state, error) and
    saves the state. Never raises."""
    try:
        why = _one_line(reason or "the run never happened")
        state = new_day_state(
            instruction or (routine_name or "the day's work"),
            canonical_intent or ("run routine %s" % routine_name
                                 if routine_name else
                                 "handle my work for the day"),
            [], today=day,
            kind="routine" if routine_name else "day",
            routine_name=routine_name)
        state["missed"] = True
        state["missed_reason"] = "missed — %s" % why
        ok, saved = save_day_state(state, base=base)
        if not ok:
            return None, saved
        return state, None
    except Exception as e:
        return None, ("I could not record that missed day (%s)."
                      % e.__class__.__name__)


def _item_at(state, index):
    """(item, error): the item at an index, or an error when
    there is none. Never raises."""
    try:
        items = state.get("items") or []
        if index is None or index < 0 or index >= len(items):
            return None, "there is no item %s in this day." % index
        return items[index], None
    except Exception as e:
        return None, ("I could not find that item (%s)."
                      % e.__class__.__name__)


def set_current(state, index, step=None):
    """Record what it was doing: the item in progress and the
    step in progress. The item moves to "doing" when it was
    "todo". This is what a restart re-reads first — where it
    left off, not a guess. Returns (state, error). The caller
    saves the state after. Never raises."""
    try:
        item, err = _item_at(state, index)
        if err:
            return state, err
        if item.get("status") == "todo":
            item["status"] = "doing"
        state["current"] = {"item_index": int(index),
                            "item_text": item.get("text"),
                            "step": (step or "").strip() or None}
        return state, None
    except Exception as e:
        return state, ("I could not record what it was doing "
                       "(%s)." % e.__class__.__name__)


def clear_current(state):
    """Nothing is in progress any more — the "what it was
    doing" slot goes back to empty (an item finished, failed,
    or was skipped). Returns the state. Never raises."""
    try:
        state["current"] = {"item_index": None, "item_text": None,
                            "step": None}
    except Exception:
        pass
    return state


def _merge_steps(existing, new):
    """Steps merged in order, de-duplicated, blank lines
    dropped. Never raises."""
    out = list(existing or [])
    for step in new or []:
        text = " ".join(str(step or "").split())
        if text and text not in out:
            out.append(text)
    return out


def record_item_steps(state, index, steps_done=None,
                      steps_to_do=None, steps_likely=None,
                      job_id=None):
    """Record an item's steps: done, still to do, and likely
    to need. Lists merge with what is already there — a
    re-read never wipes steps already recorded. Returns
    (state, error). The caller saves the state after. Never
    raises."""
    try:
        item, err = _item_at(state, index)
        if err:
            return state, err
        item["steps_done"] = _merge_steps(item.get("steps_done"),
                                          steps_done)
        item["steps_to_do"] = _merge_steps(item.get("steps_to_do"),
                                           steps_to_do)
        item["steps_likely"] = _merge_steps(
            item.get("steps_likely"), steps_likely)
        if job_id is not None:
            item["job_id"] = job_id
        return state, None
    except Exception as e:
        return state, ("I could not record those steps (%s)."
                       % e.__class__.__name__)


def add_emergent_step(state, index, step_text):
    """A step figured out along the way, mid-job: it goes in
    the item's steps-to-do list, where the brain re-reads it
    before the next step. Emergent steps are expected, not a
    failure — this is the room for them. A step already
    listed (done or to do) is not added twice. Returns
    (state, error). Never raises."""
    try:
        item, err = _item_at(state, index)
        if err:
            return state, err
        text = " ".join(str(step_text or "").split())
        if not text:
            return state, "there is no step in that — name the step."
        if text in (item.get("steps_done") or []) or \
                text in (item.get("steps_to_do") or []):
            return state, None
        item["steps_to_do"] = list(item.get("steps_to_do") or []) \
            + [text]
        return state, None
    except Exception as e:
        return state, ("I could not add that step (%s)."
                       % e.__class__.__name__)


def sync_item_steps_from_job(state, index, job):
    """Pull an item's steps from its steps-engine job dict:
    done steps -> steps_done, open steps -> steps_to_do, and
    the job id onto the item. The runner calls this after
    every step, then saves the state — the day-state always
    knows what the job did, without the job's whole
    trajectory ever entering context. Returns (state, error).
    Never raises."""
    try:
        item, err = _item_at(state, index)
        if err:
            return state, err
        job = job or {}
        done, todo = [], []
        for step in job.get("steps") or []:
            text = " ".join(str(step.get("text") or "").split())
            if not text:
                continue
            if step.get("status") == "done":
                done.append(text)
            elif step.get("status") == "open":
                todo.append(text)
        item["steps_done"] = _merge_steps(item.get("steps_done"),
                                          done)
        item["steps_to_do"] = _merge_steps(item.get("steps_to_do"),
                                           todo)
        # A step that finished is no longer to do.
        item["steps_to_do"] = [s for s in item["steps_to_do"]
                               if s not in item["steps_done"]]
        if job.get("id"):
            item["job_id"] = job["id"]
        return state, None
    except Exception as e:
        return state, ("I could not sync those steps (%s)."
                       % e.__class__.__name__)


def counts(state):
    """{"todo": n, "doing": n, "done": n, "failed": n,
    "skipped": n, "needs_you": n} for a day-state."""
    out = {s: 0 for s in ITEM_STATUSES}
    try:
        for item in state.get("items") or []:
            if item.get("status") in out:
                out[item.get("status")] += 1
    except Exception:
        pass
    return out


def record_item_lesson(item_text, blocker, base=None,
                       procedure="day-work"):
    """Write ONE plain-language lesson to the corrections
    store after an item fails — the fail-small rule: the
    lesson is what blocked it, in her words, so the next run
    does not repeat it. Lessons are capped at the 3 most
    recent per procedure (corrections.py); owner-taught rules
    are never touched. Returns (ok, message). Never raises."""
    try:
        from tools import corrections as _corr
        lesson = ("Item %r failed: %s"
                  % (_one_line(item_text, 120),
                     _one_line(blocker or "it could not be verified",
                               150)))
        return _corr.add_correction(procedure, lesson, base=base,
                                    lesson=True)
    except Exception as e:
        return False, ("I could not write that lesson down (%s)."
                       % e.__class__.__name__)


# --- The day report --------------------------------------------------

def format_day_report(state):
    """The end-of-day report, in her words: done / failed /
    skipped / needs-you, one line each; failed items say what
    blocked them, needs-you items say what they are waiting
    for. Nothing hidden — a still-to-do list closes it. Plain
    text, no codes. Never raises."""
    try:
        items = state.get("items") or []
        c = counts(state)
        if state.get("kind") == "routine":
            lines = ["Routine %r — %s"
                     % (state.get("routine_name") or "routine",
                        state.get("date") or "today")]
        else:
            lines = ["Your day — %s" % (state.get("date") or "today")]
        if state.get("missed"):
            lines.append("This run was MISSED — %s"
                         % (state.get("missed_reason")
                            or "the run never happened"))
        if state.get("instruction"):
            lines.append("You asked: %r" % state["instruction"])
        if state.get("finish_line"):
            lines.append("Done means: %s" % state["finish_line"])
        if state.get("source_file"):
            lines.append("From: %s" % state["source_file"])
        lines.append("Done %d, failed %d, skipped %d, needs you %d."
                     % (c["done"], c["failed"], c["skipped"],
                        c["needs_you"]))
        if state.get("last_verified_success"):
            lines.append("Last verified success: %s"
                         % state["last_verified_success"])

        def _section(title, wanted, with_reason):
            lines.append("")
            lines.append("%s:" % title)
            rows = [i for i in items if i.get("status") in wanted]
            if not rows:
                lines.append("  - none")
                return
            for item in rows:
                line = "  - %s" % (item.get("text") or "")
                if with_reason and item.get("reason"):
                    line += " — %s" % item["reason"]
                lines.append(line)

        # Proof on every run: a done item carries its proof
        # on its own line, so the report shows what was
        # verified, not just what was attempted.
        lines.append("")
        lines.append("Done:")
        done_rows = [i for i in items if i.get("status") == "done"]
        if not done_rows:
            lines.append("  - none")
        for item in done_rows:
            line = "  - %s" % (item.get("text") or "")
            if item.get("proof"):
                line += " — proof: %s" % item["proof"]
            elif item.get("reason"):
                line += " — %s" % item["reason"]
            lines.append(line)
        _section("Failed", ("failed",), True)
        _section("Skipped", ("skipped",), True)
        _section("Needs you", ("needs_you",), True)
        todo = [i for i in items
                if i.get("status") in ("todo", "doing")]
        lines.append("")
        lines.append("Still to do (%d):" % len(todo))
        if not todo:
            lines.append("  - nothing left")
        for item in todo:
            lines.append("  - %s" % (item.get("text") or ""))
        return "\n".join(lines)
    except Exception:
        return "Your day — I could not put the report together."


# --- The day report as a letter --------------------------------------

def write_day_letter(state, base=None, today=None):
    """Write the day's report as a letter in the LETTERS folder,
    through the existing letters mechanism
    (tools/letters.write_letter) — the delivery for the
    needs-you queue, waiting for when she gets back around.
    No second letters system is built here: the letter goes
    in the letters folder's outbox as a dated plain-text
    letter with its hash sidecar, the letters state counts
    it, and she answers it on the Wren's Open Questions
    page — the same as every other letter. Master OFF or
    Master OFF blocks it, inside write_letter; nothing
    here bypasses that.

    In plain words, the letter says what it couldn't do and
    what it can do: the failed and needs-you items land under
    "What I couldn't work out" (each with what blocked it),
    every needs-you and failed item becomes a numbered
    question she can answer by number, and the spark line
    names the day including what got done. The letter also
    carries the letters module's own sections (what it is
    still carrying, what it got wrong) — that is the existing
    letter shape, and the day content is added to it, not a
    replacement for it.

    A letter is written only when something is waiting for
    her (needs-you or failed items): a day with nothing
    waiting needs no letter sitting there — the report lives
    in the day-state file. One letter per day: a second call
    for the same day returns the letter already written.
    Returns write_letter's dict {"ok", "message", "path",
    ...} — path is None when no letter was written — and the
    state gains "letter_path" (the caller saves the state
    after). Never raises."""
    try:
        items = state.get("items") or []
        waiting = [i for i in items
                   if i.get("status") in ("needs_you", "failed")]
        done = [i for i in items if i.get("status") == "done"]
        if not waiting:
            return {"ok": False,
                    "message": ("nothing is waiting for you from "
                                "this day — everything that could "
                                "be done is done, so no letter is "
                                "sitting in the letters folder."),
                    "path": None}
        existing = state.get("letter_path")
        if existing:
            try:
                from pathlib import Path as _Path
                if _Path(existing).is_file():
                    return {"ok": True,
                            "message": ("that day's letter is "
                                        "already in the letters "
                                        "folder."),
                            "path": existing}
            except Exception:
                pass
        day = state.get("date") or (today
                                    or date.today().isoformat())
        done_names = "; ".join(i.get("text") or ""
                               for i in done[:3])
        if len(done) > 3:
            done_names += "; and %d more" % (len(done) - 3)
        spark_text = ("the day's work from %s — I did %d thing%s"
                      % (day, len(done),
                         "" if len(done) == 1 else "s"))
        if done_names:
            spark_text += " (%s)" % done_names
        spark_text += (", and %d thing%s need your help"
                       % (len(waiting),
                          "" if len(waiting) == 1 else "s"))
        errors = []
        for item in items:
            if item.get("status") == "failed":
                errors.append("I couldn't do %r — %s"
                              % (item.get("text") or "",
                                 item.get("reason") or
                                 "it could not be verified"))
            elif item.get("status") == "needs_you":
                errors.append("I couldn't do %r on my own — %s"
                              % (item.get("text") or "",
                                 item.get("reason") or
                                 "it needs you"))
        questions = []
        for item in items:
            if item.get("status") == "needs_you":
                questions.append(
                    "For %r: %s — what should I do?"
                    % (item.get("text") or "",
                       item.get("reason") or "it needs you"))
        for item in items:
            if item.get("status") == "failed":
                questions.append(
                    "I tried %r but %s — is there another way "
                    "you would like me to do it?"
                    % (item.get("text") or "",
                       item.get("reason") or
                       "it could not be verified"))
        from tools import letters as _letters
        result = _letters.write_letter(
            base=base,
            spark={"open_loop": spark_text},
            errors=errors, questions=questions, today=today)
        if result.get("ok") and result.get("path"):
            state["letter_path"] = result["path"]
        return result
    except Exception as e:
        return {"ok": False,
                "message": ("I could not put that day's letter "
                            "together (%s) — nothing was written."
                            % e.__class__.__name__),
                "path": None}


# --- One call: Desktop file -> day-state -----------------------------

def load_tasks_into_day_state(instruction, canonical_intent,
                              bindings=None, desktop_dir=None,
                              hint="tasks", base=None, today=None):
    """Find the tasks file on the Desktop, read it, and build
    + save the day-state for it. Returns (state, error):
    error is None on success. No file found, an unreadable
    file, or a file with no tasks is a plain error — the day
    is never started from a guessed file. The full day-runner
    loop is AFTER V36; this only builds the day, it does not
    run it. Never raises."""
    try:
        path, _score, method = find_task_file_detail(
            desktop_dir, hint)
        if path is None:
            return None, method
        parsed, err = read_task_file(path)
        if err:
            return None, err
        state = new_day_state(instruction, canonical_intent,
                              parsed["items"], bindings=bindings,
                              source_file=str(path), today=today)
        ok, saved = save_day_state(state, base=base)
        if not ok:
            return None, saved
        return state, None
    except Exception as e:
        return None, ("I could not start that day (%s)."
                      % e.__class__.__name__)
