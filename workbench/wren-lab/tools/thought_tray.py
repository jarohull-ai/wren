"""Thought tray for Wren PC (V15, two-thoughts combo, approved
2026-11-10 ~18:22, ideas 1+2+4).

Your turn always wins + the thought parks in a one-slot tray
(newest wins) and comes out at the next real pause; 5-minute
grace after your last message before any proactive thought;
thoughts also live in their own tray instead of popping into
your chat.

The tray is one slot, persisted in self/thought_tray.json:
parking a new thought replaces the one already there (newest
wins). The replaced thought is not lost — it stays in the
thoughts list in the same file, it just stops waiting in the
tray. Releasing is the owner's move, at a real pause: the
"Show thought" button (or `talk --thought`) delivers it into
chat exactly like a spoken thought. Until released, a thought
never interrupts chat, never speaks, and never pops up.

Stdlib only. Never raises — a missing or corrupt tray file
reads as empty, and a failed save leaves the in-memory tray
in place.
"""

import json
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
TRAY_FILE = BASE / "self" / "thought_tray.json"


def _blank_tray():
    return {"thought_id": None, "text": "", "topic": "",
            "is_question": False, "parked_at": None,
            "source": "", "interest_id": None,
            # V40.7: how the release must deliver this thought.
            # "needs_brain" means the text is CONTEXT for the
            # brain (a sight description, a curiosity topic),
            # never words to read out — the brain phrases it,
            # in its own words, or says nothing. "spark" is a
            # curiosity's topic/fact; "facts" is a sight's or
            # health finding's facts. Wren's own saved thoughts
            # (notebook wonders) carry none of these and are
            # read out exactly as saved.
            "needs_brain": False, "spark": "", "facts": None}


def _blank_data():
    return {"tray": _blank_tray(), "thoughts": []}


def _load(path=None):
    path = Path(path) if path else TRAY_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank_data()
    if not isinstance(data, dict):
        return _blank_data()
    tray = data.get("tray")
    if not isinstance(tray, dict):
        tray = _blank_tray()
    thoughts = data.get("thoughts")
    if not isinstance(thoughts, list):
        thoughts = []
    return {"tray": tray, "thoughts": thoughts}


def _save(data, path=None):
    path = Path(path) if path else TRAY_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def get_tray(path=None):
    """The parked thought dict, or a blank tray when empty."""
    try:
        tray = _load(path)["tray"]
        out = _blank_tray()
        out["thought_id"] = tray.get("thought_id")
        out["text"] = str(tray.get("text") or "")
        out["topic"] = str(tray.get("topic") or "")
        out["is_question"] = bool(tray.get("is_question"))
        out["parked_at"] = tray.get("parked_at")
        # The trace rides with the thought, so "why did you
        # ask me that?" can be answered from the tray itself.
        out["source"] = str(tray.get("source") or "")
        out["interest_id"] = tray.get("interest_id")
        # V40.7: the delivery shape rides along too — see
        # _blank_tray.
        out["needs_brain"] = bool(tray.get("needs_brain"))
        out["spark"] = tray.get("spark") or ""
        out["facts"] = tray.get("facts")
        return out
    except Exception:
        return _blank_tray()


def has_thought(path=None):
    """True when a thought is waiting in the tray."""
    tray = get_tray(path)
    return bool(tray.get("thought_id") is not None and tray.get("text"))


def park(thought, path=None):
    """Park a thought in the one-slot tray (newest wins).
    thought is a dict with text/topic/is_question (id optional,
    plus optional "source" and "interest_id" carrying the trace
    for follow-ups and interests, and optional "needs_brain" /
    "spark" / "facts" — V40.7: context for the brain, never
    words to read out). The thought is also appended
    to the thoughts list, so the replaced one is kept, not lost.
    Returns the tray dict.

    Identity guard (V37, integration fix): the tray is the
    delivery funnel for think-and-speak — a parked thought is
    a reply the owner is about to see — so the text passes the
    guard here, before it is stored. A thought that never
    claims the owner's name passes through unchanged, and the
    stored history then matches the chat log (which also keeps
    the guarded text)."""
    data = _load(path)
    thought_id = thought.get("id")
    if thought_id is None:
        thought_id = int(time.time() * 1000)
    try:
        from tools import identity_guard as _idguard
        text = _idguard.guard_text_best_effort(
            thought.get("text", ""))
    except Exception:
        text = thought.get("text", "")
    record = {"id": thought_id,
              "text": text,
              "topic": thought.get("topic", ""),
              "is_question": bool(thought.get("is_question")),
              "parked_at": int(time.time() * 1000),
              "source": str(thought.get("source") or ""),
              "interest_id": thought.get("interest_id"),
              "needs_brain": bool(thought.get("needs_brain")),
              "spark": thought.get("spark") or "",
              "facts": thought.get("facts")}
    data["thoughts"].append(record)
    data["tray"] = {"thought_id": thought_id,
                    "text": record["text"], "topic": record["topic"],
                    "is_question": record["is_question"],
                    "parked_at": record["parked_at"],
                    "source": record["source"],
                    "interest_id": record["interest_id"],
                    "needs_brain": record["needs_brain"],
                    "spark": record["spark"],
                    "facts": record["facts"]}
    _save(data, path)
    return dict(data["tray"])


def release(path=None):
    """Take the parked thought out of the tray and return it, or
    None when the tray is empty. The tray is cleared first, so a
    release can never deliver the same thought twice.

    Identity guard (V37, integration fix): the release is the
    delivery itself (GUI pause release, CLI `thought show`), so
    the text passes the guard here too — the backstop for a
    thought parked before this guard existed (the tray file
    persists across versions) or parked by any path that did
    not guard it. Park already guards, so a normally parked
    thought passes through unchanged."""
    data = _load(path)
    tray = data.get("tray") or {}
    if not tray.get("text"):
        return None
    try:
        from tools import identity_guard as _idguard
        text = _idguard.guard_text_best_effort(tray.get("text", ""))
    except Exception:
        text = tray.get("text", "")
    out = {"thought_id": tray.get("thought_id"),
           "text": text, "topic": tray.get("topic", ""),
           "is_question": bool(tray.get("is_question")),
           "parked_at": tray.get("parked_at"),
           "source": str(tray.get("source") or ""),
           "interest_id": tray.get("interest_id"),
           "needs_brain": bool(tray.get("needs_brain")),
           "spark": tray.get("spark") or "",
           "facts": tray.get("facts")}
    data["tray"] = _blank_tray()
    _save(data, path)
    return out


def clear(path=None):
    """Empty the tray without delivering anything. The thought
    stays in the thoughts list, so it is not lost — it just
    stops waiting."""
    data = _load(path)
    data["tray"] = _blank_tray()
    _save(data, path)
    return True


def list_thoughts(path=None):
    """Every thought ever parked, newest last. The tray is the
    waiting one; this is the record."""
    try:
        return list(_load(path)["thoughts"])
    except Exception:
        return []
