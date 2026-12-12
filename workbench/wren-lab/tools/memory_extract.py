"""Mem0-style memory (Wren V40.7, Slice 3, item H).

Two phases per turn, after the reply — never in the reply
path (research report §2, Mem0):

1. Extract atomic facts from the turn.
2. Against similar stored facts, decide ADD / UPDATE /
   DELETE / NOOP for each, and store with source turn +
   timestamp. Facts carry valid_from / valid_to; a
   contradicted fact is marked superseded, not deleted.

Cheap by construction: a gate runs first, so most chit-chat
costs no model call at all — only turns containing a durable
fact (a name, a preference, a date, a decision) get
extracted. Extraction itself is rule-based when no
``generate_fn`` is given (the production async path: no
model call, no thread contention with the talk brain); a
caller that supplies a ``generate_fn`` gets the brain
extracting facts as JSON instead. The ADD/UPDATE/DELETE
decision is the same either way, and it runs on the same
store rules as the rest of memory (store_row + supersede).

Stdlib only. Never raises: a turn that cannot be extracted
yields no decisions, never a crash and never an invented
fact.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

# --- The gate ------------------------------------------------------------
# A turn contains a durable fact when it names one of these:
# a name, a preference, a date, a decision, a job, a place.
# Everything else is chit-chat and costs nothing.

_DURABLE_RES = (
    re.compile(r"\bmy (name|favourite|favorite|birthday|job|"
               r"address|phone|email)\b", re.I),
    re.compile(r"\bcall me\b", re.I),
    re.compile(r"\bi (prefer|like|love|hate|don'?t like|"
               r"can'?t stand)\b", re.I),
    re.compile(r"\bi (really|just|actually|definitely) "
               r"(prefer|like|love|hate)\b", re.I),
    re.compile(r"\b(prefer|favourite|favorite)\b.*\bover\b", re.I),
    re.compile(r"\b(i|we) decided\b", re.I),
    re.compile(r"\bmy (dog|cat|partner|girlfriend|boyfriend|"
               r"wife|husband|friend|doctor)\b", re.I),
    re.compile(r"\b(birthday|anniversary|appointment)\b.*\b(is|on)\b",
               re.I),
    re.compile(r"\bremember (that|this|to)\b", re.I),
    re.compile(r"\bfrom now on\b", re.I),
    re.compile(r"\balways\b.*\b(use|do|say|call|open)\b", re.I),
    re.compile(r"\bnever\b.*\b(use|do|say|call|open)\b", re.I),
)


def contains_durable_fact(text):
    """The cheap gate: True when the turn may hold a durable
    fact worth extracting. No model call, ever. Never
    raises."""
    try:
        text = (text or "").strip()
        if not text:
            return False
        return any(rx.search(text) for rx in _DURABLE_RES)
    except Exception:
        return False


# --- Extraction ----------------------------------------------------------
# Rule-based extraction: the durable shapes, in plain words.
# The brain path takes the same shapes as JSON and returns
# the same [{"fact", "kind"}] list.

_PREFER_RE = re.compile(
    r"\bi prefer (.+?) over (.+?)(?:[.!?]|$)", re.I)
_PREFER_BARE_RE = re.compile(r"\bi prefer (.+?)(?:[.!?]|$)", re.I)
_FAVOURITE_RE = re.compile(
    r"\bmy (?:favourite|favorite) (\w+) is (.+?)(?:[.!?]|$)", re.I)
_LIKE_RE = re.compile(
    r"\bi (like|love|hate|don'?t like|can'?t stand) (.+?)"
    r"(?:[.!?]|$)", re.I)
_BIRTHDAY_RE = re.compile(
    r"\bmy birthday is (.+?)(?:[.!?]|$)", re.I)
_NAME_RE = re.compile(
    r"\b(?:my name is|call me) ([A-Z][\w\-']+)", re.I)
_DECIDED_RE = re.compile(
    r"\b(?:i|we) decided (?:to |that )?(.+?)(?:[.!?]|$)", re.I)
_ALWAYS_RE = re.compile(
    r"\balways (use|do|say|call|open) (.+?)(?:[.!?]|$)", re.I)


def _clean(value):
    return " ".join((value or "").split()).strip(" .,;:!?")


def _rule_extract(text):
    """Atomic facts out of a turn, by rule. Returns
    [{"fact", "kind"}] — "fact" is the canonical sentence
    stored, "kind" is preference / like / identity / date /
    decision / standing_rule. Never raises."""
    facts = []
    try:
        text = (text or "").strip()
        if not text:
            return facts
        m = _PREFER_RE.search(text)
        if m:
            pref, disp = _clean(m.group(1)), _clean(m.group(2))
            if pref:
                facts.append({
                    "fact": "User prefers: %s over %s"
                            % (pref, disp) if disp else
                            "User prefers: %s" % pref,
                    "kind": "preference"})
        else:
            m = _PREFER_BARE_RE.search(text)
            if m and _clean(m.group(1)):
                facts.append({
                    "fact": "User prefers: %s" % _clean(m.group(1)),
                    "kind": "preference"})
        m = _FAVOURITE_RE.search(text)
        if m:
            thing, value = _clean(m.group(1)), _clean(m.group(2))
            if thing and value:
                facts.append({
                    "fact": "User's favourite %s is %s"
                            % (thing, value),
                    "kind": "like"})
        for m in _LIKE_RE.finditer(text):
            verb, thing = m.group(1).lower(), _clean(m.group(2))
            if not thing:
                continue
            if verb in ("like", "love"):
                facts.append({"fact": "User likes %s" % thing,
                              "kind": "like"})
            else:
                facts.append({"fact": "User dislikes %s" % thing,
                              "kind": "like"})
        m = _BIRTHDAY_RE.search(text)
        if m and _clean(m.group(1)):
            facts.append({"fact": "User's birthday is %s"
                                  % _clean(m.group(1)),
                          "kind": "date"})
        m = _NAME_RE.search(text)
        if m and _clean(m.group(1)):
            facts.append({"fact": "User's name is %s"
                                  % _clean(m.group(1)),
                          "kind": "identity"})
        m = _DECIDED_RE.search(text)
        if m and _clean(m.group(1)):
            facts.append({"fact": "Decision: %s" % _clean(m.group(1)),
                          "kind": "decision"})
        m = _ALWAYS_RE.search(text)
        if m:
            verb, thing = m.group(1).lower(), _clean(m.group(2))
            if thing:
                facts.append({"fact": "Always %s %s" % (verb, thing),
                              "kind": "standing_rule"})
        # De-duplicate, keeping order.
        seen = set()
        out = []
        for fact in facts:
            if fact["fact"] not in seen:
                seen.add(fact["fact"])
                out.append(fact)
        return out
    except Exception:
        return []


_EXTRACT_PROMPT = (
    "From this turn, pull out the atomic facts worth "
    "remembering — a name, a preference, a date, a decision, "
    "a standing rule. Reply with ONE JSON array and nothing "
    "else, like this:\n"
    '[{"fact": "User prefers: coffee over tea", '
    '"kind": "preference"}]\n'
    "Only durable facts — never chit-chat, never something "
    "already said in this same turn as a question. An empty "
    "array when there is nothing durable.\n\nTurn: {turn}"
)


def _brain_extract(turn, generate_fn):
    """Atomic facts out of a turn, by the brain. Returns
    [{"fact", "kind"}] — [] on any failure. Never raises."""
    try:
        out = generate_fn(_EXTRACT_PROMPT.replace("{turn}", turn))
        if isinstance(out, dict):
            if not out.get("ok", True):
                return []
            raw = out.get("text") or ""
        else:
            raw = str(out or "")
        m = re.search(r"\[.*\]", raw, re.S)
        if not m:
            return []
        data = json.loads(m.group(0))
        facts = []
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                fact = _clean(item.get("fact"))
                if not fact:
                    continue
                facts.append({"fact": fact,
                              "kind": (item.get("kind") or "general")})
        return facts
    except Exception:
        return []


def extract_facts(turn, generate_fn=None):
    """Atomic facts out of one turn. With a ``generate_fn``
    the brain extracts; without one the rules do. Either way
    the return shape is the same. Never raises."""
    try:
        turn = (turn or "").strip()
        if not turn:
            return []
        if callable(generate_fn):
            facts = _brain_extract(turn, generate_fn)
            if facts:
                return facts
            # A brain that found nothing falls back to the
            # rules — a missed durable fact is worse than a
            # second cheap pass.
        return _rule_extract(turn)
    except Exception:
        return []


# --- ADD / UPDATE / DELETE -----------------------------------------------
# Against similar stored facts: ADD when there is nothing
# like it, NOOP when it is already stored, UPDATE when a live
# fact says something else about the same thing (the old row
# is superseded, never rewritten), DELETE when the turn takes
# a fact back ("I don't like X any more", "forget that I
# said...") — the old row is superseded, never deleted.

_RETRACTION_RES = (
    re.compile(r"\bno longer\b", re.I),
    re.compile(r"\bnot\s+any\s*more\b", re.I),
    re.compile(r"\bnot\s+anymore\b", re.I),
    re.compile(r"\bdon'?t\b.*\bany\s*more\b", re.I),
    re.compile(r"\bdon'?t\b.*\banymore\b", re.I),
    re.compile(r"\bforget (that|about|that i)\b", re.I),
    re.compile(r"\bchanged my mind\b", re.I),
)

_PREFER_TEXT_RE = re.compile(
    r"^User prefers:\s*(.+?)(?:\s+over\s+(.+))?$", re.I)


def _words(text):
    return {w for w in re.findall(r"[a-z0-9']+", (text or "").lower())
            if len(w) > 2}


def _overlap(a, b):
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _preference_pair(fact_text):
    """(preferred, dispreferred) from a "User prefers: X over
    Y" fact, or (None, None). Never raises."""
    try:
        m = _PREFER_TEXT_RE.match((fact_text or "").strip())
        if not m:
            return None, None
        pref = (m.group(1) or "").strip().lower() or None
        disp = (m.group(2) or "").strip().lower() or None
        return pref, disp
    except Exception:
        return None, None


def _preference_conflicts(new, old):
    """True when a new preference contradicts a live one: the
    same choice stated again, or an item that was dispreferred
    now preferred (or the reverse). The same rule
    forever_memory.store_row uses — mirrored here so the
    decision does not reach into that module's privates.
    Never raises."""
    try:
        new_pref, new_disp = new
        old_pref, old_disp = old
        if new_pref and old_pref and new_pref == old_pref \
                and (new_disp or None) == (old_disp or None):
            return True
        if new_pref and old_disp and new_pref == old_disp:
            return True
        if new_disp and old_pref and new_disp == old_pref:
            return True
        return False
    except Exception:
        return False


def _find_similar(fact_text, store):
    """Live rows similar to this fact, best first — the
    memory's own retrieval (keyword leg, no embedder needed
    here; the caller may pass one through ``store``'s cached
    vectors instead). Returns the rows. Never raises."""
    try:
        from tools import forever_memory as fm
        hits = fm.retrieve(store, fact_text, top_k=3,
                           graph_leg=False)
        return [h.get("row") for h in hits if h.get("row")]
    except Exception:
        return []


def _is_retraction(turn, fact):
    """True when the turn takes a fact back rather than
    stating one. Never raises."""
    try:
        text = "%s %s" % (turn or "", (fact or {}).get("fact") or "")
        return any(rx.search(text) for rx in _RETRACTION_RES)
    except Exception:
        return False


def decide_fact(fact, store, turn=None):
    """ADD / UPDATE / DELETE / NOOP for one extracted fact
    against the store. Returns {"decision", "fact", "old",
    "reason"} — "old" is the live row this decides about, or
    None. Never raises; a fact that cannot be judged is an
    ADD, never a guess at a DELETE."""
    try:
        fact_text = (fact or {}).get("fact") or ""
        kind = (fact or {}).get("kind") or "general"
        if not fact_text.strip():
            return {"decision": "NOOP", "fact": fact, "old": None,
                    "reason": "empty fact"}
        similar = _find_similar(fact_text, store)
        # A retraction deletes (supersedes) the live fact it
        # takes back — and nothing else.
        if _is_retraction(turn, fact):
            for row in similar:
                if _overlap(fact_text, row.get("text") or "") \
                        >= 0.3:
                    return {"decision": "DELETE", "fact": fact,
                            "old": row,
                            "reason": "the turn takes this back"}
            return {"decision": "NOOP", "fact": fact, "old": None,
                    "reason": "nothing stored to take back"}
        # A preference is judged by its ordered pair, not by
        # word overlap: "tea over coffee" and "coffee over
        # tea" share every word and mean the opposite. The
        # same pair restated is a NOOP; a conflicting pair is
        # an UPDATE.
        if kind == "preference":
            new_pref, new_disp = _preference_pair(fact_text)
            if new_pref:
                try:
                    from tools import forever_memory as fm
                    for old in fm.get_preferences(store):
                        old_pref, old_disp = _preference_pair(
                            old.get("text") or "")
                        if old_pref is None and old_disp is None:
                            old_pref = (old.get("preferred") or
                                        "").strip().lower() or None
                            old_disp = (old.get("dispreferred") or
                                        "").strip().lower() or None
                        if (new_pref, new_disp or None) == \
                                (old_pref, old_disp or None):
                            return {"decision": "NOOP", "fact": fact,
                                    "old": old,
                                    "reason": "already stored"}
                        if _preference_conflicts(
                                (new_pref, new_disp),
                                (old_pref, old_disp)):
                            return {"decision": "UPDATE", "fact": fact,
                                    "old": old,
                                    "reason": "a newer preference "
                                              "replaces this one"}
                except Exception:
                    pass
        # Already stored, word for word or near it.
        for row in similar:
            if _overlap(fact_text, row.get("text") or "") >= 0.8:
                return {"decision": "NOOP", "fact": fact, "old": row,
                        "reason": "already stored"}
        # Same thing, different value — a new favourite, a new
        # birthday, a changed decision — updates the old row.
        for row in similar:
            if _overlap(fact_text, row.get("text") or "") >= 0.4:
                return {"decision": "UPDATE", "fact": fact,
                        "old": row,
                        "reason": "a newer fact about the same "
                                  "thing replaces this one"}
        return {"decision": "ADD", "fact": fact, "old": None,
                "reason": "nothing like it stored"}
    except Exception:
        return {"decision": "ADD", "fact": fact, "old": None,
                "reason": "could not compare — stored as new"}


def _store_extras(fact, kind, source_turn, date):
    """The structured extras for one stored fact: a
    preference rides as a preference row (so store_row's own
    supersede rules fire), every fact carries its source
    turn and its valid_from. Never raises."""
    try:
        extras = {"source_turn": source_turn or "",
                  "valid_from": date}
        if kind == "preference":
            pref, disp = _preference_pair((fact or {}).get("fact"))
            if pref:
                extras["polarity"] = "prefer"
                extras["preferred"] = pref
                if disp:
                    extras["dispreferred"] = disp
        return extras
    except Exception:
        return {"source_turn": source_turn or "",
                "valid_from": date}


def apply_decision(decision, store, date=None, log=None,
                   source_turn=None):
    """Apply one ADD / UPDATE / DELETE / NOOP decision to the
    store. UPDATE supersedes the old row and stores the new
    one; DELETE supersedes the old row and stores nothing;
    the old row is never rewritten and never deleted.
    Returns the new row for ADD/UPDATE, the old row for
    DELETE, None for NOOP. Never raises."""
    try:
        from tools import forever_memory as fm
        date = date or fm.today()
        kind = (decision or {}).get("decision")
        fact = (decision or {}).get("fact") or {}
        old = (decision or {}).get("old")
        fact_text = (fact.get("fact") or "").strip()
        if kind == "NOOP" or not fact_text:
            return None
        if kind == "DELETE":
            if old is not None:
                fm.supersede_row(
                    store, old.get("id"), reason="taken back",
                    date=date, raw_clause=fact_text, log=log)
            return old
        if kind == "UPDATE" and old is not None:
            # Supersede first, so the new row's superseded_by
            # link is set by store_row below where the rules
            # already cover it — and directly here where they
            # do not (a general fact has no singleton rule).
            new_row = fm.store_row(
                store, fact_text, kind="semantic",
                importance=60, confidence=70,
                source="memory extraction",
                topic=" ".join(fact_text.lower().split()[:4]),
                date=date, log=log,
                **_store_extras(fact, fact.get("kind"),
                                source_turn, date))
            fm.supersede_row(
                store, old.get("id"), reason="changed",
                date=date, raw_clause=fact_text,
                new_row_id=new_row.get("id"), log=log)
            return new_row
        return fm.store_row(
            store, fact_text, kind="semantic",
            importance=60, confidence=70,
            source="memory extraction",
            topic=" ".join(fact_text.lower().split()[:4]),
            date=date, log=log,
            **_store_extras(fact, fact.get("kind"),
                            source_turn, date))
    except Exception:
        return None


def process_turn(turn, store, generate_fn=None, date=None,
                 source_turn=None, log=None):
    """One turn through the Mem0 pipeline: gate -> extract ->
    decide each fact -> apply. Returns the list of decisions
    ([{"decision", "fact", "old", "reason", "row"}]).
    Chit-chat costs nothing (the gate stops it before any
    extraction). Never raises: a turn that cannot be
    processed yields no decisions."""
    try:
        from tools import forever_memory as fm
        date = date or fm.today()
        turn = (turn or "").strip()
        if not turn:
            return []
        if not contains_durable_fact(turn):
            return []
        facts = extract_facts(turn, generate_fn=generate_fn)
        decisions = []
        for fact in facts:
            decision = decide_fact(fact, store, turn=turn)
            row = apply_decision(decision, store, date=date,
                                 log=log, source_turn=source_turn or turn)
            decision = dict(decision)
            decision["row"] = row
            decisions.append(decision)
        return decisions
    except Exception:
        return []


# --- Async after the reply ---------------------------------------------
# The production path: a daemon thread, after the reply is
# already shown, loads the store, runs the pipeline, and
# saves. No model call (generate_fn=None — rule-based
# extraction only, so the thread never contends with the talk
# brain), no waiting, no reply-path cost. A second call while
# one is still running is skipped — extractions never pile
# up.

_LOCK = threading.Lock()
_RUNNING = {"busy": False}


def schedule_after_reply(turn, store_path=None, base=None):
    """Run the extraction pipeline for one turn, in a daemon
    thread, after the reply. Returns True when a thread was
    started, False when the turn held nothing durable or an
    extraction is already running. Never raises, never
    blocks."""
    try:
        if not contains_durable_fact(turn or ""):
            return False
        with _LOCK:
            if _RUNNING["busy"]:
                return False
            _RUNNING["busy"] = True

        def _run():
            try:
                from tools import forever_memory as fm
                path = None
                if store_path:
                    path = store_path
                elif base:
                    path = Path(base) / "self" / "memories.json"
                store = fm.load_memories(path)
                process_turn(turn, store, generate_fn=None)
                fm.save_memories(store, path)
            except Exception:
                pass
            finally:
                with _LOCK:
                    _RUNNING["busy"] = False

        thread = threading.Thread(target=_run, daemon=True,
                                  name="wren-memory-extract")
        thread.start()
        return True
    except Exception:
        try:
            with _LOCK:
                _RUNNING["busy"] = False
        except Exception:
            pass
        return False
