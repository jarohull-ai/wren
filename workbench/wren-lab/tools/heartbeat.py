"""The heartbeat (Bunny, Nov 22): Wren looks at its own lists and
thinks about them at random times, about every 10 minutes, checks
what it needs to do and makes sure it is actually doing it, so
nothing gets missed.

Settled answers: Q1 tell her right away; Q2 runs always (asleep /
away / there); Q3 BOTH the lists AND the real thing itself; Q4
pause-answer-continue, one brain takes turns. Plus memory
reflection: Wren thinks about its memories randomly on its own and
forms opinions, to be more aware.

House rules (design ~/workspace/v37-deep-test/HEARTBEAT-DESIGN.md):
never raises (a failed reader is skipped, the check continues);
deterministic first, brain only where thinking is the point; no new
switches (gated by think.proactive_allowed); the five protections
hold; routines are only noticed, never started; the heartbeat never
marks anything done itself.

This module is pure: it reads files and probes state, and writes
only its own store (self/heartbeat.json). It never touches the
talk path, the do-channel, or any door. The GUI tick composes these
functions; the CLI can call check() the same way.

Deviations from the design, found in the tree while building
(see HEARTBEAT-BUILD.md):
- tools/tasks.py statuses are "open"/"done"/"needs_you", not
  "todo/doing/done/cancelled/blocked" — the task checkers use the
  real shape (an open task's date is its last-note date).
- A day item's proof is usually a file path (report_path) or a
  filename ("notes.txt (written and read back)"); the proof check
  extracts a path-like token and looks it up under the tree.
- store_row clamps confidence to an int, so an opinion row stores
  confidence 40 (the same number the day review stores for its
  reflections), not the string "plausible".
- A proof-gone item is NOT re-marked needs-you by the heartbeat:
  the finding asks her and she decides (the design's §3.2 and §7.2
  disagree here; §7.2 — heartbeat writes stay inside its own
  store — wins).
- Routines have no due/schedule concept in tools/routines.py, so
  a missed routine run is a heuristic: a routine that ran on 2+
  of the last 7 days but has no run for yesterday.
- The design gates the heartbeat on proactive_allowed (think-and-
  speak or alive must be on), so turning those off turns the whole
  heartbeat off. Bunny's Q2 said "always" — if that gate ever
  blocks a check she expects, that is a decision for her later,
  not V40.
"""

import hashlib
import json
import random
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from tools import health_watch as _hw

BASE = Path(__file__).resolve().parent.parent

HEARTBEAT_FILENAME = "heartbeat.json"

# Cadence: a random interval drawn uniformly from 7-13 minutes
# (mean 10) after each check. Never a fixed clock.
INTERVAL_MIN_SECONDS = 7 * 60
INTERVAL_MAX_SECONDS = 13 * 60

# Reflection cadence: about 1 in 4 heartbeat checks, brain free.
REFLECTION_EVERY_N = 4

# Stored opinion rows: same cap shape as the day review's
# reflections (REFLECTION_MAX = 8).
OPINION_MAX_LIVE = 8

# Thresholds reused from the health watch, so the two systems
# never disagree about what "stuck" or "old" means.
LOOP_OLD_DAYS = _hw.LOOP_OLD_DAYS
DEADLINE_NO_PROGRESS_DAYS = _hw.DEADLINE_NO_PROGRESS_DAYS
TASK_FAILURES_STUCK = _hw.TASK_FAILURES_STUCK

# A missed reminder is surfaced once it is this far past due
# (the reminder tick itself asks once per tick, earliest first;
# the heartbeat covers the backlog behind it).
REMINDER_MISSED_DAYS = 2

# A task with no update in this long is stuck.
TASK_STALE_DAYS = 7

# A queued long-run task waiting this long with nothing running.
QUEUE_WAIT_DAYS = 7

_FILE_TOKEN_RE = re.compile(r"^[\w\-./]+$")
_WRITE_NAME_RE = re.compile(r"^[\w\-]+\.[\w]{1,5}$")


def gate_ok(switches):
    """The one proactive gate, shared: may the heartbeat run
    at all? Master off means nothing
    proactive happens; think-and-speak (or Alive) must be on.
    The GUI tick and the CLI both consult this before any
    check or telling. Never raises."""
    try:
        from tools import think as _think
        ok, _reason = _think.proactive_allowed(switches or {})
        return bool(ok)
    except Exception:
        return False


def _today(today=None):
    if today is None:
        return date.today()
    if isinstance(today, str):
        try:
            return date.fromisoformat(today)
        except ValueError:
            return date.today()
    return today


def _parse_date(value, today=None):
    """A YYYY-MM-DD string (or date) -> date, or None."""
    try:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value).strip()[:10])
    except (ValueError, TypeError, AttributeError):
        return None


def _days_ago(when, today=None):
    day = _today(today)
    d = _parse_date(when)
    if d is None:
        return None
    return (day - d).days


def _key_hash(text):
    return hashlib.sha1(str(text or "").encode("utf-8")).hexdigest()[:8]


def _one_line(text, limit=160):
    return " ".join(str(text or "").split())[:limit].strip()


# ---------------------------------------------------------------------------
# State: self/heartbeat.json — what was told, what is unseen, when
# to check next. The lists themselves are the truth; this store
# remembers only bookkeeping, never a copy of the lists.
# ---------------------------------------------------------------------------

def default_state():
    return {
        "next_check_at": 0,
        "last_check_at": 0,
        "check_count": 0,
        "told": {},
        "unseen": [],
        "muted": {},
        "reflection_watermark": {"last_row_id": 0, "last_at": 0},
    }


def state_path(base=None):
    root = Path(base) if base else BASE
    return root / "self" / HEARTBEAT_FILENAME


def load_state(path=None):
    """The heartbeat store, or a blank one when missing or
    corrupt. A corrupt store loses only bookkeeping — the
    lists are the truth, so the worst case is one repeated
    telling. Never raises."""
    try:
        p = Path(path) if path else state_path()
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default_state()
        state = default_state()
        for key, value in data.items():
            if key in state:
                state[key] = value
        if not isinstance(state.get("told"), dict):
            state["told"] = {}
        if not isinstance(state.get("unseen"), list):
            state["unseen"] = []
        if not isinstance(state.get("muted"), dict):
            state["muted"] = {}
        if not isinstance(state.get("reflection_watermark"), dict):
            state["reflection_watermark"] = {"last_row_id": 0,
                                             "last_at": 0}
        return state
    except Exception:
        return default_state()


def save_state(state, path=None):
    """Write the store, atomically. Never raises."""
    try:
        from tools import safe_io
        p = Path(path) if path else state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write_json(p, state)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Cadence
# ---------------------------------------------------------------------------

def draw_next_due(now=None, rng=None):
    """The next due time: now plus a uniform 7-13 minute draw
    (mean 10). Seedable for tests."""
    now = now if now is not None else time.time()
    r = rng or random
    return float(now) + r.randint(INTERVAL_MIN_SECONDS,
                                  INTERVAL_MAX_SECONDS)


def is_due(state, now=None):
    """Is a check due? Missing state means due now."""
    now = now if now is not None else time.time()
    try:
        return float(now) >= float((state or {}).get(
            "next_check_at") or 0)
    except (TypeError, ValueError):
        return True


def advance_after_check(state, now=None, rng=None):
    """Stamp this check and draw the next due time. A due check
    that waits because Wren is busy is late, not lost — the
    caller simply does not advance until the check runs, so the
    interval is never re-drawn and the check is never skipped."""
    now = now if now is not None else time.time()
    state["last_check_at"] = float(now)
    state["check_count"] = int(state.get("check_count") or 0) + 1
    state["next_check_at"] = draw_next_due(now, rng=rng)
    return state


def reflection_due(state):
    """About 1 in 4 checks gets a reflection round."""
    return int(state.get("check_count") or 0) % REFLECTION_EVERY_N == 0


# ---------------------------------------------------------------------------
# Delivery store: told once a day, one short re-surface the next
# day when still true and still unseen, then silence until the
# item changes. "Leave it" mutes the telling without deleting
# the item (the GUI wires the reply to mark_muted; until then
# the re-surface bound still holds).
# ---------------------------------------------------------------------------

def _told_entry(state, key):
    entry = (state.get("told") or {}).get(key)
    return entry if isinstance(entry, dict) else None


def should_tell(state, key, today=None, last_owner_at=None):
    """May this finding be told now? Returns (tell, short):
    tell False when it was already told today, or told
    yesterday and already re-surfaced, or muted. short True
    for the one next-day re-surface, in shorter words. A
    finding counts as seen when the owner replied after it was
    told (last_owner_at past the told time). Never raises."""
    try:
        day = _today(today)
        if key in (state.get("muted") or {}):
            return False, False
        entry = _told_entry(state, key)
        if entry is None:
            return True, False
        told_day = _parse_date(entry.get("date"))
        if told_day is None:
            return True, False
        if told_day >= day:
            return False, False
        if (day - told_day).days > 1:
            # Told more than a day ago and still true: it is a
            # fresh telling again (the item changed, or the
            # store is stale) — tell it in full.
            return True, False
        if entry.get("resurfaced"):
            return False, False
        told_at = entry.get("at")
        if last_owner_at is not None and told_at is not None:
            try:
                if float(last_owner_at) > float(told_at):
                    return False, False
            except (TypeError, ValueError):
                pass
        return True, True
    except Exception:
        return True, False


def mark_told(state, key, today=None, at=None, resurfaced=False):
    """Record a telling. Never raises."""
    try:
        day = _today(today)
        entry = _told_entry(state, key) or {}
        entry["date"] = day.isoformat()
        entry["at"] = float(at if at is not None else time.time())
        if resurfaced:
            entry["resurfaced"] = True
        state.setdefault("told", {})[key] = entry
    except Exception:
        pass
    return state


def mark_muted(state, key, today=None):
    """She said "leave it": stop telling this finding without
    deleting the underlying item. If the item later changes
    state its key changes, and the heartbeat notices the
    change like any other. Never raises."""
    try:
        state.setdefault("muted", {})[key] = _today(today).isoformat()
    except Exception:
        pass
    return state


def is_muted(state, key):
    try:
        return key in (state.get("muted") or {})
    except Exception:
        return False


def park_unseen(state, findings):
    """Findings found while busy: parked, in order, to be
    delivered on the next free tick (never held for a
    10-minute idle pause). A finding already parked is not
    parked twice. Never raises."""
    try:
        parked = state.setdefault("unseen", [])
        have = {f.get("key") for f in parked if isinstance(f, dict)}
        for finding in findings or []:
            if not isinstance(finding, dict):
                continue
            key = finding.get("key")
            if not key or key in have:
                continue
            parked.append({"key": key,
                           "line": finding.get("line", ""),
                           "fix": finding.get("fix", ""),
                           "subject": finding.get("subject", "")})
            have.add(key)
    except Exception:
        pass
    return state


def take_unseen(state):
    """Take the parked findings, oldest first, and clear the
    park. Never raises."""
    try:
        unseen = list(state.get("unseen") or [])
        state["unseen"] = []
        return [f for f in unseen if isinstance(f, dict)]
    except Exception:
        return []


def filter_fresh(findings, state, today=None, last_owner_at=None):
    """Split findings into (tell, tell_short): full tellings and
    the one next-day short re-surface. Never raises."""
    tell, short = [], []
    try:
        for finding in findings or []:
            if not isinstance(finding, dict):
                continue
            key = finding.get("key")
            if not key:
                continue
            ok, is_short = should_tell(state, key, today=today,
                                       last_owner_at=last_owner_at)
            if not ok:
                continue
            if is_short:
                short.append(finding)
            else:
                tell.append(finding)
    except Exception:
        return list(findings or []), []
    return tell, short


def short_line(finding):
    """The next-day re-surface, in shorter words. DISPLAY text
    (Review tab) — never spoken verbatim (V40.7: the brain
    phrases what, if anything, to say about a finding)."""
    subject = _one_line((finding or {}).get("subject") or
                        (finding or {}).get("line") or "", 80)
    if subject:
        return "Still stuck on %s — want me to try again?" % subject
    return "That is still stuck — want me to try again?"


def finding_facts(finding):
    """One finding as plain FACTS for the brain: what is stuck
    or waiting, and the open question it leaves — never a
    sentence to read out. The brain phrases what (if
    anything) to say about it, in its own words (V40.7). The
    finding's ``line``/``fix`` stay as DISPLAY text (Review
    tab); this is what speech is built from. Never raises."""
    try:
        finding = finding or {}
        line = " ".join((finding.get("line") or "").split())
        fix = " ".join((finding.get("fix") or "").split())
        subject = " ".join((finding.get("subject") or "").split())
        parts = []
        if line:
            parts.append(line)
        if fix:
            parts.append(fix)
        if not parts and subject:
            parts.append(subject)
        return " ".join(parts)
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# List checkers — each takes plain inputs and returns findings in
# the health-watch shape: {key, line, fix, subject}. A throwing
# checker contributes nothing; check() guards each one. ``line``
# and ``fix`` are DISPLAY text (Review tab) — never spoken
# verbatim (V40.7): speech is built from finding_facts() and
# phrased by the brain, in its own words.
# ---------------------------------------------------------------------------

def check_tasks(tasks, today=None):
    """tasks.md tasks (real statuses: open / done / needs_you).
    An open task's date is its last-note date, so "no update in
    N days" is the stuck signal. Returns findings."""
    found = []
    day = _today(today)
    try:
        for task in tasks or []:
            if not isinstance(task, dict):
                continue
            text = _one_line(task.get("text"), 100)
            if not text:
                continue
            status = (task.get("status") or "").strip()
            project = (task.get("project") or "personal").strip()
            key_base = "%s:%s" % (project, _key_hash(text))
            note = _one_line(task.get("note"), 120)
            if status == "needs_you":
                line = "That task is waiting on you: %s." % text
                if note:
                    line += " %s" % note
                found.append({
                    "key": "task_needs_you:" + key_base,
                    "line": line,
                    "fix": "Shall I carry on with it, or leave it waiting?",
                    "subject": text})
                continue
            if status != "open":
                continue
            # A step waiting on her rolls up to the task.
            step_note = ""
            for step in task.get("steps") or []:
                if isinstance(step, dict) \
                        and (step.get("status") or "") == "needs_you":
                    step_note = _one_line(step.get("note")
                                          or step.get("text"), 120)
                    break
            if step_note:
                found.append({
                    "key": "task_needs_you:" + key_base,
                    "line": ("That task is waiting on you: %s — %s."
                             % (text, step_note)),
                    "fix": "Shall I carry on with it, or leave it waiting?",
                    "subject": text})
                continue
            age = _days_ago(task.get("date"), day)
            if age is not None and age >= TASK_STALE_DAYS:
                done_steps = [s for s in (task.get("steps") or [])
                              if isinstance(s, dict)
                              and s.get("status") == "done"]
                if done_steps:
                    line = ("That task has not moved in %d days: %s — "
                            "some steps are done, but it is still open."
                            % (age, text))
                else:
                    line = ("That task has not moved in %d days: %s."
                            % (age, text))
                found.append({
                    "key": "task_stuck:" + key_base,
                    "line": line,
                    "fix": "Shall I look at why it is stuck, or leave it?",
                    "subject": text})
    except Exception:
        return found
    return found


def check_day_states(day_states, today=None):
    """Day and routine states: failed items, needs-you items,
    and days that passed with items still open (missed=True).
    day_states is a list of (date_str, state_dict). A routine
    state is the same shape, kind "routine". Returns findings."""
    found = []
    day = _today(today)
    try:
        for date_str, state in day_states or []:
            if not isinstance(state, dict):
                continue
            kind = (state.get("kind") or "day").strip()
            name = (state.get("routine_name") or "").strip()
            what = ("the %s routine" % name) if kind == "routine" \
                else ("that day" if not date_str
                      else "the day %s" % date_str)
            for index, item in enumerate(state.get("items") or []):
                if not isinstance(item, dict):
                    continue
                text = _one_line(item.get("text"), 100)
                if not text:
                    continue
                status = (item.get("status") or "").strip()
                reason = _one_line(item.get("reason")
                                   or item.get("note"), 120)
                key_base = "%s:%d" % (date_str or "?", index)
                if status == "failed":
                    line = "That %s item failed: %s." % (what, text)
                    if reason:
                        line += " %s" % reason
                    found.append({
                        "key": "day_failed:" + key_base,
                        "line": line,
                        "fix": "Shall I try it again, or leave it?",
                        "subject": text})
                elif status == "needs-you":
                    line = "That %s item is waiting on you: %s." \
                        % (what, text)
                    if reason:
                        line += " %s" % reason
                    found.append({
                        "key": "day_needs_you:" + key_base,
                        "line": line,
                        "fix": "What does it need?",
                        "subject": text})
            if state.get("missed"):
                open_items = [i for i in (state.get("items") or [])
                              if isinstance(i, dict)
                              and (i.get("status") or "") in
                              ("todo", "doing")]
                if open_items:
                    names = ", ".join(
                        _one_line(i.get("text"), 40)
                        for i in open_items[:2])
                    found.append({
                        "key": "day_missed:%s" % (date_str or "?"),
                        "line": ("That day passed with %d item(s) still "
                                 "open: %s." % (len(open_items), names)),
                        "fix": "Shall I carry them over, or leave them?",
                        "subject": names})
    except Exception:
        return found
    return found


def check_routine_missed(routine_runs, today=None):
    """A routine that ran on 2+ of the last 7 days but has no
    run for yesterday never ran when it usually does.
    routine_runs is a list of (slug, date_str). Routines have
    no due/schedule concept in tools/routines.py, so this is a
    heuristic, said as one — never a claim of a schedule.
    Returns findings."""
    found = []
    day = _today(today)
    try:
        yesterday = (day - timedelta(days=1)).isoformat()
        week_ago = (day - timedelta(days=7)).isoformat()
        by_slug = {}
        for slug, date_str in routine_runs or []:
            if not slug or not date_str:
                continue
            by_slug.setdefault(slug, set()).add(str(date_str))
        for slug in sorted(by_slug):
            dates = by_slug[slug]
            recent = {d for d in dates if week_ago <= d < day.isoformat()}
            if len(recent) >= 2 and yesterday not in dates:
                found.append({
                    "key": "routine_missed:%s:%s" % (slug, yesterday),
                    "line": ("That %s routine did not run yesterday — "
                             "it usually does." % slug),
                    "fix": "Shall I run it now, or leave it?",
                    "subject": "%s routine" % slug})
    except Exception:
        return found
    return found


def check_reminders_missed(missed, today=None):
    """Missed reminders (due before today, never fired, not yet
    asked about — reminder_tick.missed_now's shape): one
    finding each, once 2+ days past due. The reminder tick
    itself asks once per tick, earliest first; this covers
    the backlog behind it. missed is a list of reminder
    dicts with text and a due date. Returns findings."""
    found = []
    day = _today(today)
    try:
        for item in missed or []:
            if not isinstance(item, dict):
                continue
            text = _one_line(item.get("text") or item.get("name"), 100)
            if not text:
                continue
            due = _parse_date(item.get("date") or item.get("due")
                              or item.get("when"))
            age = (day - due).days if due is not None else None
            try:
                overdue = int(item.get("days_overdue"))
                if age is None or overdue > age:
                    age = overdue
            except (TypeError, ValueError):
                pass
            if age is None or age < REMINDER_MISSED_DAYS:
                continue
            key = "reminder_missed:%s" % _key_hash(text + "|" + str(due))
            found.append({
                "key": key,
                "line": ("That reminder missed: %s — it was due %s."
                         % (text, due.isoformat())),
                "fix": "Did you make it, or shall I set it again?",
                "subject": text})
    except Exception:
        return found
    return found


def check_longrun(state, today=None):
    """The long-run queue state (self/longrun.json): paused
    with a reason, or a queued task waiting a long time with
    nothing running. Returns findings."""
    found = []
    day = _today(today)
    try:
        state = state or {}
        if state.get("paused"):
            reason = _one_line(state.get("pause_reason")
                               or "paused", 140)
            found.append({
                "key": "longrun_paused",
                "line": "The long-run queue paused itself: %s." % reason,
                "fix": ("Shall I look at why it keeps failing, or "
                        "leave it paused?"),
                "subject": "long-run queue"})
        failures = 0
        try:
            failures = int(state.get("failures_in_a_row") or 0)
        except (TypeError, ValueError):
            failures = 0
        if failures >= TASK_FAILURES_STUCK and not state.get("paused"):
            stuck = _hw.check_task_stuck(failures)
            if stuck:
                found.append({
                    "key": "longrun_paused",
                    "line": stuck["line"],
                    "fix": stuck["fix"],
                    "subject": "long-run queue"})
        for item in state.get("queue") or []:
            if not isinstance(item, dict):
                continue
            if item.get("done") or item.get("failed"):
                continue
            age = _days_ago(item.get("added"), day)
            if age is not None and age >= QUEUE_WAIT_DAYS:
                text = _one_line(item.get("text"), 100)
                if not text:
                    continue
                found.append({
                    "key": "longrun_waiting:" + _key_hash(text),
                    "line": ("That queued task has been waiting %d "
                             "days: %s." % (age, text)),
                    "fix": "Shall I run it now, or leave it waiting?",
                    "subject": text})
                break
    except Exception:
        return found
    return found


def check_open_loops(rows, today=None):
    """Live "Open loop:" memory rows 7+ days old. A young loop
    is still open, not yet a finding — the heartbeat is a
    check, not a nag. Returns findings."""
    found = []
    day = _today(today)
    try:
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            if row.get("status") != "live":
                continue
            text = str(row.get("text") or "")
            if not text.startswith("Open loop: "):
                continue
            loop = text[len("Open loop: "):].strip()
            if len(loop) < 8:
                continue
            age = _days_ago(row.get("created"), day)
            if age is None or age < LOOP_OLD_DAYS:
                continue
            found.append({
                "key": "loop_old:" + _key_hash(loop),
                "line": "Open loop %d days old: %s." % (age, loop),
                "fix": "Shall I draft a follow-up, or is this one closed?",
                "subject": loop})
    except Exception:
        return found
    return found


def check_deadlines(deadlines, today=None):
    """Deadlines due within 2 days with no progress noted —
    the health watch's threshold and wording shape, one
    finding per deadline (the watch itself returns only the
    first). Returns findings."""
    found = []
    day = _today(today)
    try:
        for d in deadlines or []:
            if not isinstance(d, dict) or d.get("done"):
                continue
            when = _parse_date(d.get("date"))
            if when is None:
                continue
            left = (when - day).days
            if 0 <= left <= DEADLINE_NO_PROGRESS_DAYS \
                    and not (d.get("note") or "").strip():
                text = _one_line(d.get("text"), 100)
                found.append({
                    "key": "deadline_no_progress:"
                           + _key_hash(text + "|" + when.isoformat()),
                    "line": ("Deadline in %d day(s) with no progress "
                             "noted: %s (%s)."
                             % (left, text, when.isoformat())),
                    "fix": "Want to work on it now, or move the date?",
                    "subject": text})
    except Exception:
        return found
    return found


# ---------------------------------------------------------------------------
# Real-state checks (Q3, leg b): the list says one thing, the real
# thing says another. A check that cannot be done is never filled
# in with a guess — it is simply not a finding.
# ---------------------------------------------------------------------------

def _find_proof_file(name, base=None):
    """Where a written file lives: the tree root, workbench/,
    any project's folder, or runs/. Returns the Path, or None
    when no such file exists anywhere Wren writes."""
    try:
        root = Path(base) if base else BASE
        name = str(name or "").strip().strip("\"'").strip()
        if not name or "/" in name.replace("\\", "/") and \
                ".." in name.replace("\\", "/").split("/"):
            return None
        candidates = [root / name, root / "workbench" / name,
                      root / "runs" / name]
        for project_dir in (root / "projects").iterdir() \
                if (root / "projects").is_dir() else []:
            if project_dir.is_dir():
                candidates.append(project_dir / name)
        for candidate in candidates:
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
        return None
    except Exception:
        return None


def extract_file_proof(proof):
    """The file a proof string names, or None. Proofs look like
    a report path ("runs/report-....json"), a filename
    ("notes.txt (written and read back)"), or a plain sentence
    ("the plan ran clean (job 12)") — only the first two name
    a file. Never a guess: a token must look like a filename
    (letters, digits, - _ . /) and carry an extension or a
    slash. Never raises."""
    try:
        for token in re.split(r"[\s(),;]+", str(proof or "")):
            token = token.strip().strip("\"'").strip()
            if not token or len(token) > 200:
                continue
            if not _FILE_TOKEN_RE.match(token):
                continue
            last = token.rsplit("/", 1)[-1]
            if "." in last and _WRITE_NAME_RE.match(last):
                return token
            if "/" in token and "." in last:
                return token
        return None
    except Exception:
        return None


def check_file_state(path, since=None):
    """A file's real state: "ok", "missing", "empty", or "stale"
    (modified before `since`, a date or epoch). Never raises."""
    try:
        p = Path(path)
        if not p.is_file():
            return "missing"
        try:
            if p.stat().st_size == 0:
                return "empty"
        except OSError:
            return "missing"
        if since is not None:
            try:
                if isinstance(since, (int, float)):
                    stamp = float(since)
                else:
                    d = _parse_date(since)
                    stamp = datetime(d.year, d.month, d.day).timestamp() \
                        if d is not None else None
                if stamp is not None and p.stat().st_mtime < stamp:
                    return "stale"
            except (OSError, TypeError, ValueError):
                pass
        return "ok"
    except Exception:
        return "missing"


def check_process_alive(name, processes):
    """Is a program with this name running? `processes` is a
    list of process names (the caller supplies the real list;
    tests pass a fake one). A name match only — running says
    nothing about what the program is doing. Returns True,
    False, or None when the list itself is unusable. Never
    raises."""
    try:
        if processes is None:
            return None
        want = str(name or "").strip().lower()
        if not want:
            return None
        for proc in processes:
            if want in str(proc or "").lower():
                return True
        return False
    except Exception:
        return None


def check_day_item_proofs(day_states, base=None, today=None):
    """Re-verify what a day item's proof claims. Three
    disagreements, each a finding — and in none of them does
    the heartbeat re-mark the item; she decides:
    - done + proof file gone/empty -> "I marked this done but
      the file is gone. Shall I do it again?"
    - todo/doing + the deliverable file already there -> "this
      looks done already. Shall I mark it done?"
    - failed + the deliverable file there now -> the failure
      note is stale. Returns findings."""
    found = []
    day = _today(today)
    try:
        from tools import steps_engine as _se
        derive = _se._derive_write_from_task
    except Exception:
        derive = None
    try:
        for date_str, state in day_states or []:
            if not isinstance(state, dict):
                continue
            for index, item in enumerate(state.get("items") or []):
                if not isinstance(item, dict):
                    continue
                text = _one_line(item.get("text"), 100)
                if not text:
                    continue
                status = (item.get("status") or "").strip()
                key_base = "%s:%d" % (date_str or "?", index)
                if status == "done":
                    proof = item.get("proof")
                    named = extract_file_proof(proof)
                    if not named:
                        continue
                    found_file = _find_proof_file(named, base)
                    state_of = ("missing" if found_file is None
                                else check_file_state(
                                    found_file,
                                    since=item.get(
                                        "last_verified_success")))
                    if state_of in ("missing", "empty"):
                        found.append({
                            "key": "proof_missing:" + key_base,
                            "line": ("I marked this done, but the file "
                                     "it points at is gone: %s (%s)."
                                     % (text, named)),
                            "fix": "Shall I do it again, or leave it?",
                            "subject": text})
                    continue
                if status in ("todo", "doing", "failed") \
                        and derive is not None:
                    try:
                        name, _content = derive(text)
                    except Exception:
                        name = ""
                    if not name:
                        continue
                    found_file = _find_proof_file(name, base)
                    if found_file is None:
                        continue
                    if check_file_state(found_file) != "ok":
                        continue
                    if status == "failed":
                        found.append({
                            "key": "proof_stale_fail:" + key_base,
                            "line": ("That item failed, but the file is "
                                     "there now: %s (%s)."
                                     % (text, name)),
                            "fix": "Shall I mark it done?",
                            "subject": text})
                    else:
                        found.append({
                            "key": "proof_present:" + key_base,
                            "line": ("This looks done already — the file "
                                     "is there: %s (%s)."
                                     % (text, name)),
                            "fix": "Shall I mark it done?",
                            "subject": text})
    except Exception:
        return found
    return found


def check_steps_jobs(jobs, today=None):
    """Steps jobs that say done but carry an open step, or a
    done step that was never verified. A job that finished
    cleanly says nothing. jobs is a list of job dicts.
    Returns findings."""
    found = []
    try:
        for job in jobs or []:
            if not isinstance(job, dict):
                continue
            if (job.get("status") or "") != "done":
                continue
            task = _one_line(job.get("task_text")
                             or job.get("id"), 100)
            steps = job.get("steps") or []
            open_steps = [s for s in steps
                          if isinstance(s, dict)
                          and s.get("status") == "open"]
            unverified = [s for s in steps
                          if isinstance(s, dict)
                          and s.get("status") == "done"
                          and not s.get("verified")]
            if open_steps:
                found.append({
                    "key": "job_open_steps:"
                           + _key_hash(job.get("id") or task),
                    "line": ("That job says done, but %d step(s) are "
                             "still open: %s."
                             % (len(open_steps), task)),
                    "fix": "Shall I carry on with the open steps?",
                    "subject": task})
            elif unverified:
                found.append({
                    "key": "job_unverified:"
                           + _key_hash(job.get("id") or task),
                    "line": ("That job says done, but a step was never "
                             "verified: %s." % task),
                    "fix": "Shall I check the result, or leave it?",
                    "subject": task})
    except Exception:
        return found
    return found


def check_server_alive(handles):
    """Wren-managed servers whose process died: `handles` is a
    list of {"model": ..., "proc": ...} (runner._ACTIVE_SERVERS
    values). A handle with a dead process is a finding; a
    handle with no process object is not judged. Returns
    findings."""
    found = []
    try:
        for handle in handles or []:
            if not isinstance(handle, dict):
                continue
            proc = handle.get("proc")
            if proc is None:
                continue
            try:
                alive = proc.poll() is None
            except Exception:
                continue
            if alive:
                continue
            model = _one_line(Path(str(handle.get("model") or
                                   "the brain server")).name, 60)
            found.append({
                "key": "server_dead:" + _key_hash(model),
                "line": "The %s server stopped." % model,
                "fix": "Shall I start it again?",
                "subject": model})
    except Exception:
        return found
    return found


# ---------------------------------------------------------------------------
# Gathering the real inputs — one guarded read per source, so one
# unreadable file never stops the check.
# ---------------------------------------------------------------------------

def _read_tasks(base):
    """Every project's tasks.md, parsed. Returns a list of task
    dicts with a "project" key. Never raises."""
    tasks = []
    try:
        from tools import tasks as tasksmod
        from tools.tasks_door import _known_projects
        for project in _known_projects(base):
            try:
                path = tasksmod.tasks_path(project,
                                           projects_dir=None)
            except Exception:
                continue
            try:
                parsed = tasksmod.parse_tasks(path)
            except Exception:
                continue
            for task in parsed.get("tasks") or []:
                if isinstance(task, dict):
                    task = dict(task)
                    task["project"] = project
                    tasks.append(task)
    except Exception:
        pass
    return tasks


def _read_day_states(base, today=None):
    """Today's and yesterday's day states, plus routine states
    from the last 7 days. Returns a list of (date_str, state).
    Never raises."""
    states = []
    day = _today(today)
    try:
        from tools import day_tasks as dt
        for offset in (0, 1):
            d = (day - timedelta(days=offset)).isoformat()
            try:
                state, _err = dt.load_day_state(d, base=base)
            except Exception:
                state = None
            if state is not None:
                states.append((d, state))
        try:
            day_dir = Path(base) / "self" / dt.DAY_STATES_DIRNAME
            week_ago = (day - timedelta(days=7)).isoformat()
            for path in sorted(day_dir.glob("routine-*.json")):
                try:
                    import json as _json
                    raw = _json.loads(path.read_text(
                        encoding="utf-8"))
                except Exception:
                    continue
                if not isinstance(raw, dict) \
                        or "items" not in raw:
                    continue
                date_str = str(raw.get("date") or "")
                if date_str < week_ago or date_str > day.isoformat():
                    continue
                states.append((date_str, raw))
        except Exception:
            pass
    except Exception:
        pass
    return states


def _read_routine_runs(base, today=None):
    """(slug, date) pairs for routine runs in the last 7 days.
    Never raises."""
    runs = []
    day = _today(today)
    try:
        from tools import day_tasks as dt
        day_dir = Path(base) / "self" / dt.DAY_STATES_DIRNAME
        week_ago = (day - timedelta(days=7)).isoformat()
        for path in sorted(day_dir.glob("routine-*.json")):
            try:
                import json as _json
                raw = _json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(raw, dict):
                continue
            slug = str(raw.get("routine_name") or "")
            date_str = str(raw.get("date") or "")
            if slug and week_ago <= date_str <= day.isoformat():
                runs.append((slug, date_str))
    except Exception:
        pass
    return runs


def _read_reminders(base):
    """The reminders list, or [] when it cannot be read."""
    try:
        from tools import tracker as _tracker
        res = _tracker.reminders()
        if isinstance(res, dict):
            return list(res.get("items") or [])
        return list(res or [])
    except Exception:
        return []


def _read_deadlines(base):
    try:
        from tools import tracker as _tracker
        return list(_tracker.list_all_deadlines(
            Path(base) / "projects"))
    except Exception:
        return []


def _read_longrun(base):
    try:
        from tools import longrun as _lr
        return dict(_lr._load_state(Path(base) / "self"
                                    / "longrun.json"))
    except Exception:
        return {}


def _read_rows(base):
    """Live memory rows, or []. Never raises."""
    try:
        from tools import forever_memory as fm
        store = fm.load_memories(Path(base) / "self"
                                 / "memories.json")
        return [r for r in (store.get("rows") or [])
                if isinstance(r, dict) and r.get("status") == "live"]
    except Exception:
        return []


def _read_jobs(base):
    """Steps job dicts in self/steps_jobs/. Never raises."""
    jobs = []
    try:
        jobs_dir = Path(base) / "self" / "steps_jobs"
        if jobs_dir.is_dir():
            for path in sorted(jobs_dir.glob("*.json")):
                try:
                    raw = json.loads(path.read_text(
                        encoding="utf-8"))
                except Exception:
                    continue
                if isinstance(raw, dict):
                    jobs.append(raw)
    except Exception:
        pass
    return jobs


def _read_server_handles():
    """The in-process server registry (runner._ACTIVE_SERVERS
    values), or []. Never raises."""
    try:
        from tools import runner
        with runner._SERVER_LOCKS_GUARD:
            return list(runner._ACTIVE_SERVERS.values())
    except Exception:
        return []


def gather_inputs(base=None, today=None):
    """All the check's inputs, each read guarded. `base` is the
    tree root (self/, projects/, runs/ live under it). Callers
    may pass inputs straight to check() instead — tests do."""
    base = Path(base) if base else BASE
    day = _today(today)
    inputs = {"tasks": [], "day_states": [], "routine_runs": [],
              "reminders": [], "deadlines": [], "longrun": {},
              "rows": [], "jobs": [], "server_handles": []}
    try:
        inputs["tasks"] = _read_tasks(base)
    except Exception:
        pass
    try:
        inputs["day_states"] = _read_day_states(base, day)
    except Exception:
        pass
    try:
        inputs["routine_runs"] = _read_routine_runs(base, day)
    except Exception:
        pass
    try:
        inputs["reminders"] = _read_reminders(base)
    except Exception:
        pass
    try:
        inputs["deadlines"] = _read_deadlines(base)
    except Exception:
        pass
    try:
        inputs["longrun"] = _read_longrun(base)
    except Exception:
        pass
    try:
        inputs["rows"] = _read_rows(base)
    except Exception:
        pass
    try:
        inputs["jobs"] = _read_jobs(base)
    except Exception:
        pass
    try:
        inputs["server_handles"] = _read_server_handles()
    except Exception:
        pass
    return inputs


def check(base=None, today=None, now=None, inputs=None):
    """Run every checker and return the findings, most urgent
    first (stuck/paused/missing, then waiting, then old).
    Never raises; a throwing checker contributes nothing.
    `inputs` may be passed straight in (tests do); otherwise
    they are gathered from `base`."""
    day = _today(today)
    try:
        data = inputs if inputs is not None \
            else gather_inputs(base, day)
    except Exception:
        data = {}
    findings = []

    def _run(fn, *args):
        try:
            out = fn(*args)
        except Exception:
            return
        if out:
            findings.extend(out)

    _run(check_tasks, data.get("tasks"), day)
    _run(check_day_states, data.get("day_states"), day)
    _run(check_routine_missed, data.get("routine_runs"), day)
    _run(check_longrun, data.get("longrun"), day)
    _run(check_open_loops, data.get("rows"), day)
    _run(check_deadlines, data.get("deadlines"), day)
    _run(check_day_item_proofs, data.get("day_states"), base, day)
    _run(check_steps_jobs, data.get("jobs"), day)
    _run(check_server_alive, data.get("server_handles"))
    try:
        from tools import reminder_tick as _rt
        if now is None:
            now_dt = datetime.now()
        elif isinstance(now, datetime):
            now_dt = now
        else:
            try:
                now_dt = datetime.fromtimestamp(float(now))
            except (TypeError, ValueError, OSError):
                now_dt = datetime.now()
        missed = _rt.missed_now(
            data.get("reminders"), now=now_dt,
            fired_path=Path(base) / "self" / "reminders_fired.json"
            if base else None,
            asked_path=Path(base) / "self" / "reminders_asked.json"
            if base else None)
        _run(check_reminders_missed, missed, day)
    except Exception:
        pass
    order = {"task_stuck": 0, "proof_missing": 0, "longrun_paused": 0,
             "server_dead": 0, "day_failed": 0, "job_open_steps": 0,
             "job_unverified": 0, "proof_stale_fail": 1,
             "task_needs_you": 1, "day_needs_you": 1,
             "proof_present": 1, "loop_old": 2,
             "deadline_no_progress": 2, "day_missed": 2,
             "routine_missed": 2, "reminder_missed": 2,
             "longrun_waiting": 2}
    try:
        findings.sort(key=lambda f: order.get(
            str(f.get("key") or "").split(":")[0], 3))
    except Exception:
        pass
    return findings


# ---------------------------------------------------------------------------
# Memory reflection — Wren thinking about its memories, forming
# opinions. The pick is deterministic, no brain; the thinking
# goes through the thinker route (the GUI wires it); the opinion
# is stored as a reflection row, never in the user-model block.
# Surfacing is Wren's call (design §6.4, revised Nov 22 ~23:04):
# it may speak a thought in chat whenever it feels like it, or
# park it in the tray when it doesn't feel like speaking yet
# or she is busy.
# ---------------------------------------------------------------------------

def is_self_row(row):
    """True when a memory row is about Wren itself — its own
    name in the topic or the text. An opinion on such a row
    goes to the self-summary (§6.4.3), not to a reflection
    row: it is about what Wren is, likes, or wants. The test
    is the row naming Wren — the deterministic proxy for
    \"about Wren itself\". Never raises."""
    try:
        text = "%s %s" % ((row or {}).get("topic") or "",
                          (row or {}).get("text") or "")
        return "wren" in text.lower()
    except Exception:
        return False


def split_delivery(opinion):
    """Split a generated opinion into (clean text, wants to
    speak). The brain decides delivery in the same generation
    (design §6.4, revised Nov 22 ~23:04 — Wren may speak a
    thought in chat whenever it feels like it): it begins
    with 'SAY: ' when it wants to tell her now, 'THINK: '
    when it would rather just think it for now. The prefix
    is a delivery instruction, not part of the opinion, so
    the stored row and the spoken or parked text never carry
    it. No prefix means the tray — speaking in chat is
    opt-in by Wren, never assumed. A prefix anywhere but
    the start is ordinary words, not an instruction. Never
    raises."""
    try:
        text = (opinion or "").strip()
    except Exception:
        return "", False
    upper = text.upper()
    if upper.startswith("SAY:"):
        return text[4:].strip(), True
    if upper.startswith("THINK:"):
        return text[6:].strip(), False
    return text, False


def pick_reflection_row(rows, watermark=None):
    """One live memory row to reflect on, or None. Skips hidden
    rows, identity rows, reflection rows themselves, and rows
    already carrying an opinion. Prefers rows recently
    accessed, then recently created — what she has been
    talking about lately is worth thinking about. The
    watermark (reflection_watermark.last_row_id) keeps the
    pick moving forward instead of returning the same row.
    Never raises."""
    try:
        wm = watermark or {}
        last_id = 0
        try:
            last_id = int(wm.get("last_row_id") or 0)
        except (TypeError, ValueError):
            last_id = 0
        reflected = set()
        candidates = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            if row.get("status") != "live":
                continue
            if row.get("kind") == "reflection":
                if row.get("ref_kind") == "opinion":
                    for pid in row.get("provenance") or []:
                        try:
                            reflected.add(int(pid))
                        except (TypeError, ValueError):
                            pass
                continue
            if row.get("hidden_at"):
                continue
            if row.get("identity_field"):
                continue
            if not (row.get("text") or "").strip():
                continue
            candidates.append(row)
        candidates = [r for r in candidates
                      if r.get("id") not in reflected]
        if not candidates:
            return None

        def _score(row):
            accessed = row.get("access_days") or []
            last_access = max((str(a) for a in accessed),
                              default="")
            created = str(row.get("created") or "")
            return (last_access, created, int(row.get("id") or 0))

        candidates.sort(key=_score, reverse=True)
        for row in candidates:
            try:
                if int(row.get("id") or 0) > last_id:
                    return row
            except (TypeError, ValueError):
                continue
        return candidates[0] if candidates else None
    except Exception:
        return None


def build_reflection_prompt(row):
    """The thought text for the thinker: the memory, plus the
    question — what do I think about that, what does it mean
    to me? The wording is Wren's own view, never a fact about
    her or the world. Never raises."""
    try:
        text = _one_line(row.get("text"), 200)
        topic = _one_line(row.get("topic"), 60)
        if topic:
            return ("I remember: %s. What do I think about %s — "
                    "what does it mean to me, and what is my "
                    "opinion about it?" % (text, topic))
        return ("I remember: %s. What do I think about that — "
                "what does it mean to me, and what is my opinion "
                "about it?" % text)
    except Exception:
        return ""


def opinion_rows(rows):
    """Live opinion reflection rows. Never raises."""
    try:
        return [r for r in rows or []
                if isinstance(r, dict)
                and r.get("status") == "live"
                and r.get("kind") == "reflection"
                and r.get("ref_kind") == "opinion"]
    except Exception:
        return []


def store_opinion(store, row, opinion_text, date=None):
    """Store one opinion as a reflection row about a row. Same
    shape as the day review's reflections: kind "reflection",
    ref_kind "opinion", topic of the source row, provenance
    the source row id, confidence 40 (the stored int the day
    review uses — store_row clamps confidence to an int, so
    the design's "plausible" string cannot be stored). Same
    idempotence (same topic + same text is not stored twice),
    same cap (8 live opinions). It never edits a live row and
    never supersedes anything. Returns the new row, or None
    when nothing was stored. Never raises."""
    try:
        from tools import forever_memory as fm
        text = _one_line(opinion_text, 400)
        if not text:
            return None
        topic = _one_line(row.get("topic"), 80)
        rows = store.get("rows") or []
        for old in rows:
            if not isinstance(old, dict):
                continue
            if old.get("status") != "live":
                continue
            if old.get("kind") != "reflection":
                continue
            if old.get("ref_kind") != "opinion":
                continue
            if (old.get("topic") or "") == topic \
                    and _one_line(old.get("text")) == text:
                return None
        live = opinion_rows(rows)
        if len(live) >= OPINION_MAX_LIVE:
            return None
        day = _today(date)
        return fm.store_row(
            store, text, kind="reflection", importance=40,
            confidence=40, source="heartbeat reflection",
            topic=topic, date=day.isoformat(),
            ref_kind="opinion",
            provenance=[int(row.get("id"))])
    except Exception:
        return None
