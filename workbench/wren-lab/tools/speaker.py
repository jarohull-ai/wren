"""Speaker roles in the chat path for Wren PC (V15, #22).

A guest's words must NEVER be filed as the owner's facts.
Every chat-path caller passed speaker="owner" and nothing else,
so anyone else talking to Wren got their words — including
taught facts and person notes — stored as if the owner said
them. The role machinery one layer down already exists
(forever_memory PERSON_ROLES, "guest turn — never stored"); the
chat path never supplied any role but owner.

This module is the talker check + the plain way to say who is
talking. Roles: owner, named other (a told name), guest.
- "talking as <name>" / "this is <name> speaking" sets the
  talker for the turn — and for the turns after, until the
  owner says "that is me again" / "talking as me".
- A guest turn is learned as nothing: learn_turn is never
  called with speaker="owner" for it, and corrections are
  refused.
- Voice sessions already distinguish Guest Voice 1/2/3 in
  hands-free; the typed-chat path uses the same three roles
  here, so the two paths agree.

Stdlib only. Never raises.
"""

import re

ROLES = ("owner", "named other", "guest")


def owner_names(book):
    """The owner's told names from a people book: every person
    whose record carries the "owner" role (taught with "my name
    is …" / "call me …"), plus their aliases. No name is ever
    hard-coded here — a shipped build starts knowing no owner's
    name and learns it only from being told. A missing or empty
    book is an empty list, never a crash."""
    names = []
    try:
        people = (book or {}).get("people", {}) or {}
    except AttributeError:
        return []
    for record in people.values():
        if not isinstance(record, dict):
            continue
        roles = record.get("roles") or {}
        if roles.get("owner", 0) > 0:
            if record.get("name"):
                names.append(record["name"])
            for alias in record.get("aliases") or []:
                if alias:
                    names.append(alias)
    return names

AS_RE = re.compile(
    r"^\s*(?:talking as|this is|it'?s)\s+([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})"
    r"(?:\s+speaking)?\s*$")
ME_AGAIN_RE = re.compile(
    r"^\s*(?:that(?:'?s| is) me again|talking as me|it(?:'?s| is) me|"
    r"back to me)\s*$", re.I)
GUEST_RE = re.compile(
    r"^\s*(?:a guest is (?:talking|here)|someone else is talking|"
    r"my friend is talking)\s*$", re.I)


class TalkerTracker:
    """Who is talking right now. Starts as the owner; the owner
    says who is talking, in plain words. Session-only — a new
    session starts as the owner again, never as a guest left
    over from last time."""

    def __init__(self):
        self.role = "owner"
        self.name = None

    def parse_turn(self, text, owner_names=None):
        """A turn that changes who is talking returns
        (changed, reply) — the reply is what Wren says back.
        Any other turn returns (False, ""). ``owner_names`` is
        the owner's told names from the people book (see
        owner_names()): "talking as <one of those>" is the owner
        talking again, any other name is a named other. With no
        owner names given, only "me" counts as the owner — the
        owner's name is never hard-coded here."""
        text = (text or "").strip()
        if ME_AGAIN_RE.match(text):
            self.role, self.name = "owner", None
            return True, "Got it — talking to you again."
        m = AS_RE.match(text)
        if m:
            name = m.group(1).strip()
            known = {n.lower() for n in (owner_names or [])}
            if name.lower() == "me" or name.lower() in known:
                self.role, self.name = "owner", name
                return True, "Got it — talking to you."
            self.role, self.name = "named other", name
            return True, ("Got it — %s is talking now. I will not "
                          "file what %s says as your facts."
                          % (name, name))
        if GUEST_RE.match(text):
            self.role, self.name = "guest", None
            return True, ("Got it — a guest is talking. I will not "
                          "file what they say as your facts.")
        return False, ""

    def speaker_for_learn(self):
        """The speaker string learn_turn/correct take: "owner"
        only when the owner is talking, anything else is a guest
        turn and is never stored."""
        return "owner" if self.role == "owner" else "guest"

    def is_owner(self):
        return self.role == "owner"

    def describe(self):
        if self.role == "owner":
            return "owner"
        if self.role == "named other":
            return "named other (%s)" % self.name
        return "guest"


def check_before_learn(speaker):
    """The talker check, in one place: only the owner may teach.
    Returns (allowed, reason)."""
    if speaker == "owner":
        return True, ""
    return False, ("that was not you talking, so I did not file it "
                   "as one of your facts.")


# --- persistence -------------------------------------------------------
# The CLI is one process per turn, so the talker survives across
# turns in self/talker.json. The GUI keeps its own TalkerTracker
# in memory for the session and saves it the same way on change.
# A missing or corrupt file reads as the owner talking — the
# safe default, since the owner is the one usually talking.

import json as _json
from pathlib import Path as _Path

_TALKER_FILE = _Path(__file__).resolve().parent.parent / "self" / "talker.json"


def load_talker(path=None):
    """The saved talker, or a fresh owner talker."""
    tracker = TalkerTracker()
    try:
        data = _json.loads(_Path(path or _TALKER_FILE).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return tracker
    if isinstance(data, dict) and data.get("role") in ROLES:
        tracker.role = data["role"]
        tracker.name = data.get("name")
    return tracker


def save_talker(tracker, path=None):
    """Save who is talking. A failed save is silent — the next
    turn starts as the owner again, which is the safe default."""
    try:
        target = _Path(path or _TALKER_FILE)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(_json.dumps(
            {"role": tracker.role, "name": tracker.name}),
            encoding="utf-8")
        tmp.replace(target)
        return True
    except OSError:
        return False
