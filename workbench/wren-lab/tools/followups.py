"""Follow-up generation for Wren PC (companions that care, stage 1).

"How did that go?" — the most ordinary caring sentence there
is. A follow-up is generated from a memory row about a future
event (a quote due, a visit, a job, a decision) when the due
time passes. It is stored as an interest row (kind "follow_up")
in tools/interests.py — not a new rule set: the same genuine
test, the same 24h cooldown, the same brushed-off-forever rule,
the same trace requirement.

Rules:
- Whose timing is it: a follow-up whose time the owner set —
  a due date in the owner's own words ("due 2026-11-14") or a
  time the owner asked for — waits for that time, and is never
  offered early. A follow-up with no user-set time is Wren's
  judgment: it becomes a low-priority candidate for the think
  tick, and Wren decides when to ask (Bunny, Nov 11 ~06:21
  CST). A time is never guessed from loose words: "due Friday"
  or "ask me after the weekend" is not parsed — it is Wren's
  judgment, not a parsed date. A date the owner tried to set
  that is not a real date ("due 2026-13-40") is silence, not
  a guess. The row records which it is (timing_source "user"
  or "wren" — see tools/interests.py).
- A follow-up is offered once, through the think tick / tray,
  and a user-set one only after its due time — never early.
- The owner answering it closes the open loop
  (interests.answer_interest()).
- The owner brushing it off drops it forever.

Pure Python, stdlib only. No network, no model calls.
Genderless language throughout.
"""

import re
from datetime import date

from tools import interests as _int

DUE_RE = re.compile(r"\bdue\s+(\d{4})-(\d{2})-(\d{2})\b")


def parse_due(text):
    """The due date in a memory row's text, as YYYY-MM-DD —
    "due 2026-11-14" — or None when there is none, or when the
    date is not a real date. Strict on purpose: a due time is
    never guessed from vague words."""
    m = DUE_RE.search(str(text or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)),
                    int(m.group(3))).isoformat()
    except ValueError:
        return None


def _loop_core(text):
    """The event inside an "Open loop: ..." row, without the
    "due YYYY-MM-DD" tail and without trailing punctuation —
    "the fence quote", not "the fence quote due 2026-11-14".
    A dangling verb is dropped too: "The fence quote is due
    ..." leaves "The fence quote", not "The fence quote is"."""
    core = str(text or "").strip()
    if core.startswith("Open loop: "):
        core = core[len("Open loop: "):].strip()
    core = DUE_RE.sub("", core).strip()
    core = core.rstrip(".?!,;").strip()
    low = core.lower()
    if low.endswith(" is"):
        core = core[:-3].strip()
    elif low.endswith(" was"):
        core = core[:-4].strip()
    return core


def _is_open_loop(row):
    """Is this memory row an open loop — something unfinished
    the owner is tracking? The row's kind is the authority
    ("open_loop"); a row whose text starts with "Open loop: "
    counts too, for rows stored that way. A person row is
    never an open loop — waiting to hear back from a person
    is not an event to follow up on. Never raises."""
    if not isinstance(row, dict):
        return False
    if row.get("status") != "live":
        return False
    if row.get("kind") in ("person", "people"):
        return False
    if row.get("kind") == "open_loop":
        return True
    return str(row.get("text", "")).strip().startswith("Open loop: ")


def generate_followup(row, due=None, today=None, interests_path=None):
    """Generate one follow-up from a memory row, or None.

    row is a memory-row dict. Only live open loops generate
    follow-ups — a future event the owner is tracking. due is
    an explicit YYYY-MM-DD date, or it is read from the row's
    text ("due YYYY-MM-DD"). When a due date exists, it is the
    owner's timing: the follow-up is generated only once its
    due time has passed — never early. When no due date exists,
    the timing is Wren's own judgment ("wren") and the
    follow-up is generated without a date gate. A due date the
    owner tried to set that is not a real date ("due
    2026-13-40") is silence, never a guess. The owner saying
    "do not ask" about it means silence, and a row that is
    itself a question ("Should I...?") is not followed up —
    the owner is asking, not waiting. The question is "How did
    <event> go?" and the trace is the row itself
    (source_row_id).
    Returns the stored interest row, or None."""
    if not _is_open_loop(row):
        return None
    text = str(row.get("text", "")).strip()
    if not text:
        return None
    if due is not None:
        # An explicit due that is not a real date is silence —
        # never a guess at the owner's time.
        due = _int._valid_date(due)
        if due is None:
            return None
        timing = "user"
    else:
        due = parse_due(text)
        if due is not None:
            timing = "user"
        elif DUE_RE.search(text):
            # The owner tried to set a time, but it is not a
            # real date: silence, never a guess.
            return None
        else:
            # No user-set time at all: Wren judges the timing.
            timing = "wren"
    day = today or date.today().isoformat()
    if timing == "user" and due > day:
        # Not yet — the event has not happened.
        return None
    if "do not ask" in text.lower():
        return None
    if "?" in text:
        # A question, not an event: the owner is asking, not
        # waiting for something to happen.
        return None
    core = _loop_core(text)
    if not core:
        return None
    # "How did the fence quote go?" reads better than "How did
    # The fence quote go?" — an opening article goes lowercase.
    # A name ("Violet") is left exactly as written.
    q_core = core
    for art in ("The ", "A ", "An "):
        if q_core.startswith(art):
            q_core = art.lower() + q_core[len(art):]
            break
    question = "How did %s go?" % q_core
    src_text = text[len("Open loop: "):] \
        if text.startswith("Open loop: ") else text
    context = {
        "open_loop": core,
        "question": question,
        "source": "open loop: %s" % src_text,
        "kind": "follow_up",
        "due": due,
        "timing_source": timing,
        "source_row_id": row.get("id"),
    }
    candidates = _int.notice_interest(context, today=today)
    if not candidates:
        return None
    return _int.add_candidate(candidates[0], today=today,
                              path=interests_path)


def generate_for_open_loops(store, today=None, interests_path=None):
    """Generate follow-ups for every live open loop with a due
    date in the store. Returns the list of follow-up rows
    created (rows that already had one are not duplicated).
    Never raises on a weird row — one bad row is skipped,
    plainly, and the rest still generate."""
    created = []
    try:
        from tools import forever_memory as fm

        rows = fm.live_rows(store)
    except Exception:
        rows = [r for r in (store or {}).get("rows", [])
                if isinstance(r, dict) and r.get("status") == "live"
                and not r.get("is_hidden_topic_marker")]
    # Only rows created by THIS call count: a follow-up that
    # already exists is returned unchanged by add_interest(),
    # and that is not a new follow-up.
    try:
        seen_ids = {r.get("id") for r in
                    _int.load_interests(interests_path)}
    except Exception:
        seen_ids = set()
    for row in rows:
        try:
            made = generate_followup(row, today=today,
                                     interests_path=interests_path)
        except Exception:
            made = None
        if made is not None and made.get("id") not in seen_ids:
            seen_ids.add(made.get("id"))
            created.append(made)
    return created


def due_followups(today=None, path=None):
    """Follow-ups ready to be offered, in order — the
    candidates for the think tick. Owner-set ones whose due
    date has passed come first, Wren-judged ones follow. See
    interests.due_interests()."""
    return _int.due_interests(today=today, path=path)
