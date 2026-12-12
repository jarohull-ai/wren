"""Shared proactive state for Wren PC (proactive chattiness rework,
Nov 13, 2026).

Plain-word commands, not switches: "talk more", "stay quiet for a
while", "that's enough". One small JSON file
(self/proactive_state.json) shared by the chat turn, the voice
loop, and the thinker tick, so all three agree about whether Wren
is chatty, quiet, or normal right now.

- talk_more: the owner said "talk more" — shorter think delays,
  more frequent release. Ends when the owner says "that's enough"
  (which quiets for a while instead).
- quiet_until: the owner said "stay quiet for a while" or "that's
  enough" — unprompted talk stops until then. Listening and
  remembering do NOT stop, and Wren still answers when spoken to.
  A snooze is not a shutdown: it never turns a mode off.
- pending_how_long: Wren asked "how long?" after "stay quiet for
  a while" and is waiting for the owner's answer.
- last_owner_activity_at / last_unprompted_at / last_scored_event_at:
  the response window (Nov 13 deep think §12.2) — after Wren speaks
  unprompted and gets no reply, it does not speak again until
  something NEW happens (she responds, or a new scored event
  arrives). No clock, no cap: events, not timers.

Bunny's decisions behind this file (Nov 13 ~21:53–23:41 CST):
no fixed anti-nagging timers, no quiet hours, no per-hour limits
of any kind — Wren decides the timing itself; "that's enough" is
gentle (quiet for a while, never off); the owner tells Wren, and
Wren decides for itself.

Stdlib only. Never raises — a missing or corrupt state file reads
as the default state, and a failed save leaves the in-memory
state in place.
"""

import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from tools import phrase_match as _pm

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
STATE_FILE = SELF_DIR / "proactive_state.json"
THINK_STATE_FILE = SELF_DIR / "think_state.json"

# "Stay quiet for a while" with no length given: a starting
# guess, not a limit — Wren decides, and the owner can always
# name a longer or shorter time.
DEFAULT_SNOOZE_SECONDS = 30 * 60

_TALK_MORE_PHRASES = (
    "talk more",
    "i want to talk more",
    "chat with me",
    "keep talking",
    "talk to me more",
    "be more chatty",
)

_STAY_QUIET_PHRASES = (
    "stay quiet for a while",
    "stay quiet",
    "be quiet",
    "be quiet for a bit",
    "be quiet for a while",
    "give me some quiet",
    "quiet for a while",
    "stay quiet for a bit",
)

_GENTLE_PHRASES = (
    "that's enough",
    "that is enough",
    "enough",
    "that's enough for now",
    "that is enough for now",
)

_UNTIL_RE = re.compile(
    r"until\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?",
    re.I)

# A command that starts with a refusal is not the command:
# "don't talk more" is the opposite of "talk more". The
# refusal is now checked per clause inside tools/phrase_match
# (a negation in the same clause before the phrase), so a
# later clause can still hold a command ("don't be so quiet,
# talk to me more").


def _blank_state():
    return {"talk_more": False,
            "quiet_until": None,
            "quiet_reason": "",
            "pending_how_long": False,
            "last_owner_activity_at": None,
            "last_unprompted_at": None,
            "last_scored_event_at": None,
            "last_wonder_opener": ""}


def state_path(base=None):
    """The state file path for a tree base (None = this tree)."""
    if base is None:
        return STATE_FILE
    return Path(base) / "self" / "proactive_state.json"


def load_state(path=None):
    """The state dict, with defaults for anything missing. A
    missing or corrupt file reads as the default state."""
    path = Path(path) if path else STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank_state()
    if not isinstance(data, dict):
        return _blank_state()
    out = _blank_state()
    for key, value in data.items():
        if key in out:
            out[key] = value
    return out


def save_state(state, path=None):
    """Atomic save. Returns False instead of raising."""
    path = Path(path) if path else STATE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _think_state_path(base=None):
    if base is None:
        return THINK_STATE_FILE
    return Path(base) / "self" / "think_state.json"


def note_owner_activity(now=None, path=None, base=None):
    """The owner did something (typed, spoke, answered): record
    it, in this state AND in the thinker's state file, so the
    thinker's pause rule and the response window see the same
    moment. Never raises."""
    now = now if now is not None else time.time()
    try:
        state = load_state(path)
        state["last_owner_activity_at"] = now
        save_state(state, path)
    except Exception:
        pass
    try:
        tpath = _think_state_path(base)
        data = json.loads(tpath.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
        data["last_owner_at"] = now
        tpath.parent.mkdir(parents=True, exist_ok=True)
        tmp = tpath.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(tpath)
    except Exception:
        pass
    return now


def note_unprompted_spoken(now=None, path=None):
    """Wren spoke unprompted (a thought released into chat, a
    natter spoken aloud). The response window starts here:
    nothing unprompted again until she responds or something
    new happens. Never raises."""
    now = now if now is not None else time.time()
    try:
        state = load_state(path)
        state["last_unprompted_at"] = now
        save_state(state, path)
    except Exception:
        pass
    return now


def note_scored_event(now=None, path=None):
    """A scored-worthy event arrived from the senses stream —
    something new for the response window to open on. Never
    raises."""
    now = now if now is not None else time.time()
    try:
        state = load_state(path)
        state["last_scored_event_at"] = now
        save_state(state, path)
    except Exception:
        pass
    return now


def is_quiet(now=None, path=None):
    """True while a snooze is running (unprompted talk off,
    listening and answering still on). An expired snooze
    reads as quiet over — no clock is kept past its end."""
    now = now if now is not None else time.time()
    try:
        until = load_state(path).get("quiet_until")
        if until is None:
            return False
        return now < float(until)
    except (TypeError, ValueError):
        return False


def quiet_until_text(now=None, path=None):
    """The snooze end as plain words ("until 21:30"), or ""
    when no snooze is running. Never raises."""
    try:
        until = load_state(path).get("quiet_until")
        if until is None:
            return ""
        return "until %s" % datetime.fromtimestamp(
            float(until)).strftime("%H:%M")
    except Exception:
        return ""


def set_talk_more(on, path=None):
    """Talk-more on or off. Turning it on also ends any
    snooze — the owner changed their mind. Never raises."""
    try:
        state = load_state(path)
        state["talk_more"] = bool(on)
        if on:
            state["quiet_until"] = None
            state["quiet_reason"] = ""
            state["pending_how_long"] = False
        save_state(state, path)
        return dict(state)
    except Exception:
        return _blank_state()


def set_quiet(until, reason="", path=None, now=None):
    """Snooze unprompted talk until an epoch time. Never raises."""
    try:
        state = load_state(path)
        state["quiet_until"] = float(until) if until is not None else None
        state["quiet_reason"] = str(reason or "")
        state["talk_more"] = False
        save_state(state, path)
        return dict(state)
    except Exception:
        return _blank_state()


def _named_duration_re():
    """Explicit lengths: a number of hours/minutes, "an hour",
    "half an hour", "until 9", "a few" (= 3), "a couple (of)"
    (= 2), "a little while" (= the default snooze), and the
    date words "tonight", "tomorrow", "tomorrow morning".
    Bare "a while" / "a bit" / "later" are NOT named — they
    are vague, and vague is what the "how long?" question is
    for."""
    return re.compile(
        r"(\d+\s*(?:hours?|hrs?|minutes?|mins?)"
        r"|\ban hour\b|\bhalf an hour\b"
        r"|\buntil\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?"
        r"|\ba few\s+(?:hours?|hrs?|minutes?|mins?)"
        r"|\bfew\s+(?:hours?|hrs?|minutes?|mins?)"
        r"|\ba couple(?:\s+of)?\s+(?:hours?|hrs?|minutes?|mins?)"
        r"|\bcouple(?:\s+of)?\s+(?:hours?|hrs?|minutes?|mins?)"
        r"|\btomorrow\s+morning\b|\btomorrow\b|\btonight\b"
        r"|\ba little while\b)", re.I)


def _has_named_duration(text):
    """True when the turn names a length Wren can count —
    "3 hours", "a few hours", "a couple minutes", "until 9",
    "a little while", "tonight", "tomorrow", "tomorrow
    morning". Bare "a while" / "a bit" / "later" are vague
    and return False. Never raises."""
    try:
        return bool(_named_duration_re().search(text or ""))
    except Exception:
        return False


def parse_duration(text, now=None, base=None):
    """A duration in plain words -> epoch seconds, or None.

    Understands "10 minutes", "2 hours", "an hour", "half an
    hour", "for 30 minutes", "until 9", "until 21:30", "until
    9pm", "a few hours" (= 3 hours), "a couple hours" (= 2),
    "a few minutes" (= 3), "a couple minutes" (= 2), "a
    little while" (the default snooze), and "a while" / "a
    bit" (the default snooze). Date words (Nov 14): "until
    tomorrow" is the start of tomorrow (midnight),
    "tomorrow morning" is 09:00 tomorrow, "tonight" is 18:00
    today — or midnight, when 18:00 has already passed
    (tonight is over, so the quiet runs to tomorrow). Bare
    "later" is vague and returns None — unless she has taught
    what "later" means ("later means 2 hours", stored by
    tools/preferences.py), in which case it returns now +
    that many minutes. The caller asks "how long?" instead of
    guessing. "Until" with no am/pm: an hour at or before now
    reads as this evening, later reads as this morning; a time
    already past moves 12 hours on. A duration that cannot be
    read returns None — never guessed.
    Never raises."""
    now = now if now is not None else time.time()
    t = (text or "").strip().lower()
    if not t:
        return None
    try:
        m = _UNTIL_RE.search(t)
        if m:
            hour = int(m.group(1))
            minute = int(m.group(2) or 0)
            ampm = (m.group(3) or "").lower()
            if ampm == "pm" and hour < 12:
                hour += 12
            elif ampm == "am" and hour == 12:
                hour = 0
            elif not ampm and 1 <= hour <= 11:
                # No am/pm: an hour at or before now is this
                # evening, a later hour is this morning.
                cur = datetime.fromtimestamp(now)
                if hour <= cur.hour:
                    hour += 12
            target = datetime.fromtimestamp(now).replace(
                hour=hour % 24, minute=minute, second=0,
                microsecond=0)
            if target.timestamp() <= now:
                target = target + timedelta(hours=12)
            return target.timestamp()
        # Date words (Nov 14): a named day beats a vague length.
        # "tomorrow" is the start of tomorrow (midnight),
        # "tomorrow morning" is 09:00, "tonight" is 18:00
        # today — or midnight, when 18:00 has already passed
        # (tonight is over, so the quiet runs to tomorrow).
        # Bare "later" is vague and returns None — the caller
        # asks "how long?" instead of guessing.
        if re.search(r"\btomorrow\s+morning\b", t):
            target = (datetime.fromtimestamp(now)
                      + timedelta(days=1)).replace(
                          hour=9, minute=0, second=0, microsecond=0)
            return target.timestamp()
        if re.search(r"\btomorrow\b", t):
            target = (datetime.fromtimestamp(now)
                      + timedelta(days=1)).replace(
                          hour=0, minute=0, second=0, microsecond=0)
            return target.timestamp()
        if re.search(r"\btonight\b", t):
            cur = datetime.fromtimestamp(now)
            target = cur.replace(hour=18, minute=0, second=0,
                                 microsecond=0)
            if target.timestamp() <= now:
                target = (cur + timedelta(days=1)).replace(
                    hour=0, minute=0, second=0, microsecond=0)
            return target.timestamp()
        if "half an hour" in t:
            return now + 30 * 60
        if "an hour" in t or re.search(r"\b1 hour\b", t):
            return now + 60 * 60
        # "a few" is 3 and "a couple" is 2, hours or minutes
        # ("a few hours", "a couple minutes", "few hours",
        # "couple of hours"). The number is read from the
        # words, never guessed. Specific lengths beat vague
        # ones: "a little while to quiet ... for a few hours"
        # is a few hours, not a little while.
        m = re.search(
            r"\b(?:a\s+)?few\s+"
            r"(hours?|hrs?|minutes?|mins?)\b", t)
        if m:
            unit = m.group(1)
            span = 3600 if unit.startswith(("hour", "hr")) else 60
            return now + 3 * span
        m = re.search(
            r"\b(?:a\s+)?couple(?:\s+of)?\s+"
            r"(hours?|hrs?|minutes?|mins?)\b", t)
        if m:
            unit = m.group(1)
            span = 3600 if unit.startswith(("hour", "hr")) else 60
            return now + 2 * span
        # A number of hours and/or minutes, anywhere in the
        # text ("10 minutes", "quiet for 10 minutes", "2 hours
        # and 30 minutes"). The old single regex had every
        # group optional, so it matched empty at position 0
        # and never reached the number.
        hours = 0
        minutes = 0
        m = re.search(r"(\d+)\s*(?:hours?|hrs?)", t)
        if m:
            hours = int(m.group(1))
        m = re.search(r"(\d+)\s*(?:minutes?|mins?)", t)
        if m:
            minutes = int(m.group(1))
        if hours or minutes:
            return now + hours * 3600 + minutes * 60
        if "a little while" in t:
            return now + DEFAULT_SNOOZE_SECONDS
        if "a while" in t or "a bit" in t:
            return now + DEFAULT_SNOOZE_SECONDS
        # "later", when she has taught what it means ("later
        # means 2 hours", stored by tools/preferences.py) —
        # otherwise "later" stays vague and the caller asks
        # "how long?", never guessed. The tracker door uses
        # this only for explicit minute/hour durations
        # (option (c), Nov 15 — short reminders fire on the
        # existing 60-second tick); bare "later" is still NOT
        # routed through the tracker door — it asks when
        # instead (see wren-reminder-options-2026-11-15.md).
        if re.search(r"\blater\b", t):
            try:
                from tools import preferences as _prefs
                minutes = _prefs.default_later_minutes(base=base)
            except Exception:
                minutes = None
            if minutes:
                return now + int(minutes) * 60
    except Exception:
        return None
    return None


def _has_later(text):
    """True when the turn says "later" with no named length
    beside it — the case parse_duration answers from the
    taught later_minutes, or not at all. Never raises."""
    try:
        return bool(re.search(r"\blater\b", text or ""))
    except Exception:
        return False


def all_proactive_phrases():
    """Every proactive command phrase, for the fuzzy
    fallback (a garbled "tock more" still means talk more).
    Never raises."""
    try:
        return (_TALK_MORE_PHRASES + _STAY_QUIET_PHRASES
                + _GENTLE_PHRASES)
    except Exception:
        return ()


def canonical_for_phrase(phrase):
    """The canonical command a proactive phrase means —
    the command the doors run when the phrase (or its
    garble) lands. None when the phrase is not a proactive
    phrase. Never raises."""
    try:
        low = (phrase or "").strip().lower()
        if low in _TALK_MORE_PHRASES:
            return "talk to me more"
        if low in _STAY_QUIET_PHRASES:
            return "stay quiet for a while"
        if low in _GENTLE_PHRASES:
            return "that's enough"
        return None
    except Exception:
        return None


def _norm(text):
    return _pm.normalize(text)


def _is_talk_more(text):
    # Forgiving (Nov 14): the phrase may sit anywhere in the
    # turn — "talk to me more don't be so quiet" fires, and
    # "don't be so quiet, talk to me more" fires. A phrase
    # followed by "about X" is chat about a topic, not a
    # command, and a negation in the same clause refuses it.
    return _pm.match_command(text, _TALK_MORE_PHRASES,
                             topic_guard=True)


def _is_stay_quiet(text):
    # Forgiving (Nov 14): any stay-quiet phrase anywhere in
    # the turn, negation-guarded. The length is decided by
    # the caller: a named duration in the turn is used, a
    # vague "for a while" asks "how long?".
    return _pm.match_command(text, _STAY_QUIET_PHRASES,
                             topic_guard=True)


def _is_gentle(text):
    # Forgiving (Nov 14): "that's enough" anywhere in the
    # turn; bare "enough" keeps its old endswith behaviour
    # ("I've had enough" fires, "we have enough food" does
    # not). A negation in the same clause refuses it.
    return _pm.match_command(text, _GENTLE_PHRASES,
                             topic_guard=True, single_word="final")


def handle_proactive_command(text, now=None, path=None):
    """A plain-word proactive command in chat (or heard aloud):
    "talk more", "stay quiet for a while", "that's enough",
    or an answer to Wren's "how long?".

    Forgiving (Nov 14, Bunny): the phrase may sit anywhere in
    the turn, not only at the end — "talk to me more don't be
    so quiet" and "can you just give me like a little while to
    quiet and not talk for a few hours" both land. The guards
    stay: a negation in the same clause refuses the command
    ("don't talk more"), and a phrase followed by "about X"
    is chat about a topic ("talk more about the fence").
    A duration may sit anywhere in the turn too ("stay quiet
    for a few hours", "quiet for a couple hours") — then the
    snooze takes that length and Wren does not ask "how
    long?". A vague "for a while" still asks.

    Returns (handled, reply): handled True means the turn was
    the command and the reply is the whole answer; handled
    False means ordinary chat — the turn falls through to the
    brain untouched. Never raises."""
    now = now if now is not None else time.time()
    try:
        text_n = _norm(text)
        if not text_n:
            return False, None
        state = load_state(path)
        # The tree the state file lives in, for the taught
        # "later" minutes (tools/preferences.py). None means
        # the live tree — the CLI call passes no path. The
        # file lives at <tree>/self/proactive_state.json in
        # production, but a test tree may put it straight
        # under the tree — either way the base is the tree,
        # never the file's grandparent by accident.
        _base = None
        if path:
            try:
                _p = Path(path).resolve()
                _base = str(_p.parent.parent
                            if _p.parent.name == "self"
                            else _p.parent)
            except Exception:
                _base = None
        # An answer to "how long?" comes first: Wren asked,
        # the owner answered with a length.
        if state.get("pending_how_long"):
            until = parse_duration(text_n, now=now, base=_base)
            if until is not None:
                state["pending_how_long"] = False
                state["quiet_until"] = until
                state["quiet_reason"] = "stay quiet"
                state["talk_more"] = False
                save_state(state, path)
                return True, ("Got it — quiet %s. I'm still "
                              "listening, and I'll still answer "
                              "when you talk to me."
                              % quiet_until_text(now=now, path=path))
            # Not a length: the owner moved on. Clear the
            # pending ask and let the turn fall through to
            # normal chat — the default snooze stays.
            state["pending_how_long"] = False
            save_state(state, path)
            return False, None
        if _is_talk_more(text_n):
            state["talk_more"] = True
            state["quiet_until"] = None
            state["quiet_reason"] = ""
            save_state(state, path)
            return True, ("Okay — I'll talk more. I'll bring "
                          "things up when I have something genuine "
                          "to say.")
        if _is_gentle(text_n):
            state["talk_more"] = False
            state["quiet_until"] = now + DEFAULT_SNOOZE_SECONDS
            state["quiet_reason"] = "that's enough"
            state["pending_how_long"] = False
            save_state(state, path)
            return True, ("Okay, I'll quiet down for a while. I'm "
                          "still listening — talk to me whenever "
                          "you like.")
        # "Stay quiet ..." (and the other stay-quiet phrases)
        # anywhere in the turn. When the turn itself names a
        # length ("stay quiet for a few hours", "give me some
        # quiet for a couple hours"), the snooze takes it and
        # Wren does not ask "how long?". A vague length ("for
        # a while", "for a bit") asks, and snoozes for the
        # default while it waits (Bunny, Nov 13 ~21:53).
        if _is_stay_quiet(text_n):
            until = None
            if _has_named_duration(text_n) or _has_later(text_n):
                until = parse_duration(text_n, now=now, base=_base)
            state["talk_more"] = False
            state["quiet_until"] = (
                until if until is not None
                else now + DEFAULT_SNOOZE_SECONDS)
            state["quiet_reason"] = "stay quiet"
            state["pending_how_long"] = until is None
            save_state(state, path)
            if until is not None:
                return True, ("Okay, I'll stay quiet %s. I'm still "
                              "listening, and I'll still answer "
                              "when you talk to me."
                              % quiet_until_text(now=now, path=path))
            return True, ("Okay, I'll stay quiet for a while — "
                          "how long?")
        # "Quiet ..." with a named length but no stay-quiet
        # phrase ("can you just give me like a little while to
        # quiet and not talk for a few hours"): the quiet word
        # sits mid-turn and the length names the snooze.
        if (_has_named_duration(text_n) or _has_later(text_n)) \
                and _pm.match_command(
                text_n, ("quiet",), single_word="anywhere"):
            until = parse_duration(text_n, now=now, base=_base)
            if until is not None:
                state["talk_more"] = False
                state["quiet_until"] = until
                state["quiet_reason"] = "stay quiet"
                state["pending_how_long"] = False
                save_state(state, path)
                return True, ("Okay, I'll stay quiet %s. I'm still "
                              "listening, and I'll still answer "
                              "when you talk to me."
                              % quiet_until_text(now=now, path=path))
        return False, None
    except Exception:
        return False, None
