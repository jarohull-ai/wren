"""Dialogue state for Wren PC (Nov 15, 2026) — the short
structured memory the deterministic doors consult between
turns, so follow-ons are state operations, not guesses.

What it keeps, in one small JSON file (self/dialogue_state.json,
same shape as self/proactive_state.json and self/briefing.json):
- last_action: the last turn that a door acted on
  {text, reply} — "do it again" re-runs this text through
  the doors. Only turns a door actually answered are
  recorded; ordinary chat is never recorded, so "do it
  again" never re-runs a chat reply.
- last_options: the last pair/list of alternatives, each
  {label, command} — "the other one" runs the member that
  is NOT the last chosen one. Recorded by the
  self-correction pre-pass (the discarded instruction +
  the repair) and by any door that presents a list.
- pending: one outstanding question Wren asked that the
  next turn answers — {kind, question, canonical, heard}.
  Kinds: "fuzzy" (a distance-2 fuzzy match asked "Did you
  mean ...?") and "paraphrase" (a mid-score paraphrase
  asked the same). "yes" runs the canonical command;
  "no" drops it, plainly; any other turn clears it and
  carries on as normal. The most recent question wins.

Stdlib only. Never raises — a missing or corrupt file
reads as empty state, and a failed save leaves the
in-memory state in place. The file is the owner's own
dialogue record; nothing in it leaves the machine.
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
STATE_FILE = SELF_DIR / "dialogue_state.json"


# The situation model (Nov 21, 2026 — deeper understanding,
# direction 1): the small structured record of what is going
# on, kept OUTSIDE the model and re-injected as context, so
# Wren answers from an explicit record instead of from what
# it happens to hold in its weights. One record, one file —
# it lives in dialogue_state.json, the short structured
# memory the doors already consult between turns; there is no
# second state file. Fields (all plain words, all visible
# and correctable by the owner):
# - who: who is involved (people/entities this turn is about)
# - what: what is going on / the current task or topic
# - where: where (screen, file, place) when it matters
# - why: why — the reason or cause as understood so far
# - next: what happens next (Wren's side)
# - open_questions: questions still open (list)
# - commitments: things Wren said it will do (list)
# - just_happened: what just happened (last turn's outcome)
# - expected_next: what is expected next from the owner
#   (set when Wren asks a question, cleared when answered)
# The deterministic writers (record_action, set_pending)
# fill what/just_happened/expected_next from the turn
# itself; the judgment fields (why, next) are written by
# the ReAct loop and the checker-gated reflection, which
# have something checkable to write from. Two of the
# judgment fields are ALSO filled from the turn itself
# (Phase 3 fix round, GAP 1): open_questions and
# commitments are derived from the turn's own words —
# a question Wren asked, a question the reply declined,
# a thing Wren's reply said it will do — so the "what is
# still open" half of the record fills itself instead of
# waiting for a hand-written update_situation call.
# Nothing here is ever hard-deleted: an update replaces
# one field's value, and the owner can correct any field
# in plain words.
_SITUATION_SCALARS = ("who", "what", "where", "why", "next",
                      "just_happened", "expected_next")
_SITUATION_LISTS = ("open_questions", "commitments")
_SITUATION_SCALAR_MAX = 500
_SITUATION_ITEM_MAX = 300
_SITUATION_LIST_MAX = 10


def _blank_situation():
    out = {k: "" for k in _SITUATION_SCALARS}
    out.update({k: [] for k in _SITUATION_LISTS})
    return out


def _clean_situation(raw):
    """A situation dict in the known shape, or a blank one.
    Wrong-typed values are dropped to blank for that field,
    unknown keys are dropped, long values are cut — never a
    crash, never a corrupt shape reaching the caller. Never
    raises."""
    out = _blank_situation()
    try:
        if not isinstance(raw, dict):
            return out
        for key in _SITUATION_SCALARS:
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                out[key] = " ".join(value.split()) \
                    [:_SITUATION_SCALAR_MAX]
        for key in _SITUATION_LISTS:
            value = raw.get(key)
            if isinstance(value, list):
                items = [" ".join(str(v).split())[:_SITUATION_ITEM_MAX]
                         for v in value
                         if str(v or "").strip()]
                out[key] = items[:_SITUATION_LIST_MAX]
    except Exception:
        return _blank_situation()
    return out


def _blank():
    return {"last_action": None, "last_options": [],
            "pending": None, "situation": _blank_situation(),
            "updated_at": 0}


def load_state(base=None, path=None):
    """The dialogue state dict; empty state when the file is
    missing or corrupt. Never raises."""
    try:
        p = Path(path) if path else (Path(base) / "self" /
                                     "dialogue_state.json"
                                     if base else STATE_FILE)
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return _blank()
        out = _blank()
        out.update({k: data.get(k) for k in
                    ("last_action", "last_options", "pending")})
        out["situation"] = _clean_situation(data.get("situation"))
        if not isinstance(out["last_options"], list):
            out["last_options"] = []
        return out
    except Exception:
        return _blank()


def save_state(state, base=None, path=None):
    """Write the state file. Returns True on success.
    Never raises."""
    try:
        p = Path(path) if path else (Path(base) / "self" /
                                     "dialogue_state.json"
                                     if base else STATE_FILE)
        p.parent.mkdir(parents=True, exist_ok=True)
        data = dict(state or {})
        data["updated_at"] = time.time()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2),
                       encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception:
        return False


def situation(base=None, path=None):
    """The current situation record, in the known shape —
    blank when nothing is recorded yet. Never raises."""
    try:
        return _clean_situation(
            load_state(base=base, path=path).get("situation"))
    except Exception:
        return _blank_situation()


def _state_file_unreadable(path):
    """True when the state file exists but cannot be read as
    a JSON object — the corrupt-file case. A missing file is
    not unreadable: it is simply new. Never raises."""
    try:
        p = Path(path)
        if not p.exists():
            return False
        data = json.loads(p.read_text(encoding="utf-8"))
        return not isinstance(data, dict)
    except Exception:
        return True


def update_situation(updates, base=None, path=None):
    """Merge updates into the stored situation record. Only
    the known fields are written, and only in the right shape
    — a wrong-typed value is dropped, never stored; unknown
    keys are dropped. Returns True on success. Never raises.

    The house corrupt-file pattern, on this writer only: when
    the file on disk exists but cannot be read, it is
    quarantined (never deleted) and the update starts from a
    blank record, with a plain note — the update never
    overwrites a corrupt file from blank. The read path
    (load_state) is unchanged by this: a corrupt file still
    reads as empty state there, as before."""
    try:
        p = Path(path) if path else (Path(base) / "self" /
                                     "dialogue_state.json"
                                     if base else STATE_FILE)
        if _state_file_unreadable(p):
            try:
                from tools import safe_io
                kept = safe_io.quarantine_corrupt(p)
                print(safe_io.corrupt_note(p, kept))
            except Exception:
                pass
            if _state_file_unreadable(p):
                # The corrupt file could not be moved aside —
                # never overwrite it from blank. The update is
                # refused, plainly, and nothing is lost.
                print("I could not update what is going on — the "
                      "record file could not be read or moved "
                      "aside, so I left it exactly as it was.")
                return False
        if not isinstance(updates, dict) or not updates:
            return False
        state = load_state(base=base, path=path)
        current = _clean_situation(state.get("situation"))
        fresh = _clean_situation(updates)
        for key in _SITUATION_SCALARS:
            if fresh[key]:
                current[key] = fresh[key]
        for key in _SITUATION_LISTS:
            if fresh[key]:
                current[key] = fresh[key]
        state["situation"] = current
        return save_state(state, base=base, path=path)
    except Exception:
        return False


def situation_text(base=None, path=None):
    """The situation as compact plain lines for the brain's
    context — only the fields that say something, each one
    short line. "" when nothing is recorded. Never raises."""
    try:
        sit = situation(base=base, path=path)
        labels = (("who", "Who is involved"),
                  ("what", "What is going on"),
                  ("where", "Where"),
                  ("why", "Why"),
                  ("next", "What happens next"),
                  ("just_happened", "What just happened"),
                  ("expected_next", "What is expected next"))
        lines = ["What is going on:"]
        for key, label in labels:
            value = (sit.get(key) or "").strip()
            if value:
                lines.append("- %s: %s" % (label, value))
        for key, label in (("open_questions", "Open questions"),
                           ("commitments",
                            "Things I said I will do")):
            items = sit.get(key) or []
            if items:
                lines.append("- %s: %s" % (label, "; ".join(items)))
        return "\n".join(lines) if len(lines) > 1 else ""
    except Exception:
        return ""


def _norm_item(item):
    """One open item, whitespace-normalised, for dedupe and
    removal compares. Never raises."""
    try:
        return " ".join(str(item or "").split()).strip().lower()
    except Exception:
        return ""


def _merge_open_items(current, additions):
    """Append new open items to the stored list, deduped
    (case-insensitive, on the normalised text), keeping the
    newest _SITUATION_LIST_MAX — the list is oldest-first,
    so the oldest drop off when it fills. Never raises."""
    try:
        out = [i for i in (current or []) if str(i or "").strip()]
        seen = {_norm_item(i) for i in out}
        for item in (additions or []):
            clean = " ".join(str(item or "").split()) \
                [:_SITUATION_ITEM_MAX]
            if not clean or _norm_item(clean) in seen:
                continue
            seen.add(_norm_item(clean))
            out.append(clean)
        return out[-_SITUATION_LIST_MAX:]
    except Exception:
        return [i for i in (current or []) if str(i or "").strip()]


def _drop_open_item(current, item):
    """The stored list without the one item matching the
    given text (normalised compare) — the answered or
    dropped question leaves the open list. Never raises."""
    try:
        drop = _norm_item(item)
        if not drop:
            return [i for i in (current or []) if str(i or "").strip()]
        return [i for i in (current or [])
                if str(i or "").strip()
                and _norm_item(i) != drop]
    except Exception:
        return [i for i in (current or []) if str(i or "").strip()]


_QUESTION_WORDS = (
    "what", "who", "where", "when", "why", "how", "which",
    "is", "are", "can", "could", "should", "would", "do",
    "does", "did", "will", "shall", "may", "might",
)
_COMMITMENT_RE = re.compile(
    r"\bi(?:'ll| will)\s+([^.!?;]+)", re.I)
_COMMITMENT_NOT_DOING = ("need", "have to", "have got to",
                        "need to")


def _is_question_shaped(text):
    """True when the turn is a question: it ends with "?" or
    opens with a question word. Never raises."""
    try:
        stripped = " ".join(str(text or "").split()).strip()
        if not stripped:
            return False
        if stripped.endswith("?"):
            return True
        first = stripped.split()[0].strip("\"'(").lower() \
            if stripped.split() else ""
        return first in _QUESTION_WORDS
    except Exception:
        return False


def _derive_open_items(text, reply):
    """The open items a turn itself carries, derived purely
    from its own words — no inference, never raises. Returns
    (open_questions, commitments), each 0 or 1 items:
    - a commitment: Wren's reply says "I will ..." / "I'll
      ..." — the clause is the thing Wren said it will do.
      "I'll need ..." / "I'll have to ..." is a need, not a
      doing, and is skipped.
    - an open question Wren asked: the reply is itself one
      short question — it stays open until the owner answers.
    - an unanswered question: the owner asked a question and
      the reply declines it ("I don't know ...") — the
      question stays open. Only when the turn itself is
      question-shaped, so a declined command ("look up the
      weather" + "I don't know") adds nothing.
    A plain turn carries none of these, so it adds nothing —
    the judgment fields a hand-written update set are never
    disturbed by an unrelated turn."""
    try:
        questions = []
        commitments = []
        reply_clean = " ".join(str(reply or "").split()).strip()
        text_clean = " ".join(str(text or "").split()).strip()
        if reply_clean:
            m = _COMMITMENT_RE.search(reply_clean)
            if m:
                clause = m.group(1).strip()
                low = clause.lower()
                if clause and not any(
                        low.startswith(w)
                        for w in _COMMITMENT_NOT_DOING):
                    commitments.append(
                        clause[:_SITUATION_ITEM_MAX])
            if reply_clean.endswith("?") \
                    and len(reply_clean) <= _SITUATION_ITEM_MAX:
                questions.append(reply_clean)
            elif reply_clean.lower().startswith("i don't know") \
                    and _is_question_shaped(text_clean):
                questions.append(text_clean[:_SITUATION_ITEM_MAX])
        return questions, commitments
    except Exception:
        return [], []


def record_action(text, reply=None, base=None, path=None):
    """Remember a turn a door acted on, so "do it again"
    can re-run it. The recorded text is the turn as it ran
    (after correction/alias rewrites). The situation record
    is refreshed in the same write: what this turn was about,
    what just happened — and the open items the turn itself
    carries (a question Wren asked, a question the reply
    declined, a thing the reply said Wren will do), derived
    from the turn's own words. Never raises."""
    try:
        if not (text or "").strip():
            return False
        state = load_state(base=base, path=path)
        state["last_action"] = {"text": (text or "").strip(),
                                "reply": reply or ""}
        sit = _clean_situation(state.get("situation"))
        # A message-store turn ("Tell Violet that dinner is
        # at 7.") must NEVER land in "what" with its words:
        # "what" rides in every later prompt, so the next
        # person to arrive would read someone else's message
        # in "What is going on:". The redacted form names the
        # recipient only ("Left a message for Violet.").
        _what = " ".join((text or "").split()) \
            [:_SITUATION_SCALAR_MAX]
        try:
            from tools import message_delivery as _mdmod
            _redacted = _mdmod.redacted_situation_text(text)
            if _redacted:
                _what = _redacted
        except Exception:
            pass
        sit["what"] = _what
        if (reply or "").strip():
            sit["just_happened"] = " ".join(
                str(reply).split())[:_SITUATION_SCALAR_MAX]
        questions, commitments = _derive_open_items(text, reply)
        if questions:
            sit["open_questions"] = _merge_open_items(
                sit.get("open_questions") or [], questions)
        if commitments:
            sit["commitments"] = _merge_open_items(
                sit.get("commitments") or [], commitments)
        state["situation"] = sit
        return save_state(state, base=base, path=path)
    except Exception:
        return False


def record_talk_turn(text, reply, base=None, path=None):
    """Record a completed plain talk turn in the situation model —
    the brain-turn half of record_action. Door-handled turns and
    do-channel actions already record themselves (record_action /
    _observe_step); a plain brain turn recorded nothing, so the
    situation's "what" went stale after any brain turn — and a
    "what did I just ask" question then answered the last DOOR
    turn instead of the last turn (Phase 2, p3-07). A turn already
    recorded (its text is the current "what") is left alone, so
    an observe line is never overwritten with the talk reply.
    Only a real reply records — a failed generation leaves the
    last completed turn standing. Never raises."""
    try:
        if not (text or "").strip() or not (reply or "").strip():
            return False
        state = load_state(base=base, path=path)
        sit = _clean_situation(state.get("situation"))
        current = " ".join((text or "").split())[:_SITUATION_SCALAR_MAX]
        if current and current == (sit.get("what") or ""):
            return False
        return record_action(text, reply, base=base, path=path)
    except Exception:
        return False


def last_action(base=None, path=None):
    """The last acted-on turn's text, or None. Never raises."""
    try:
        act = load_state(base=base, path=path).get("last_action")
        if isinstance(act, dict):
            return act.get("text") or None
        return None
    except Exception:
        return None


def record_options(options, base=None, path=None):
    """Remember a pair/list of alternatives: a list of
    {label, command}. "the other one" runs the member that
    is not the last chosen one. Never raises."""
    try:
        opts = [{"label": str(o.get("label") or ""),
                 "command": str(o.get("command") or "")}
                for o in (options or [])
                if isinstance(o, dict) and o.get("command")]
        if not opts:
            return False
        state = load_state(base=base, path=path)
        state["last_options"] = opts
        return save_state(state, base=base, path=path)
    except Exception:
        return False


def last_options(base=None, path=None):
    """The last recorded alternatives, or []. Never raises."""
    try:
        opts = load_state(base=base, path=path).get("last_options")
        return [o for o in (opts or []) if isinstance(o, dict)
                and o.get("command")]
    except Exception:
        return []


def set_pending(kind, question, canonical, heard="",
                base=None, path=None):
    """Ask one confirming question; the next turn answers
    it. Only one pending question exists at a time — a new
    one replaces the old. The situation record names what is
    expected next from the owner in the same write, and the
    question joins the open-questions list (it stays open
    until the owner answers it — take_pending drops it
    again). Never raises."""
    try:
        state = load_state(base=base, path=path)
        state["pending"] = {"kind": kind or "",
                            "question": question or "",
                            "canonical": canonical or "",
                            "heard": heard or ""}
        sit = _clean_situation(state.get("situation"))
        sit["expected_next"] = (
            "Waiting for the owner to answer: %s"
            % " ".join(str(question or "").split())
            [:_SITUATION_SCALAR_MAX]) if (question or "").strip() \
            else ""
        if (question or "").strip():
            sit["open_questions"] = _merge_open_items(
                sit.get("open_questions") or [],
                [" ".join(str(question).split())
                 [:_SITUATION_ITEM_MAX]])
        state["situation"] = sit
        return save_state(state, base=base, path=path)
    except Exception:
        return False


def pending(base=None, path=None):
    """The outstanding question dict, or None. Never raises."""
    try:
        p = load_state(base=base, path=path).get("pending")
        return p if isinstance(p, dict) and p.get("canonical") \
            else None
    except Exception:
        return None


def take_pending(base=None, path=None):
    """Take the outstanding question and clear it, or None
    when there is none. The situation's expected-next is
    cleared in the same write — the wait is over — and the
    answered question leaves the open-questions list.
    Never raises."""
    try:
        state = load_state(base=base, path=path)
        p = state.get("pending")
        state["pending"] = None
        sit = _clean_situation(state.get("situation"))
        sit["expected_next"] = ""
        if isinstance(p, dict) and (p.get("question") or "").strip():
            sit["open_questions"] = _drop_open_item(
                sit.get("open_questions") or [], p["question"])
        state["situation"] = sit
        save_state(state, base=base, path=path)
        return p if isinstance(p, dict) and p.get("canonical") \
            else None
    except Exception:
        return None


def clear_pending(base=None, path=None):
    """Drop the outstanding question without answering it.
    The situation's expected-next is cleared in the same
    write — and the dropped question leaves the
    open-questions list, since Wren is no longer waiting
    on it. Never raises."""
    try:
        state = load_state(base=base, path=path)
        p = state.get("pending")
        state["pending"] = None
        sit = _clean_situation(state.get("situation"))
        sit["expected_next"] = ""
        if isinstance(p, dict) and (p.get("question") or "").strip():
            sit["open_questions"] = _drop_open_item(
                sit.get("open_questions") or [], p["question"])
        state["situation"] = sit
        return save_state(state, base=base, path=path)
    except Exception:
        return False


# Follow-on words (Nov 15): "do it again" is a STATE
# operation, not a language problem — re-execute the last
# action from the stored record. "that one" is the last
# action; "the other one" is the other member of the last
# recorded pair/list. A bare "it" or "that" is a follow-on
# too, when there is a last action to point at.
_REPEAT_PHRASES = (
    "do it again", "do that again", "do that", "again",
    "once more", "one more time", "repeat that",
    "do it one more time", "and again", "do it",
    "that one", "that", "it",
)
_THAT_ONE_RE = re.compile(
    r"^(?:open|launch|start|do|use|play|show|read)\s+"
    r"(that one|the other one)\s*$", re.I)
_OTHER_ONE_ONLY_RE = re.compile(
    r"^(the other one|the other)\s*$", re.I)
_NO_THE_X_ONE_RE = re.compile(
    r"^no,?\s+the\s+(.+?)\s+one\s*$", re.I)
_REPAIR_VERBS = (
    re.compile(r"^(open|launch|start)\b", re.I),
    re.compile(r"^(look up|search(?: the web)? for|google)\b",
               re.I),
)


def resolve_follow_on(text, base=None, path=None):
    """Rewrite a follow-on turn into the standalone command
    it means, or None when the turn is not a follow-on (or
    there is nothing to follow on from). The rewrite runs
    through the ordinary doors, so it acts exactly like the
    original command. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        low = stripped.lower()
        # A negation attached to the repeat refuses it
        # ("don't do it again", "never do that again").
        # A leading "no," is a clause separator, not a
        # refusal ("no, do it again" still repeats — the
        # "no" answers whatever came before).
        if low.startswith(("don't ", "dont ", "do not ",
                           "never ", "not ", "can't ", "cant ",
                           "cannot ")):
            return None
        last = last_action(base=base, path=path)
        if low in _REPEAT_PHRASES:
            return last
        m = _THAT_ONE_RE.match(stripped)
        if m:
            if m.group(1).lower() == "the other one":
                return _other_option(base=base, path=path)
            return last
        if _OTHER_ONE_ONLY_RE.match(stripped):
            return _other_option(base=base, path=path)
        m = _NO_THE_X_ONE_RE.match(stripped)
        if m and last:
            slot = m.group(1).strip()
            for pat in _REPAIR_VERBS:
                vm = pat.match(last)
                if vm:
                    return vm.group(1) + " " + slot
        return None
    except Exception:
        return None


def _other_option(base=None, path=None):
    """The recorded alternative that is NOT the last action,
    or None when there is no pair to choose from. Never
    raises."""
    try:
        opts = last_options(base=base, path=path)
        last = last_action(base=base, path=path)
        others = [o["command"] for o in opts
                  if o.get("command") and o["command"] != last]
        if len(others) == 1:
            return others[0]
        return None
    except Exception:
        return None
