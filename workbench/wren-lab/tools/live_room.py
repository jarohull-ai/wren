"""Live room for Wren PC (V15, #27) — multi-person real-time queue.

Messages from other people (author + role: owner / trusted /
mod / sub / general) queue up and Wren works through them in
priority order, marking each handled. Pure app logic on top of
the existing chat loop: the queue is a list in self/live_room.json,
the handler is whatever the caller passes (the GUI chat turn,
or the CLI talk path).

Priority: owner first, then trusted, mod, sub, general. Within
a role, oldest first. A handled message is marked handled with
the time — never silently dropped, never answered twice.

Stdlib only. Never raises.
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
LIVE_FILE = BASE / "self" / "live_room.json"

ROLES = ("owner", "trusted", "mod", "sub", "general")
ROLE_PRIORITY = {"owner": 0, "trusted": 1, "mod": 2, "sub": 3,
                 "general": 4}


def _blank():
    return {"messages": []}


def _load(path=None):
    path = Path(path) if path else LIVE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict) or not isinstance(
            data.get("messages"), list):
        return _blank()
    return data


def _save(data, path=None):
    path = Path(path) if path else LIVE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def submit(author, role, text, kind="chat", path=None):
    """Queue a message. Role is normalised to one of the five;
    an unknown role is "general". Returns the message dict."""
    role = (role or "general").lower()
    if role not in ROLES:
        role = "general"
    data = _load(path)
    msg = {"id": len(data["messages"]) + 1,
           "author": (author or "someone").strip(),
           "role": role, "text": (text or "").strip(),
           "kind": kind, "handled": False,
           "received_at": int(time.time()), "handled_at": None,
           "reply": ""}
    data["messages"].append(msg)
    _save(data, path)
    return msg


def pending(path=None):
    """Unhandled messages, in priority order: owner first, then
    trusted, mod, sub, general; oldest first within a role."""
    msgs = [m for m in _load(path)["messages"] if not m.get("handled")]
    msgs.sort(key=lambda m: (ROLE_PRIORITY.get(m.get("role"), 4),
                             m.get("received_at", 0), m.get("id", 0)))
    return msgs


def pending_count(path=None):
    return len(pending(path))


def batch_summary(path=None):
    """One plain line about what is waiting."""
    msgs = pending(path)
    if not msgs:
        return "The live room is quiet — nothing waiting."
    by_role = {}
    for m in msgs:
        by_role[m.get("role")] = by_role.get(m.get("role"), 0) + 1
    parts = ["%d %s" % (n, r) for r, n in sorted(
        by_role.items(), key=lambda kv: ROLE_PRIORITY.get(kv[0], 4))]
    return "%d waiting: %s." % (len(msgs), ", ".join(parts))


def mark_handled(message_id, reply="", path=None):
    """Mark a message handled (with the reply given, when any).
    Returns True when the message existed."""
    data = _load(path)
    for m in data["messages"]:
        if m.get("id") == message_id:
            m["handled"] = True
            m["handled_at"] = int(time.time())
            m["reply"] = reply or ""
            _save(data, path)
            return True
    return False


def process_queue(handler, path=None):
    """Work through the queue in priority order, calling
    handler(message) for each and marking it handled with the
    reply the handler returns. A handler failure marks the
    message failed, never handled, and stops the queue — the
    rest wait for the next pass. Returns the handled messages."""
    handled = []
    for msg in pending(path):
        try:
            reply = handler(msg)
        except Exception as e:
            # The failure is written to the file, not only to
            # the in-memory copy: a message that failed stays
            # unhandled (it is retried on the next pass), but
            # the failure itself is on the record instead of
            # vanishing when this pass ends.
            data = _load(path)
            for m in data["messages"]:
                if m.get("id") == msg.get("id"):
                    m["reply"] = "failed: %s" % e
                    break
            _save(data, path)
            break
        mark_handled(msg.get("id"), reply=reply or "", path=path)
        handled.append(msg)
    return handled


# --- Meeting notes (Stage 3 S3-7, Q41/42/43) -----------------------

_MEETING_NOTES_FILE = "meeting_notes.json"

_DECISION_RE = (
    "decided", "agreed", "we decided", "we agreed",
    "we'll go with", "we will go with", "decision:",
    "settled on", "going with",
)


def _is_decision(text):
    low = (text or "").lower()
    return any(phrase in low for phrase in _DECISION_RE)


def build_meeting_notes(messages, title=None, now=None):
    """The meeting note shape, from the room's messages
    (Stage 3 S3-7 — the shape the scripted-room test cases
    prove). Pure function, never raises:

    - ``who_spoke``: authors in the order they first spoke.
    - ``decisions``: messages that say a decision was made,
      each with the quote in the speaker's own words.
    - ``open_items``: questions asked that no decision
      answers, and "still to decide" lines — each with who
      raised it.
    - ``actions``: "NAME will TASK by DEADLINE" (or
      "NAME to TASK by DEADLINE") lines, where NAME is
      someone who spoke in the room — name, task, deadline,
      each with the quote it came from. A name that never
      spoke is not an action: it is not guessed at.

    Scripted (fictional) participants only in tests — never
    real people, never in self/."""
    now = now if now is not None else int(time.time())
    messages = [m for m in (messages or []) if isinstance(m, dict)]
    who_spoke = []
    for m in messages:
        author = (m.get("author") or "someone").strip()
        if author and author not in who_spoke:
            who_spoke.append(author)
    names_lower = {name.lower(): name for name in who_spoke}
    decisions = []
    open_items = []
    actions = []
    for m in messages:
        text = (m.get("text") or "").strip()
        if not text:
            continue
        author = (m.get("author") or "someone").strip()
        if _is_decision(text):
            decisions.append({"quote": text, "by": author})
            continue
        # Actions: "Name will <task> by <deadline>" or
        # "Name to <task> by <deadline>" — the name must be
        # someone who spoke in the room.
        matched_action = False
        for pattern in (
                r"^(\w[\w ]*?)\s+will\s+(.+?)\s+by\s+(.+?)\.?$",
                r"^(\w[\w ]*?)\s+to\s+(.+?)\s+by\s+(.+?)\.?$"):
            found = re.match(pattern, text, re.IGNORECASE)
            if not found:
                continue
            name, task, deadline = (
                found.group(1).strip(), found.group(2).strip(),
                found.group(3).strip())
            if name.lower() not in names_lower:
                continue
            actions.append({"name": names_lower[name.lower()],
                            "task": task, "deadline": deadline,
                            "quote": text})
            matched_action = True
            break
        if matched_action:
            continue
        if text.endswith("?") or "still to decide" in text.lower():
            open_items.append({"text": text, "by": author})
    return {"title": (title or "Room notes").strip(),
            "at": now,
            "who_spoke": who_spoke,
            "decisions": decisions,
            "open_items": open_items,
            "actions": actions}


def meeting_notes_text(note):
    """One meeting note as plain lines, for the CLI and the
    Live tab. Never raises."""
    try:
        note = note or {}
        lines = ["Meeting notes — %s."
                 % (note.get("title") or "Room notes")]
        who = note.get("who_spoke") or []
        lines.append("Who spoke: %s."
                     % (", ".join(who) if who else "nobody yet"))
        decisions = note.get("decisions") or []
        if decisions:
            lines.append("Decided:")
            for d in decisions:
                lines.append('  - "%s" (%s)'
                             % (d.get("quote") or "",
                                d.get("by") or "someone"))
        open_items = note.get("open_items") or []
        if open_items:
            lines.append("Still open:")
            for item in open_items:
                lines.append("  - %s (%s)"
                             % (item.get("text") or "",
                                item.get("by") or "someone"))
        actions = note.get("actions") or []
        if actions:
            lines.append("Actions:")
            for a in actions:
                lines.append("  - %s — %s, by %s"
                             % (a.get("name") or "someone",
                                a.get("task") or "",
                                a.get("deadline") or "no date given"))
        if not decisions and not open_items and not actions:
            lines.append("Nothing decided, open, or assigned yet.")
        return "\n".join(lines)
    except Exception:
        return "Meeting notes — I could not put them together."


def save_meeting_note(note, path=None, base=None):
    """Append one note to self/meeting_notes.json (or the
    given path). Returns True when it was saved. Never
    raises."""
    try:
        if path is not None:
            file_path = Path(path)
        elif base:
            file_path = Path(base) / "self" / _MEETING_NOTES_FILE
        else:
            file_path = BASE / "self" / _MEETING_NOTES_FILE
        try:
            data = json.loads(file_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict) or not isinstance(
                data.get("notes"), list):
            data = {"notes": []}
        data["notes"].append(note or {})
        file_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = file_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(file_path)
        return True
    except OSError:
        return False


def meeting_notes_from_room(path=None, title=None, base=None,
                            save=True):
    """Build meeting notes from the room's messages — every
    message in the file, handled or still waiting — and save
    them. Returns the note dict. Never raises."""
    try:
        room_path = path
        if room_path is None and base:
            room_path = Path(base) / "self" / "live_room.json"
        messages = _load(room_path)["messages"]
        note = build_meeting_notes(messages, title=title)
        if save:
            save_meeting_note(note, base=base)
        return note
    except Exception:
        return build_meeting_notes([], title=title)
