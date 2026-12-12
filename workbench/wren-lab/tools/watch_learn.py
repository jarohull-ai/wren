"""Learning by watching — record once, replay on demand (Wren V6).

The owner says "watch me do this", does the thing once while Wren
records the input steps (clicks, typed text, keys, scrolls, and the
app / window in front), and the steps are saved as a named
procedure in one plain file the owner can read, edit, and delete.
Later the owner says "do the thing I showed you" and Wren replays
those steps, in order, in the open, with a visible
watching / replaying indicator — and stops at any moment.

WHAT THIS HONESTLY IS — a macro recorder, not understanding:
- (a) Recording raw input events: this module does that. A click
  is a screen coordinate, typed text is typed text. It works when
  the screen looks the same as when it was recorded — same window,
  same place, same size. Move the window and the clicks land in
  the wrong place; the replay checks the window title when it can
  and stops when it does not match, but it cannot know what a
  button DOES.
- (b) Understanding what each step does: this module does NOT do
  that. That needs a vision model reading the screen, and no
  vision layer is built here — see RESEARCH_WATCH_LEARN.md for
  why (no vision model is bundled, the smallest honest one is
  still slow on this hardware, and it would guess at meanings).
  Every step carries a plain-language label ("Click at 400, 300",
  "Type 'hello'") so the owner can read exactly what will happen.
- (c) Generalising to a new situation: NOT promised. A procedure
  learned on one screen does not adapt to a different screen.

SAFETY — the same rules as everywhere else in Wren:
- Nothing is watched without the owner explicitly asking Wren to
  watch THAT exact task, by name. There is no background watcher,
  nothing auto-starts, and ``begin_watch`` is the only entry
  point. Watching stops the moment the owner says stop.
- Nothing is replayed without the owner asking for that exact
  procedure, by name. A learned procedure NEVER runs silently in
  the background.
- A step that would buy, post, send, or log in NEVER runs in a
  replay. The replay stops at that step and says so plainly, so
  the owner can do that step by hand and then resume after it
  (``replay_procedure(..., start_index=N)``).
- The Master switch stops watching and replaying, including mid-replay.
  Master OFF blocks both. A proposed ``watch_learn`` switch, when
  present in switches.json and OFF, blocks both too (default OFF;
  see PATCH_WATCH_LEARN.md — the switch is proposed, not added).
- Recording captures everything typed, including anything typed
  into a password field — a procedure file holds typed text in
  plain words. Do not record a login. A ``type`` step whose text
  mentions a password is flagged needs-you and never replays.

HOW THE LIVE PATH WORKS (and what it needs):
- Recording uses ``pynput`` listeners; replaying uses ``pyautogui``.
  Both are free, neither is bundled, neither is installed here —
  ``recorder_available()`` / ``engine_available()`` refuse plainly
  when they are missing. Stage 3 S3-4 wires the same hands through
  the desktop ladder instead (``replay_with_desktop`` below):
  the procedure store already describes the steps, and the
  desktop executor (tools/desktop.py) runs them rung by rung —
  UIA first, blind input last — with the allowlist checked and
  every step read back. On a machine with nothing installed both
  paths refuse plainly; neither ever pretends a step ran.
- Observing input uses ``pynput`` listeners (free, no admin on
  Windows — install it into Wren's own venv with
  ``.venv\\Scripts\\python.exe -m pip install pynput`` on
  Windows, ``.venv/bin/python -m pip install pynput`` on
  Linux); replaying input uses ``pyautogui`` (free, same venv
  command with ``pyautogui``). Neither is bundled and neither
  is imported here at module level — this module is stdlib
  only, and both are checked lazily:
  ``recorder_available()`` / ``engine_available()`` say plainly
  whether they are installed, and recording / replaying without
  them refuses plainly instead of pretending. Neither library is
  installed in this sandbox, so the live path is honestly
  unproven here — the tests use recorded event streams and a
  fake engine instead (see tests/test_watch_learn.py).
- The window in front is read best-effort: Windows
  ``GetForegroundWindow`` via ctypes, or ``xdotool`` on Linux
  when it is there. When it cannot be read, the step simply has
  no window label, and replay cannot check the window — it says
  so instead of guessing.
- Screen checks during replay are optional and hash-only: when
  a ``capture`` callable is given, the screen hash before and
  after each step must differ, or the replay stops unverified.
  Only the hash is kept, in memory, never a screenshot file.
  Without a capture, replay still runs but every step is marked
  "not checked against the screen" and the summary says so
  plainly — check the result yourself.

Plain files: one JSON file per procedure under ``procedures/``
(one file, no sidecar, so nothing can drift apart). The file is
plain text: name, goal, app / window, screen size, and steps
with plain labels. The owner can read it, edit it, delete it.
Nothing is learned into memory from a procedure — procedures
are files, not memories.

Genderless language throughout; the owner is "the owner".
Stdlib only at import.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import date
from pathlib import Path

from tools import safe_io, venv_pip

BASE = Path(__file__).resolve().parent.parent
PROCEDURES_DIR = BASE / "procedures"
SWITCHES_FILE = BASE / "self" / "switches.json"

# A recording with more steps than this is refused — a runaway
# listener must not fill the disk with one procedure.
MAX_STEPS = 500
# A pause between two recorded events becomes the next step's
# delay_before. Replayed pauses are capped, and pauses under
# this long are not slept at all (they are typing rhythm, not
# waiting for something).
MAX_DELAY_SECONDS = 10.0
MIN_SLEEP_SECONDS = 0.5
# Mouse moves are not recorded as steps: the cursor path between
# clicks is not replayed, only the click positions. (See the
# research note — recording every move would be thousands of
# steps of noise.)

# --- Plain-language step labels ------------------------------------

_KEY_LABELS = {
    "enter": "Enter", "tab": "Tab", "space": "Space",
    "backspace": "Backspace", "esc": "Escape", "escape": "Escape",
    "delete": "Delete", "up": "Up arrow", "down": "Down arrow",
    "left": "Left arrow", "right": "Right arrow",
    "home": "Home", "end": "End", "page_up": "Page Up",
    "page_down": "Page Down", "insert": "Insert",
    "shift": "Shift", "ctrl": "Ctrl", "alt": "Alt", "cmd": "Windows key",
    "caps_lock": "Caps Lock", "num_lock": "Num Lock",
}


def _key_label(key):
    """One key name in plain words ("enter" -> "Enter",
    "ctrl+c" -> "Ctrl + c")."""
    key = str(key or "").strip().lower()
    if key.startswith("key."):
        key = key[4:]
    if "+" in key:
        parts = []
        for part in key.split("+"):
            part = part.strip()
            parts.append(part if len(part) == 1 else _key_label(part))
        return " + ".join(parts)
    if key in _KEY_LABELS:
        return _KEY_LABELS[key]
    if key.startswith("f") and key[1:].isdigit():
        return key.upper()
    if len(key) == 1:
        return "'%s'" % key
    return key.replace("_", " ")


def describe_step(step):
    """One step in plain words, for the file and for the owner.

    Unknown steps are described as what they are ("a step I do
    not know how to describe") rather than guessed at."""
    if not isinstance(step, dict):
        return "a step I cannot read"
    action = step.get("action")
    if action == "click":
        button = str(step.get("button") or "left")
        where = "at %s, %s" % (step.get("x"), step.get("y"))
        if button != "left":
            return "Right-click %s" % where if button == "right" \
                else "%s-click %s" % (button.capitalize(), where)
        return "Click %s" % where
    if action == "type":
        return "Type %r" % (step.get("text") or "")
    if action == "key":
        return "Press %s" % _key_label(step.get("key"))
    if action == "wait":
        return "Wait %s seconds" % (step.get("seconds"))
    if action == "open":
        return "Open %s" % (step.get("target") or "")
    if action == "scroll":
        dy = step.get("dy", 0)
        try:
            dy = int(dy)
        except (TypeError, ValueError):
            dy = 0
        if dy > 0:
            return "Scroll up %d" % dy
        if dy < 0:
            return "Scroll down %d" % abs(dy)
        return "Scroll"
    return "a step I do not know how to describe (%s)" % (action,)


def parse_step_text(text):
    """Parse one step typed in plain words, or None when it cannot
    be parsed. Forms: "click 400,300", "right-click 400,300",
    "type hello", "press enter" / "key tab" / "press ctrl+c",
    "wait 3", "open notepad", "scroll up 3" / "scroll down 2".

    This is the fallback when the live recorder is not installed:
    the owner does the thing and types (or says) each step in
    plain words as they go. A step typed here is only recorded
    when the owner typed it — nothing is inferred."""
    t = (text or "").strip()
    if not t:
        return None
    low = t.lower()
    m = re.match(r"(right-?click|middle-?click)\s+(-?\d+)\s*,\s*(-?\d+)\s*$",
                 low)
    if m:
        button = "right" if m.group(1).startswith("right") else "middle"
        return {"action": "click", "x": int(m.group(2)),
                "y": int(m.group(3)), "button": button}
    m = re.match(r"click\s+(-?\d+)\s*,\s*(-?\d+)\s*$", low)
    if m:
        return {"action": "click", "x": int(m.group(1)),
                "y": int(m.group(2)), "button": "left"}
    m = re.match(r"type\s+(.+)$", t, re.DOTALL)
    if m and m.group(1).strip():
        return {"action": "type", "text": m.group(1).strip()}
    m = re.match(r"(?:press|key)\s+([a-z0-9_+\-]+)\s*$", low)
    if m:
        return {"action": "key", "key": m.group(1)}
    m = re.match(r"wait\s+(\d+(?:\.\d+)?)\s*$", low)
    if m:
        return {"action": "wait", "seconds": float(m.group(1))}
    m = re.match(r"open\s+(.+)$", t, re.DOTALL)
    if m and m.group(1).strip():
        return {"action": "open", "target": m.group(1).strip()}
    m = re.match(r"scroll\s+(up|down)\s+(\d+)\s*$", low)
    if m:
        amount = int(m.group(2))
        return {"action": "scroll", "dx": 0,
                "dy": amount if m.group(1) == "up" else -amount}
    return None


# --- The needs-you gate, step-scoped -------------------------------

# Same shape as the task-list gate (tools/tasks.py), scoped to one
# step's words: explicit buying / posting / sending / logging in.
# When in doubt it NEEDS YOU — the gate fails safe, never open.
_NEEDS_YOU_RULES = [
    (re.compile(r"\b(buy|purchase|checkout|add to cart|pay for|"
                r"subscribe to|order\s+(a|an|the|some|\d+|my)\b)"),
     "buying needs you — a replay never buys anything on its own"),
    (re.compile(r"\b(post|publish|share|upload)\b"),
     "posting or sharing needs you — nothing leaves this machine "
     "without an explicit choice for that exact thing"),
    (re.compile(r"\b(send|email|e-mail|dm|call|phone|contact)\b"
                r"|\bmessage\s+(me|someone|to|the|my)\b"
                r"|\btext\s+(me|someone|her|him|them|the)\b"),
     "sending or contacting someone needs you — a replay never "
     "sends anything on its own"),
    (re.compile(r"\b(log ?in|login|sign ?in|password|credentials)\b"),
     "logging in needs you — a replay never logs in anywhere on "
     "its own"),
    (re.compile(r"\b(book|reserve)\s+(a|an|the|my)\b"),
     "booking or reserving needs you — it reaches outside this machine"),
]


def classify_step(step):
    """Classify one step: (needs_you, reason).

    The step's own words are checked — its label, its typed text,
    its open target. A plain click or typed note is doable; a step
    whose words say buy / post / send / log in needs the owner,
    every time, and a replay stops there."""
    if not isinstance(step, dict):
        return True, "that step cannot be read, so it needs you"
    words = " ".join(str(step.get(k) or "")
                     for k in ("label", "text", "target", "key"))
    low = words.lower()
    for rx, reason in _NEEDS_YOU_RULES:
        if rx.search(low):
            return True, reason
    return False, None


def _steps_needing_you(steps):
    """Indices (0-based) of the steps in ``steps`` that need you."""
    return [i for i, s in enumerate(steps or [])
            if classify_step(s)[0]]


# --- Names and files -------------------------------------------------

def slugify(name):
    """A procedure name as a safe file slug ("Open the report"
    -> "open-the-report")."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower())
    return slug.strip("-")


def procedure_path(name, procedures_dir=None):
    """The file for a procedure name (or slug)."""
    slug = slugify(name)
    base = Path(procedures_dir) if procedures_dir else PROCEDURES_DIR
    return base / ("%s.json" % slug)


def _validate_steps(steps):
    """Plain reason a step list cannot be saved, or None."""
    if not isinstance(steps, list) or not steps:
        return "a procedure needs at least one step."
    if len(steps) > MAX_STEPS:
        return ("that is %d steps — over the %d-step limit, so it "
                "was not saved." % (len(steps), MAX_STEPS))
    known = {"click", "type", "key", "wait", "open", "scroll"}
    for i, step in enumerate(steps):
        if not isinstance(step, dict) or step.get("action") not in known:
            return ("step %d is not a step I know how to replay — "
                    "it was not saved." % (i + 1))
    return None


def save_procedure(proc, procedures_dir=None, overwrite=False):
    """Save a procedure dict as one plain JSON file.

    Returns (ok, message, path). A name that already exists
    refuses unless ``overwrite`` is True — saving over a learned
    procedure by accident would lose it. Steps are re-labelled
    and re-checked for needs-you here, so a hand-edited file
    that gains a buy / post / send / login step is caught at
    the next save."""
    name = str((proc or {}).get("name") or "").strip()
    if not name:
        return False, "Give the procedure a name first.", None
    if not slugify(name):
        return False, ("That name has no letters or numbers in it — "
                       "give the procedure a name I can save it under."), None
    steps = list((proc or {}).get("steps") or [])
    problem = _validate_steps(steps)
    if problem:
        return False, problem, None
    path = procedure_path(name, procedures_dir)
    if path.exists() and not overwrite:
        return False, ("There is already a procedure called %r — "
                       "pick a different name, or delete the old one "
                       "first." % name), None
    record = {
        "name": name,
        "slug": slugify(name),
        "goal": str(proc.get("goal") or "").strip(),
        "created": str(proc.get("created") or date.today().isoformat()),
        "app": proc.get("app"),
        "window": proc.get("window"),
        "screen": proc.get("screen"),
        "steps": [],
        "needs_you_steps": _steps_needing_you(steps),
        "notes": str(proc.get("notes") or "").strip(),
    }
    for step in steps:
        row = dict(step)
        row["label"] = describe_step(step)
        row["needs_you"] = bool(classify_step(step)[0])
        record["steps"].append(row)
    try:
        safe_io.atomic_write_json(path, record)
    except OSError as e:
        return False, ("I could not save that procedure (%s) — "
                       "nothing was written." % e), None
    return True, "Saved %r (%d steps)." % (name, len(steps)), str(path)


def load_procedure(name, procedures_dir=None):
    """Load one procedure by name or slug. Returns the dict, or
    None when there is no such procedure (a corrupt file is kept
    aside and also returns None, plainly)."""
    path = procedure_path(name, procedures_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        try:
            kept = safe_io.quarantine_corrupt(path)
            print(safe_io.corrupt_note(path, kept))
        except Exception:
            pass
        return None
    if not isinstance(data, dict) or not data.get("steps"):
        return None
    return data


def list_procedures(procedures_dir=None):
    """Every saved procedure, oldest first: {"name", "goal",
    "steps", "created", "needs_you_steps"} each. Unreadable
    files are skipped, never a crash."""
    base = Path(procedures_dir) if procedures_dir else PROCEDURES_DIR
    try:
        files = sorted(base.glob("*.json"))
    except OSError:
        return []
    rows = []
    for path in files:
        proc = load_procedure(path.stem, procedures_dir)
        if proc is None:
            continue
        rows.append({
            "name": proc.get("name") or path.stem,
            "slug": proc.get("slug") or path.stem,
            "goal": proc.get("goal") or "",
            "steps": len(proc.get("steps") or []),
            "created": proc.get("created") or "",
            "needs_you_steps": proc.get("needs_you_steps") or [],
        })
    return rows


def delete_procedure(name, procedures_dir=None):
    """Delete one procedure file. Returns (ok, message). The file
    is gone for good — there is no recycle bin here — so the
    caller (CLI / GUI) asks first."""
    path = procedure_path(name, procedures_dir)
    if not path.exists():
        return False, "There is no procedure called %r." % name
    try:
        path.unlink()
    except OSError as e:
        return False, ("I could not delete that procedure (%s) — "
                       "it is still there." % e)
    return True, "Deleted %r." % name


def render_procedure(proc):
    """A procedure as plain text the owner can read: name, goal,
    and every step in plain words, with needs-you steps marked."""
    if not isinstance(proc, dict):
        return "There is no such procedure."
    lines = ["Procedure: %s" % (proc.get("name") or "?")]
    if proc.get("goal"):
        lines.append("Goal: %s" % proc["goal"])
    if proc.get("app") or proc.get("window"):
        lines.append("App: %s%s" % (
            proc.get("app") or "?",
            (" (window: %s)" % proc["window"]) if proc.get("window")
            else ""))
    if proc.get("screen"):
        lines.append("Screen when recorded: %s" % (proc["screen"],))
    steps = proc.get("steps") or []
    lines.append("Steps (%d):" % len(steps))
    needs = set(proc.get("needs_you_steps") or _steps_needing_you(steps))
    for i, step in enumerate(steps):
        line = "  %d. %s" % (i + 1, describe_step(step))
        if i in needs:
            _flag, reason = classify_step(step)
            line += "  — NEEDS YOU: %s" % reason
        lines.append(line)
    if needs:
        lines.append("A replay stops at a step marked NEEDS YOU and "
                     "asks — it never does that step on its own.")
    return "\n".join(lines)


# --- Switches: the gate ------------------------------------------------

def switches_blocked(switches_path=None):
    """The plain reason watching / replaying is blocked right now,
    or None. Master OFF block (the same rule
    as the brain's switch_block — read here directly, because
    brain.switch_block() takes no path and the wiring and tests
    need to point at one file). There is NO watch_learn switch
    (Bunny, 2026-11-09 ~21:20 CST, all builds ~21:30): the
    owner's explicit ask ("watch record <name>", or the GUI's
    "Watch me do this" button) is the gate. A stale switches.json
    carrying a watch_learn key does not block either — the key is
    ignored. A missing or unreadable file blocks nothing, exactly
    like switch_block."""
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if not data.get("master", True):
        return "Master switch is OFF — tools are off. Turn the Master switch on in the Switches tab."
    return None


# --- The live engines: checked lazily, never at import ---------------

def recorder_available():
    """(ok, message): is the input recorder (pynput) installed?

    ``pynput`` is free, needs no admin on Windows
    (install it into Wren's own venv — see venv_pip), and is NOT
    bundled — this only reports whether it is here."""
    try:
        import pynput  # noqa: F401
    except Exception:
        return False, ("pynput is not installed, so I cannot watch "
                       "live input. Install it with: %s — or type "
                       "each step in plain words instead (see "
                       "parse_step_text)."
                       % venv_pip.venv_pip_command("pynput"))
    return True, "pynput is installed — live watching can run."


def engine_available():
    """(ok, message): is the replay engine (pyautogui) installed?

    ``pyautogui`` is free (install it into Wren's own venv —
    see venv_pip) and is NOT bundled — this only reports
    whether it is here."""
    try:
        import pyautogui  # noqa: F401
    except Exception:
        return False, ("pyautogui is not installed, so I cannot "
                       "replay clicks and keys. Install it with: "
                       "%s." % venv_pip.venv_pip_command("pyautogui"))
    return True, "pyautogui is installed — replay can run."


def _ensure_recorder():
    """Install pynput on first live-watch use (V36, Nov 18)
    and verify it imports — the same prove-it rule as the
    other libraries. Called only from an ACTION (starting a
    live watch), never from a status probe: recorder_available()
    stays the pure reporter. Returns (ok, msg). Never raises."""
    ok, msg = recorder_available()
    if ok:
        return True, msg
    ok, detail = venv_pip.ensure_packages(
        sys.executable, ["pynput"], timeout=180)
    if not ok:
        return False, detail
    return recorder_available()


def _ensure_engine():
    """Install pyautogui on first replay use (V36, Nov 18) —
    same shape as _ensure_recorder. Returns (ok, msg)."""
    ok, msg = engine_available()
    if ok:
        return True, msg
    ok, detail = venv_pip.ensure_packages(
        sys.executable, ["pyautogui"], timeout=180)
    if not ok:
        return False, detail
    return engine_available()


def screen_size():
    """The primary screen size as "WIDTHxHEIGHT", or None when it
    cannot be read (no engine installed, or no screen here)."""
    try:
        import pyautogui
        size = pyautogui.size()
        return "%sx%s" % (size.width, size.height)
    except Exception:
        return None


def foreground_window():
    """The title of the window in front right now, or None.

    Windows: the Win32 foreground window via ctypes (no install).
    Linux: ``xdotool`` when it is there. Anything else, or any
    failure, is None — a step simply has no window label then,
    and replay cannot check the window."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return None
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return None
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value or None
        except Exception:
            return None
    try:
        import shutil
        if not shutil.which("xdotool"):
            return None
        proc = subprocess.run(
            ["xdotool", "getwindowfocus", "getwindowname"],
            capture_output=True, text=True, timeout=2)
        title = (proc.stdout or "").strip()
        return title or None
    except Exception:
        return None


def capture_screen_hash():
    """A short hash of the screen right now, or None.

    Pillow's ImageGrab (Windows: built in; Linux: needs an X
    session). Only the hash is kept, in memory, for the
    before/after check during a verified replay — no screenshot
    is ever saved. None means the screen could not be read here."""
    try:
        from PIL import ImageGrab
        shot = ImageGrab.grab()
        small = shot.convert("L").resize((64, 36))
        return hashlib.md5(small.tobytes()).hexdigest()
    except Exception:
        return None


# --- Watching / replaying state (the visible indicator) --------------

_STATE = {"status": "idle", "procedure": None, "step": None,
          "steps_total": None}
_STOP = threading.Event()


def set_state(status, procedure=None, step=None, steps_total=None):
    """Set the visible state: "idle", "watching", or "replaying"."""
    _STATE.update({"status": status, "procedure": procedure,
                   "step": step, "steps_total": steps_total})


def current_state():
    """The current state dict (a copy)."""
    return dict(_STATE)


def state_text():
    """The indicator line, in plain words — what the GUI shows
    while watching or replaying, and "Idle." otherwise."""
    status = _STATE.get("status")
    name = _STATE.get("procedure") or "?"
    step = _STATE.get("step")
    total = _STATE.get("steps_total")
    if status == "watching":
        where = (" — step %s of %s" % (step, total)
                 if step and total else "")
        return ("WATCHING: %s%s. I am recording what is done — "
                "say stop any time." % (name, where))
    if status == "replaying":
        where = (" — step %s of %s" % (step, total)
                 if step and total else "")
        return ("REPLAYING: %s%s. I am doing the steps that were "
                "recorded — say stop any time." % (name, where))
    return "Idle."


def request_stop():
    """Ask watching / replaying to stop at the next step boundary."""
    _STOP.set()


def clear_stop():
    _STOP.clear()


def stop_requested():
    return _STOP.is_set()


# --- Recording ---------------------------------------------------------

# Keys that are modifiers on their own: pressing one alone is not
# a step, but holding one while pressing another key is part of
# that step ("ctrl+c").
_MODIFIERS = {"shift", "ctrl", "alt", "cmd", "win", "super",
              "ctrl_l", "ctrl_r", "shift_l", "shift_r",
              "alt_l", "alt_r", "alt_gr", "cmd_l", "cmd_r"}
_KEY_NAMES = {"Key.enter": "enter", "Key.tab": "tab",
              "Key.space": "space", "Key.backspace": "backspace",
              "Key.esc": "esc", "Key.escape": "esc",
              "Key.delete": "delete", "Key.up": "up",
              "Key.down": "down", "Key.left": "left",
              "Key.right": "right", "Key.home": "home",
              "Key.end": "end", "Key.page_up": "page_up",
              "Key.page_down": "page_down", "Key.insert": "insert",
              "Key.shift": "shift", "Key.ctrl": "ctrl",
              "Key.alt": "alt", "Key.cmd": "cmd",
              "Key.caps_lock": "caps_lock", "Key.num_lock": "num_lock"}


def _normalise_key_name(raw):
    """A pynput key value as a plain name ("Key.enter" -> "enter",
    a one-character key stays itself)."""
    if raw is None:
        return None
    text = str(raw)
    if text in _KEY_NAMES:
        return _KEY_NAMES[text]
    if text.startswith("Key."):
        return text[4:].lower()
    return text


def normalise_event(event):
    """One raw input event as a recorded step dict, or None when
    the event is not a step.

    Accepted shapes (the shapes a ``pynput`` listener hands over,
    or the same shapes written by hand in a test):
    - {"kind": "click", "x", "y", "button", "pressed"} — only a
      press is a step; a release is not.
    - {"kind": "key", "key", "pressed"} — a press is a step; a
      release only clears a held modifier (handled by the
      session, not here).
    - {"kind": "scroll", "dx", "dy"}.
    - {"kind": "type", "text"} — text typed as one step.
    - {"kind": "move", ...} — ignored: the cursor path between
      clicks is not replayed.
    An already-shaped step ({"action": "click", ...}) passes
    through unchanged."""
    if not isinstance(event, dict):
        return None
    if "action" in event:
        return dict(event)
    kind = event.get("kind")
    if kind == "click":
        if not event.get("pressed", True):
            return None
        try:
            x = int(event["x"])
            y = int(event["y"])
        except (KeyError, TypeError, ValueError):
            return None
        return {"action": "click", "x": x, "y": y,
                "button": str(event.get("button") or "left").lower()}
    if kind == "key":
        if not event.get("pressed", True):
            return None
        key = _normalise_key_name(event.get("key"))
        if not key:
            return None
        return {"action": "key", "key": key}
    if kind == "scroll":
        try:
            dx = int(event.get("dx") or 0)
            dy = int(event.get("dy") or 0)
        except (TypeError, ValueError):
            return None
        if dx == 0 and dy == 0:
            return None
        return {"action": "scroll", "dx": dx, "dy": dy}
    if kind == "type":
        text = str(event.get("text") or "")
        if not text:
            return None
        return {"action": "type", "text": text}
    return None


class RecordingSession:
    """One watching session: the owner asked Wren to watch one
    named task, and every input event is noted here until the
    owner says stop.

    Typed characters are coalesced: "h", "e", "l", "l", "o" become
    one step "Type 'hello'". A held modifier joins the key it
    modifies ("ctrl+c"). The pause before each step is kept as
    ``delay_before`` so a replay waits where the owner waited.
    The app / window in front is noted on each step when a
    ``window_fn`` is given (the live recorder passes
    ``foreground_window``); without one, steps carry no window
    and replay cannot check it — said plainly, never guessed."""

    def __init__(self, name, goal, window_fn=None, clock=None):
        self.name = str(name or "").strip()
        self.goal = str(goal or "").strip()
        self.window_fn = window_fn
        self.clock = clock or time.monotonic
        self.steps = []
        self.stopped = False
        self._typed = []
        self._held = set()
        self._last_time = None
        self._started = date.today().isoformat()

    # -- internals ---------------------------------------------------

    def _window_now(self):
        if self.window_fn is None:
            return None
        try:
            return self.window_fn() or None
        except Exception:
            return None

    def _delay(self, now):
        if self._last_time is None:
            return 0.0
        return round(max(0.0, now - self._last_time), 2)

    def _add_step(self, step, now):
        if len(self.steps) >= MAX_STEPS:
            return False
        step = dict(step)
        step["delay_before"] = self._delay(now)
        window = self._window_now()
        if window:
            step["window"] = window
        step["label"] = describe_step(step)
        self.steps.append(step)
        self._last_time = now
        return True

    def _flush_typed(self, now):
        """Turn buffered characters into one "type" step."""
        if not self._typed:
            return True
        text = "".join(self._typed)
        self._typed = []
        return self._add_step({"action": "type", "text": text}, now)

    # -- the owner doing things --------------------------------------

    def note_event(self, event, now=None):
        """Note one raw input event. Returns (ok, message).

        Releases only clear held modifiers. Modifier presses
        alone are not steps. Printable characters buffer into a
        "type" step; backspace edits that buffer when there is
        one. Anything else flushes the buffer first, then records
        its own step."""
        if self.stopped:
            return False, "Watching already stopped — nothing was recorded."
        now = self.clock() if now is None else now
        if not isinstance(event, dict):
            return False, "That was not an input event — nothing was recorded."
        kind = event.get("kind")
        # Key releases only clear a held modifier.
        if kind == "key" and not event.get("pressed", True):
            key = _normalise_key_name(event.get("key"))
            if key:
                self._held.discard(key)
            self._last_time = now
            return True, ""
        if kind == "move":
            return True, ""
        step = normalise_event(event)
        if step is None:
            return True, ""
        if step["action"] == "key":
            key = step["key"]
            if key in _MODIFIERS:
                self._held.add(key)
                self._last_time = now
                return True, ""
            if len(key) == 1 and key.isprintable() and not self._held:
                self._typed.append(key)
                self._last_time = now
                return True, ""
            if key == "backspace" and self._typed:
                self._typed.pop()
                self._last_time = now
                return True, ""
            if not self._flush_typed(now):
                return False, "Too many steps — watching stopped."
            if self._held:
                combo = "+".join(sorted(self._held) + [key])
                step = {"action": "key", "key": combo}
            if not self._add_step(step, now):
                return False, "Too many steps — watching stopped."
            return True, ""
        if step["action"] == "type":
            # Typed-as-one-step text joins the buffer, so a paste
            # and typed characters next to each other stay one step.
            self._typed.extend(list(step["text"]))
            self._last_time = now
            return True, ""
        if not self._flush_typed(now):
            return False, "Too many steps — watching stopped."
        if not self._add_step(step, now):
            return False, "Too many steps — watching stopped."
        return True, ""

    def note_step_text(self, text, now=None):
        """Note one step typed in plain words ("click 400,300",
        "type hello"). Returns (ok, message)."""
        if self.stopped:
            return False, "Watching already stopped — nothing was recorded."
        now = self.clock() if now is None else now
        step = parse_step_text(text)
        if step is None:
            return False, ("I could not read that as a step — say it "
                           "as 'click 400,300', 'type hello', 'press "
                           "enter', 'wait 3', or 'open notepad'. "
                           "Nothing was recorded.")
        if not self._flush_typed(now):
            return False, "Too many steps — watching stopped."
        if not self._add_step(step, now):
            return False, "Too many steps — watching stopped."
        return True, "Recorded: %s" % describe_step(step)

    def stop(self):
        """Stop watching. Buffered typing is flushed into a step."""
        if self.stopped:
            return
        self.stopped = True
        self._flush_typed(self.clock())
        set_state("idle")

    def finish(self, procedures_dir=None, overwrite=False):
        """Stop watching and save the steps as a named procedure.

        Returns (ok, procedure_or_None, message). No steps means
        nothing is saved — watching an empty task learns nothing."""
        self.stop()
        if not self.steps:
            return False, None, ("Nothing was recorded — no steps to "
                                 "save. Do the thing once while "
                                 "watching, then finish.")
        proc = {
            "name": self.name,
            "goal": self.goal,
            "created": self._started,
            "app": self.steps[0].get("window"),
            "window": self.steps[0].get("window"),
            "screen": screen_size(),
            "steps": [dict(s) for s in self.steps],
            "notes": "",
        }
        ok, msg, _path = save_procedure(
            proc, procedures_dir, overwrite=overwrite)
        if not ok:
            return False, None, msg
        return True, load_procedure(self.name, procedures_dir), msg


def begin_watch(name, goal, window_fn=None, switches_path=None):
    """Start watching one exact task the owner named.

    Returns (session_or_None, message). Refuses when the switches
    block it, when there is no name, or when there is no goal —
    watching needs to know what the task is for, so the owner
    can tell later whether it was learned right. Asking to watch
    observes nothing by itself; the session only records what
    the owner does after this call."""
    blocked = switches_blocked(switches_path)
    if blocked:
        return None, blocked
    name = str(name or "").strip()
    goal = str(goal or "").strip()
    if not name:
        return None, "Give the thing a name first — 'watch me do this' needs a name to save it under."
    if not goal:
        return None, ("Tell me what the task is first — I only watch "
                      "one exact task you name, never just anything.")
    session = RecordingSession(name, goal, window_fn=window_fn)
    # A fresh, explicit ask starts unstopped: an old stop from an
    # earlier run does not carry over into this one.
    clear_stop()
    set_state("watching", procedure=name, step=0,
              steps_total=None)
    return session, ("Watching: %s — do it once, one step at a time. "
                     "Say stop any time." % name)


def finish_watching(session, procedures_dir=None, overwrite=False):
    """Finish a session: stop watching, save the procedure.
    Returns (ok, procedure_or_None, message)."""
    if session is None:
        return False, None, "Nothing is being watched."
    return session.finish(procedures_dir, overwrite=overwrite)


# --- Replaying ---------------------------------------------------------

def _real_act(step):
    """One step through the real engine (pyautogui), or an honest
    refusal when it is not installed. "open" uses the OS launcher
    instead (os.startfile on Windows)."""
    action = step.get("action")
    if action == "wait":
        try:
            time.sleep(float(step.get("seconds", 1)))
        except (TypeError, ValueError):
            return False, "that wait step has no sensible number of seconds"
        return True, "waited %s seconds" % (step.get("seconds"))
    if action == "open":
        target = str(step.get("target") or "")
        if not target:
            return False, "that open step names nothing to open"
        try:
            if os.name == "nt":
                os.startfile(target)  # noqa: S606 - owner-named, no shell
            else:
                subprocess.Popen([target])
            return True, "opened %s" % target
        except Exception as exc:
            return False, ("could not open %s (%s)"
                           % (target, exc.__class__.__name__))
    ok, msg = _ensure_engine()
    if not ok:
        return False, msg
    import pyautogui
    try:
        if action == "click":
            pyautogui.click(step.get("x", 0), step.get("y", 0),
                            button=step.get("button") or "left")
            return True, "clicked %s, %s" % (step.get("x"), step.get("y"))
        if action == "type":
            pyautogui.typewrite(step.get("text", ""), interval=0.02)
            return True, "typed text"
        if action == "key":
            keys = str(step.get("key") or "enter").split("+")
            if len(keys) > 1:
                pyautogui.hotkey(*keys)
            else:
                pyautogui.press(keys[0])
            return True, "pressed %s" % (step.get("key"))
        if action == "scroll":
            pyautogui.scroll(step.get("dy", 0), step.get("dx", 0))
            return True, "scrolled"
        return False, "unknown action %r" % (action,)
    except Exception as exc:
        return False, ("that step failed (%s)" % exc.__class__.__name__)


def _sleep_interruptible(seconds, stop_event):
    """Sleep, waking early when a stop is asked for. Returns True
    when the full sleep ran, False when stopped early."""
    end = time.monotonic() + max(0.0, float(seconds))
    while True:
        if stop_event is not None and stop_event.is_set():
            return False
        if _STOP.is_set():
            return False
        remaining = end - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.1, remaining))


def _finish_replay(name, report, corrections="", record=None,
                   base=None):
    """Finish a replay report (Stage 4 S2, teach-by-correction):
    attach the owner's rules for the procedure, shown back
    before the run, and record the outcome. ``record`` is None
    (no outcome recorded — a stop, a needs-you step, a window
    mismatch, or an unverified step is not a failure of the
    procedure), True (a clean run clears a demotion), or False
    (a failed run demotes it, with the report's reason kept as
    the note). ``base`` is the corrections tree root (the
    procedures dir's tree root, or None for the real tree).
    The corrections module can never break a replay — a
    failure to read or write it is swallowed here."""
    out = dict(report)
    if corrections:
        out["corrections"] = corrections
    if record is not None:
        try:
            from tools import corrections as _corr
            _corr.record_outcome(name, bool(record),
                                 note=report.get("reason") or "",
                                 base=base)
        except Exception:
            pass
    return out


def replay_procedure(name, procedures_dir=None, engine=None,
                     stop_event=None, window_checker=None,
                     capture=None, verify=False,
                     start_index=0, switches_path=None):
    """Replay a saved procedure, on the owner's say-so, in the open.

    ``engine`` does one step -> (ok, note); without one the real
    engine runs (pyautogui, or an honest refusal when it is not
    installed). ``window_checker`` reports the window in front
    right now (a title string, or None when it cannot be read);
    when a step names a window and the checker names a different
    one, the replay stops — the window moved, so the clicks
    would land in the wrong place. ``capture`` returns a screen
    hash (see capture_screen_hash); with ``verify=True`` the hash
    must change after each step, or the replay stops unverified.
    Without a capture, steps are marked "not checked against the
    screen" and the summary says so plainly. ``start_index``
    resumes after a step the owner did by hand (see below).

    Returns {"ok", "status", "results", "stuck_step", "reason",
    "steps_done", "checked_screen"}. Status is one of "done",
    "needs_you", "stopped", "failed", "refused",
    "window_mismatch", "unverified". A needs-you step is NEVER
    performed: the replay stops before it, and the reason tells
    the owner to do that step by hand and resume after it with
    start_index. A stop — the owner's word, or
    master OFF — ends the replay between steps, never mid-step."""
    blocked = switches_blocked(switches_path)
    if blocked:
        return {"ok": False, "status": "refused", "results": [],
                "stuck_step": None, "reason": blocked,
                "steps_done": 0, "checked_screen": False}
    proc = load_procedure(name, procedures_dir)
    if proc is None:
        return {"ok": False, "status": "refused", "results": [],
                "stuck_step": None,
                "reason": "There is no procedure called %r." % name,
                "steps_done": 0, "checked_screen": False}
    # Stage 4 S2 — teach-by-correction: the owner's rules for
    # this procedure are shown back before it runs (and a
    # failed run demotes it, a clean run clears the demotion).
    # The corrections module can never break a replay: a
    # failure to read it means no show-back, nothing more.
    # The corrections live beside the procedures: the tree
    # root is the procedures dir's parent — or its parent's
    # parent when the dir sits under self/ (the real tree's
    # self/procedures/). Tests pass a tmp procedures dir
    # straight under the tmp root, and the same rule finds
    # it. Never writes into the real tree from a test.
    corrections_text = ""
    corrections_base = None
    if procedures_dir is not None:
        _pdir = Path(procedures_dir)
        if _pdir.parent.name == "self":
            corrections_base = _pdir.parent.parent
        else:
            corrections_base = _pdir.parent
    try:
        from tools import corrections as _corr
        corrections_text = _corr.show_back(
            name, base=corrections_base) or ""
    except Exception:
        corrections_text = ""
    steps = proc.get("steps") or []
    if start_index < 0 or start_index >= len(steps):
        return _finish_replay(name, {"ok": False, "status": "refused",
                                "results": [],
                                "stuck_step": None,
                                "reason": ("Start step %d is past the end — that "
                                           "procedure has %d steps."
                                           % (start_index + 1, len(steps))),
                                "steps_done": 0, "checked_screen": False},
                              corrections_text)
    act = engine or _real_act
    if engine is None:
        # "open" / "wait" steps need no engine — only refuse
        # outright when a click / type / key / scroll step is
        # actually reached. The check below runs per step.
        _engine_ok, _engine_msg = _ensure_engine()
    else:
        _engine_ok, _engine_msg = True, ""
    results = []
    checked_screen = bool(capture is not None and verify)
    # A fresh, explicit replay starts unstopped: an old stop from
    # an earlier run does not carry over into this one. A stop
    # asked for DURING this replay still ends it (checked below).
    clear_stop()
    set_state("replaying", procedure=proc.get("name"),
              step=start_index + 1, steps_total=len(steps))
    try:
        for number, step in enumerate(steps, 1):
            if number - 1 < start_index:
                continue
            set_state("replaying", procedure=proc.get("name"),
                      step=number, steps_total=len(steps))
            # Stops are checked between steps, never mid-step.
            if (stop_event is not None and stop_event.is_set()) \
                    or _STOP.is_set():
                return _finish_replay(name, {"ok": False, "status": "stopped",
                                        "results": results, "stuck_step": number,
                                        "reason": ("Stopped at step %d — the rest "
                                                   "was not done." % number),
                                        "steps_done": len(results),
                                        "checked_screen": checked_screen},
                                      corrections_text)
            mid_blocked = switches_blocked(switches_path)
            if mid_blocked:
                return _finish_replay(name, {"ok": False, "status": "stopped",
                                        "results": results, "stuck_step": number,
                                        "reason": ("Stopped at step %d: %s The rest "
                                                   "was not done."
                                                   % (number, mid_blocked)),
                                        "steps_done": len(results),
                                        "checked_screen": checked_screen},
                                      corrections_text)
            # The needs-you gate: stop BEFORE the step, ask the
            # owner to do it by hand, resume after it.
            needs_you, reason = classify_step(step)
            if needs_you:
                return _finish_replay(name, {"ok": False, "status": "needs_you",
                                        "results": results, "stuck_step": number,
                                        "reason": ("Stopped at step %d (%s): %s Do "
                                                   "that step by hand, then replay "
                                                   "again from step %d."
                                                   % (number, describe_step(step),
                                                      reason, number + 1)),
                                        "steps_done": len(results),
                                        "checked_screen": checked_screen},
                                      corrections_text)
            # The window guard: the clicks were recorded against
            # one window — a different window means they would
            # land in the wrong place.
            window = step.get("window")
            if window and window_checker is not None:
                try:
                    current = window_checker(step)
                except Exception:
                    current = None
                if current and current != window:
                    return _finish_replay(name, {"ok": False, "status": "window_mismatch",
                                            "results": results, "stuck_step": number,
                                            "reason": ("Stopped at step %d: the "
                                                       "window in front is %r, but "
                                                       "this step was recorded with "
                                                       "%r in front — the clicks "
                                                       "would land in the wrong "
                                                       "place. Bring %r forward and "
                                                       "replay again."
                                                       % (number, current, window,
                                                          window)),
                                            "steps_done": len(results),
                                            "checked_screen": checked_screen},
                                          corrections_text)
            # The recorded pause before this step (where the owner
            # waited, the replay waits too — capped, interruptible).
            delay = 0.0
            try:
                delay = float(step.get("delay_before") or 0.0)
            except (TypeError, ValueError):
                delay = 0.0
            if delay >= MIN_SLEEP_SECONDS:
                if not _sleep_interruptible(
                        min(delay, MAX_DELAY_SECONDS), stop_event):
                    return _finish_replay(name, {"ok": False, "status": "stopped",
                                            "results": results, "stuck_step": number,
                                            "reason": ("Stopped while waiting before "
                                                       "step %d." % number),
                                            "steps_done": len(results),
                                            "checked_screen": checked_screen},
                                          corrections_text)
            before_hash = None
            if capture is not None:
                try:
                    before_hash = capture()
                except Exception:
                    before_hash = None
            if engine is None and step.get("action") not in (
                    "wait", "open") and not _engine_ok:
                results.append({"step": step, "ok": False,
                                "note": _engine_msg, "verified": False})
                return _finish_replay(name, {"ok": False, "status": "failed",
                                        "results": results, "stuck_step": number,
                                        "reason": ("Stuck at step %d: %s"
                                                   % (number, _engine_msg)),
                                        "steps_done": len(results) - 1,
                                        "checked_screen": checked_screen},
                                      corrections_text, record=False,
                                      base=corrections_base)
            try:
                ok, note = act(step)
            except Exception as exc:
                ok, note = False, ("that step failed (%s)"
                                   % exc.__class__.__name__)
            verified = False
            verify_note = ""
            if capture is not None and verify:
                after_hash = None
                try:
                    after_hash = capture()
                except Exception:
                    after_hash = None
                if before_hash is not None and after_hash is not None:
                    if before_hash != after_hash:
                        verified = True
                        verify_note = "the screen changed after that step"
                    else:
                        verify_note = ("the screen did not change "
                                       "after that step")
                else:
                    verify_note = ("the screen could not be read "
                                   "after that step")
            elif capture is not None:
                verify_note = ("screen captured but not checked — "
                               "verify was not asked for")
            else:
                verify_note = ("not checked against the screen — "
                               "check the result yourself")
            results.append({"step": step, "ok": bool(ok), "note": note,
                            "verified": verified,
                            "verify_note": verify_note})
            if not ok:
                return _finish_replay(name, {"ok": False, "status": "failed",
                                        "results": results, "stuck_step": number,
                                        "reason": ("Stuck at step %d (%s): %s"
                                                   % (number, describe_step(step), note)),
                                        "steps_done": len(results) - 1,
                                        "checked_screen": checked_screen},
                                      corrections_text, record=False,
                                      base=corrections_base)
            if capture is not None and verify and not verified:
                return _finish_replay(name, {"ok": False, "status": "unverified",
                                        "results": results, "stuck_step": number,
                                        "reason": ("Stuck at step %d: I did the step "
                                                   "but could not verify it did "
                                                   "anything (%s) — so I am not "
                                                   "claiming it worked."
                                                   % (number, verify_note)),
                                        "steps_done": len(results) - 1,
                                        "checked_screen": checked_screen},
                                      corrections_text)
        done = len(steps) - start_index
        if checked_screen:
            reason = ("Replayed %d steps, each one checked against "
                      "the screen." % done)
        else:
            reason = ("Replayed %d steps — NOT checked against the "
                      "screen, so check the result yourself."
                      % done)
        return _finish_replay(name, {"ok": True, "status": "done", "results": results,
                                "stuck_step": None, "reason": reason,
                                "steps_done": done, "checked_screen": checked_screen},
                              corrections_text, record=True,
                              base=corrections_base)
    finally:
        set_state("idle")


def format_replay(report):
    """A replay report in plain words, for the CLI / GUI. The
    owner's corrections for the procedure (Stage 4 S2) come
    first, when there are any — the rule is shown back before
    the steps run, not after."""
    if not isinstance(report, dict):
        return "That replay returned nothing usable."
    lines = []
    corrections = (report.get("corrections") or "").strip()
    if corrections:
        lines.append(corrections)
        lines.append("")
    lines.append(report.get("reason") or "Replay finished.")
    for i, item in enumerate(report.get("results") or []):
        step = item.get("step") or {}
        mark = "done" if item.get("ok") else "failed"
        line = "  %d. %s — %s" % (i + 1, describe_step(step), mark)
        if item.get("note"):
            line += " (%s)" % item["note"]
        if item.get("verify_note"):
            line += " [%s]" % item["verify_note"]
        lines.append(line)
    return "\n".join(lines)


# --- The S3-4 hands: replay through the desktop ladder ---------------

def hands_status():
    """Which hands are here, in one place: the recorder, the
    replay engine, and the desktop ladder's rungs. Never raises."""
    try:
        from tools import desktop as _desk
        status = _desk.hands_status()
    except Exception:
        status = {"uia": False, "com": False, "blind": False,
                  "recorder": False,
                  "summary": "I could not check the desktop hands."}
    rec_ok, _rec_msg = recorder_available()
    eng_ok, _eng_msg = engine_available()
    status["recorder"] = bool(rec_ok)
    status["engine"] = bool(eng_ok)
    return status


def replay_with_desktop(name, procedures_dir=None, allowlist_base=None,
                        switches=None, stop_event=None, capture=None):
    """Replay a saved procedure through the desktop ladder
    (Stage 3 S3-4, tools/desktop.py) instead of straight through
    pyautogui.

    Each recorded step runs as an attended app-control step: the
    app_control switch + the S3-0 allowlist are checked, the
    step runs down the ladder (UIA first, blind input last),
    and every step is read back — a step with no verifiable
    result stops the replay instead of being claimed as done.
    The procedure names its app (its \"app\" field, or the window
    a step was recorded against); a procedure naming no app at
    all waits for the owner instead of being guessed at.

    On a machine with no Windows hands installed this refuses
    plainly — the same honest result as the direct replay —
    because there is nothing here that can click or type.
    Returns the same report shape as :func:`replay_procedure`:
    {\"ok\", \"status\", \"results\", \"stuck_step\", \"reason\",
    \"steps_done\", \"checked_screen\"}. Status is one of \"done\",
    \"needs_you\", \"stopped\", \"failed\", \"refused\".
    """
    from tools import desktop as _desk
    blocked = switches_blocked()
    if blocked:
        return {"ok": False, "status": "refused", "results": [],
                "stuck_step": None, "reason": blocked,
                "steps_done": 0, "checked_screen": False}
    proc = load_procedure(name, procedures_dir)
    if proc is None:
        return {"ok": False, "status": "refused", "results": [],
                "stuck_step": None,
                "reason": "There is no procedure called %r." % name,
                "steps_done": 0, "checked_screen": False}
    steps = proc.get("steps") or []
    if not steps:
        return {"ok": False, "status": "refused", "results": [],
                "stuck_step": None,
                "reason": "Procedure %r has no steps to replay."
                          % name,
                "steps_done": 0, "checked_screen": False}
    app = (proc.get("app") or "").strip().lower() or None
    results = []
    clear_stop()
    set_state("replaying", procedure=proc.get("name"),
              step=1, steps_total=len(steps))
    try:
        for number, step in enumerate(steps, 1):
            set_state("replaying", procedure=proc.get("name"),
                      step=number, steps_total=len(steps))
            if (stop_event is not None and stop_event.is_set()) \
                    or _STOP.is_set():
                return {"ok": False, "status": "stopped",
                        "results": results, "stuck_step": number,
                        "reason": ("Stopped at step %d — the rest "
                                   "was not done." % number),
                        "steps_done": len(results),
                        "checked_screen": bool(capture is not None)}
            needs_you, reason = classify_step(step)
            if needs_you:
                return {"ok": False, "status": "needs_you",
                        "results": results, "stuck_step": number,
                        "reason": ("Stopped at step %d (%s): %s Do "
                                   "that step by hand, then replay "
                                   "again from step %d."
                                   % (number, describe_step(step),
                                      reason, number + 1)),
                        "steps_done": len(results),
                        "checked_screen": bool(capture is not None)}
            step_app = app or (step.get("window") or "").strip().lower()
            desk_step = dict(step)
            desk_step["text"] = describe_step(step)
            desk_step["tool"] = "app_control"
            desk_step["app"] = step_app or None
            try:
                result = _desk.execute_app_step(
                    desk_step, switches=switches,
                    allowlist_base=allowlist_base, capture=capture)
            except Exception as exc:
                result = {"ok": False, "tool": "app_control",
                          "needs_you": False, "verified": False,
                          "read_back": "",
                          "note": ("that step failed (%s)"
                                   % exc.__class__.__name__)}
            results.append({"step": step, "ok": bool(result.get("ok")),
                            "note": result.get("note") or "",
                            "verified": bool(result.get("verified")),
                            "verify_note": (
                                result.get("read_back") or
                                "not checked against the screen — "
                                "check the result yourself")})
            if result.get("needs_you"):
                return {"ok": False, "status": "needs_you",
                        "results": results, "stuck_step": number,
                        "reason": ("Stopped at step %d (%s): %s"
                                   % (number, describe_step(step),
                                      result.get("note") or "")),
                        "steps_done": len(results) - 1,
                        "checked_screen": bool(capture is not None)}
            if not result.get("ok"):
                return {"ok": False, "status": "failed",
                        "results": results, "stuck_step": number,
                        "reason": ("Stuck at step %d (%s): %s"
                                   % (number, describe_step(step),
                                      result.get("note") or "")),
                        "steps_done": len(results) - 1,
                        "checked_screen": bool(capture is not None)}
            if not result.get("verified"):
                return {"ok": False, "status": "failed",
                        "results": results, "stuck_step": number,
                        "reason": ("Stuck at step %d: I did the step "
                                   "but could not verify it did "
                                   "anything — so I am not claiming "
                                   "it worked." % number),
                        "steps_done": len(results) - 1,
                        "checked_screen": bool(capture is not None)}
        return {"ok": True, "status": "done", "results": results,
                "stuck_step": None,
                "reason": ("Replayed %d steps through the desktop "
                           "ladder, each one read back."
                           % len(steps)),
                "steps_done": len(steps),
                "checked_screen": bool(capture is not None)}
    finally:
        set_state("idle")
