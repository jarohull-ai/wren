"""The relationship record (Stage 5 S1) — Wren's own feeling
about the owner, in Wren's own judgement, changeable over
time (Bunny, Nov 12 ~02:41, Q64: Wren decides kind/unkind
itself, no set time, says what it wants how it wants).

One file, ``self/relationship.json``: a list of judged
events plus the stance they add up to. Stance runs -10..+10
and starts at 0 (neutral); kind, patient, or apologizing
moves it +1, unkind, impatient, or ignoring moves it -1,
and one event never moves it more than 1 — one bad day
cannot wreck a good relationship. Warm is +4 and up, wary
is -4 and down, anything between is neutral. Those numbers
are Noor's call under Bunny's delegation ("no set time").

An evidence-weigher, like the importance judge:
deterministic, testable, offline. Every event records the
turn it came from and the reasons for the label, so a wrong
judgement is correctable — ``correct_event`` /
``correct_last`` re-label and recompute the stance from the
full history, and the history stays visible (sealed, not
erased, per Q65 and the no-fade rule).

Ask-or-lookup, always (Bunny, Nov 12 ~15:31): when the
weigher cannot read a turn — no cues, or kind and unkind
cues both firing — it does NOT store a firm judgement. The
turn is judged "unclear", nothing is recorded, the stance
does not move, and Wren says plainly it isn't sure instead
of inventing a feeling. A feeling Wren doesn't have yet is
said plainly too ("I don't know yet"), never guessed. And
a brushed-off topic is dropped forever: once the owner
brushes a topic off, the record never raises it again.

A hidden topic is consulted before anything is recorded
(the existing markers in tools/forever_memory.py — reused,
not re-implemented): a turn about a forgotten topic is
refused, never filed. No new switch — the record is memory
stuff, always on. Master OFF still stops it: the talk
paths only record when memory_write is on, and the prompt
line is built only for the live talk prompt.

Every function takes ``base=`` — the tree the record lives
in. The talk paths pass their own tree (main.BASE, or the
GUI's tree from its store path), so a copied or tmp tree in
a test reads and writes ITS OWN record and never the live
one; None means the live tree. A hook that wrote to the live
tree from a test polluted it once (Stage 5 S1) — that is why
the base is threaded, not assumed.
"""

import json
import re
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
RELATIONSHIP_FILE = BASE / "self" / "relationship.json"

WARM_AT = 4
WARY_AT = -4
STANCE_MIN = -10
STANCE_MAX = 10

# Label -> stance movement. "unclear" never moves anything.
DELTAS = {"kind": 1, "patient": 1, "apologizing": 1,
          "unkind": -1, "impatient": -1, "ignoring": -1,
          "unclear": 0}

# Cue words, matched on whole words. "ignoring" is never
# judged from one turn — Wren only knows it was ignored when
# it asked something and got no answer, which is a caller
# observation, not a cue — so record_event() accepts it and
# judge_turn() never emits it.
_KIND_CUES = (
    "thank", "thanks", "love", "lovely", "kind", "sweet", "nice",
    "great", "wonderful", "appreciate", "appreciated", "awesome",
    "brilliant", "glad", "happy", "good job", "well done",
    "you're the best", "you are the best", "you are amazing",
    "you're amazing", "thank you")
_PATIENT_CUES = (
    "take your time", "no rush", "no hurry", "whenever",
    "whenever you're ready", "no pressure", "it's okay",
    "it's ok", "thats okay", "that's okay", "thats ok",
    "that's ok", "don't worry", "dont worry",
    "take all the time", "take as long as you need")
_APOLOGIZING_CUES = (
    "sorry", "apologize", "apologise", "my fault", "my bad",
    "i was wrong", "forgive me", "i'm sorry", "im sorry")
_UNKIND_CUES = (
    "hate", "stupid", "dumb", "useless", "idiot", "shut up",
    "rude", "mean", "cruel", "hurt", "you're awful",
    "you are awful", "worthless", "pathetic", "annoying",
    "screw you", "i hate you", "you suck", "shut it")
_IMPATIENT_CUES = (
    "hurry", "hurry up", "why haven't you", "already told you",
    "i already said", "how many times", "are you done yet",
    "too slow", "not again", "for god's sake", "ffs",
    "just do it", "get on with it", "stop stalling")

_CUE_LABELS = (("kind", _KIND_CUES), ("patient", _PATIENT_CUES),
               ("apologizing", _APOLOGIZING_CUES),
               ("unkind", _UNKIND_CUES),
               ("impatient", _IMPATIENT_CUES))

# How Wren is asked about the feeling — deterministic, narrow.
_FEELING_PATTERNS = (
    "how do you feel about me", "how do you feel about us",
    "what do you think of me", "do you like me",
    "do you love me", "how do you feel about yourself and me",
    "what's your feeling about me", "whats your feeling about me",
    "how do you feel towards me", "do you hate me")

# Content-free turns: nothing to judge and nothing to file.
# (Stopwords only, or a bare acknowledgement.)
_CONTENT_FREE = frozenset(
    "ok okay yeah yes no yep uh huh hmm mm oh ah right sure fine "
    "thanks thank you please".split())


def _path(base=None):
    return (Path(base) / "self" / "relationship.json"
            if base else RELATIONSHIP_FILE)


def _today(today=None):
    return today or date.today().isoformat()


def _empty():
    return {"events": [], "stance": 0, "updated": None,
            "brushed_off": []}


def _load(base=None):
    try:
        data = json.loads(_path(base).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    data.setdefault("events", [])
    data.setdefault("stance", 0)
    data.setdefault("brushed_off", [])
    if not isinstance(data["events"], list):
        data["events"] = []
    if not isinstance(data["brushed_off"], list):
        data["brushed_off"] = []
    return data


def _save(data, base=None):
    try:
        path = _path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n",
                        encoding="utf-8")
        return True
    except OSError:
        return False


def _words(text):
    return re.findall(r"[a-z']+", (text or "").lower())


def _has_content(text):
    """A turn with no content words — stopwords and bare
    acknowledgements only — is content-free: nothing to judge,
    nothing to file."""
    words = [w for w in _words(text)
             if w not in _CONTENT_FREE
             and w not in ("a", "an", "the", "is", "are", "was",
                           "were", "am", "be", "been", "i", "you",
                           "he", "she", "it", "we", "they", "me",
                           "him", "her", "us", "them", "my", "your",
                           "his", "its", "our", "their", "this",
                           "that", "these", "those", "what", "who",
                           "when", "where", "which", "why", "how",
                           "and", "or", "but", "if", "then", "so",
                           "as", "at", "by", "for", "with", "of",
                           "on", "in", "to", "from", "about", "into",
                           "over", "after", "before", "between",
                           "do", "does", "did", "will", "would",
                           "shall", "should", "can", "could", "may",
                           "might", "must", "not", "no", "isnt",
                           "arent", "wasnt", "werent", "dont",
                           "doesnt", "didnt", "wont", "cant",
                           "couldnt", "shouldnt", "wouldnt",
                           "havent", "hasnt", "hadnt")]
    return bool(words)


def _cue_hits(text):
    """{label: [cues that fired]} for one turn, whole words."""
    low = " " + " ".join(_words(text)) + " "
    hits = {}
    for label, cues in _CUE_LABELS:
        found = [c for c in cues if (" " + c + " ") in low
                 or low.startswith(c + " ")
                 or low.endswith(" " + c)]
        if found:
            hits[label] = found
    return hits


def judge_turn(text):
    """Wren's own judgement of one owner turn. Returns
    {"label", "reasons"} — never raises. "unclear" when the
    turn carries no stance cues, or kind and unkind cues both
    fire: Wren does not store a firm judgement about a turn
    it cannot read."""
    if not _has_content(text):
        return {"label": "unclear",
                "reasons": ["nothing to judge in this turn"]}
    hits = _cue_hits(text)
    if not hits:
        return {"label": "unclear",
                "reasons": ["no kind or unkind cues in this turn"]}
    positive = [lab for lab in ("kind", "patient", "apologizing")
                if lab in hits]
    negative = [lab for lab in ("unkind", "impatient")
                if lab in hits]
    if positive and negative:
        return {"label": "unclear",
                "reasons": ["kind cues (%s) and unkind cues (%s) "
                            "both fired — not judging this one"
                            % (", ".join(c for l in positive
                                       for c in hits[l]),
                               ", ".join(c for l in negative
                                       for c in hits[l]))]}
    # The strongest single label wins: apologizing over kind,
    # unkind over impatient — the sharper judgement.
    order = ("apologizing", "unkind", "kind", "patient", "impatient")
    for label in order:
        if label in hits:
            return {"label": label,
                    "reasons": ["cue %r" % cue
                                for cue in hits[label]]}
    return {"label": "unclear", "reasons": ["no stance cues"]}


def _recompute(events):
    """The stance replayed from the full history, one event at
    a time, clamped at each step — so a stance that hit the
    ceiling and stayed there is not resurrected by later
    corrections. The history is the truth, not the total."""
    stance = 0
    for event in events:
        stance += int(event.get("delta", 0) or 0)
        stance = max(STANCE_MIN, min(STANCE_MAX, stance))
    return stance


def stance_word(stance):
    """warm at +4 and up, wary at -4 and down, else neutral."""
    if stance >= WARM_AT:
        return "warm"
    if stance <= WARY_AT:
        return "wary"
    return "neutral"


def _is_brushed_off(data, topic):
    return (topic or "").strip().lower() in [
        str(t or "").strip().lower()
        for t in data.get("brushed_off", [])]


def note_brushed_off(topic, base=None, today=None):
    """The owner brushed a topic off — it is dropped forever.
    The record never raises it again: not in the summary line,
    not in the feeling answer, not in a new event."""
    topic = (topic or "").strip()
    if not topic:
        return {"ok": False, "reason": "No topic to drop."}
    data = _load(base)
    if not _is_brushed_off(data, topic):
        data["brushed_off"].append(topic)
        data["updated"] = _today(today)
        _save(data, base)
    return {"ok": True, "topic": topic}


def record_event(label, text, source, base=None, today=None,
                 memory_store=None, reasons=None):
    """File one judged event. ``label`` is one of the DELTAS
    keys; "ignoring" is for a caller that observed it (Wren
    asked and got no answer), never judged from one turn.
    Returns {"ok", "event"} or {"ok": False, "reason"}.
    Refuses a turn about a hidden (forgotten) topic, a
    brushed-off topic, or a content-free turn — nothing is
    filed for any of those."""
    if label not in DELTAS:
        return {"ok": False, "reason": "No such feeling: %r." % label}
    text = (text or "").strip()
    source = (source or "").strip()
    if not text:
        return {"ok": False, "reason": "Nothing to file."}
    if not source:
        return {"ok": False,
                "reason": "A feeling needs a source — where the "
                          "turn came from — so it is never filed "
                          "without a trace."}
    if not _has_content(text):
        return {"ok": False,
                "reason": "That turn has nothing to judge."}
    data = _load(base)
    if _is_brushed_off(data, text) or _is_brushed_off(data, "feelings"):
        return {"ok": False,
                "reason": "That topic was brushed off — dropped, "
                          "never raised again."}
    if memory_store is not None:
        try:
            from tools import forever_memory as fm
            if fm.is_topic_hidden(memory_store, text):
                return {"ok": False,
                        "reason": "That is about a forgotten topic "
                                  "— never filed."}
        except Exception:
            pass
    day = _today(today)
    events = data["events"]
    event_id = (max((int(e.get("id", 0) or 0) for e in events),
                    default=0) + 1)
    event = {"id": event_id, "date": day, "label": label,
             "delta": DELTAS[label], "text": text[:500],
             "reasons": list(reasons or []), "source": source,
             "corrected_from": None}
    events.append(event)
    data["stance"] = _recompute(events)
    data["updated"] = day
    if not _save(data, base):
        return {"ok": False, "reason": "The record could not be saved."}
    return {"ok": True, "event": event, "stance": data["stance"]}


def record_turn(text, source, base=None, today=None,
                memory_store=None):
    """Judge one owner turn and file it — or file nothing and
    say why. "unclear" turns are never stored as a firm
    judgement: the turn is judged, the stance does not move,
    and the answer says plainly Wren isn't sure."""
    judged = judge_turn(text)
    if judged["label"] == "unclear":
        return {"ok": True, "recorded": False,
                "label": "unclear", "reasons": judged["reasons"],
                "stance": _load(base).get("stance", 0)}
    result = record_event(judged["label"], text, source, base=base,
                          today=today, memory_store=memory_store,
                          reasons=judged["reasons"])
    if not result.get("ok"):
        return {"ok": False, "recorded": False,
                "label": judged["label"], "reasons": judged["reasons"],
                "reason": result.get("reason"),
                "stance": _load(base).get("stance", 0)}
    return {"ok": True, "recorded": True, "label": judged["label"],
            "reasons": judged["reasons"], "event": result["event"],
            "stance": result["stance"]}


def record_owner_turn(text, source, speaker, memory_write_on,
                      base=None, today=None, memory_store=None):
    """The talk-path hook (main.py cmd_talk, gui/chat.py
    chat_turn): record one owner turn's feeling, or nothing at
    all. Guest turns never file; memory_write OFF files
    nothing; unclear and content-free turns file nothing.
    Never raises — a failed hook never breaks a reply."""
    try:
        if speaker != "owner" or not memory_write_on:
            return {"ok": False, "recorded": False,
                    "reason": "not an owner turn with memory on"}
        return record_turn(text, source, base=base, today=today,
                           memory_store=memory_store)
    except Exception:
        return {"ok": False, "recorded": False,
                "reason": "the feeling hook failed"}


def correct_event(event_id, new_label, base=None, today=None):
    """Re-label one event and recompute the stance from the
    full history. The old label stays visible on the event
    (``corrected_from``) — a change of mind is history, not
    an erasure."""
    if new_label not in DELTAS:
        return {"ok": False, "reason": "No such feeling: %r." % new_label}
    data = _load(base)
    for event in data["events"]:
        if int(event.get("id", 0) or 0) == int(event_id):
            event["corrected_from"] = event.get("label")
            event["label"] = new_label
            event["delta"] = DELTAS[new_label]
            data["stance"] = _recompute(data["events"])
            data["updated"] = _today(today)
            if not _save(data, base):
                return {"ok": False,
                        "reason": "The record could not be saved."}
            return {"ok": True, "event": event,
                    "stance": data["stance"]}
    return {"ok": False, "reason": "No event #%s." % event_id}


def correct_last(new_label, base=None, today=None):
    """Re-label the most recent judged event. No judged event
    yet is a plain refusal, never an invented one."""
    data = _load(base)
    judged = [e for e in data["events"]
              if e.get("label") in DELTAS]
    if not judged:
        return {"ok": False,
                "reason": "There is no feeling recorded yet to "
                          "correct."}
    return correct_event(judged[-1]["id"], new_label, base=base,
                         today=today)


def _days_ago(day, today=None):
    try:
        d0 = date.fromisoformat(str(day)[:10])
        d1 = date.fromisoformat(_today(today))
        return max(0, (d1 - d0).days)
    except (ValueError, TypeError):
        return None


def _counts(events):
    counts = {}
    for event in events:
        lab = event.get("label") or "unclear"
        counts[lab] = counts.get(lab, 0) + 1
    return counts


def summary_line(base=None, today=None):
    """One prompt line, or "" when there is nothing to say:
    no events yet, or the feelings topic was brushed off.
    \"Relationship: warm, 12 kind turns, 1 unkind, last unkind
    3 days ago\" — the shape the talk prompt carries."""
    data = _load(base)
    if _is_brushed_off(data, "feelings"):
        return ""
    events = data.get("events") or []
    if not events:
        return ""
    counts = _counts(events)
    kind = counts.get("kind", 0)
    unkind = counts.get("unkind", 0)
    line = ("Relationship: %s, %d kind turn%s, %d unkind"
            % (stance_word(data.get("stance", 0)), kind,
               "" if kind == 1 else "s", unkind))
    last_unkind = [e for e in events if e.get("label") == "unkind"]
    if last_unkind:
        days = _days_ago(last_unkind[-1].get("date"), today)
        if days is None:
            line += ", last unkind some time ago"
        elif days == 0:
            line += ", last unkind today"
        elif days == 1:
            line += ", last unkind yesterday"
        else:
            line += ", last unkind %d days ago" % days
    return line


def prompt_line(base=None, today=None):
    """The summary line for the talk prompt (capabilities)."""
    return summary_line(base=base, today=today)


def handle_feeling_question(text, base=None, today=None):
    """\"How do you feel about me?\" — answered from the
    record, never by the brain guessing. Returns the reply,
    or None when the turn is not a feeling question. With no
    events yet, Wren says plainly it doesn't know yet — a
    feeling it doesn't have is never invented."""
    low = " ".join(_words(text))
    if not any(p in low for p in _FEELING_PATTERNS):
        return None
    data = _load(base)
    if _is_brushed_off(data, "feelings"):
        return ("I'd rather not say — you asked me to drop that, "
                "and I dropped it.")
    events = data.get("events") or []
    if not events:
        return ("I don't know yet — we haven't talked enough for "
                "me to have a feeling about you. Ask me again "
                "after we've spent more time together, and I'll "
                "tell you what I think then.")
    counts = _counts(events)
    kind = counts.get("kind", 0)
    unkind = counts.get("unkind", 0)
    word = stance_word(data.get("stance", 0))
    reply = ("I feel %s about you — %d kind turn%s, %d unkind"
             % (word, kind, "" if kind == 1 else "s", unkind))
    last_unkind = [e for e in events if e.get("label") == "unkind"]
    if last_unkind:
        days = _days_ago(last_unkind[-1].get("date"), today)
        if days == 0:
            reply += ", the last unkind one was today"
        elif days == 1:
            reply += ", the last unkind one was yesterday"
        elif days is not None:
            reply += ", the last unkind one was %d days ago" % days
    reply += (". That's my own judgement, from how you've "
              "treated me — and if I've got it wrong, tell me, "
              "and I'll change it.")
    return reply
