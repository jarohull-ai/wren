"""Project tracker with reminders — dates and deadlines on top of
the Projects tab's plain files.

Each project keeps a plain ``deadlines.md`` in its own folder,
next to ``notes.md`` and ``tasks.md`` (see gui/project_store.py),
one deadline per line, plain markdown checkboxes::

    - [ ] 2026-11-20: finish the shelf
    - [x] 2026-11-15: order the wood (done 2026-11-14: done by hand)

A done deadline stays in the file, marked done — it is never
deleted and never silently dropped. A past-due deadline stays
listed as overdue until it is marked done or the owner edits
the file by hand. Nothing here invents a date: a deadline only
exists when the owner writes one, with a real calendar date
(``YYYY-MM-DD``); a bad date is refused plainly, never guessed
at.

Reminders are quiet, never nagging: a reminder is a plain line
("Due today — shelf: finish the shelf"), surfaced in chat and
in the GUI Projects tab, never a popup. They respect the same
gates as everything else: when the master
switch is off, no reminder is ever surfaced. (A proposed
``reminders`` switch — see PATCH_TRACKER_BACKUP.md — gates the
surfacing too, once the coordinator adds it; until then a missing
key reads as on.)

Stdlib only, offline, genderless language, no personal names.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROJECTS_DIR = BASE / "projects"
SELF_DIR = BASE / "self"

DEADLINES_FILE = "deadlines.md"

_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
# "- [ ] 2026-11-20: text" / "- [x] 2026-11-20: text (done DATE: note)"
_DEADLINE_RE = re.compile(
    r"^-\s*\[( |x|X)\]\s*(\d{4}-\d{2}-\d{2})\s*:\s*(.*)$")
_NOTE_RE = re.compile(
    r"\s*\((done)(?:\s+(\d{4}-\d{2}-\d{2}))?\s*:\s*(.*)\)\s*$")


def _parse_date(text):
    """A real calendar date from "YYYY-MM-DD", or None.

    Strict: the shape must match and the day must exist
    (2026-02-30 is not a date). Never guesses, never rolls over."""
    m = _DATE_RE.match((text or "").strip())
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _split_note(text):
    """Split "text (done DATE: note)" into (text, date, note)."""
    m = _NOTE_RE.search(text or "")
    if not m:
        return (text or "").strip(), None, None
    return (text[:m.start()].strip(), m.group(2),
            (m.group(3) or "").strip())


def parse_deadlines_text(text):
    """Parse deadlines.md text.

    Returns {"deadlines", "other_lines", "malformed"}: deadlines
    are {"date", "text", "done", "note", "done_date"} dicts in
    file order (date is "YYYY-MM-DD"); other_lines are the
    non-deadline lines, kept verbatim; malformed are lines that
    look like a deadline line but match no valid shape, or carry
    no text — ignored by the due lists, reported plainly, never
    silently dropped from the file."""
    deadlines, other, malformed = [], [], []
    for line in (text or "").splitlines():
        stripped = line.strip()
        m = _DEADLINE_RE.match(stripped)
        if m:
            marker, when, rest = m.group(1), m.group(2), m.group(3)
            body, done_date, note = _split_note(rest)
            if not body or _parse_date(when) is None:
                malformed.append(line)
                continue
            deadlines.append({"date": when, "text": body,
                              "done": marker in ("x", "X"),
                              "note": note, "done_date": done_date})
        elif stripped.startswith("- ["):
            malformed.append(line)
        else:
            other.append(line)
    return {"deadlines": deadlines, "other_lines": other,
            "malformed": malformed}


def parse_deadlines(path):
    """Parse a deadlines.md file. A missing or unreadable file is
    an empty list, not an error — the caller decides whether a
    missing file means "no deadlines yet"."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {"deadlines": [], "other_lines": [], "malformed": []}
    return parse_deadlines_text(text)


def _render_deadline(d):
    """One deadline back to its file line, with its note suffix."""
    marker = "[x]" if d["done"] else "[ ]"
    line = "- %s %s: %s" % (marker, d["date"], d["text"])
    note = (d.get("note") or "").strip()
    if note:
        line += " (done %s: %s)" % (d.get("done_date") or "", note)
    return line


def render_deadlines_text(parsed):
    """Rebuild the file text: every line kept, deadlines in file
    order. Headings / notes that came before the first deadline
    stay first; anything else follows the deadlines — the words
    are all kept, the order of notes relative to deadlines is
    not promised (same shape as tools/tasks.py)."""
    lines = list(parsed["other_lines"]) + list(parsed.get("malformed", []))
    lines.extend(_render_deadline(d) for d in parsed["deadlines"])
    return "\n".join(lines) + ("\n" if lines else "")


def write_deadlines(path, parsed):
    """Write a parsed list back, atomically. Returns (ok, message)."""
    from tools import safe_io
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write(path, render_deadlines_text(parsed))
    except OSError as e:
        return False, ("I could not save those deadlines (%s) — the "
                       "old file is unchanged." % e)
    return True, "Deadlines saved."


def project_dir_of(project, projects_dir=None):
    """The project folder for a slug or a folder path."""
    p = Path(project)
    if p.is_dir():
        return p
    if p.exists() and p.is_file():
        return p.parent
    return (Path(projects_dir) if projects_dir else PROJECTS_DIR) / p.name


def deadlines_path(project, projects_dir=None):
    """The deadlines.md path for a project slug or a folder path."""
    p = Path(project)
    if p.name == DEADLINES_FILE:
        return p
    if p.is_dir():
        return p / DEADLINES_FILE
    if p.suffix == ".md" and p.parent != Path("."):
        return p
    return project_dir_of(p, projects_dir) / DEADLINES_FILE


def add_deadline(project, date_str, text, projects_dir=None):
    """Add one deadline to a project. Returns (ok, message, parsed).

    ``date_str`` must be a real calendar date, "YYYY-MM-DD";
    anything else is refused plainly — the date is never
    guessed. An empty deadline is not added. A past date is
    allowed (the owner may record something already overdue);
    it shows up as overdue, never as due today."""
    text = (text or "").strip()
    when = _parse_date(date_str)
    path = deadlines_path(project, projects_dir)
    parsed = parse_deadlines(path)
    if when is None:
        return False, ("That is not a real date — use YYYY-MM-DD, "
                       "for example 2026-11-20. Nothing was added."), parsed
    if not text:
        return False, ("Write the deadline first — an empty deadline "
                       "was not added."), parsed
    parsed["deadlines"].append({"date": when.isoformat(), "text": text,
                                "done": False, "note": None,
                                "done_date": None})
    ok, msg = write_deadlines(path, parsed)
    return ok, msg, parsed


def _resolve_deadlines_path(path_or_project, projects_dir=None):
    p = Path(path_or_project)
    if p.name == DEADLINES_FILE:
        return p
    if p.is_dir():
        return p / DEADLINES_FILE
    if p.suffix == ".md" and p.parent != Path("."):
        return p
    return deadlines_path(p, projects_dir)


def mark_deadline_done(path_or_project, index, note=None, today=None,
                       projects_dir=None):
    """Mark deadline ``index`` done, with a one-line note. Returns
    (ok, message, parsed). An out-of-range index changes nothing;
    the done deadline stays in the file, never deleted."""
    path = _resolve_deadlines_path(path_or_project, projects_dir)
    parsed = parse_deadlines(path)
    if index < 0 or index >= len(parsed["deadlines"]):
        return False, "That deadline is not on the list any more.", parsed
    parsed["deadlines"][index].update(
        {"done": True, "note": (note or "").strip() or "done",
         "done_date": today or date.today().isoformat()})
    ok, msg = write_deadlines(path, parsed)
    return ok, msg, parsed


def mark_deadline_open(path_or_project, index, projects_dir=None):
    """Reopen deadline ``index`` (done -> open, note kept off).
    Returns (ok, message, parsed)."""
    path = _resolve_deadlines_path(path_or_project, projects_dir)
    parsed = parse_deadlines(path)
    if index < 0 or index >= len(parsed["deadlines"]):
        return False, "That deadline is not on the list any more.", parsed
    parsed["deadlines"][index].update(
        {"done": False, "note": None, "done_date": None})
    ok, msg = write_deadlines(path, parsed)
    return ok, msg, parsed


def mark_done_by_key(project, date_str, text, note=None,
                     today=None, projects_dir=None):
    """Mark the first open deadline matching (project, date,
    text) done. Returns (ok, message). The missed check-in
    answer ("yes, I made it") only ever has the
    project/date/text, never the file index — so the lookup
    lives here, next to the storage. A missing project
    reads as "personal", where both reminder doors store.
    Never raises."""
    try:
        if not (project or "").strip():
            project = "personal"
        path = deadlines_path(project, projects_dir)
        parsed = parse_deadlines(path)
        for idx, d in enumerate(parsed["deadlines"]):
            if d.get("done"):
                continue
            if str(d.get("date")) == str(date_str) and \
                    (d.get("text") or "") == (text or ""):
                ok, msg, _parsed = mark_deadline_done(
                    path, idx, note=note, today=today,
                    projects_dir=projects_dir)
                return ok, msg
        return False, "That deadline is not on the list any more."
    except Exception:
        return False, "I could not mark that one done."


def list_deadlines(project, projects_dir=None):
    """One project's deadlines, open and done, in date order
    (file order kept within the same date)."""
    parsed = parse_deadlines(deadlines_path(project, projects_dir))
    pdir = project_dir_of(project, projects_dir)
    out = []
    for d in parsed["deadlines"]:
        out.append({"project": pdir.name, "date": d["date"],
                    "text": d["text"], "done": d["done"],
                    "note": d.get("note"),
                    "done_date": d.get("done_date")})
    out.sort(key=lambda r: (r["date"], r["text"]))
    return out


def list_all_deadlines(projects_dir=None):
    """Every project's deadlines, open and done, in date order.
    Projects with no deadlines.md simply contribute nothing."""
    pdir = Path(projects_dir) if projects_dir else PROJECTS_DIR
    out = []
    if not pdir.is_dir():
        return out
    try:
        entries = sorted(pdir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return out
    for entry in entries:
        if entry.is_dir():
            out.extend(list_deadlines(entry, projects_dir))
    out.sort(key=lambda r: (r["date"], r["project"], r["text"]))
    return out


def _open_deadlines(projects_dir=None):
    """All open (not done) deadlines, in date order."""
    return [d for d in list_all_deadlines(projects_dir) if not d["done"]]


def _as_date(item):
    return _parse_date(item["date"])


def due_today(projects_dir=None, today=None):
    """Open deadlines due today. ``today`` is "YYYY-MM-DD"
    (default: today)."""
    day = _parse_date(today) if today else date.today()
    if day is None:
        day = date.today()
    return [d for d in _open_deadlines(projects_dir)
            if _as_date(d) == day]


def overdue(projects_dir=None, today=None):
    """Open deadlines whose date has already passed — past-due
    items stay listed here until marked done, never dropped."""
    day = _parse_date(today) if today else date.today()
    if day is None:
        day = date.today()
    out = []
    for d in _open_deadlines(projects_dir):
        when = _as_date(d)
        if when is not None and when < day:
            item = dict(d)
            item["days_overdue"] = (day - when).days
            out.append(item)
    return out


def due_soon(days=7, projects_dir=None, today=None):
    """Open deadlines due within the next ``days`` days, today
    included (so due_soon(7) covers today through 7 days out).
    ``days`` must be 0 or more; a negative value is treated as 0."""
    day = _parse_date(today) if today else date.today()
    if day is None:
        day = date.today()
    try:
        span = max(0, int(days))
    except (TypeError, ValueError):
        span = 7
    end = day + timedelta(days=span)
    out = []
    for d in _open_deadlines(projects_dir):
        when = _as_date(d)
        if when is not None and day <= when <= end:
            item = dict(d)
            item["days_left"] = (when - day).days
            out.append(item)
    return out


# --- Switches / gating ----------------------------------------------

def _read_switches(switches_path=None):
    """Current switches as a dict. A missing or unreadable file
    reads as {} — the caller treats a missing key as on (see
    _blocked_reason), so the tracker works standalone and before
    the coordinator adds the proposed switches."""
    path = Path(switches_path) if switches_path else SELF_DIR / "switches.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _blocked_reason(switches_path=None):
    """The plain reason reminders must not be surfaced right now,
    or None. Master off always blocks; the
    proposed ``reminders`` switch blocks too when it exists and
    is off — a missing key reads as on, so reminders work before
    the switch is added."""
    s = _read_switches(switches_path)
    if s.get("master") is False:
        return "Master switch is OFF — tools are off. Turn the Master switch on in the Switches tab."
    if s.get("reminders") is False:
        return "Reminders are off — turn them on in the Switches tab."
    return None


def reminders(projects_dir=None, today=None, switches_path=None,
              soon_days=7):
    """Everything that needs reminding about, as one dict.

    Returns {"ok", "blocked", "items", "lines"}: items are
    {"project", "date", "text", "status", "days_overdue" /
    "days_left"} with status "overdue" / "due_today" /
    "due_soon", in date order, overdue first; lines are the
    plain one-line-per-reminder rows to surface in chat or the
    GUI. When blocked (master off, reminders
    switch off) the items and lines are empty and "blocked"
    carries the plain reason — a blocked reminder is never
    surfaced anywhere."""
    blocked = _blocked_reason(switches_path)
    if blocked:
        return {"ok": False, "blocked": blocked, "items": [],
                "lines": []}
    day = _parse_date(today) if today else date.today()
    if day is None:
        day = date.today()
    items = []
    for d in overdue(projects_dir, day.isoformat()):
        item = dict(d)
        item["status"] = "overdue"
        items.append(item)
    for d in due_today(projects_dir, day.isoformat()):
        item = dict(d)
        item["status"] = "due_today"
        item["days_left"] = 0
        items.append(item)
    seen = {(i["project"], i["date"], i["text"]) for i in items}
    for d in due_soon(soon_days, projects_dir, day.isoformat()):
        key = (d["project"], d["date"], d["text"])
        if key in seen:
            continue
        item = dict(d)
        item["status"] = "due_soon"
        items.append(item)
        seen.add(key)
    items.sort(key=lambda r: (r["date"], r["project"], r["text"]))
    return {"ok": True, "blocked": None, "items": items,
            "lines": [reminder_line(i) for i in items]}


def reminder_line(item):
    """One reminder as a plain line, e.g.
    "Overdue — shelf: finish the shelf (was due 2026-11-05, 3 days ago)"."""
    status = item.get("status")
    if status == "overdue":
        n = item.get("days_overdue", 0)
        ago = "1 day ago" if n == 1 else "%d days ago" % n
        return ("Overdue — %s: %s (was due %s, %s)"
                % (item["project"], item["text"], item["date"], ago))
    if status == "due_today":
        return ("Due today — %s: %s"
                % (item["project"], item["text"]))
    n = item.get("days_left", 0)
    if n == 1:
        when = "tomorrow"
    else:
        when = "in %d days" % n
    return ("Due %s (%s) — %s: %s"
            % (when, item["date"], item["project"], item["text"]))


def reminder_lines(projects_dir=None, today=None, switches_path=None,
                   soon_days=7):
    """The plain reminder lines, or [] when nothing is due or
    reminders are blocked. The one-call shape for chat and GUI."""
    return reminders(projects_dir, today, switches_path,
                     soon_days)["lines"]


def format_due(items, today=None):
    """Plain-text rendering of due/overdue items (for the CLI and
    the Projects tab). Items carry "status" as reminders() sets
    it; plain lists from due_today()/due_soon()/overdue() are
    labelled from their dates against ``today``."""
    if not items:
        return "Nothing is due — no deadlines are coming up."
    day = _parse_date(today) if today else date.today()
    if day is None:
        day = date.today()
    lines = []
    for item in items:
        status = item.get("status")
        if not status:
            when = _as_date(item)
            if when is None:
                status = "due_soon"
            elif when < day:
                status = "overdue"
                item = dict(item)
                item["days_overdue"] = (day - when).days
            elif when == day:
                status = "due_today"
            else:
                status = "due_soon"
                item = dict(item)
                item["days_left"] = (when - day).days
            item = dict(item)
            item["status"] = status
        lines.append(reminder_line(item))
    return "\n".join(lines)


# -- chat door: "remind me ... tonight / tomorrow" (Nov 14) ----------

_REMIND_FIRST_RE = re.compile(
    r"\bremind\s+me\s+(tomorrow\s+morning|tomorrow|tonight)"
    r"\s+(?:to\s+)?(.+?)\s*$", re.I)
_REMIND_LAST_RE = re.compile(
    r"\bremind\s+me\s+(?:to\s+)?(.+?)\s+"
    r"(tomorrow\s+morning|tomorrow|tonight)\s*$", re.I)
_REMIND_LATER_RE = re.compile(
    r"\bremind\s+me\s+(?:to\s+)?(.+?)\s+later\s*$", re.I)
_REMIND_LATER_FIRST_RE = re.compile(
    r"\bremind\s+me\s+later\s+(?:to\s+)?(.+?)\s*$", re.I)
_REMIND_LATER_BARE_RE = re.compile(
    r"\bremind\s+me\s+later\s*$", re.I)
_REMIND_BARE_RE = re.compile(
    r"\bremind\s+me\s+(tomorrow\s+morning|tomorrow|tonight)"
    r"\s*$", re.I)

# Short reminders (Nov 15, option (c) — Bunny delegated the
# choice to Noor, who chose the existing 60-second tick):
# "remind me in 20 minutes to call mum", "remind me to call
# mum in 2 hours". The duration half is read by
# tools/proactive_state.parse_duration; only relative
# minute/hour durations count — bare "later" still asks when,
# and clock times ("until 9") are not short reminders.
# Stored exactly like a dated reminder, with the due date+time
# in its text, so the existing tick fires it within about a
# minute, once only, never twice, never before its time.
# The no-fixed-timers rule is lifted for reminders ONLY — it
# still stands everywhere else: Wren still decides for itself
# when to speak, still no quiet hours, still no per-hour caps.
# Only reminders fire on a clock.
_REMIND_IN_FIRST_RE = re.compile(
    r"\bremind\s+me\s+in\s+(.+?)\s+to\s+(.+?)\s*$", re.I)
_REMIND_IN_BARE_RE = re.compile(
    r"\bremind\s+me\s+in\s+(.+?)\s*$", re.I)

# Event-anchored reminders (V40.10, Gate 4): "remind me 30
# minutes before my dentist", "remind me an hour before the
# dentist" — the reminder fires off the event, not a fixed
# time. The duration half is read by the same short-duration
# reader as the "in 20 minutes" reminders; only relative
# minute/hour durations count. A phrase with no duration
# ("remind me to call mum before dinner") never matches
# here — the duration check guards it.
_REMIND_BEFORE_RE = re.compile(
    r"\bremind\s+me\s+(.+?)\s+before\s+(?:my\s+|the\s+)?(.+?)\s*$",
    re.I)


def _short_duration_epoch(fragment, now):
    """Epoch seconds for a relative minute/hour duration, or
    None when the fragment is not one — clock times, date
    words and bare "later" never count here. Never raises."""
    frag = (fragment or "").strip()
    if not frag:
        return None
    if not re.match(
            r"(?:\d+\s*(?:hours?|hrs?|minutes?|mins?)"
            r"(?:\s+and\s+\d+\s*(?:hours?|hrs?|minutes?|mins?))?"
            r"|an?\s+hour|half\s+an?\s+hour"
            r"|a\s+few\s+(?:hours?|hrs?|minutes?|mins?)"
            r"|a\s+couple(?:\s+of)?\s+(?:hours?|hrs?|minutes?|mins?)"
            r"|a\s+little\s+while|a\s+while|a\s+bit)$",
            frag, re.I):
        return None
    try:
        from tools import proactive_state as _ps
        return _ps.parse_duration(frag, now=now)
    except Exception:
        return None


def _short_duration_label(epoch, now, fragment):
    """Plain words for a short due time — "in 20 minutes",
    "in 2 hours", "in 1 hour 30 minutes". Vague lengths ("a
    little while") say "in about 30 minutes", so the
    convention is named and she can correct it. Never
    raises."""
    try:
        seconds = max(0, int(epoch - now))
        minutes = int(round(seconds / 60.0))
        vague = bool(re.search(r"\bwhile\b|\bbit\b",
                               fragment or ""))
        about = "about " if vague else ""
        if minutes <= 0:
            return "in less than a minute"
        if minutes < 60:
            return "in %s%d minute%s" % (
                about, minutes, "s" if minutes != 1 else "")
        hours, rest = divmod(minutes, 60)
        if rest == 0:
            return "in %s%d hour%s" % (
                about, hours, "s" if hours != 1 else "")
        return "in %d hour%s %d minutes" % (
            hours, "s" if hours != 1 else "", rest)
    except Exception:
        return "in a little while"


def _store_short_reminder(what, due_epoch, now_epoch, fragment,
                          base):
    """Store a short reminder like a dated one, with its due
    date+time in its text — the existing 60-second tick fires
    it within about a minute, once only. Returns the reply."""
    due = datetime.fromtimestamp(due_epoch)
    stamp = "%s %02d:%02d" % (due.date().isoformat(), due.hour,
                              due.minute)
    stored = "%s (%s)" % (what, stamp)
    projects_dir = (Path(base) / "projects" if base else None)
    ok, _msg, _parsed = add_deadline(
        "personal", due.date().isoformat(), stored,
        projects_dir=projects_dir)
    if not ok:
        return ("I could not save that reminder — "
                "nothing was stored.")
    return ("I'll remind you %s about %s."
            % (_short_duration_label(due_epoch, now_epoch,
                                     fragment),
               what))

# The clock time a date word means, named in the reply so she
# can correct it — a labelled convention, never a silent
# guess. "tonight" is 6pm, "tomorrow" / "tomorrow morning"
# is 9am. The full date+time rides in the stored text, so the
# firing check reads the right day (a bare "6pm" would fire
# today even on a tomorrow reminder).
_REMIND_TIMES = {"tonight": (0, 18, 0, "tonight at 6"),
                 "tomorrow": (1, 9, 0, "tomorrow morning at 9"),
                 "tomorrow morning": (1, 9, 0,
                                      "tomorrow morning at 9")}


def handle_chat_turn(text, switches=None, base=None):
    """A dated reminder in chat: "remind me tonight to call
    mum", "remind me to call mum tomorrow morning". The
    reminder is stored as a tracker deadline under the
    personal project, dated, with the clock time in its text
    — so the existing due-reminder firing reads it on the
    right day, through the dated path, never a timer.
    Short reminders (Nov 15, option (c)): "remind me in 20
    minutes to call mum" is stored the same way, with its due
    date+time in its text, and the existing 60-second GUI
    tick fires it within about a minute, once only. The
    no-fixed-timers rule is lifted for reminders ONLY.
    "remind me later" has no date, so Wren asks when instead
    of guessing. A negation before the verb refuses it. Never
    raises."""
    try:
        from tools import phrase_match as _pm
        sw = dict(switches or {})
        if sw.get("master") is False:
            return None
        if sw.get("reminders") is False:
            return None
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        what, when = None, None
        m = _REMIND_FIRST_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            when = m.group(1).strip().lower()
            what = (m.group(2) or "").strip()
        if when is None:
            m = _REMIND_LAST_RE.search(stripped)
            if m and not _pm.negated_before(stripped, m.start()):
                what = (m.group(1) or "").strip()
                when = m.group(2).strip().lower()
        if when is not None:
            if not what:
                return ("What should I remind you about %s?"
                        % when)
            days, hour, minute, label = _REMIND_TIMES[when]
            day = date.today() + timedelta(days=days)
            stamp = "%s %02d:%02d" % (day.isoformat(), hour, minute)
            stored = "%s (%s)" % (what, stamp)
            projects_dir = (Path(base) / "projects"
                            if base else None)
            ok, _msg, _parsed = add_deadline(
                "personal", day.isoformat(), stored,
                projects_dir=projects_dir)
            if not ok:
                return ("I could not save that reminder — "
                        "nothing was stored.")
            return ("I'll remind you %s about %s."
                    % (label, what))
        m = _REMIND_BARE_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            return ("What should I remind you about %s?"
                    % m.group(1).strip().lower())
        # Event-anchored (V40.10, Gate 4): "remind me 30
        # minutes before my dentist" — the reminder fires off
        # the event's CURRENT start, re-read fresh every tick,
        # so a moved event moves the reminder and a cancelled
        # event kills it. The event is found by name; when no
        # event matches, Wren says so plainly and never
        # guesses. The stored date is only where the event was
        # when the reminder was made — the anchor (uid +
        # minutes) is what fires it.
        m = _REMIND_BEFORE_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            frag = (m.group(1) or "").strip()
            event_name = (m.group(2) or "").strip()
            dur_epoch = _short_duration_epoch(frag, time.time())
            if dur_epoch is not None and event_name:
                minutes = int(round(
                    (dur_epoch - time.time()) / 60.0))
                from tools import calendar as _calmod
                event = _calmod.find_event_by_name(
                    event_name, base=base)
                if event is None:
                    return ("I don't see %s on your calendar — "
                            "which day is it?" % event_name)
                summary = (event.get("summary")
                           or event_name).strip()
                start = _calmod._event_dt(event.get("start"))
                day = start.date() if start is not None \
                    else date.today()
                # The anchor rides in the stored text, like the
                # short reminders' due date+time: deadlines.md
                # is markdown, and only date + text survive its
                # round-trip — an event_uid key on the row would
                # be dropped on the next read. The firing
                # parses the anchor back out of the text. The
                # uid gets its own parenthetical — "(event
                # <uid>)" — so the reader can find it exactly
                # and the firing line can strip it cleanly.
                stored = "%s (%d minutes before) (event %s)" % (
                    summary, minutes, event.get("uid") or "")
                projects_dir = (Path(base) / "projects"
                                if base else None)
                ok, _msg, _parsed = add_deadline(
                    "personal", day.isoformat(), stored,
                    projects_dir=projects_dir)
                if not ok:
                    return ("I could not save that reminder — "
                            "nothing was stored.")
                return ("I'll remind you %d minutes before your %s."
                        % (minutes, summary))
        # Short reminders (option (c)): "in 20 minutes",
        # "in 2 hours" — stored with their due time, fired by
        # the existing 60-second tick. Only relative minute /
        # hour durations count here; clock times and bare
        # "later" fall through to the later patterns below.
        now_epoch = time.time()
        m = _REMIND_IN_FIRST_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            frag = (m.group(1) or "").strip()
            what = (m.group(2) or "").strip()
            dur = _short_duration_epoch(frag, now_epoch)
            if dur is not None:
                if not what:
                    return ("What should I remind you about %s?"
                            % _short_duration_label(
                                dur, now_epoch, frag))
                return _store_short_reminder(
                    what, dur, now_epoch, frag, base)
        m = _REMIND_IN_BARE_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            frag = (m.group(1) or "").strip()
            dur = _short_duration_epoch(frag, now_epoch)
            if dur is not None:
                return ("What should I remind you about %s?"
                        % _short_duration_label(
                            dur, now_epoch, frag))
        # "remind me to call mum in 20 minutes" — try the
        # " in " splits from the last one, so "look in the
        # fridge in 20 minutes" keeps its whole what.
        m = re.search(r"\bremind\s+me\s+", stripped, re.I)
        if m and not _pm.negated_before(stripped, m.start()):
            rest = stripped[m.end():]
            if rest.lower().startswith("to "):
                rest = rest[3:]
            for im in reversed(list(re.finditer(
                    r"\s+in\s+", rest, re.I))):
                what = rest[:im.start()].strip()
                frag = rest[im.end():].strip()
                dur = _short_duration_epoch(frag, now_epoch)
                if dur is not None and what:
                    return _store_short_reminder(
                        what, dur, now_epoch, frag, base)
        m = _REMIND_LATER_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            return ("When later — tonight, or tomorrow morning?")
        m = _REMIND_LATER_FIRST_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            return ("When later — tonight, or tomorrow morning?")
        m = _REMIND_LATER_BARE_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            return ("When later — tonight, or tomorrow morning?")
        return None
    except Exception:
        return None
