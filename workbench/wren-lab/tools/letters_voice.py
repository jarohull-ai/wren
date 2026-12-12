"""Voice offer + walkthrough for Wren's Open Questions letters.

Bunny (Nov 13 ~04:53): when Wren has waiting letters and she is
using Wren by voice, Wren should speak up and offer, in plain
words, to talk through them now or leave them on the tab — and
then, if she says talk about them now, read the waiting letters
to her one by one out loud and take her spoken answers as replies.

Shape, exactly as ordered:

- The offer is spoken ONCE per batch of waiting letters. A new
  letter arriving after an offer re-arms it; the same batch is
  never offered twice. The record lives in
  self/letters_voice.json: the names of the letters already
  offered. A waiting letter whose name is not in that record
  is a new batch.
- Voice gate: the offer speaks only through the GUI's _speak
  gate (Voice switch on, or eyes-free effective). Master OFF
  or Master OFF stops it entirely. There are no quiet
  hours (Bunny, Nov 13 ~23:11): the offer speaks whenever a
  voice session is going. The offer never wakes a quiet room.
- The answer ("talk about it now" vs "check the tab" vs
  anything else) is handled through the normal chat-turn path
  (gui/app.py _send_chat), not a new listener. An explicit
  "talk" starts the walkthrough; an explicit "later" closes
  the offer with one short confirmation; anything else is
  treated as "later" and the turn runs normally — never a
  nag, never a loop.
- Walkthrough order: oldest waiting letter first. Each letter
  is read aloud, then her spoken reply for it is taken (or
  "skip" to move on, "stop" to leave the rest for later). A
  question about the letter being read ("wait, what does that
  mean?") is ANSWERED, never filed: it falls through to the
  normal chat turn, the walkthrough stays on the same letter,
  and after the answer Wren says once, briefly, that she is
  still on that one. The question rule is the "?" at the end
  of the turn — no "?" means a reply, even when the words
  carry "what". Each reply is filed through the SAME path as
  a typed reply on the letters page (tools/letters.py
  submit_owner_reply — source "owner"). The letters
  themselves stay on the letters page — only the offer and
  the walkthrough happen in chat/voice.
- No new switches. No changes to the letters format, statuses,
  or the Noor-channel gate. The GUI owns the speaking and the
  turn interception; this module is pure logic + the offered
  record, so it can be tested with fake letters and fake
  switches. Never raises.
"""

import json
import re
from pathlib import Path

from tools import letters as let
from tools import safe_io
from tools.switches import eyes_free_active

BASE = Path(__file__).resolve().parent.parent

STATE_FILE = "letters_voice.json"

OFFER_TEXT = (
    "I have some things I put in the Wren's Open Questions tab. "
    "You can check it there, or we can talk about them now — "
    "which way would you prefer to handle it?")

LATER_TEXT = (
    "No problem — they're on the Open Questions tab whenever "
    "you want them.")

WALKTHROUGH_INTRO = (
    "Let's talk about them — oldest first. Say your reply for "
    "each one, or say skip to move on, or stop to leave the "
    "rest for later.")

WALKTHROUGH_DONE = "That's all of them — nothing waiting now."

WALKTHROUGH_STOPPED = (
    "Stopped — the rest stay on the Open Questions page for later.")

WALKTHROUGH_STILL_HERE = (
    "Still on this one — say your reply, or skip, or stop.")

WALKTHROUGH_EMPTY = (
    "Nothing waiting now — the Open Questions page is clear.")


def _root(base=None):
    return Path(base) if base else BASE


def _state_path(base=None):
    return _root(base) / "self" / STATE_FILE


def _load_state(base=None):
    """The offered record, or a blank one. Never raises."""
    try:
        data = json.loads(_state_path(base).read_text(
            encoding="utf-8"))
    except Exception:
        return {"offered": []}
    if not isinstance(data, dict):
        return {"offered": []}
    offered = data.get("offered") or []
    if not isinstance(offered, list):
        return {"offered": []}
    return {"offered": [str(n) for n in offered]}


def _save_state(state, base=None):
    """Write the offered record, atomically. Never raises."""
    try:
        path = _state_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write_json(path, state)
    except Exception:
        pass


def waiting_letters(base=None):
    """Waiting outbox letters, oldest first: each {"name",
    "date", "text"}. The conversation view already sorts
    oldest first. Never raises."""
    try:
        messages = let.conversation(base)
    except Exception:
        return []
    out = []
    for m in messages:
        if m.get("from") == "Wren" and m.get("state") == "waiting":
            out.append({"name": m.get("name"),
                        "date": m.get("date"),
                        "text": m.get("text") or ""})
    return out


def offered_names(base=None):
    """The names of letters already offered. Never raises."""
    return list(_load_state(base)["offered"])


def mark_offered(base=None, names=()):
    """Record these letters as offered, and forget any offered
    name whose letter no longer sits in the outbox (answered
    letters never come back, so the record stays small).
    Returns the saved state. Never raises."""
    state = _load_state(base)
    offered = set(state["offered"])
    offered.update(str(n) for n in (names or ()) if n)
    try:
        keep = set(let.letter_status(base).get("outbox") or [])
    except Exception:
        keep = None
    if keep is not None:
        offered &= keep
    state["offered"] = sorted(offered)
    _save_state(state, base)
    return state


def unoffered_waiting(base=None):
    """Waiting letters that have never been offered — the new
    batch, if any. Never raises."""
    offered = set(_load_state(base)["offered"])
    return [w for w in waiting_letters(base)
            if w.get("name") not in offered]


def offer_allowed(switches, hour=None, in_active_session=False):
    """May the offer be spoken at all? Returns (ok, reason) —
    reason is plain words when not ok. Master OFF kills it
    entirely. Voice must be on (or eyes-free
    effective) — the offer is a voice thing, never a typed
    thing. NO quiet hours (Bunny, Nov 13 ~23:11 — the fixed
    22:00-07:00 window is gone everywhere; the owner tells
    Wren, and Wren decides for itself from live context).
    ``hour`` is accepted and ignored (kept so older callers
    still work). This is NOT the think-and-speak gate: the
    offer does not need the proactive switch on, only a voice
    session to speak into."""
    s = switches or {}
    if s.get("master") is False:
        return False, "Master switch is OFF — turn it on in the Switches tab to use it."
    if not s.get("voice") and not eyes_free_active(s):
        return False, "Voice is off"
    return True, ""


# -- Classifying what she says -------------------------------------
#
# Phrases match as substrings (a whole phrase cannot hide inside
# another word); single words match as whole words only — "yes"
# must not fire inside "yesterday", "now" must not fire inside
# "know", "ok" must not fire inside "smoke". Later markers win
# over talk markers: a mixed answer ("talk about it later") is
# unclear, and unclear is "later", never a nag and never a loop.

_TALK_PHRASES = (
    "talk about it", "talk about them", "talk about those",
    "talk about", "let's talk", "lets talk", "talk now",
    "go through them", "go through it", "go through",
    "read them to me", "read them", "read it", "tell me",
    "let's do it", "lets do it", "do that",
)
_TALK_WORDS = {"yes", "yeah", "sure", "okay", "ok", "please",
               "talk", "now"}
_LATER_PHRASES = (
    "check the tab", "check it", "look at the tab",
    "i'll check", "i will check", "not now", "leave it",
    "leave them", "another time", "in a bit", "not yet",
)
_LATER_WORDS = {"later", "no", "nope"}
_SKIP_PHRASES = ("skip this one", "skip this", "move on",
                 "pass on this")
_SKIP_WORDS = {"skip", "next", "pass"}
_STOP_PHRASES = (
    "that's enough", "thats enough", "leave the rest",
    "leave it", "not now", "that's all", "thats all",
    "no more", "stop here", "that's it", "thats it",
)
_STOP_WORDS = {"stop", "enough", "later"}


def _norm(text):
    """Lowercased, punctuation stripped, single spaces — the
    one normal form every classifier below reads."""
    lowered = (text or "").lower()
    lowered = re.sub(r"[^a-z0-9' ]", " ", lowered)
    return " ".join(lowered.split())


def _has_phrase(normed, phrases):
    return any(p in normed for p in phrases)


def _has_word(normed, words):
    return bool(set(normed.split()) & set(words))


def classify_offer_answer(text):
    """Her answer to the spoken offer: "talk" (start the
    walkthrough), "later" (leave them on the tab), or
    "unclear" (no marker either way — the caller treats it
    as "later": the offer is gone, never a nag, never a loop,
    but the turn itself still runs normally instead of being
    consumed). A bare "yes" is "talk": the offer just proposed
    talking about them now, and yes is agreement with that.
    Never raises."""
    try:
        normed = _norm(text)
        if not normed:
            return "unclear"
        if (_has_phrase(normed, _LATER_PHRASES)
                or _has_word(normed, _LATER_WORDS)):
            return "later"
        if (_has_phrase(normed, _TALK_PHRASES)
                or _has_word(normed, _TALK_WORDS)):
            return "talk"
        return "unclear"
    except Exception:
        return "unclear"


def classify_walkthrough_turn(text):
    """Her turn during the walkthrough: "question" (she asks
    about the letter being read — answered, never filed),
    "skip" (move on), "stop" (leave the rest for later), or
    "reply" (file this as her answer for the letter being
    read). A question is a turn that ends with "?" (trailing
    spaces stripped first) — that one mark is the rule, so
    "What?" counts and "I don't know what to say" and "What
    a day" do not: they carry no "?" and stay replies. The
    question check runs first: "should I skip this?" and a
    bare "skip?" are questions, not commands — an uncertain
    command is answered, never obeyed blindly. Never
    raises."""
    try:
        if (text or "").strip().endswith("?"):
            return "question"
        normed = _norm(text)
        if not normed:
            return "reply"
        if (_has_phrase(normed, _SKIP_PHRASES)
                or _has_word(normed, _SKIP_WORDS)):
            return "skip"
        if (_has_phrase(normed, _STOP_PHRASES)
                or _has_word(normed, _STOP_WORDS)):
            return "stop"
        return "reply"
    except Exception:
        return "reply"


# -- Speaking a letter --------------------------------------------

def speakable_letter_text(text):
    """The letter body as plain spoken words: the markdown
    title and the routing header are dropped, section headers
    become spoken lead-ins, bullets and numbered questions
    become plain sentences. The words themselves are never
    changed — only the markdown around them. Never raises."""
    try:
        out = []
        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("# "):
                continue
            if line.startswith("To: ") or line.startswith("From: "):
                continue
            if line.startswith("## "):
                out.append(line[3:].strip() + ":")
                continue
            if line.startswith("- "):
                out.append(line[2:].strip())
                continue
            line = re.sub(r"^\d+\.\s*", "", line)
            out.append(line)
        return " ".join(out)
    except Exception:
        return (text or "").strip()


def walkthrough_lead(index, total):
    """The spoken lead-in for one letter in the walkthrough:
    "Here's the first one." then "Next one — 2 of 3." and so
    on. Never raises."""
    try:
        if index <= 0:
            return "Here's the first one."
        return "Next one — %d of %d." % (index + 1, total)
    except Exception:
        return "Next one."
