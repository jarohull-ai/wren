"""The interest record for Wren PC (companions that care, stages 0-1).

What Wren is interested in about the owner over time, built from
real memories and observations. One row per interest: topic,
question, source, dates, status. The owner can read it, correct
it, hide items, and close a topic forever.

The one-line test, enforced in code: every caring act must trace
to a real memory, a real observation, or a real open loop — never
to a timer or a template. So an interest row cannot exist without
a source: add_interest() refuses a row with no source, and the
source is the plain-words trace the owner can ask about ("why did
you ask me that?").

Same rules as curiosity (tools/curiosity.py), reused not reinvented:
- Genuinely interested only — notice_interest() uses the same
  _is_genuine() test (open loop, named unknown, gap in a stored
  fact). Nothing is invented to have something to ask about.
- No cooldown: the 24-hour/topic cooldown is gone (Bunny, Nov 13
  ~21:53). A topic is never repeated because it was already
  SPOKEN (content overlap with what was said), never because a
  day has not passed. mark_asked() still stamps last_asked, as
  a record of when it was asked — not as a timer.
- A brushed-off interest is dropped and NEVER repeated.
  add_interest() refuses a topic that was brushed off, and
  close_topic() ("don't ask about that") closes a topic forever.
- Whose timing is it: a follow-up row knows whether its timing
  came from the owner ("user" — a due date in the owner's own
  words, or a time the owner asked for) or from Wren ("wren" —
  no time was set, so Wren judges when to ask). A user-set time
  is a gate: never early. A Wren-judged follow-up is a low-
  priority candidate for the think tick, like any interest. A
  time is never guessed from loose words ("due Friday" is not
  a time — it is Wren's judgment, not a parsed date).
- Never says "need input": questions are cleaned the same way
  curiosity cleans them.
- At most one open interest is offered at a time.

Honesty lines, in code (research note #32, section 4):
- Never fake feelings: this is a record with rules, not a feeling.
  Nothing here says "I feel" about anything.
- Never pretend to know: no source, no row. A question about a
  thing the owner never mentioned cannot exist.
- Never use caring to extract: questions trace to what the owner
  already offered. A closed topic stays closed.
- The owner decides: brush-off, close-topic, hide, correct — all
  owner moves, all honoured forever. The Master switch stops all
  proactive caring (enforced at the think tick, not here — this
  module only stores; it never speaks).
- Caring never touches the needs-you gate: nothing in this module
  approves, buys, posts, sends, logs in, or deletes. It cannot —
  it has no path to any of those.

Pure Python, stdlib only. No network, no model calls.
Genderless language throughout.
"""

import json
from datetime import date
from pathlib import Path

from tools import curiosity as _cur

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
INTERESTS_FILE = SELF_DIR / "interests.json"

STATUSES = ("open", "answered", "dropped", "brushed_off")
KINDS = ("interest", "follow_up", "noticing")
TIMING_SOURCES = ("user", "wren")
ANSWER_SOURCES = ("owner", "learned", "observed")


def _timing_source(row):
    """Whose timing a follow-up row carries: "user" or "wren".

    An explicit field wins. A row from before this field
    existed is read from what it has: a due date means the
    owner set a time; no due date means Wren judges. Never
    raises — a weird row is Wren's judgment, never a guess
    at the owner's time."""
    try:
        timing = row.get("timing_source")
    except AttributeError:
        return "wren"
    if timing in TIMING_SOURCES:
        return timing
    return "user" if row.get("due") else "wren"


def _today(today=None):
    """Return today's date as YYYY-MM-DD (overrideable for tests)."""
    if today is None:
        return date.today().isoformat()
    return str(today)


def _valid_date(text):
    """A YYYY-MM-DD date string, or None when it is not one."""
    try:
        date.fromisoformat(str(text))
    except (ValueError, TypeError):
        return None
    return str(text)


def _norm_topic(topic):
    return " ".join(str(topic).strip().lower().split())


def _load(path):
    path = Path(path)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {"interests": [], "closed_topics": []}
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
        return {"interests": [], "closed_topics": []}
    if not isinstance(data, dict):
        return {"interests": [], "closed_topics": []}
    rows = data.get("interests", [])
    if not isinstance(rows, list):
        rows = []
    closed = data.get("closed_topics", [])
    if not isinstance(closed, list):
        closed = []
    return {"interests": [r for r in rows if isinstance(r, dict)],
            "closed_topics": [str(c) for c in closed]}


def _save(data, path):
    from tools import safe_io

    try:
        safe_io.atomic_write_json(path, data)
    except OSError as e:
        print("I could not save %s (%s) — the previous file is "
              "unchanged, nothing was lost." % (path, e))
        raise


def load_interests(path=None):
    """Return the list of interest rows (empty list if none stored)."""
    return _load(path or INTERESTS_FILE)["interests"]


def load_closed_topics(path=None):
    """Return the list of topics the owner closed forever."""
    return _load(path or INTERESTS_FILE)["closed_topics"]


def save_interests(rows, closed_topics=None, path=None):
    """Persist rows and the closed-topic list together."""
    if closed_topics is None:
        closed_topics = load_closed_topics(path)
    _save({"interests": list(rows),
           "closed_topics": list(closed_topics)},
          path or INTERESTS_FILE)


def _next_id(rows):
    # Only integer ids count: a corrupt row with a string id
    # must never break the next id (max() over mixed types
    # raises). The row itself is left alone — loading never
    # loses data, it just does not trust it for the next id.
    return max((r.get("id", 0) for r in rows if isinstance(r, dict)
                and isinstance(r.get("id"), int)),
               default=0) + 1


def _derive_question(text):
    """A fallback question from a gap or unknown, used only when
    the caller supplied no explicit question. A phrase that
    already starts with a question word is used as-is; anything
    else becomes "What is ...?". Explicit questions are always
    better — this is just so a derived question is never
    nonsense."""
    bare = str(text or "").strip().rstrip(".?")
    if bare.lower().startswith(("how ", "what ", "why ", "when ",
                                "where ", "who ", "which ")):
        return bare + "?"
    return "What is %s?" % bare


def notice_interest(context, today=None):
    """Notice candidate interests from a real spark.

    context is a dict, for example:
        {"open_loop": "the fence quote",
         "question": "How did the fence quote go?",
         "source": "open loop: the fence quote due 2026-11-14",
         "kind": "follow_up", "due": "2026-11-14",
         "source_row_id": 42}
        {"unknown": "the coop project",
         "question": "What is the coop project about?",
         "source": "new project mentioned today",
         "kind": "noticing"}
    A context with no genuine spark returns [] — the same
    _is_genuine() test curiosity uses, plus one stricter rule
    of our own: a gap needs the fact it comes from. A gap with
    no fact is a made-up question, and a made-up question is
    refused. An explicit "question" in the context is used
    as-is (cleaned); otherwise the question is derived the way
    curiosity derives one. Candidates are NOT stored here —
    call add_candidate() or add_interest() to keep one.
    Returns [] when nothing genuine was noticed. Never uses
    the phrase "need input".
    """
    if not isinstance(context, dict):
        return []
    gap = str(context.get("gap") or "").strip()
    fact = str(context.get("fact") or "").strip()
    unknown = str(context.get("unknown") or "").strip()
    if not _cur._is_genuine(context):
        return []
    if gap and not fact:
        # A gap with no fact is a made-up question — refused.
        return []
    day = _today(today)
    kind = context.get("kind") or "interest"
    if kind not in KINDS:
        raise ValueError("interest kind must be one of %s" % (KINDS,))
    due = _valid_date(context.get("due")) if context.get("due") else None
    timing = context.get("timing_source")
    if timing is not None and timing not in TIMING_SOURCES:
        raise ValueError("timing_source must be one of %s"
                         % (TIMING_SOURCES,))
    if timing is None and kind == "follow_up":
        # No explicit timing: a due date means the owner set
        # the time; no due date means Wren judges.
        timing = "user" if due else "wren"
    source = str(context.get("source", "")).strip()
    topic = fact or gap or unknown
    question = context.get("question")
    if context.get("open_loop"):
        loop = str(context["open_loop"]).strip()
        topic = loop
        if not question:
            question = "What happened with %s" % loop.rstrip(".?")
    elif unknown:
        topic = unknown
        if not question:
            question = _derive_question(unknown)
    else:
        if not question:
            question = _derive_question(gap)
    raw = str(question or "").strip()
    if not raw.endswith("?") and not raw.lower().startswith(
            ("how ", "what ", "why ", "when ", "where ", "who ",
             "which ")):
        # A question that is not a question is not genuine —
        # _clean_spark never frames a statement as a question, so
        # the shape has to be checked on the raw text first.
        return []
    if "need input" in raw.lower():
        return []
    question = _cur._clean_spark(raw)
    return [{
        "topic": topic,
        "question": question,
        "source": source or ("stored fact: %s" % fact if fact
                             else "recent turn"),
        "kind": kind,
        "due": due,
        "timing_source": timing,
        "source_row_id": context.get("source_row_id"),
        "source_turn": context.get("source_turn"),
    }]


def add_candidate(candidate, today=None, path=None):
    """Store one candidate from notice_interest(), or None when
    it cannot be stored (no trace, brushed-off topic, closed
    topic). See add_interest() for the rules."""
    if not isinstance(candidate, dict):
        return None
    return add_interest(
        candidate.get("topic", ""), candidate.get("question", ""),
        candidate.get("source", ""), kind=candidate.get("kind") or "interest",
        due=candidate.get("due"), source_row_id=candidate.get("source_row_id"),
        source_turn=candidate.get("source_turn"), today=today, path=path,
        timing_source=candidate.get("timing_source"))


def add_interest(topic, question, source, kind="interest", due=None,
                 source_row_id=None, source_turn=None, today=None,
                 path=None, timing_source=None):
    """Store an interest as open.

    The one-line test, in code: a row with no source cannot
    exist — source is the trace (the memory row, the turn, the
    open loop it came from), and without it the row is refused
    (returns None). A topic the owner brushed off or closed is
    refused too, forever. An open row on the same topic already
    exists: it is returned unchanged, never duplicated.
    timing_source is "user" or "wren" (follow-ups only): whose
    timing the row carries. When it is not given, a follow-up
    with a due date reads as the owner's time, and one without
    reads as Wren's judgment.
    Returns the stored (or existing) row, or None.
    """
    day = _today(today)
    topic = str(topic).strip()
    source = str(source).strip()
    if not topic or not source:
        # No trace, no row. A timer firing is not a trace; a
        # template is not a trace; a topic the model finds
        # interesting is not a trace.
        return None
    if kind not in KINDS:
        raise ValueError("interest kind must be one of %s" % (KINDS,))
    if due is not None:
        due = _valid_date(due)
        if due is None:
            raise ValueError("due must be a YYYY-MM-DD date or None")
    if timing_source is not None \
            and timing_source not in TIMING_SOURCES:
        raise ValueError("timing_source must be one of %s"
                         % (TIMING_SOURCES,))
    if timing_source is None and kind == "follow_up":
        # No explicit timing: a due date means the owner set
        # the time; no due date means Wren judges.
        timing_source = "user" if due else "wren"
    data = _load(path or INTERESTS_FILE)
    rows = data["interests"]
    norm = _norm_topic(topic)
    if norm in [_norm_topic(c) for c in data["closed_topics"]]:
        return None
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
        "topic": topic,
        "question": _cur._clean_spark(question),
        "kind": kind,
        "source": source,
        "source_row_id": source_row_id,
        "source_turn": source_turn,
        "due": due,
        "first_noticed": day,
        "last_asked": None,
        "status": "open",
        "hidden": False,
        "corrections": [],
        "answer": None,
        "answer_source": None,
    }
    if timing_source is not None:
        row["timing_source"] = timing_source
    rows.append(row)
    _save(data, path or INTERESTS_FILE)
    return row


def next_interest(today=None, path=None):
    """Return at most one open interest, or None.

    The earliest open interest, not hidden, not brushed off.
    No cooldown (Bunny, Nov 13 ~21:53). Brushed-off, answered,
    and dropped interests are never offered. Follow-ups are never
    offered here either — they have their own timing
    (due_interests): owner-set ones only after their due time,
    Wren-judged ones whenever Wren judges."""
    for row in load_interests(path):
        if row.get("status") != "open":
            continue
        if row.get("kind") == "follow_up":
            continue
        if row.get("hidden"):
            continue
        return row
    return None


def open_interests(today=None, path=None):
    """All open interests, in order — the low-score candidates
    for the think tick. Hidden, brushed-off, answered, and
    dropped rows are never in it. Follow-ups are never in it
    either: a follow-up is offered only through due_interests()
    — owner-set ones after their due time, Wren-judged ones
    whenever Wren judges — never early, never through this list."""
    out = []
    for row in load_interests(path):
        if row.get("status") != "open":
            continue
        if row.get("kind") == "follow_up":
            continue
        if row.get("hidden"):
            continue
        out.append(row)
    return out


def due_interests(today=None, path=None):
    """Follow-ups ready to be offered, in order.

    A follow-up whose timing came from the owner ("user") is
    offered only after its due date — never early, never
    "just in case". A follow-up whose timing is Wren's own
    ("wren" — the owner set no time) is offered whenever Wren
    judges the time itself. Owner-set follow-ups whose time has
    come come first, Wren-judged ones follow, by id. A row from
    before timing was recorded reads as user-timed when it has
    a due date, Wren-timed when it has none. A user-timed row
    with no due date at all is never offered — a time that
    cannot be read is not guessed."""
    day = _today(today)
    out = []
    for row in load_interests(path):
        if row.get("status") != "open":
            continue
        if row.get("kind") != "follow_up":
            continue
        if row.get("hidden"):
            continue
        if _timing_source(row) == "user":
            due = row.get("due")
            if not due or due > day:
                continue
        out.append(row)
    out.sort(key=lambda r: (0 if _timing_source(r) == "user" else 1,
                            r.get("due") or "", r.get("id", 0)))
    return out


def mark_asked(interest_id, today=None, path=None):
    """Stamp a row as asked: last_asked today. The stamp is a
    record of when it was asked — not a timer: there is no
    cooldown any more (Bunny, Nov 13 ~21:53), so a topic is
    never held back by the clock. Returns the updated row, or
    None if the id was not found."""
    day = _today(today)
    data = _load(path or INTERESTS_FILE)
    for row in data["interests"]:
        if row.get("id") == interest_id:
            row["last_asked"] = day
            _save(data, path or INTERESTS_FILE)
            return row
    return None


def brush_off(interest_id, today=None, path=None):
    """Drop an interest the owner brushed off. It is never
    repeated: add_interest() refuses that topic forever, and
    next_interest() / due_interests() never offer it.
    Returns the updated row, or None if the id was not found."""
    data = _load(path or INTERESTS_FILE)
    for row in data["interests"]:
        if row.get("id") == interest_id:
            row["status"] = "brushed_off"
            _save(data, path or INTERESTS_FILE)
            return row
    return None


def close_topic(topic, today=None, path=None):
    """Close a topic forever ("don't ask about that").

    Every open row on the topic is brushed off, and the topic
    joins the closed list, so no future interest on it can
    ever be stored. Returns the list of rows closed."""
    data = _load(path or INTERESTS_FILE)
    norm = _norm_topic(topic)
    closed = []
    for row in data["interests"]:
        if _norm_topic(row.get("topic", "")) != norm:
            continue
        if row.get("status") == "open":
            row["status"] = "brushed_off"
            closed.append(row)
    if norm and norm not in [_norm_topic(c) for c in data["closed_topics"]]:
        data["closed_topics"].append(str(topic).strip())
    _save(data, path or INTERESTS_FILE)
    return closed


def drop_interest(interest_id, path=None):
    """Drop an open interest without a brush-off (e.g. no longer
    relevant). Returns the updated row, or None if not found."""
    data = _load(path or INTERESTS_FILE)
    for row in data["interests"]:
        if row.get("id") == interest_id:
            row["status"] = "dropped"
            _save(data, path or INTERESTS_FILE)
            return row
    return None


def hide_interest(interest_id, path=None):
    """Hide an interest: it stays visible in the list, but it
    is never offered again until shown. Returns the updated
    row, or None if not found."""
    data = _load(path or INTERESTS_FILE)
    for row in data["interests"]:
        if row.get("id") == interest_id:
            row["hidden"] = True
            _save(data, path or INTERESTS_FILE)
            return row
    return None


def show_interest(interest_id, path=None):
    """Show a hidden interest again. Returns the updated row,
    or None if not found."""
    data = _load(path or INTERESTS_FILE)
    for row in data["interests"]:
        if row.get("id") == interest_id:
            row["hidden"] = False
            _save(data, path or INTERESTS_FILE)
            return row
    return None


def correct_interest(interest_id, question=None, topic=None, note=None,
                     today=None, path=None):
    """Correct an interest the way the owner said it.

    The owner's word wins: the question or topic is replaced,
    and the correction is kept in the row's corrections list
    (in her words, with the date), so the record shows what
    changed and why. Returns the updated row, or None."""
    day = _today(today)
    data = _load(path or INTERESTS_FILE)
    for row in data["interests"]:
        if row.get("id") == interest_id:
            if question is not None:
                row["question"] = _cur._clean_spark(question)
            if topic is not None and str(topic).strip():
                row["topic"] = str(topic).strip()
            if note is not None and str(note).strip():
                row.setdefault("corrections", []).append(
                    "%s: %s" % (day, str(note).strip()))
            _save(data, path or INTERESTS_FILE)
            return row
    return None


def answer_interest(interest_id, answer, source="owner", today=None,
                    path=None, memories_path=None, store=None,
                    store_path=None):
    """Record an answer to an interest.

    source is "owner", "learned", or "observed". The row moves
    to answered. An owner answer is stored as a semantic memory
    row (confidence 80, provenance "interest:<id> owner
    answer") — only the answer is stored, never the question.
    When the interest traces to a live "Open loop:" memory row
    and a store is given, that loop is closed (hidden, reason
    "answered") — the open loop closes when the owner answers.
    Returns (interest_row, memory_row_or_None), or (None, None)
    if the id was not found.
    """
    if source not in ANSWER_SOURCES:
        raise ValueError("answer source must be one of %s" % (ANSWER_SOURCES,))
    day = _today(today)
    data = _load(path or INTERESTS_FILE)
    memory_row = None
    for row in data["interests"]:
        if row.get("id") == interest_id:
            row["status"] = "answered"
            row["answer"] = str(answer).strip()
            row["answer_source"] = source
            _save(data, path or INTERESTS_FILE)
            if source == "owner":
                memory_row = _cur.append_memory_row(
                    kind="semantic",
                    text=str(answer).strip(),
                    importance=60,
                    confidence=80,
                    source="interest:%d owner answer" % interest_id,
                    topic=row.get("topic", ""),
                    today=day,
                    memories_path=memories_path,
                )
            loop_id = row.get("source_row_id")
            if store is not None and isinstance(loop_id, int):
                try:
                    from tools import forever_memory as fm

                    loop = fm.get_row(store, loop_id)
                    if loop is not None and loop.get("status") == "live" \
                            and str(loop.get("text", "")).startswith(
                                "Open loop: "):
                        fm.hide_row(store, loop_id, reason="answered",
                                    date=day)
                        if store_path is not None:
                            fm.save_memories(store, store_path)
                except Exception:
                    # Closing the loop is a courtesy, not the
                    # answer: a failure here never loses the
                    # owner's answer, which is already saved.
                    pass
            return row, memory_row
    return None, None


def explain(interest_id, path=None, store=None):
    """Answer "why did you ask me that?" — with the trace.

    Returns plain text: what the interest is about, the source
    it came from, when it was first noticed, and — when the
    trace points at a memory row — the row's own words. Never
    a shrug, never "I just wondered". Returns None when the
    id is not found."""
    for row in load_interests(path):
        if row.get("id") == interest_id:
            parts = ["I asked about %s because %s." % (
                row.get("topic", "that"),
                row.get("source", "you mentioned it"))]
            if row.get("first_noticed"):
                parts.append("I first noticed it on %s."
                             % row["first_noticed"])
            loop_id = row.get("source_row_id")
            if store is not None and isinstance(loop_id, int):
                try:
                    from tools import forever_memory as fm

                    loop = fm.get_row(store, loop_id)
                    if loop is not None:
                        parts.append("The memory it came from says: "
                                     "'%s'." % str(loop.get("text", "")))
                except Exception:
                    pass
            return " ".join(parts)
    return None


def list_interests(path=None):
    """Every interest row, in id order — the whole list, with
    sources and dates, for the owner to read."""
    rows = load_interests(path)
    return sorted(rows, key=lambda r: r.get("id", 0))
