"""Action ledger (V40.10, Piece 1 of the self-understanding design).

Short-term memory of what Wren itself did and said — one entry per
action, so Wren can know what it just did instead of only what the
owner just said. Store: ``self/action_ledger.json``.

This is the ledger's first use (the saved-pictures feature records
its saves and deletions here). The already-did-it door that READS the
ledger to catch repeat requests lives in this module too (V40.10):
``canonicalize`` / ``already_did`` / ``stash_fact`` /
``promote_candidates`` / ``recent_actions_for_guide``. The door is
only ever consulted by call sites the coordinator wires in — this
module never acts on its own, and an explicit redo always bypasses
it (see ``already_did``).

``already_did`` returns a ``(status, entry)`` pair so the caller can
tell the three outcomes apart:

- ``("match", entry)`` — same action, same person, same context,
  inside the window, outcome ok. The brain gets a stashed fact.
- ``("uncertain", entry)`` — same action for the same person, but
  a different context, just outside the window, or only similar
  wording. This becomes a QUESTION ("did I already do this?"),
  never a silent repeat and never a silent skip.
- ``("no-match", None)`` — nothing in the ledger satisfies the
  request; the turn proceeds exactly as today.

Entry shape (from the design report):

    {"id": 12, "at": 1765..., "action": "save_picture",
     "canonical": "save a picture of the screen",
     "said": None, "did": "Saved a picture of the recipe on the screen",
     "for_whom": "owner", "context": "", "source": "asked",
     "outcome": "ok", "turn": 441}

- ``action`` / ``canonical``: the action name and its canonical form
  (a short plain phrase; canonicalization is a door table elsewhere,
  not a brain judgment).
- ``said`` / ``did``: what Wren said or did, in its own words
  (short, capped 200 chars like ``_observe_step``'s line).
- ``for_whom``: who it was for (owner / a named person / "room").
- ``context``: the situation it belongs to (room / chat / task id).
- ``source``: "asked" (someone told it to) vs "own" (it did it on
  its own).
- ``outcome``: "ok" / "failed" / "partial". A failed or half-finished
  action does NOT count as done.
- ``at`` / ``turn``: when, for the window and for expiry.

Window: the ledger holds the last 20 entries. Older entries drop off
the short-term ledger — they are not deleted, they are candidates for
promotion to long-term memory (a later piece). The cap is what keeps
the context cost bounded.

Stdlib only. Never raises: a corrupt store reads as empty, a failed
write is a silent no-op (the caller still did the action; the record
is best-effort, never a reason to fail the action itself).
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STORE_NAME = "action_ledger.json"
MAX_ENTRIES = 20
MAX_TEXT_CHARS = 200


def store_path(base=None):
    """Path of the ledger store."""
    try:
        root = Path(base) if base else BASE
    except Exception:
        root = BASE
    return root / "self" / STORE_NAME


def load(base=None):
    """All ledger entries, oldest first. Corrupt/missing reads as []."""
    try:
        path = store_path(base)
        if not path.is_file():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        out = []
        for row in data:
            if isinstance(row, dict) and row.get("action"):
                out.append(row)
        return out
    except Exception:
        return []


def recent(base=None, n=5):
    """The newest ``n`` entries, newest first."""
    try:
        n = int(n)
    except Exception:
        n = 5
    if n <= 0:
        return []
    return list(reversed(load(base)))[:n]


def _save(base, entries):
    """Atomic write (tmp + replace). Returns True on success."""
    try:
        path = store_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, indent=2),
                       encoding="utf-8")
        tmp.replace(path)
        return True
    except Exception:
        return False


def record(base=None, action="", canonical="", said=None, did=None,
           for_whom="owner", context="", source="asked",
           outcome="ok", turn=None, at=None):
    """Record one action Wren took. Returns the entry dict, or None
    when nothing could be recorded (no action name, or the write
    failed). The ledger is capped at MAX_ENTRIES: a 21st entry drops
    the oldest (promoted-or-dropped, never silently kept growing).
    Never raises."""
    try:
        action = (action or "").strip()
        if not action:
            return None
        entries = load(base)
        next_id = 1
        for row in entries:
            try:
                next_id = max(next_id, int(row.get("id") or 0) + 1)
            except Exception:
                pass
        entry = {
            "id": next_id,
            "at": at if at is not None else time.time(),
            "action": action,
            "canonical": (canonical or action).strip() or action,
            "said": (str(said)[:MAX_TEXT_CHARS]
                     if said is not None else None),
            "did": (str(did)[:MAX_TEXT_CHARS]
                    if did is not None else None),
            "for_whom": (for_whom or "owner").strip() or "owner",
            "context": (context or "").strip(),
            "source": (source or "asked").strip() or "asked",
            "outcome": (outcome or "ok").strip() or "ok",
            "turn": turn,
        }
        entries.append(entry)
        entries = entries[-MAX_ENTRIES:]
        _save(base, entries)
        return entry
    except Exception:
        return None


# ------------------------------------------------------------------
# Already-did-it door (V40.10, Piece 1, reader side).
# ------------------------------------------------------------------

WINDOW_SECONDS = 3600  # 60 minutes, per the design report.
STASH_MAX_CHARS = 600  # ~150 tokens at the chars/4 estimate.
# Token-set similarity at or above this is the same action worded
# slightly differently; below it down to _UNCERTAIN_JACCARD it is
# only similar enough to ask about.
_MATCH_JACCARD = 0.6
_UNCERTAIN_JACCARD = 0.4
PROMOTE_MIN_AGE_SECONDS = 1800  # 30 minutes: old enough to matter.
PROMOTE_REPEAT_COUNT = 3  # ...or done this often: a pattern, keep it.

_CONTRACTIONS = {
    "i'm": "i am", "you're": "you are", "we're": "we are",
    "it's": "it is", "that's": "that is", "don't": "do not",
    "can't": "can not", "won't": "will not", "i've": "i have",
    "you've": "you have", "didn't": "did not", "isn't": "is not",
    "aren't": "are not", "wasn't": "was not",
}
# Filler words that never change what the action is. Dropped so
# "say I'm here" and "say that you're here" canonicalize alike.
# "say" itself is kept: it is part of the action.
_FILLER = {"please", "just", "the", "a", "an", "that"}

# Door table: known phrasings that mean one canonical action.
# New phrase patterns are added here the same way doors add
# regexes — the brain never invents a canonicalization.
_CANONICAL_PATTERNS = (
    (re.compile(r"\bcount off\b"), "count_off"),
    (re.compile(r"\b(i am|you are) here\b"), "count_off"),
    (re.compile(r"\bsave (a )?picture\b"), "save_picture"),
    (re.compile(r"\bsaved (a )?picture\b"), "save_picture"),
    (re.compile(r"\bdelete (a |the )?picture\b"), "delete_picture"),
    (re.compile(r"\bdeliver(ed)? (a |the )?message\b"),
     "deliver_message"),
)


def _normalize_phrase(text):
    """Lowercase, expand contractions, drop punctuation and
    parentheticals and filler words, collapse spaces. Forgiving
    on purpose: case, punctuation and small wording differences
    must not stop a repeat from matching. Never raises."""
    try:
        t = (text or "").lower()
        t = re.sub(r"\([^)]*\)", " ", t)  # "(roll call)" is context
        for short, long_ in _CONTRACTIONS.items():
            t = re.sub(r"\b%s\b" % re.escape(short), long_, t)
        t = re.sub(r"[^a-z0-9 ]+", " ", t)
        words = [w for w in t.split() if w not in _FILLER]
        return " ".join(words)
    except Exception:
        return ""


def _canonical_action(action="", canonical=""):
    """The canonical phrase for one action: the stored
    ``canonical`` when there is one, else the action name,
    normalized and run through the door table. Never raises."""
    try:
        raw = (canonical or action or "").strip()
        norm = _normalize_phrase(raw)
        if not norm:
            return ""
        for pattern, name in _CANONICAL_PATTERNS:
            if pattern.search(norm):
                return name
        return norm
    except Exception:
        return ""


def canonicalize(action="", canonical="", for_whom="owner",
                 context=""):
    """Turn a raw action into a canonical key — same action +
    same person + same context — so repeats can be matched.
    Deterministic and forgiving (case, punctuation, small
    wording differences). Returns a string of the form
    ``"<canonical>|<for_whom>|<context>"``, e.g.
    ``canonicalize("Say I'm here", for_whom="room",
    context="room:count_off")`` ->
    ``"count_off|room|room:count_off"``. Never raises; "" when
    there is no action to canonicalize."""
    try:
        canon = _canonical_action(action, canonical)
        if not canon:
            return ""
        who = _normalize_phrase(for_whom or "owner")
        ctx = (context or "").strip().lower()
        return "%s|%s|%s" % (canon, who, ctx)
    except Exception:
        return ""


def _token_jaccard(a, b):
    """Word-set similarity of two normalized phrases, 0..1.
    Never raises."""
    try:
        set_a = set((a or "").split())
        set_b = set((b or "").split())
        if not set_a or not set_b:
            return 0.0
        return len(set_a & set_b) / len(set_a | set_b)
    except Exception:
        return 0.0


def _when_phrase(at, now):
    """Plain relative time for a stash fact ("just now",
    "2 minutes ago"). Never raises."""
    try:
        age = max(0.0, float(now) - float(at))
    except Exception:
        return "earlier"
    if age < 60:
        return "just now"
    if age < 3600:
        mins = int(age // 60)
        return "%d minute%s ago" % (mins, "s" if mins != 1 else "")
    hours = int(age // 3600)
    return "%d hour%s ago" % (hours, "s" if hours != 1 else "")


def already_did(base=None, action="", canonical="", for_whom="owner",
                context="", force=False, redo=False,
                window_seconds=WINDOW_SECONDS, now=None):
    """The already-did-it door. Returns ``(status, entry)``:

    - ``("match", entry)`` — Wren already did this same thing:
      same canonical action, same person, same context, inside
      the window, outcome "ok".
    - ``("uncertain", entry)`` — same action for the same person
      but a different context, just outside the window, or only
      similar wording. The caller turns this into a question
      ("did I already do this?"), not a silent repeat or skip.
    - ``("no-match", None)`` — nothing satisfies the request.

    A different person is a hard no-match (an action for Violet
    never satisfies a request about Bunny). A failed or partial
    entry never matches — Wren tried, it did not do it. An
    explicit redo (``force=True`` or ``redo=True`` — "do it
    again", "no, do it again") bypasses the match entirely and
    returns ``("no-match", None)``: the owner is the authority
    on whether it counts. Never raises."""
    try:
        if force or redo:
            return ("no-match", None)
        req_canon = _canonical_action(action, canonical)
        if not req_canon:
            return ("no-match", None)
        req_who = _normalize_phrase(for_whom or "owner")
        req_ctx = (context or "").strip().lower()
        try:
            now = float(now) if now is not None else time.time()
        except Exception:
            now = time.time()
        try:
            window = float(window_seconds)
        except Exception:
            window = float(WINDOW_SECONDS)
        uncertain = None
        for entry in reversed(load(base)):
            if (entry.get("outcome") or "ok").strip() != "ok":
                continue  # failed/partial: tried, not done.
            if _normalize_phrase(entry.get("for_whom") or "owner") \
                    != req_who:
                continue  # different person: a different request.
            entry_canon = _canonical_action(
                entry.get("action") or "",
                entry.get("canonical") or "")
            if not entry_canon:
                continue
            entry_ctx = (entry.get("context") or "").strip().lower()
            try:
                age = now - float(entry.get("at") or 0)
            except Exception:
                age = 0.0
            in_window = -60.0 <= age <= window
            exact = entry_canon == req_canon
            similar = _token_jaccard(entry_canon, req_canon) \
                >= _MATCH_JACCARD
            if exact or similar:
                if entry_ctx == req_ctx and in_window:
                    return ("match", entry)
                if uncertain is None:
                    uncertain = entry
                continue
            # Similar wording, same person and context, in window:
            # close enough to ask about, not to claim as done.
            if _token_jaccard(entry_canon, req_canon) \
                    >= _UNCERTAIN_JACCARD \
                    and entry_ctx == req_ctx and in_window \
                    and uncertain is None:
                uncertain = entry
        if uncertain is not None:
            return ("uncertain", uncertain)
        return ("no-match", None)
    except Exception:
        return ("no-match", None)


def stash_fact(entry, uncertain=False, now=None):
    """Format a matched ledger entry as the 1-3 line fact stashed
    for the brain prompt: what was done, for whom, when. One
    line, at most ~150 tokens (<=600 chars). A match is stated
    as a fact; an uncertain match is phrased as a question so
    the brain asks rather than assumes. Returns "" when there
    is no entry. Never raises."""
    try:
        if not isinstance(entry, dict) or not entry.get("action"):
            return ""
        now = float(now) if now is not None else time.time()
        what = (entry.get("did") or "").strip() \
            or (entry.get("said") or "").strip() \
            or (entry.get("canonical") or entry.get("action") or "")
        who = (entry.get("for_whom") or "owner").strip()
        ctx = (entry.get("context") or "").strip()
        when = _when_phrase(entry.get("at"), now)
        source = (entry.get("source") or "asked").strip()
        how = "when you asked me to" if source == "asked" \
            else "on my own"
        if entry.get("said") and not entry.get("did"):
            what = 'I said "%s"' % entry["said"].strip()
        else:
            what = "I did this: %s" % what
        detail = "%s for %s" % (what, who)
        if ctx:
            detail += " (%s)" % ctx
        detail += ", %s, %s" % (when, how)
        if uncertain:
            fact = "I did something like this before: %s — " \
                "was that the same one, or do you need me to " \
                "do it again?" % detail
        else:
            fact = "I already did this: %s." % detail
        # 1-3 lines, <=~150 tokens: one line, hard-capped.
        fact = " ".join(fact.split())
        return fact[:STASH_MAX_CHARS]
    except Exception:
        return ""


def promote_candidates(base=None, limit=5,
                       min_age_seconds=PROMOTE_MIN_AGE_SECONDS,
                       now=None):
    """Pick ledger entries worth promoting to long-term episodic
    memory — and return them as rows, WITHOUT writing anything.
    The guide/review wiring takes these rows and files them
    (kind "episodic", first-person text, source "self-action");
    this module never touches the episodic store itself.

    An entry qualifies when its outcome is "ok", there is
    something to remember (a ``said`` or ``did``), and it is
    either old enough to have nearly left the short-term window
    (``min_age_seconds``, default 30 minutes) or part of a
    pattern (the same canonical action appears at least
    ``PROMOTE_REPEAT_COUNT`` times in the ledger). Most entries
    expire quietly; only a handful are promoted, so memory is
    never flooded with every action. Returns a list of row
    dicts in ledger order (oldest first), at most ``limit``.
    Never raises."""
    try:
        now = float(now) if now is not None else time.time()
        entries = load(base)
        counts = {}
        for row in entries:
            key = _canonical_action(row.get("action") or "",
                                    row.get("canonical") or "")
            if key:
                counts[key] = counts.get(key, 0) + 1
        out = []
        for row in entries:
            if (row.get("outcome") or "ok").strip() != "ok":
                continue
            if not ((row.get("said") or "").strip()
                    or (row.get("did") or "").strip()):
                continue
            try:
                age = now - float(row.get("at") or 0)
            except Exception:
                age = 0.0
            key = _canonical_action(row.get("action") or "",
                                    row.get("canonical") or "")
            repeated = counts.get(key, 0) >= PROMOTE_REPEAT_COUNT
            if age < min_age_seconds and not repeated:
                continue
            did = (row.get("did") or "").strip()
            said = (row.get("said") or "").strip()
            if did:
                text = "I %s" % (did[:1].lower() + did[1:]
                                 if did else did)
            elif said:
                text = 'I said "%s"' % said
            else:
                text = "I did %s" % (
                    row.get("canonical") or row.get("action") or "")
            out.append({
                "kind": "episodic",
                "text": text,
                "topic": row.get("canonical")
                         or row.get("action") or "",
                "importance": 70,
                "confidence": 90,
                "source": "self-action",
                "ledger_id": row.get("id"),
                "for_whom": row.get("for_whom") or "owner",
                "context": row.get("context") or "",
            })
            if len(out) >= max(0, int(limit)):
                break
        return out
    except Exception:
        return []


def recent_actions_for_guide(base=None, n=5):
    """Recent ledger entries as short plain lines for the
    guide's ``steer()`` — the guide worker calls this; the
    shape is stable: a list of strings, newest first, each
    ``"<canonical> for <for_whom> — <outcome>"`` with the
    short ``said``/``did`` in quotes when there is one, each
    line at most ``MAX_TEXT_CHARS`` long. Returns [] when
    there is nothing. Never raises."""
    try:
        lines = []
        for row in recent(base, n=n):
            canon = (row.get("canonical") or row.get("action")
                     or "").strip()
            who = (row.get("for_whom") or "owner").strip()
            outcome = (row.get("outcome") or "ok").strip()
            line = "%s for %s — %s" % (canon, who, outcome)
            said = (row.get("said") or "").strip()
            did = (row.get("did") or "").strip()
            quote = said or did
            if quote:
                line += ' ("%s")' % quote
            lines.append(line[:MAX_TEXT_CHARS])
        return lines
    except Exception:
        return []
