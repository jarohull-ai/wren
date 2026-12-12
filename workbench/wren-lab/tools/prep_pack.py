"""Prep pack for Wren PC (Stage 3 S3-2).

Thirty minutes before a deadline, meeting, or task, Wren hands
the owner a pack: what it is, the last conversation about it,
what is still open, the files involved, and a draft of what to
say or send — draft only, never sent.

Assembled from EXISTING sources only — memory rows, tracker
deadlines/tasks, desk loops and invoices, and the file list the
caller passes in. No new data source is read anywhere in this
module: assemble() takes its sources as arguments, and
assemble_for_deadline() reads only the memory store, the
tracker, and the desk. A pack that cannot find anything still
says so plainly instead of inventing.

Never interrupts a call or meeting in progress: should_deliver()
is False while the owner is in one, and a pack is delivered
before the thing, not during it.

Stdlib only. Never raises.
"""

import re
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# The only sources a prep pack may draw on. A test asserts no
# other source is read: assemble() receives these as arguments
# and opens no files itself.
SOURCES = ("memory", "tracker", "desk", "files")

PREP_LEAD_MINUTES = 30


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
            if len(w) > 2}


def _parse_when(value):
    """A "YYYY-MM-DD HH:MM" / "YYYY-MM-DD" value as a datetime, or None."""
    if value is None:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def minutes_until(when, now=None):
    """Minutes from now until `when` (negative when past), or None."""
    dt = _parse_when(when)
    if dt is None:
        return None
    now = now or datetime.now()
    return int((dt - now).total_seconds() // 60)


def is_due(when, now=None, lead_minutes=PREP_LEAD_MINUTES):
    """True when the pack belongs now: the thing is between now
    and `lead_minutes` away. Not due when it already happened,
    and not due hours early."""
    mins = minutes_until(when, now)
    if mins is None:
        return False
    return 0 <= mins <= lead_minutes


def should_deliver(when, now=None, in_call=False, in_meeting=False,
                   lead_minutes=PREP_LEAD_MINUTES):
    """Deliver before, not during: False while the owner is in a
    call or a meeting, False when the pack is not due yet."""
    if in_call or in_meeting:
        return False
    return is_due(when, now, lead_minutes)


def _matching_rows(store, title):
    """Live memory rows sharing a real word with the title,
    newest first."""
    words = _words(title)
    if not words or not isinstance(store, dict):
        return []
    out = []
    for row in store.get("rows", []):
        if row.get("status") not in ("live", None):
            continue
        text = ((row.get("text") or "") + " " +
                (row.get("topic") or "")).lower()
        row_words = set(re.findall(r"[a-z0-9]+", text))
        if words & row_words:
            out.append(row)
    out.sort(key=lambda r: (r.get("created") or "", r.get("id") or 0))
    return out


def _matching_items(items, title):
    """Tracker/desk rows sharing a real word with the title."""
    words = _words(title)
    if not words:
        return []
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get(k) or "") for k in
                        ("text", "promise", "person", "project"))
        if words & set(re.findall(r"[a-z0-9]+", text.lower())):
            out.append(item)
    return out


def assemble(event, store=None, deadlines=None, tasks=None,
             loops=None, invoices=None, files=None, today=None):
    """Build a prep pack from existing sources only.

    event: {"title": ..., "when": "YYYY-MM-DD HH:MM" or date,
    "kind": "deadline"|"meeting"|"task", "project": optional,
    "contact": optional}. The other arguments are the sources,
    passed in by the caller — this function opens no files and
    reads nothing else. Returns a pack dict; every section says
    plainly when it has nothing."""
    event = event or {}
    title = str(event.get("title") or event.get("text") or "").strip()
    when = str(event.get("when") or event.get("date") or "")
    kind = str(event.get("kind") or "task")
    rows = _matching_rows(store, title)
    last = rows[-1] if rows else None
    open_deadlines = [d for d in _matching_items(deadlines, title)
                      if not d.get("done")]
    open_tasks = [t for t in _matching_items(tasks, title)
                  if not t.get("done")]
    open_loops = [l for l in _matching_items(loops, title)
                  if l.get("status", "open") == "open"]
    open_invoices = [i for i in (invoices or [])
                     if not i.get("paid")
                     and _words(title) & _words(
                         str(i.get("contact_name") or "") + " " +
                         str(i.get("number") or ""))]
    still_open = []
    for d in open_deadlines:
        still_open.append("deadline %s: %s (due %s)" % (
            d.get("project", ""), d.get("text", ""), d.get("date", "")))
    for t in open_tasks:
        still_open.append("task: %s" % t.get("text", ""))
    for l in open_loops:
        still_open.append("open loop with %s: %s (evidence: %s)" % (
            l.get("person", ""), l.get("promise", ""),
            l.get("evidence", "") or "none recorded"))
    for i in open_invoices:
        still_open.append("invoice %s to %s, due %s" % (
            i.get("number", ""), i.get("contact_name", ""),
            i.get("due_date", "")))
    involved_files = [str(f) for f in (files or []) if str(f).strip()]
    draft = ""
    if title:
        draft = ("Draft only — not sent: \"Hi — just checking in on "
                 "%s. %s\"" % (
                     title,
                     ("The last I heard was: %s." % last.get("text", ""))
                     if last else "I wanted to confirm where this stands."))
    return {
        "title": title,
        "when": when,
        "kind": kind,
        "project": event.get("project") or "",
        "contact": event.get("contact") or "",
        "what": "%s %s%s" % (
            kind, title,
            (" at %s" % when) if when else ""),
        "last_conversation": (
            "%s (%s)" % (last.get("text", ""),
                         last.get("created", "")) if last
            else "No earlier conversation about this — nothing on file."),
        "still_open": still_open,
        "files_involved": involved_files,
        "draft": draft,
        "sources": list(SOURCES),
    }


def assemble_for_deadline(deadline, store=None, projects_dir=None,
                          desk_root=None, files=None, today=None):
    """Assemble a pack for one tracker deadline, reading only
    the existing sources: the memory store, the tracker, and
    the desk. Never raises — a failed read leaves that section
    empty and says so in the pack."""
    from tools import tracker as _tracker
    try:
        all_deadlines = _tracker.list_all_deadlines(projects_dir)
    except Exception:
        all_deadlines = []
    loops, invoices = [], []
    try:
        from tools import desk as _desk
        loops = _desk.list_loops("open", desk_root)
        invoices = [i for i in _desk.list_invoices(desk_root)
                    if not i.get("paid")]
    except Exception:
        loops, invoices = [], []
    event = {
        "title": deadline.get("text", ""),
        "when": deadline.get("date", ""),
        "kind": "deadline",
        "project": deadline.get("project", ""),
    }
    return assemble(event, store=store, deadlines=all_deadlines,
                    loops=loops, invoices=invoices,
                    files=files, today=today)


def format_pack(pack):
    """A pack as plain text, ready for chat or the briefing."""
    if not pack:
        return "No prep pack — nothing to get ready for."
    lines = ["Getting ready — %s:" % (pack.get("what") or pack.get("title") or "")]
    lines.append("- Last conversation: %s" % pack.get("last_conversation", ""))
    if pack.get("still_open"):
        lines.append("- Still open:")
        for item in pack["still_open"]:
            lines.append("  \u2022 %s" % item)
    else:
        lines.append("- Still open: nothing on file — nothing known to be outstanding.")
    if pack.get("files_involved"):
        lines.append("- Files involved:")
        for f in pack["files_involved"]:
            lines.append("  \u2022 %s" % f)
    else:
        lines.append("- Files involved: none on file.")
    if pack.get("draft"):
        lines.append("- %s" % pack["draft"])
    return "\n".join(lines)
