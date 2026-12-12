"""Safety floor (Stage 3 S3-0) — dry-run, per-app allowlist,
read-back verification, and shadow mode.

The floor the whole stage stands on, before any real clicking:
desktop control clicks, types, deletes, and installs, so the
first three things are the brakes, not the hands.

- **Dry-run, per job.** A job with ``dry_run=True`` logs every
  write it *would* have made and executes nothing. The log
  lives in ``runs/dry-run-<date>.md`` and is readable in the
  GUI and the CLI. A dry-run job never reaches the permission
  gate's allow path as a real action — the gate is not even
  asked, because there is nothing to allow. Dry-run is a
  per-job capability, not a switch and not the default gate:
  real clicks are allowed once Wren has planned the job out on
  its own — no owner approval step (Bunny, 2026-11-17) — and a
  job can be run as dry-run when she wants to see it first.
- **Per-app allowlist.** A plain file, ``self/app_allowlist.json``,
  shown on the Review & Permissions tab, revocable and addable
  any time. Everything not on it is refused plainly, and the
  refusal is recorded — the same shape as
  ``tools/chores.py:110`` ``_safe_folder()`` (resolve first,
  allowlist only, plain refusal for anything not on it). The
  allowlist is checked before a step runs, in the steps engine;
  the app executor itself arrives in S3-4.
- **Read-back verification as a step rule.** After every action,
  code reads the result back; a step that cannot verify its own
  result stops and reports plainly instead of guessing. The
  rule lives in :func:`check_readback` and the steps engine
  calls it for every executor result: for app and browser
  steps an "ok" with no verifiable evidence — no verified flag,
  no read-back, no note of what came back — counts as failed.
  A reply or a calculation is its own evidence (the reply came
  back); a click is never trusted alone.
- **Shadow mode.** Wren runs alongside the owner while she does
  a task herself, proposing step by step what it would have
  done at each step, live, and executing NOTHING. It differs
  from dry-run by being live and alongside: dry-run is a batch
  log of what a whole job would do, run in advance; shadow is
  one proposal at a time, while she works, paced by her. A
  shadow proposal that names an app not on the allowlist is a
  refusal, recorded, not a proposal to do it anyway.

No new switch: the floor has none on purpose, like the gate.
Deny-always still wins over everything, including dry-run and
shadow — neither ever executes a write, ever.

Stdlib only. Never raises — a failed log write, a missing
allowlist file, or an unreadable entry is a plain message,
never a crash.
"""

from __future__ import annotations

import json
import time
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
RUNS_DIR = BASE / "runs"
ALLOWLIST_FILE = "app_allowlist.json"

# Tools that touch another app (tools/steps_engine.py).
APP_CONTROL_TOOLS = ("app_control", "app", "click", "type", "control")
# Tools whose "ok" must carry read-back evidence (see check_readback).
READBACK_TOOLS = APP_CONTROL_TOOLS + ("browser", "open")

# The first apps (Bunny, talk-through 2026-11-12, Q46: Discord,
# Facebook, web browser, how to play video games, common stuff).
# "web" entries run in the browser rung (Stage 2 S2, built);
# "game-launcher" entries are launchers and players, not the
# games themselves; "common" entries are the everyday PC apps.
SEED_APPS = (
    {"id": "discord", "name": "Discord", "kind": "app",
     "note": "Chat with friends and community — text first, "
             "voice when it is built."},
    {"id": "facebook", "name": "Facebook", "kind": "web",
     "note": "In the web browser — reading and drafting, "
             "never posting without her yes."},
    {"id": "web-browser", "name": "Web browser", "kind": "browser",
     "note": "Chrome, Edge, or Firefox — the browser rung."},
    {"id": "steam", "name": "Steam", "kind": "game-launcher",
     "note": "Play games — launching and playing, nothing bought."},
    {"id": "epic-games", "name": "Epic Games", "kind": "game-launcher",
     "note": "Play games — launching and playing, nothing bought."},
    {"id": "notepad", "name": "Notepad", "kind": "common",
     "note": "Plain text notes."},
    {"id": "calculator", "name": "Calculator", "kind": "common",
     "note": "The everyday calculator."},
    {"id": "file-explorer", "name": "File Explorer", "kind": "common",
     "note": "Files and folders — looking and tidying, never "
             "deleting without her yes."},
    {"id": "libreoffice-writer", "name": "LibreOffice Writer",
     "kind": "common", "note": "Documents — reading and drafting."},
    {"id": "vlc", "name": "VLC media player", "kind": "common",
     "note": "Play video and audio."},
)


def _allowlist_path(base=None):
    """The allowlist file. ``base`` is the self dir (a test hook);
    production uses the tree's self/."""
    d = Path(base) if base else SELF_DIR
    return d / ALLOWLIST_FILE


def _load_json(path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, dict) else default


def _save_json(path, data):
    """Atomic save; returns (ok, message). Never raises."""
    try:
        from tools import safe_io
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write_json(path, data)
    except OSError as e:
        return False, ("I could not save that file (%s)." % e)
    return True, "Saved."


def default_allowlist():
    """The seed allowlist: the Q46 first apps, no refusals yet."""
    return {"apps": [dict(a) for a in SEED_APPS], "refusals": []}


def load_allowlist(base=None):
    """The allowlist as stored, seeded on first read. A missing
    or unreadable file reads as the seed — never a crash, and
    never an empty list that would refuse everything she asked
    for. The seed is only written to disk when an app is added
    or removed, or a refusal recorded."""
    data = _load_json(_allowlist_path(base), None)
    if data is None:
        return default_allowlist()
    apps = data.get("apps")
    if not isinstance(apps, list):
        data["apps"] = [dict(a) for a in SEED_APPS]
    if not isinstance(data.get("refusals"), list):
        data["refusals"] = []
    return data


def save_allowlist(data, base=None):
    """Write the allowlist back. Returns (ok, message)."""
    if not isinstance(data, dict) or not isinstance(
            data.get("apps"), list):
        return False, "That is not an allowlist I can save."
    return _save_json(_allowlist_path(base), data)


def list_apps(base=None):
    """The allowed apps, in file order."""
    return [dict(a) for a in load_allowlist(base).get("apps") or []]


def _match_app(app, entries):
    """The entry for an app id or name (case-insensitive), or
    None. An id matches its entry; a name matches the entry
    whose name it is."""
    needle = (app or "").strip().lower()
    if not needle:
        return None
    for entry in entries or []:
        if needle in ((entry.get("id") or "").lower(),
                      (entry.get("name") or "").lower()):
            return entry
    return None


def is_allowed(app, base=None):
    """(allowed, entry-or-None) for an app id or name."""
    entry = _match_app(app, load_allowlist(base).get("apps"))
    return (entry is not None, entry)


def add_app(app_id, name=None, kind="app", note="", base=None):
    """Add an app to the allowlist. Returns (ok, message). An
    app already on the list is not added twice."""
    app_id = (app_id or "").strip().lower()
    if not app_id:
        return False, "Name the app first — an id like 'discord'."
    data = load_allowlist(base)
    if _match_app(app_id, data["apps"]) is not None:
        return False, "%s is already on the allowlist." % app_id
    data["apps"].append({"id": app_id,
                         "name": (name or app_id).strip() or app_id,
                         "kind": (kind or "app").strip() or "app",
                         "note": (note or "").strip()})
    ok, msg = save_allowlist(data, base)
    return (ok, ("Added %s to the app allowlist." % app_id) if ok
            else msg)


def remove_app(app_id, base=None):
    """Take an app off the allowlist. Returns (ok, message).
    Removing is revoking: the app is refused from then on."""
    app_id = (app_id or "").strip().lower()
    data = load_allowlist(base)
    before = len(data["apps"])
    data["apps"] = [a for a in data["apps"]
                    if (a.get("id") or "").lower() != app_id
                    and (a.get("name") or "").lower() != app_id]
    if len(data["apps"]) == before:
        return False, "No app named %s is on the allowlist." % app_id
    ok, msg = save_allowlist(data, base)
    return (ok, ("Removed %s from the app allowlist — it is refused "
                 "from now on." % app_id) if ok else msg)


def record_refusal(app, reason, job_id=None, base=None):
    """A refused app is written down — what it was, why, and
    when. Returns the record, or None when it could not be
    written (the refusal itself still stands: the step stops)."""
    data = load_allowlist(base)
    rec = {"id": len(data.get("refusals") or []) + 1,
           "when": time.strftime("%Y-%m-%d %H:%M:%S"),
           "job_id": job_id or "",
           "app": (app or "").strip(),
           "reason": reason or "Not on the app allowlist."}
    data.setdefault("refusals", []).append(rec)
    ok, _msg = save_allowlist(data, base)
    return dict(rec) if ok else None


def list_refusals(base=None):
    """Every recorded allowlist refusal, oldest first."""
    return [dict(r) for r in load_allowlist(base).get("refusals") or []]


def check_step_app(step, base=None, job_id=None):
    """The allowlist check for one step. Returns
    (status, app, reason) where status is "ok", "refused", or
    "unknown":

    - "ok": the step names an app on the list, or names no app
      at all and is not an app-control step (the allowlist does
      not apply to it);
    - "refused": the step names an app that is not on the list
      — refused plainly, and the refusal is recorded;
    - "unknown": an app-control step that names no app — Wren
      cannot check a list against a step that does not say
      which app it means, so the step waits for the owner
      instead of being guessed at.

    The app comes from the step's "app" field, or from an
    allowlist app's name appearing in the step text."""
    step = step or {}
    tool = (step.get("tool") or "").strip().lower()
    app = (step.get("app") or "").strip()
    entries = load_allowlist(base).get("apps") or []
    if not app:
        text = (step.get("text") or "").lower()
        for entry in entries:
            name = (entry.get("name") or "").lower()
            if name and name in text:
                return "ok", entry.get("id"), None
            ident = (entry.get("id") or "").lower()
            if ident and ident in text:
                return "ok", entry.get("id"), None
    if not app:
        if tool in APP_CONTROL_TOOLS:
            return ("unknown", None,
                    "I don't know which app that step means — name "
                    "the app so I can check the allowlist before "
                    "it runs.")
        return "ok", None, None
    allowed, entry = is_allowed(app, base)
    if allowed:
        return "ok", entry.get("id"), None
    reason = ("refused — %r is not on the app allowlist, so I will "
              "not touch it. Add it on the Review tab first if you "
              "want me to." % app)
    record_refusal(app, reason, job_id=job_id, base=base)
    return "refused", app, reason


# --- Dry-run ---------------------------------------------------------

def dry_run_log_path(today=None, runs_dir=None):
    """Today's dry-run log file (it may not exist yet)."""
    day = today or date.today().isoformat()
    rdir = Path(runs_dir) if runs_dir else RUNS_DIR
    return rdir / ("dry-run-%s.md" % day)


def log_dry_run(job_id, step_text, tool=None, runs_dir=None,
                today=None):
    """Log what a dry-run step *would* have done, and execute
    nothing. Returns {"logged", "path", "detail"}."""
    text = (step_text or "").strip()
    if not text:
        return {"logged": False, "path": None,
                "detail": "There is no step to dry-run."}
    path = dry_run_log_path(today=today, runs_dir=runs_dir)
    line = ("- %s  DRY RUN (job %s): %s%s — logged only, nothing "
            "was executed.\n"
            % (time.strftime("%H:%M:%S"), job_id or "?",
               ("(tool: %s) " % tool) if tool else "", text))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError as e:
        return {"logged": False, "path": None,
                "detail": ("I could not write the dry-run log (%s)."
                           % e)}
    return {"logged": True, "path": str(path),
            "detail": ("Dry run — would have: %s (logged only, "
                       "nothing executed)." % text)}


def read_dry_run_log(today=None, runs_dir=None, max_lines=200):
    """Today's dry-run log as plain text, newest lines last —
    what Wren would have done, and did not. A missing log says
    so plainly instead of an empty page."""
    day = today or date.today().isoformat()
    path = dry_run_log_path(today=day, runs_dir=runs_dir)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ("No dry-run log for %s yet — nothing has been "
                "dry-run today." % day)
    if not lines:
        return ("The dry-run log for %s is empty." % day)
    if max_lines and len(lines) > max_lines:
        lines = lines[-max_lines:]
    return "\n".join(lines)


# --- Read-back verification (the step rule) ------------------------

def check_readback(step, result):
    """The read-back rule for one executor result. Returns
    (verified, note), or None when no rule applies to this
    step (the step's own verification stands).

    The rule applies to app and browser steps: an "ok" with no
    verifiable evidence — no verified flag, no read-back, no
    note of what came back — is NOT verified. The step stops
    and reports plainly instead of guessing. A reply or a
    calculation is its own evidence (the reply came back), so
    the rule does not apply to it; a click is never trusted
    alone. A failed step has nothing to verify — that is the
    executor's failure, not this rule's."""
    step = step or {}
    result = result or {}
    if not result.get("ok"):
        return None
    tool = ((result.get("tool") or step.get("tool") or "")
            .strip().lower())
    if tool not in READBACK_TOOLS:
        return None
    if result.get("verified") and (result.get("read_back")
                                   or (result.get("note") or "")
                                   .strip()):
        return True, ("verified: %s"
                      % " ".join(str(result.get("read_back")
                                    or result.get("note") or "")
                                 .split())[:200])
    return False, ("the step said it did that, but nothing came back "
                   "I could check it against — not verified, stopping "
                   "instead of guessing.")


# --- Shadow mode -----------------------------------------------------

class ShadowSession:
    """Wren alongside the owner while she does a task herself:
    one proposal at a time, live, paced by her, executing
    NOTHING. Every proposal is written to the shadow log the
    moment it is made (``runs/shadow-<date>.md``) — that is
    what makes it live, and what makes it different from a
    dry-run, which is a batch log of a whole job run in advance.

    A proposal naming an app not on the allowlist is a refusal,
    recorded, not a proposal to do it anyway. There is no
    executor in this class at all — there is nothing in it
    that could run a step, by design."""

    def __init__(self, task, runs_dir=None, allowlist_base=None,
                 today=None):
        self.task = (task or "").strip()
        self.runs_dir = Path(runs_dir) if runs_dir else RUNS_DIR
        self.allowlist_base = allowlist_base
        self.day = today or date.today().isoformat()
        self.id = "shadow-%s-%s" % (
            self.day, time.strftime("%H%M%S"))
        self.path = self.runs_dir / ("shadow-%s.md" % self.day)
        self.proposals = []
        self.started = time.strftime("%H:%M:%S")
        self._write("Shadow session %s started: %r — Wren proposes, "
                    "the owner does, nothing is executed."
                    % (self.id, self.task))

    def _write(self, line):
        """Append one line to the shadow log. Never raises; a
        failed write is returned as False, never a crash."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write("- %s  %s\n" % (time.strftime("%H:%M:%S"), line))
            return True
        except OSError:
            return False

    def propose(self, step_text, tool=None, app=None):
        """Propose what Wren would have done for this step, live,
        and execute nothing. Returns {"proposal", "executed":
        False, "allowed", "note"}. ``executed`` is always False
        — there is no code path here that runs anything."""
        text = (step_text or "").strip()
        if not text:
            return {"proposal": "", "executed": False,
                    "allowed": False,
                    "note": "There is no step to propose."}
        status, _app, reason = check_step_app(
            {"text": text, "tool": tool or "", "app": app or ""},
            base=self.allowlist_base)
        if status == "refused":
            proposal = ("I would NOT do that step — %s"
                        % (reason or "that app is not allowed."))
            allowed = False
        elif status == "unknown":
            proposal = ("I would have: %s — but I don't know which "
                        "app that step means, so I would have asked "
                        "you first." % text)
            allowed = True
        else:
            proposal = "I would have: %s" % text
            allowed = True
        rec = {"step": text, "tool": tool or "",
               "proposal": proposal, "executed": False,
               "allowed": allowed}
        self.proposals.append(rec)
        ok = self._write("SHADOW: %s (proposed only — nothing "
                         "executed.)" % proposal)
        note = "" if ok else ("I could not write the shadow log — "
                              "the proposal still stands, unlogged.")
        return {"proposal": proposal, "executed": False,
                "allowed": allowed, "note": note}

    def end(self):
        """Close the session. Returns the plain summary."""
        done = len(self.proposals)
        refused = sum(1 for p in self.proposals if not p["allowed"])
        summary = ("Shadow session over: %d proposal(s), %d refused, "
                   "0 executed. Log: %s"
                   % (done, refused, self.path))
        self._write("Shadow session %s ended: %d proposal(s), "
                    "0 executed." % (self.id, done))
        return summary


def start_shadow(task, runs_dir=None, allowlist_base=None,
                 today=None):
    """Start a shadow session for a task. Returns
    (session, error)."""
    task = (task or "").strip()
    if not task:
        return None, "Name the task first — there is nothing to shadow."
    try:
        return ShadowSession(task, runs_dir=runs_dir,
                             allowlist_base=allowlist_base,
                             today=today), None
    except Exception as e:
        return None, ("I could not start a shadow session (%s)."
                      % e.__class__.__name__)
