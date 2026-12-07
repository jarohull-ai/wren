"""Curiosity drive for the Helper (Phase 8).

Plain, direct, curious — and never a nuisance. The Helper notices
things it is genuinely interested in, stores them as open topics
with their spark (the fact or unknown, as stated — never a framed
question; the brain asks in its own words, V40.7), and offers at
most one per conversation turn. It never interrupts, never repeats
a brushed-off curiosity, and never says "need input".

Rules, from the curiosity + learning brief (proven on Neuro Sentin)
and the Helper's own standing rules:
- Genuinely interested only. A curiosity must be sparked by something
  real: a recent turn, a stored fact with a gap, or an open loop.
  Nothing is invented to have something to ask about.
- No cooldown: the 24-hour/topic cooldown is gone (Bunny, Nov 13
  ~21:53 — the fixed anti-nagging timers are removed). A topic is
  never repeated because it was already SPOKEN (content overlap
  with what was said), never because a day has not passed.
- A brushed-off curiosity is dropped and NEVER repeated.
- Only answers are stored as memories — never questions. An owner
  answer becomes a semantic memory row (confidence 80) in the tiered
  store (self/memories.json).
- Curiosities chain: when the owner answers and the answer names
  something they do not know, the new unknown becomes a curiosity
  of its own, with the trace "you told me X, which made me wonder
  Y" — one question can become a conversation instead of a one-shot.
- Go-and-learn: a lookup happens ONLY with the network switch on.
  Network is OFF by default, so the normal path says plainly that
  lookups are not possible — never fakes a lookup, never invents
  an answer.
- Surfacing is offered, never pushed: next_curiosity() returns at
  most one open curiosity, or None.
- A spoken wonder is never offered again: once a curiosity has
  been asked in chat it is marked asked, and next_curiosity()
  skips it (V33 — the same wonder showed every turn because
  nothing marked it spoken).
- A resolved wonder retires: when the thing a curiosity is
  about is settled — a brain is loaded and answering, so the
  "owner picks a brain" loop is closed — resolve_open_loop()
  retires the curiosity, closes the open loop in memory, and
  hides the matching open-loop rows, so the soak and the day
  review never raise it again (V33).

Pure Python, stdlib only. No network, no model calls.
Genderless language throughout.
"""

import json
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
CURIOSITIES_FILE = SELF_DIR / "curiosities.json"
MEMORIES_FILE = SELF_DIR / "memories.json"
SWITCHES_FILE = SELF_DIR / "switches.json"

STATUSES = ("open", "answered", "dropped", "brushed_off")
ANSWER_SOURCES = ("owner", "learned", "observed")

# Words the Helper never uses when asking. "Need input" is Johnny 5's
# catchphrase and Bunny's rule is explicit: never say it.
FORBIDDEN_PHRASES = ("need input",)


def _today(today=None):
    """Return today's date as YYYY-MM-DD (overrideable for tests)."""
    if today is None:
        return date.today().isoformat()
    return str(today)


def _norm_topic(topic):
    return " ".join(str(topic).strip().lower().split())


def _load_json(path, default):
    path = Path(path)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, OSError):
        # A corrupt or unreadable file is kept aside, one plain
        # line says so, and the caller starts empty — never a
        # crash, never silent loss.
        try:
            from tools import safe_io

            kept = safe_io.quarantine_corrupt(path)
            print(safe_io.corrupt_note(path, kept))
        except Exception:
            print("I could not read %s, so I am starting from an "
                  "empty one." % path)
        return default
    if not isinstance(data, dict):
        return default
    return data


def _save_json(path, data):
    from tools import safe_io

    try:
        safe_io.atomic_write_json(path, data)
    except OSError as e:
        print("I could not save %s (%s) — the previous file is "
              "unchanged, nothing was lost." % (path, e))
        raise


def curiosity_text(row):
    """Display text for a curiosity row: the framed question for
    rows stored before V40.7, the spark for V40.7 rows, the topic
    as a last resort. Readers must use this — a bare
    row["question"] crashes on V40.7 rows, which carry "spark"
    instead (the brain asks in its own words)."""
    if not isinstance(row, dict):
        return ""
    return (str(row.get("question") or "").strip()
            or str(row.get("spark") or "").strip()
            or str(row.get("topic") or "").strip())


def load_curiosities(path=None):
    """Return the list of curiosity rows (empty list if none stored)."""
    data = _load_json(path or CURIOSITIES_FILE, {"curiosities": []})
    rows = data.get("curiosities", [])
    # Only well-formed rows: a stray non-dict entry is dropped,
    # never a crash when the rows are read.
    return [r for r in rows if isinstance(r, dict)] \
        if isinstance(rows, list) else []


def save_curiosities(rows, path=None):
    _save_json(path or CURIOSITIES_FILE, {"curiosities": list(rows)})


def _next_id(rows):
    return max((r.get("id", 0) for r in rows if isinstance(r, dict)),
               default=0) + 1


def _clean_spark(spark):
    """Keep a spark plain and direct; strip any forbidden
    phrasing. A spark is a topic/fact, never a sentence —
    the brain asks about it in its own words (V40.7), so
    nothing here is framed as a question."""
    text = " ".join(str(spark or "").strip().split())
    for phrase in FORBIDDEN_PHRASES:
        text = text.replace(phrase, "your thoughts")
        text = text.replace(phrase.title(), "your thoughts")
    return text


# Backwards-compatible alias kept for callers (e.g. tools/interests.py)
# that still reference the pre-V40.7 helper name.
_clean_question = _clean_spark


def _is_genuine(context):
    """True only when the context carries a real spark.

    A genuine spark is one of:
    - an open loop (something unfinished the Helper is tracking),
    - a named unknown (a thing, term, or fact the Helper does not know
      that matters to its work or its people),
    - a gap in a stored fact (a fact that raises a real follow-up).
    Small talk, greetings, and vague context spark nothing.
    """
    if not isinstance(context, dict):
        return False
    if context.get("open_loop"):
        return True
    if context.get("unknown"):
        return True
    if context.get("gap"):
        return True
    return False


def notice(context, today=None):
    """Notice candidate curiosities from a recent turn, fact, or loop.

    context is a dict, for example:
        {"open_loop": "Bunny picks a name for the Helper"}
        {"unknown": "how Alex Rivera tunes a guitar",
         "source": "Alex Rivera mentioned it in passing"}
        {"fact": "Jordan Lee grows tomatoes",
         "gap": "which variety grows best in shade",
         "source": "stored fact"}
    Returns a list of candidate dicts (topic, spark, source).
    A candidate carries the TOPIC and the SPARK (the fact or
    unknown, as stated) — never a sentence. The brain asks
    about it in its own words at delivery (V40.7); this
    module supplies the topic/fact, not the question.
    Candidates are NOT stored here — call add_curiosity() to keep one.
    Returns [] when nothing genuine was noticed. Never uses the
    phrase "need input".
    """
    if not _is_genuine(context):
        return []
    day = _today(today)
    candidates = []
    if context.get("open_loop"):
        loop = str(context["open_loop"]).strip()
        candidates.append({
            "topic": loop,
            "spark": _clean_spark(loop),
            "source": "open loop: %s" % loop,
        })
    if context.get("unknown"):
        unknown = str(context["unknown"]).strip()
        source = str(context.get("source", "recent turn")).strip()
        candidates.append({
            "topic": unknown,
            "spark": _clean_spark(unknown.rstrip(".?")),
            "source": source,
        })
    if context.get("gap"):
        gap = str(context["gap"]).strip()
        fact = str(context.get("fact", "")).strip()
        topic = fact or gap
        source = str(context.get("source", "stored fact")).strip()
        candidates.append({
            "topic": topic,
            "spark": _clean_spark(gap.rstrip(".?")),
            "source": source,
        })
    # One curiosity per spark, and never more than a couple per turn —
    # curiosity is an offer, not a list of demands.
    return candidates[:2]


def add_curiosity(topic, spark, source, today=None, path=None):
    """Store a curiosity as open, unless the topic was brushed
    off before. ``spark`` is the topic/fact as stated — never
    a framed question (V40.7: the brain asks in its own words;
    the row supplies the topic/fact, not the sentence). Rows
    stored before V40.7 carry "question" instead of "spark";
    readers fall back to it (see tools/think.py pick()).

    If an open curiosity on the same topic already exists, the
    existing row is returned unchanged and nothing new is
    stored — one open row per topic, not one per asking.
    Returns the stored (or existing) row, or None if the topic was
    brushed off before — a brushed-off curiosity is never stored again.
    """
    day = _today(today)
    rows = load_curiosities(path)
    norm = _norm_topic(topic)
    for row in rows:
        if _norm_topic(row.get("topic", "")) != norm:
            continue
        if row.get("status") == "brushed_off":
            return None
        if row.get("status") == "open":
            # Still open and unanswered: keep the one row.
            return row
    row = {
        "id": _next_id(rows),
        "topic": str(topic).strip(),
        "spark": _clean_spark(spark),
        "source": str(source).strip(),
        "status": "open",
        "created": day,
        "answer": None,
        "answer_source": None,
        # V33: False until the wonder has been spoken in chat —
        # next_curiosity() never offers an asked one again.
        "asked": False,
        "asked_on": None,
    }
    rows.append(row)
    save_curiosities(rows, path)
    return row


def next_curiosity(today=None, path=None):
    """Return at most one open curiosity, or None.

    The earliest open curiosity that has never been asked is
    offered. No cooldown: a topic is never repeated because it
    was already spoken, never because a day has not passed
    (Bunny, Nov 13 ~21:53). Brushed-off, answered, and dropped
    curiosities are never offered — and neither is one already
    asked (V33: mark_asked() sets that flag the turn a wonder
    is spoken, so the same question never shows every turn).
    """
    for row in load_curiosities(path):
        if row.get("status") != "open":
            continue
        if row.get("asked"):
            continue
        return row
    return None


def mark_asked(curiosity_id, today=None, path=None):
    """Mark a curiosity as asked in chat (V33).

    Called the turn a wonder is spoken, so next_curiosity()
    never offers it again. The row stays open — the owner can
    still answer it later (answer_curiosity() works by id
    whatever the asked flag says), it is simply never
    re-offered. Returns the updated row, or None if the id was
    not found.
    """
    day = _today(today)
    rows = load_curiosities(path)
    for row in rows:
        if row.get("id") == curiosity_id:
            row["asked"] = True
            row["asked_on"] = day
            save_curiosities(rows, path)
            return row
    return None


# The brain-pick open loop, by topic words: "Bunny picks a brain
# (GGUF size / machine)." A brain that is loaded and answering
# closes it — see resolve_open_loop().
BRAIN_PICK_MATCH = "picks a brain"


def retire_matching(topic_match, answer, source="observed", path=None):
    """Retire open curiosities whose topic matches (V33).

    Every OPEN row whose topic contains ``topic_match``
    (case-insensitive, whitespace-normalised) is marked
    "answered" with the given answer and source — "observed"
    when Wren itself saw the thing settle, never the owner's
    words. Returns the list of retired rows (empty when
    nothing matched). Never raises: a curiosity file that
    cannot be read or written leaves the rows as they are.
    """
    try:
        match = _norm_topic(topic_match)
        if not match:
            return []
        rows = load_curiosities(path)
        retired = []
        changed = False
        for row in rows:
            if row.get("status") != "open":
                continue
            if match not in _norm_topic(row.get("topic", "")):
                continue
            row["status"] = "answered"
            row["answer"] = str(answer).strip()
            row["answer_source"] = source
            retired.append(row)
            changed = True
        if changed:
            save_curiosities(rows, path)
        return retired
    except Exception:
        return []


def close_open_loop(topic_match, memory_path=None):
    """Close matching open loops in the legacy memory file (V33).

    Removes every string in memory.json's ``open_loops`` list
    whose text contains ``topic_match`` (case-insensitive,
    whitespace-normalised), so the soak and the day review
    never notice it into a curiosity again. Returns True when
    at least one loop was removed. Never raises: a missing or
    unreadable file means nothing to close.
    """
    try:
        match = _norm_topic(topic_match)
        if not match:
            return False
        path = Path(memory_path) if memory_path else \
            SELF_DIR / "memory.json"
        data = _load_json(path, {})
        loops = data.get("open_loops")
        if not isinstance(loops, list):
            return False
        kept = [loop for loop in loops
                if match not in _norm_topic(loop)]
        if len(kept) == len(loops):
            return False
        data["open_loops"] = kept
        from tools import safe_io

        safe_io.atomic_write_json(path, data)
        return True
    except Exception:
        return False


def resolve_open_loop(topic_match, answer, path=None, memory_path=None,
                      store=None, store_path=None):
    """Close one open loop everywhere it lives (V33).

    A wonder's subject is settled — a brain is loaded and
    answering, so the "owner picks a brain" loop is closed —
    and the loop must stop coming back from every place that
    can raise it again:
    - the open curiosity rows are retired (answered, observed),
    - the matching strings leave memory.json's ``open_loops``,
    - matching live "Open loop: ..." rows in the forever store
      are hidden (the sanctioned hide path, never a delete),
      and the store is saved when anything was hidden.
    Returns {"retired": [ids], "loops_closed": bool,
    "rows_hidden": [ids]}. Never raises: each part failing
    leaves the other parts done.
    """
    out = {"retired": [], "loops_closed": False, "rows_hidden": []}
    try:
        retired = retire_matching(topic_match, answer, path=path)
        out["retired"] = [r.get("id") for r in retired]
    except Exception:
        pass
    try:
        out["loops_closed"] = bool(
            close_open_loop(topic_match, memory_path=memory_path))
    except Exception:
        pass
    if isinstance(store, dict):
        try:
            from tools import forever_memory as _fm

            match = _norm_topic(topic_match)
            hidden = []
            for row in list(store.get("rows", []) or []):
                if not isinstance(row, dict):
                    continue
                if row.get("status") != "live":
                    continue
                text = str(row.get("text", "")).strip()
                if not text.startswith("Open loop: "):
                    continue
                core = text[len("Open loop: "):].strip()
                if match not in _norm_topic(core):
                    continue
                done = _fm.hide_row(store, row.get("id"),
                                    reason="resolved")
                if done is not None:
                    hidden.append(row.get("id"))
            out["rows_hidden"] = hidden
            if hidden:
                _fm.save_memories(store, store_path)
        except Exception:
            pass
    return out


def brush_off(curiosity_id, today=None, path=None):
    """Drop a curiosity the owner brushed off. It is never repeated.

    Sets status to "brushed_off". add_curiosity() refuses to store
    that topic again, and next_curiosity() never offers it.
    Returns the updated row, or None if the id was not found.
    """
    rows = load_curiosities(path)
    for row in rows:
        if row.get("id") == curiosity_id:
            row["status"] = "brushed_off"
            save_curiosities(rows, path)
            return row
    return None


def drop_curiosity(curiosity_id, path=None):
    """Drop an open curiosity without a brush-off (e.g. no longer
    relevant). Returns the updated row, or None if not found."""
    rows = load_curiosities(path)
    for row in rows:
        if row.get("id") == curiosity_id:
            row["status"] = "dropped"
            save_curiosities(rows, path)
            return row
    return None


def append_memory_row(kind, text, importance, confidence, source, topic,
                      today=None, memories_path=None):
    """Append one tiered memory row to self/memories.json.

    One store shape, shared with tools/forever_memory.py:
        {"schema_version": 1, "imported_from_memory_json": bool,
         "rows": [...], "next_id": int}
    If the file already has that shape, the row is appended to
    "rows" and next_id is bumped — existing rows are never lost
    and conservation still holds. A legacy {"memories": [...]}
    file is migrated into "rows" on first append. Only answers
    are ever stored as memories — never questions.
    """
    day = _today(today)
    path = Path(memories_path) if memories_path else MEMORIES_FILE
    data = _load_json(path, {})
    if not isinstance(data, dict):
        data = {}
    rows = data.get("rows")
    if not isinstance(rows, list):
        # Legacy shape {"memories": [...]} -> migrate into "rows".
        legacy = data.get("memories")
        rows = list(legacy) if isinstance(legacy, list) else []
        data.pop("memories", None)
        data["rows"] = rows
    data.setdefault("schema_version", 1)
    data.setdefault("imported_from_memory_json", False)
    next_id = data.get("next_id")
    if not isinstance(next_id, int) or next_id < 1:
        ids = [r.get("id", 0) for r in rows
               if isinstance(r, dict) and isinstance(r.get("id"), int)]
        next_id = max(ids, default=0) + 1
    row = {
        "id": next_id,
        "kind": kind,
        "text": str(text).strip(),
        "importance": int(importance),
        "confidence": int(confidence),
        "frequency": 0,
        "status": "live",
        "tier": "warm",
        "created": day,
        "valid_from": day,
        "valid_to": None,
        "superseded_by": None,
        "merged_into": None,
        "source": source,
        "topic": str(topic).strip(),
        # Additive fields, same defaults as forever_memory._new_row,
        # so rows appended here are indistinguishable from its rows.
        "hidden_at": None,
        "relation": None,
        "identity_field": None,
        "polarity": None,
        "is_hidden_topic_marker": False,
        "confirmations": 0,
        "merged_from": [],
        "access_days": [],
    }
    rows.append(row)
    data["next_id"] = next_id + 1
    _save_json(path, data)
    return row


def answer_curiosity(curiosity_id, answer, source="owner", today=None,
                     path=None, memories_path=None):
    """Record an answer to a curiosity.

    source is "owner", "learned", or "observed". An owner answer is
    stored as a semantic memory row (confidence 80, provenance
    "curiosity:<id> owner answer") in the tiered store — only the
    answer is stored, never the question.
    Returns (curiosity_row, memory_row_or_None), or (None, None) if
    the id was not found.
    """
    if source not in ANSWER_SOURCES:
        raise ValueError("answer source must be one of %s" % (ANSWER_SOURCES,))
    day = _today(today)
    rows = load_curiosities(path)
    for row in rows:
        if row.get("id") == curiosity_id:
            row["status"] = "answered"
            row["answer"] = str(answer).strip()
            row["answer_source"] = source
            save_curiosities(rows, path)
            memory_row = None
            if source == "owner":
                memory_row = append_memory_row(
                    kind="semantic",
                    text=str(answer).strip(),
                    importance=60,
                    confidence=80,
                    source="curiosity:%d owner answer" % curiosity_id,
                    topic=row.get("topic", ""),
                    today=day,
                    memories_path=memories_path,
                )
                # Chaining: an owner answer that names something
                # they do not know becomes the next curiosity.
                try:
                    chain_from_answer(
                        answer, row.get("topic", ""),
                        parent_id=curiosity_id, today=day, path=path)
                except Exception:
                    pass
            return row, memory_row
    return None, None


# Uncertainty markers in an owner answer, followed by a question
# clause — "I don't know how to tune it" names the next unknown.
_CHAIN_MARKERS = ("don't know", "do not know", "not sure", "no idea",
                  "don't understand", "do not understand",
                  "not sure how", "not sure what", "not sure why")
_QUESTION_WORDS = ("how", "what", "why", "when", "where", "who",
                   "which")
_CHAIN_FILLERS = ("if ", "whether ", "about ", "that ", ", ")


def chain_from_answer(answer, parent_topic, parent_id=None,
                      today=None, path=None):
    """Chain one curiosity from the last answer (§12.4, text-mode
    picker step 2): when the owner answers and the answer names
    something they do not know — "I don't know how to tune it",
    "I'm not sure what strings to use" — the unknown becomes a
    curiosity of its own, so one question can become a
    conversation instead of a one-shot. The new row carries
    ``chained_from`` (the parent curiosity id) and the trace
    "you told me X, which made me wonder Y", so the owner can
    always ask why Wren is asking. Only one chain per answer,
    and only when the unknown is a real question clause (a
    how/what/why/when/where/who/which phrase of at least three
    words). Returns the new row, or None when nothing chains.
    Never raises."""
    try:
        text = " ".join(str(answer or "").strip().split())
        if not text:
            return None
        lowered = text.lower()
        for marker in _CHAIN_MARKERS:
            idx = lowered.find(marker)
            if idx < 0:
                continue
            rest = text[idx + len(marker):].strip()
            for filler in _CHAIN_FILLERS:
                if rest.lower().startswith(filler):
                    rest = rest[len(filler):].strip()
            clause = rest.strip().strip(",")
            words = clause.split()
            if len(words) < 3:
                continue
            if words[0].lower() not in _QUESTION_WORDS:
                continue
            spark = _clean_spark(clause)
            topic = " ".join(words)
            # Already open on this topic (or chaining to the
            # parent itself)? Nothing new to chain — the
            # question is already waiting.
            norm = _norm_topic(topic)
            if norm == _norm_topic(parent_topic):
                continue
            for existing in load_curiosities(path):
                if existing.get("status") != "open":
                    continue
                if _norm_topic(existing.get("topic", "")) == norm:
                    return None
            source = ("you told me %s, which made me wonder %s"
                      % (str(parent_topic).strip(), spark))
            row = add_curiosity(topic, spark, source,
                                today=today, path=path)
            if row is None:
                return None
            row["chained_from"] = (parent_id if parent_id is not None
                                   else str(parent_topic).strip())
            rows = load_curiosities(path)
            for saved in rows:
                if saved.get("id") == row.get("id"):
                    saved["chained_from"] = row["chained_from"]
            save_curiosities(rows, path)
            return row
        return None
    except Exception:
        return None


def network_on(switches_path=None):
    """Read the network switch (OFF by default)."""
    data = _load_json(switches_path or SWITCHES_FILE, {})
    return bool(data.get("network", False))


def go_and_learn(curiosity_id, network=None, today=None, path=None):
    """Try to look up an answer for a curiosity about a current
    event or a fact.

    A lookup happens ONLY with the network switch on. Network is OFF
    by default, so the normal path says plainly that lookups are not
    possible — it never fakes a lookup and never invents an answer.
    Even with network on, this module has no live search wired in,
    so it says that plainly too instead of pretending to search.
    Returns a dict: {"ok": bool, "message": str}.
    """
    if network is None:
        network = network_on()
    rows = load_curiosities(path)
    row = next((r for r in rows if r.get("id") == curiosity_id), None)
    if row is None:
        return {"ok": False, "message": "No curiosity with that id."}
    if row.get("status") != "open":
        return {"ok": False,
                "message": "That curiosity is already %s." % row.get("status")}
    if not network:
        return {
            "ok": False,
            "message": (
                "I cannot look that up — the network switch is off, "
                "so I have no way to check current facts. If you turn "
                "network on, I can try; until then I will not guess."
            ),
        }
    return {
        "ok": False,
        "message": (
            "Network is on, but I have no live search wired in yet, "
            "so I cannot look that up right now. I will not guess an "
            "answer — ask me, or I can keep the question open."
        ),
    }
