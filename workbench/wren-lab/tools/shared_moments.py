"""Shared moments as stories (V40.10, human-like idea 5).

A human companion remembers "remember when we watched that
movie and the cat walked across the desk?" — the story of
us, not just facts. Wren has forever memory + sight memory
+ episodic action memory, but shared experiences (things
Wren and Bunny did TOGETHER) are a distinct kind of memory
— the story of us, not just facts. That is what makes a
companion feel like someone who was there.

What this module is: shared moments stored as episodic
memory rows, tagged shared, with the story in the row's own
words ("We watched a movie together and the cat walked
across the desk"). They ride the existing memory path —
live rows, the picker's memory branch, the brain's prompt
— so Wren can bring one up ("remember when...") in its own
words. Nothing here replaces the memory store; it only
marks the rows that are OURS.

A shared moment is recorded when the owner tells one
("remember when we...") or when Wren and Bunny finish
something together (a movie, a game — the caller records
it). The story is never invented: it is only ever the
owner's words, or what Wren actually saw happen.

Never raises. Stdlib only.
"""

import re
from pathlib import Path

from tools import forever_memory as _fm

BASE = Path(__file__).resolve().parent.parent

# "remember when we watched that movie" / "we watched a
# movie together" / "remember we did that together" — the
# owner telling a shared moment, or naming one to keep.
_REMEMBER_WHEN_RE = re.compile(
    r"\bremember\s+when\s+we\s+(.+?)\s*[!.?]*$", re.I)
_WE_TOGETHER_RE = re.compile(
    r"\bwe\s+(.+?)\s+together\b", re.I)


def _tree_base(base=None):
    return Path(base) if base else BASE


def record_shared_moment(text, base=None, who="Bunny"):
    """Record one shared moment as an episodic memory row,
    tagged shared. ``text`` is the story in plain words
    ("watched a movie and the cat walked across the desk").
    Returns the row, or None when nothing could be stored.
    Never raises."""
    try:
        story = " ".join(str(text or "").split()).strip()
        if not story:
            return None
        store = _fm.load_memories()
        # The store path: the caller's tree when a base is
        # given, else the live store — load_memories reads
        # the live path by default, so a tmp base needs its
        # own path. _fm.load_memories takes a path; the
        # tree's memories file is <base>/self/memories.json.
        if base is not None:
            store = _fm.load_memories(
                _tree_base(base) / "self" / "memories.json")
        row_text = "We %s together." % story \
            if not story.lower().startswith("we ") else \
            story if story.endswith(".") else story + "."
        row = _fm.store_row(
            store, row_text, kind="episodic", importance=80,
            confidence=90, source="shared moment",
            topic="shared: %s" % story[:60], shared=True,
            shared_with=who)
        if base is not None:
            _fm.save_memories(
                store, _tree_base(base) / "self" / "memories.json")
        else:
            _fm.save_memories(store)
        return row
    except Exception:
        return None


def shared_stories(store=None, base=None):
    """The live shared moments, most recent first. Never
    raises; [] when there are none."""
    try:
        if store is None:
            if base is not None:
                store = _fm.load_memories(
                    _tree_base(base) / "self" / "memories.json")
            else:
                store = _fm.load_memories()
        rows = [r for r in _fm.live_rows(store)
                if isinstance(r, dict) and r.get("shared")]
        rows.sort(key=lambda r: str(r.get("date") or ""),
                  reverse=True)
        return rows
    except Exception:
        return []


def story_line(base=None, store=None):
    """The most recent shared moment as one line for the
    brain's prompt — "Remember when we watched a movie
    together and the cat walked across the desk?" — so Wren
    can bring it up in its own words. "" when there is no
    shared moment yet. Never raises."""
    try:
        stories = shared_stories(store=store, base=base)
        if not stories:
            return ""
        text = (stories[0].get("text") or "").strip()
        if not text:
            return ""
        if not text.lower().startswith("remember"):
            text = "Remember when " + text[0].lower() \
                + text[1:] if text else text
        return text if text.endswith("?") else text + "?"
    except Exception:
        return ""


def handle_shared_moment(text, base=None):
    """A turn telling a shared moment: "remember when we
    watched that movie" / "we watched a movie together".
    Records it and returns the plain reply, or None when
    the turn is not one. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        low = stripped.lower()
        match = _REMEMBER_WHEN_RE.search(stripped)
        if match and not _pm.negated_before(stripped,
                                            match.start()):
            story = (match.group(1) or "").strip()
            if story:
                row = record_shared_moment(story, base=base)
                if row is not None:
                    return ("I'll remember that — we %s "
                            "together." % story)
                return None
        match = _WE_TOGETHER_RE.search(stripped)
        if match and not _pm.negated_before(stripped,
                                            match.start()):
            story = (match.group(1) or "").strip()
            if story and len(story.split()) >= 2:
                row = record_shared_moment(story, base=base)
                if row is not None:
                    return ("I'll remember that — we %s "
                            "together." % story)
        return None
    except Exception:
        return None
