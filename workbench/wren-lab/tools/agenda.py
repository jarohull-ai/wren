"""The agenda (Stage 5 S0) — Wren's own list of things to do.

Propose-only, by decision (Bunny, Nov 12 ~02:55, and the Stage 5
plan's S0): the agenda is the list that graduation needs to
graduate FROM. Wren proposes items; nothing on the list runs
itself, nothing is accepted without the owner, and an item only
ever becomes work when it graduates to a job type (S2 counts
graduations from agenda items as well as from the jobs record).

The list is one plain file the owner can read: ``self/agenda.md``,
one item per line, with a status marker in front:

- ``- [ ] 3 Look into: why do birds sing at dawn? (from: still-don't-know)``
  proposed — on the list, waiting for the owner.
- ``- [a] 3 ...`` accepted — the owner said yes to it.
- ``- [x] 3 ...`` done — finished.
- ``- [>] 3 ... -> morning-briefing`` graduated — it became the
  named job type, and S2's earning record counts it from there.

Rules, held exactly as in the interest record
(tools/interests.py): no source, no row — every item carries
where it came from, so the owner can ask "why is this on the
list?" and get a real answer. A duplicate is not added twice:
the same words already on the list return the existing item.
There is no cap on how many items the list may carry (Bunny,
Nov 12 ~05:56 — no caps at all; Wren decides when enough is
enough). The self-review tick proposes what it genuinely
thinks matters — open research questions, due follow-ups,
queued long-run tasks — and nothing else; it never invents
an item to have something to propose.

The tick is propose-only and never acts: it writes proposed
items and reports what it proposed, in plain words. Master
OFF kills it (it proposes nothing and says so). It never
executes, never accepts, never graduates — those are owner
moves, through the CLI.

Stdlib only. Never raises — a missing or corrupt list is an
empty list, and every public function returns a plain dict
or a plain list.
"""

import re
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
AGENDA_FILE = BASE / "self" / "agenda.md"

HEADER = ("# Agenda — Wren's own list of things to do\n"
          "\n"
          "Propose-only: Wren proposes items; nothing here runs\n"
          "itself. An item becomes work only when it graduates\n"
          "to a job type. Statuses: [ ] proposed, [a] accepted,\n"
          "[x] done, [>] graduated to a job type.\n")

_LINE_RE = re.compile(
    r"^-\s*\[(?P<mark>[ a x>])\]\s*(?P<id>\d+)\s+(?P<text>.*?)"
    r"(?:\s+\(from:\s*(?P<source>.*)\)\s*)?"
    r"(?:\s*->\s*(?P<job>.*))?$")
# The source group is greedy (.*), not [^)]*: a source like
# "owner (CLI)" carries its own parentheses, and [^)]* cut it
# at the first inner ")" — the "(from: ...)" then stuck to
# the text on the next load and re-saved as a doubled
# "(from: )". Greedy takes up to the LAST ")" on the line,
# so the source round-trips whole.

_MARK_TO_STATUS = {" ": "proposed", "a": "accepted",
                   "x": "done", ">": "graduated"}
_STATUS_TO_MARK = {v: k for k, v in _MARK_TO_STATUS.items()}


def _path(base=None):
    return (Path(base) / "self" / "agenda.md"
            if base else AGENDA_FILE)


def _today(today=None):
    return today or date.today().isoformat()


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _line(item):
    mark = _STATUS_TO_MARK.get(item.get("status", "proposed"), " ")
    line = "- [%s] %d %s (from: %s)" % (
        mark, item["id"], item["text"], item.get("source", ""))
    if item.get("status") == "graduated" and item.get("job_type"):
        line += " -> %s" % item["job_type"]
    return line


def load_items(base=None):
    """The agenda items, in file order. A missing or corrupt
    file is an empty list, never a crash."""
    try:
        text = _path(base).read_text(encoding="utf-8")
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return []
    items = []
    for line in text.splitlines():
        m = _LINE_RE.match(line.strip())
        if not m:
            continue
        item = {"id": int(m.group("id")),
                "text": m.group("text").strip(),
                "source": (m.group("source") or "").strip(),
                "status": _MARK_TO_STATUS.get(m.group("mark"),
                                              "proposed"),
                "job_type": (m.group("job") or "").strip() or None}
        if item["text"]:
            items.append(item)
    return items


def save_items(items, base=None):
    """Write the list back to self/agenda.md, in plain words
    the owner can read. Returns True on success."""
    try:
        path = _path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [HEADER.rstrip("\n"), ""]
        for item in items:
            lines.append(_line(item))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return True
    except OSError:
        return False


def _next_id(items):
    try:
        return max(int(i.get("id", 0)) for i in items) + 1
    except (TypeError, ValueError):
        return len(items) + 1


def add_item(text, source, base=None, today=None):
    """Add one item, proposed. No source, no row — the same
    trace discipline as the interest record. An item with
    the same words already on the list is not added twice.
    Returns {"ok", "item"} or {"ok": False, "reason"}."""
    text = (text or "").strip()
    source = (source or "").strip()
    if not text:
        return {"ok": False, "reason": "Nothing to put on the list."}
    if not source:
        return {"ok": False,
                "reason": "An agenda item needs a source — where "
                          "it came from — so it is never added "
                          "without a trace."}
    try:
        items = load_items(base)
        for existing in items:
            if _norm(existing.get("text", "")) == _norm(text):
                return {"ok": True, "item": dict(existing),
                        "reason": "That is already on the list."}
        item = {"id": _next_id(items), "text": text, "source": source,
                "status": "proposed", "job_type": None,
                "added": _today(today)}
        items.append(item)
        if not save_items(items, base):
            return {"ok": False,
                    "reason": "The agenda list could not be saved."}
        return {"ok": True, "item": item, "reason": ""}
    except Exception as e:
        return {"ok": False,
                "reason": "The agenda item could not be added (%s)."
                          % e.__class__.__name__}


def _set_status(item_id, status, base=None, job_type=None):
    """Move one item to a new status. Returns {"ok", "item"}
    or {"ok": False, "reason"}."""
    try:
        items = load_items(base)
        for item in items:
            if int(item.get("id", -1)) == int(item_id):
                item["status"] = status
                if job_type is not None:
                    item["job_type"] = job_type or None
                if not save_items(items, base):
                    return {"ok": False,
                            "reason": "The agenda list could not "
                                      "be saved."}
                return {"ok": True, "item": dict(item),
                        "reason": ""}
        return {"ok": False,
                "reason": "No agenda item %s." % item_id}
    except Exception as e:
        return {"ok": False,
                "reason": "The agenda item could not be moved (%s)."
                          % e.__class__.__name__}


def accept_item(item_id, base=None):
    """The owner says yes to an item. Proposed -> accepted."""
    return _set_status(item_id, "accepted", base=base)


def done_item(item_id, base=None):
    """An item is finished. Accepted (or proposed) -> done."""
    return _set_status(item_id, "done", base=base)


def graduate_item(item_id, job_type, base=None):
    """An item becomes work: it graduates to the named job
    type, and S2's earning record counts it from there.
    Returns {"ok", "item"} or {"ok": False, "reason"}."""
    job_type = (job_type or "").strip()
    if not job_type:
        return {"ok": False,
                "reason": "Graduating needs the job type it "
                          "becomes — a name, not a guess."}
    return _set_status(item_id, "graduated", base=base,
                       job_type=job_type)


def list_text(base=None):
    """The list in plain words, for the CLI and the owner."""
    items = load_items(base)
    if not items:
        return ("The agenda is empty — nothing proposed yet. "
                "Wren proposes items when it reviews what is "
                "still open (agenda propose).")
    lines = ["The agenda — %d item(s):" % len(items)]
    for item in items:
        mark = _STATUS_TO_MARK.get(item.get("status", "proposed"),
                                   " ")
        line = "  [%s] %d %s (from: %s)" % (
            mark, item["id"], item["text"],
            item.get("source") or "?")
        if item.get("status") == "graduated" and item.get("job_type"):
            line += " -> %s" % item["job_type"]
        lines.append(line)
    return "\n".join(lines)


def propose_from_open_loops(base=None, switches=None, today=None):
    """The self-review tick: look at what is still open and
    propose one agenda item per open loop — open research
    questions, due follow-ups, queued long-run tasks — that
    is not already on the list. Propose-only: it never
    executes, never accepts, never graduates. Master OFF
    proposes nothing, and says so plainly.
    Returns {"proposed": [items], "reason": str}."""
    switches = switches or {}
    if switches.get("master") is False:
        return {"proposed": [],
                "reason": "Master is OFF — nothing proposed."}
    proposed = []
    try:
        from tools import research_loop as _rl
        open_qs = _rl.list_open_questions(base=base, today=today)
    except Exception:
        open_qs = []
    for q in open_qs:
        text = "Look into: %s" % (q.get("question") or "").strip()
        if not (q.get("question") or "").strip():
            continue
        r = add_item(text, "self-review tick: still-don't-know",
                     base=base, today=today)
        if r.get("ok") and not r.get("reason"):
            proposed.append(r["item"])
    try:
        from tools import followups as _fu
        _ipath = (Path(base) / "self" / "interests.json"
                  if base else None)
        due = _fu.due_followups(today=today, path=_ipath)
    except Exception:
        due = []
    for row in due:
        topic = (row.get("topic") or "").strip()
        if not topic:
            continue
        text = "Follow up: %s" % topic
        r = add_item(text, "self-review tick: due follow-up",
                     base=base, today=today)
        if r.get("ok") and not r.get("reason"):
            proposed.append(r["item"])
    try:
        from tools import longrun as _lr
        _spath = (Path(base) / "self" / "longrun.json"
                  if base else None)
        loop = _lr.LongRun(state_path=_spath)
        queued = loop.pending_queue()
    except Exception:
        queued = []
    for task in queued:
        text = "Queued task: %s" % (task.get("text") or "").strip()
        if not (task.get("text") or "").strip():
            continue
        r = add_item(text, "self-review tick: long-run queue",
                     base=base, today=today)
        if r.get("ok") and not r.get("reason"):
            proposed.append(r["item"])
    if not proposed:
        return {"proposed": [],
                "reason": "Nothing new to propose — everything "
                          "still open is already on the list."}
    return {"proposed": proposed,
            "reason": "Proposed %d item(s) — nothing runs itself; "
                      "say yes to one, or let it wait."
                      % len(proposed)}


def review_tick(base=None, switches=None, today=None):
    """The self-review tick, by its plain name. Same as
    propose_from_open_loops — the tick that proposes."""
    return propose_from_open_loops(base=base, switches=switches,
                                   today=today)


_AGENDA_LIST_PHRASES = ("what's on the agenda", "what is on the agenda",
                        "show the agenda", "show me the agenda",
                        "my agenda", "what's my agenda",
                        "what is my agenda", "agenda")
_AGENDA_ADD_RE = re.compile(
    r"\b(?:add|put)\s+(.+?)\s+(?:to|on)(?:\s+the)?\s+agenda\s*$", re.I)
_AGENDA_DONE_RES = (
    re.compile(r"\bagenda(?:\s+item)?\s+(\d+)\s+(?:is\s+)?done\b", re.I),
    re.compile(r"\bdone\s+(?:with\s+)?agenda(?:\s+item)?\s+(\d+)\b",
               re.I),
    re.compile(r"\bmark\s+agenda(?:\s+item)?\s+(\d+)\s+done\b", re.I),
)


def handle_chat_turn(text, switches=None, base=None):
    """An agenda ask in chat: "what's on the agenda" lists it,
    "add X to the agenda" adds it (source: chat — the owner
    said it here), "agenda item 3 is done" marks it done.
    Forgiving (Nov 14): politeness around the ask lands, and
    a negation before the verb refuses it ("don't add X to
    the agenda" adds nothing). Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        for pat in _AGENDA_DONE_RES:
            m = pat.search(stripped)
            if m and not _pm.negated_before(stripped, m.start()):
                result = done_item(int(m.group(1)), base=base)
                if result.get("ok"):
                    return ("Done — agenda item %s is marked done."
                            % m.group(1))
                return result.get("reason") or (
                    "I could not find agenda item %s." % m.group(1))
        m = _AGENDA_ADD_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            item = m.group(1).strip()
            if not item:
                return ("What should I put on the agenda?")
            result = add_item(item, "chat", base=base)
            if not result.get("ok"):
                return result.get("reason") or (
                    "I could not add that to the agenda.")
            if result.get("reason"):
                return result["reason"]
            return ("Added to the agenda: %s."
                    % result["item"]["text"])
        if _pm.match_command(text, _AGENDA_LIST_PHRASES,
                             single_word="whole"):
            return list_text(base)
        return None
    except Exception:
        return None
