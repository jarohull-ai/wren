"""The thinker notebook (proactive chattiness rework, Nov 13, 2026;
always-aware plan §3.1, design note §8 and §12.5).

A model running all the time forgets everything between turns
unless it writes it down. The notebook is the thinker's memory
between ticks: what it is watching, what is still open, what it
is wondering about, what changed since last time — and what it
wants. Without it, every tick starts fresh and guesses; with it,
a thought can be felt once and returned to later.

The notebook is a file (self/thinker_notes.json), plain JSON,
human-readable. ONE writer only: the thinker tick, through this
module. The talker reads it, never writes it.

Every note carries:
- the QUESTION it raised, not just the fact ("Is that cat
  yours?" is a thought; "cat on desk" is a record),
- its source (which stream, when),
- the honesty tag — saw, heard, or guessed, never a guess
  written as seen,
- a freshness date,
- a RETURN CONDITION — when to bring it up ("when she mentions
  the guitar", "when the download finishes", "when she asks
  what I was thinking"), not a time.

Wonders NEVER expire (Bunny, Nov 13 ~23:34 CST): if the moment
never comes, Wren brings it up anyway at a real pause, saying
it was thinking about it and wanted to bring it up — phrased
DIFFERENTLY every time, never a repeated template. The opener
rotates, and the notebook remembers which one was used last so
the next one is never the same.

The notebook is also where Wren thinks about ITSELF (Bunny,
Nov 13 ~23:03 CST): self-knowledge — who and what it is, its
own wants and limits — lives here as notes of kind "self".

The notebook is NEVER visible (Bunny, Nov 13 ~23:11 and
~23:41 CST): no Notebook tab, no "thinking about" line, no
page, no file view in the GUI. Wren shares thoughts only when
it wants to, in the regular chat and/or out loud, its choice.

Stdlib only. Never raises — a missing or corrupt notebook
reads as empty, and a failed save leaves the in-memory notes
in place.
"""

import json
import time
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
NOTEBOOK_FILE = SELF_DIR / "thinker_notes.json"

KINDS = ("wonder", "watching", "self", "last_look")
HONESTY = ("saw", "heard", "guessed")

# A wonder whose moment never comes is brought up anyway after
# it has waited this long — a starting guess, not a limit:
# Wren decides, and the owner can always change it.
OVERDUE_SECONDS = 24 * 60 * 60

# How a wonder is brought up when its moment never came, or
# when it speaks at all: the opener rotates, never the same
# twice in a row, so Wren never sounds like a recording.
WONDER_OPENERS = (
    "I was thinking about this and wanted to bring it up",
    "I wanted to talk to you about this",
    "This has been on my mind",
    "I kept thinking about this",
    "I was wondering about this earlier",
    "Something I have been holding on to",
)


def notebook_path(base=None):
    """The notebook file path for a tree base (None = this tree)."""
    if base is None:
        return NOTEBOOK_FILE
    return Path(base) / "self" / "thinker_notes.json"


def _blank():
    return {"notes": [], "last_opener": ""}


def _load(path=None):
    path = Path(path) if path else NOTEBOOK_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict):
        return _blank()
    notes = data.get("notes")
    if not isinstance(notes, list):
        return _blank()
    out = _blank()
    out["notes"] = [dict(n) for n in notes if isinstance(n, dict)]
    out["last_opener"] = str(data.get("last_opener") or "")
    return out


def _save(data, path=None):
    path = Path(path) if path else NOTEBOOK_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _today():
    return date.today().isoformat()


def _next_id(notes):
    return max((n.get("id", 0) for n in notes
                if isinstance(n.get("id"), int)), default=0) + 1


def load_notes(path=None):
    """All notes, oldest first. Never raises."""
    try:
        return list(_load(path)["notes"])
    except Exception:
        return []


def add_note(kind, question, source, honesty="saw",
             return_condition=None, text="", path=None):
    """Write one note. ``kind`` is wonder / watching / self /
    last_look. ``question`` is the thought it raised (for a
    wonder, the question itself — "Is that cat yours?").
    ``honesty`` is saw / heard / guessed — a guess is labelled
    a guess, never written as seen. ``return_condition`` is
    {"kind": "topic"|"event"|"time"|"any", "value": str} or
    None (no natural later moment — then it is not a wonder
    that waits, it is a note). A wonder with the same question
    already parked is returned unchanged, never duplicated.
    Returns the note dict, or None when nothing was written.
    Never raises."""
    try:
        if kind not in KINDS:
            return None
        question = (question or "").strip()
        if not question:
            return None
        if honesty not in HONESTY:
            honesty = "guessed"
        data = _load(path)
        for note in data["notes"]:
            if note.get("status") == "parked" and \
                    note.get("kind") == kind and \
                    (note.get("question") or "").strip().lower() \
                    == question.lower():
                return dict(note)
        note = {"id": _next_id(data["notes"]),
                "kind": kind,
                "question": question,
                "text": (text or "").strip(),
                "source": str(source or "").strip(),
                "honesty": honesty,
                "created": _today(),
                "created_at": time.time(),
                "freshness": _today(),
                "return_condition": return_condition,
                "status": "parked",
                "spoken_at": None}
        data["notes"].append(note)
        _save(data, path)
        return dict(note)
    except Exception:
        return None


def add_wonder(question, source, honesty="saw",
               return_condition=None, text="", path=None):
    """One parked wonder: a scored line that names something
    Wren does not know, or connects to an open loop — with
    the question it raised and a return condition for when
    to bring it up. See add_note. Never raises."""
    return add_note("wonder", question, source, honesty=honesty,
                    return_condition=return_condition, text=text,
                    path=path)


def add_self_note(text, source, honesty="saw", path=None):
    """A note about Wren itself — who and what it is, what it
    wants, what its limits are. Self-knowledge lives here,
    in the notebook, like any other thought. Never raises."""
    return add_note("self", text, source, honesty=honesty,
                    return_condition=None, path=path)


def open_wonders(path=None):
    """Parked wonders, oldest first. Never raises."""
    try:
        return [n for n in load_notes(path)
                if n.get("kind") == "wonder"
                and n.get("status") == "parked"]
    except Exception:
        return []


def _condition_fired(condition, context):
    """Has this wonder's return condition fired against the
    live context? context is {"thread": str, "topics": [str],
    "events": [str] (recent stream texts), "now": epoch}.
    Never raises."""
    try:
        condition = condition or {}
        kind = (condition.get("kind") or "any").strip()
        value = str(condition.get("value") or "").strip()
        if kind == "any" or not value:
            return False
        context = context or {}
        if kind == "topic":
            hay = " ".join([str(context.get("thread") or "")]
                           + [str(t) for t in
                              (context.get("topics") or [])]).lower()
            return value.lower() in hay
        if kind == "event":
            for event in (context.get("events") or []):
                if value.lower() in str(event).lower():
                    return True
            return False
        if kind == "time":
            try:
                return float(context.get("now") or time.time()) \
                    >= float(value)
            except (TypeError, ValueError):
                return False
        return False
    except Exception:
        return False


def due_wonders(context=None, now=None, path=None):
    """Parked wonders whose moment has come: the return
    condition fired against the live context, or the wonder
    has waited past OVERDUE_SECONDS with its moment never
    coming — wonders never expire, they are brought up
    anyway. Earliest first. Never raises."""
    now = now if now is not None else time.time()
    try:
        context = dict(context or {})
        context.setdefault("now", now)
        due = []
        for note in open_wonders(path):
            if _condition_fired(note.get("return_condition"),
                                context):
                due.append(note)
                continue
            created_at = note.get("created_at")
            if created_at is not None:
                try:
                    waited = now - float(created_at)
                except (TypeError, ValueError):
                    waited = 0
            else:
                # Notes written before created_at existed:
                # age by their freshness date instead.
                try:
                    waited = (date.today()
                              - date.fromisoformat(
                                  note.get("freshness") or ""))
                    waited = waited.days * 24 * 3600
                except Exception:
                    waited = 0
            if waited >= OVERDUE_SECONDS:
                due.append(note)
        return due
    except Exception:
        return []


def mark_done(note_id, path=None):
    """A wonder is done: it spoke, and it is not raised again.
    Returns the updated note, or None. Never raises."""
    try:
        data = _load(path)
        for note in data["notes"]:
            if note.get("id") == note_id:
                note["status"] = "done"
                _save(data, path)
                return dict(note)
        return None
    except Exception:
        return None


def mark_spoken(note_id, now=None, path=None):
    """A wonder spoke: mark it done and stamp when. Returns
    the updated note, or None. Never raises."""
    try:
        data = _load(path)
        for row in data["notes"]:
            if row.get("id") == note_id:
                row["status"] = "done"
                row["spoken_at"] = now if now is not None \
                    else time.time()
                _save(data, path)
                return dict(row)
        return None
    except Exception:
        return None


def next_wonder_opener(last=""):
    """The next way to bring a wonder up — rotating through
    the openers, never the same twice in a row, so Wren never
    sounds like a recording. Never raises."""
    try:
        if last in WONDER_OPENERS:
            nxt = (WONDER_OPENERS.index(last) + 1) \
                % len(WONDER_OPENERS)
            return WONDER_OPENERS[nxt]
        return WONDER_OPENERS[0]
    except Exception:
        return WONDER_OPENERS[0]


def wonder_text(wonder, opener=None, path=None):
    """A wonder as spoken words: the opener, then the
    question. The opener used is remembered on the notebook
    so the next wonder opens differently. Never raises."""
    try:
        wonder = wonder or {}
        question = (wonder.get("question") or "").strip()
        if not question:
            return ""
        if opener is None:
            data = _load(path)
            opener = next_wonder_opener(data.get("last_opener") or "")
            data["last_opener"] = opener
            _save(data, path)
        return "%s — %s" % (opener, question)
    except Exception:
        return (wonder or {}).get("question") or ""


def set_last_look(description, source="", path=None):
    """Remember the last look, so the next look can compare
    ("the cat is gone now"). The description is one line,
    with its source and honesty. Never raises."""
    try:
        description = (description or "").strip()
        if not description:
            return None
        data = _load(path)
        for note in data["notes"]:
            if note.get("kind") == "last_look":
                note["status"] = "done"
        note = add_note("last_look", description, source,
                        honesty="saw", path=path)
        return note
    except Exception:
        return None


def get_last_look(path=None):
    """The parked last-look note, or None. Never raises."""
    try:
        for note in load_notes(path):
            if note.get("kind") == "last_look" and \
                    note.get("status") == "parked":
                return dict(note)
        return None
    except Exception:
        return None


def look_changed(new_description, path=None):
    """Has the scene changed since the last look? Compares
    content words: overlap over 70% is the same scene, under
    it is a changed scene worth saying about. Returns
    (changed, reason). Never raises."""
    try:
        from tools import senses_stream as streammod
        last = get_last_look(path)
        if last is None:
            return True, "first look — nothing to compare against"
        overlap = streammod.content_overlap(
            new_description or "", last.get("question") or "")
        if overlap > 0.7:
            return False, "same scene as the last look"
        return True, "the scene changed since the last look"
    except Exception:
        return True, "could not be compared"
