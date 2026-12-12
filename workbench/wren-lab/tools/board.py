"""The decider — board + scorer + decider tick (Stage 2, S3).

The choosing half that did not exist: the live-room queue
(``tools/live_room.py``) holds messages, the think tick
(``tools/think.py``) picks thoughts, the background-jobs loop
runs jobs — but nothing decided across all inputs at once.
This module is that choosing.

Three pieces, in the plan's shape:

- **Board (data).** Flags, mode, last-answered records,
  and the activity log. Plain data, saved to
  ``self/board.json``. The board is the one place the pieces
  share: every decision is written down there, so the owner
  can later ask "what did you do?" and get an answer.
- **Scorer (pure function).** The design's point values, in a
  file (``self/scorer_weights.json``) and not in the model, so
  they can be tuned after the scripted-room test shows what
  they do. No model, no I/O, no waiting — unit-testable with
  no model at all.
- **Decider tick (seconds).** Picks one thing — at most one —
  or stays silent. It does no generation itself: if the
  decider ever waited on a model, the whole mode would stall,
  so it never waits. The brain only ever picks from a short
  list (at most 10 room messages, at most 5 candidates
  scored), never the whole room.

Rules the tick holds, in order:

1. The Master switch stops all of it; master off kills all of it.
2. Busy never gets interrupted — speaking, listening,
   thinking, or typing means the tick waits. Waiting is not
   dropping: a candidate that waits stays queued.
3. The S1 permission gate decides every browser job first:
   deny wins (dropped, refusal recorded), ask parks on the
   review list (the job stays unfinished), allow proceeds.
4. Sequential always, in this step: one pick per tick, one
   thing at a time. The parallel-mode switches (Stage 3 S3-6,
   decision 38 — one per capability plus a master all-on, all
   default OFF) are wired for the thinker; the decider still
   picks one thing per tick until a later stage wires its
   parallel half, and the app says so.
5. A direct question always breaks silence. A thought (or a
   sight worth thinking about) speaks only when nothing else is
   waiting — never while someone's message waits unanswered.
   A sight becomes a thought for the brain, which decides
   whether to say anything (V40.7: change -> think -> maybe
   speak) — a sight never speaks by itself.
6. A snooze ("stay quiet for a while", "that's enough")
   blocks thoughts and sights only. Answering someone
   who is talking to Wren right now is not speaking up
   unprompted, so the room is still answered. There are no
   quiet hours any more (Bunny, Nov 13 ~23:11).
7. One failure never takes the room down: a decider error
   falls back to silence with a plain reason, and the queue
   is untouched.

Stage 3 S3-7 — the room, text half. The tick loop wiring
lives here, not in a new module: ``room_tick_once`` runs one
live tick (decider tick + the tick's own jobs — the
"not important now" ask, marking a picked room message
handled when a reply handler is given), and
``run_room_loop`` runs that tick every
``DECIDER_TICK_SECONDS`` (5 s, the S3-6 sampling cadence's
starting value) while the room is live. The tick consults
the thinker's memory-read path (``tools/thinker_memory.py
read_for_thinker``) on its own initiative — live rows,
people, relationship record — and attaches what it found
to the decision as ``decision["memory"]``; master off
stays silent and reads nothing. The eye indicator has
three states in the room — looking / listening / thinking
(``room_eye_state``) — and the blinking eye stays the
standard header icon. Meeting notes are built by
``tools/live_room.py`` from the room's messages.

Stdlib only. Never raises on a run — a bad weights file
reads as the defaults, a bad board file reads as a blank
board, and a bad candidate scores zero and is skipped.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

BOARD_FILE = "board.json"
WEIGHTS_FILE = "scorer_weights.json"

# Stage 3 S3-7 — the live tick cadence: one decider tick
# every 5 seconds while the room is live. The S3-6 sampling
# cadence's starting value; a changeable number, not a law.
DECIDER_TICK_SECONDS = 5

# The room's eye indicator: one indicator, three states
# (Bunny, Q48 — "you decide"). Looking is the room-live
# idle state — Wren watching the room. Listening is the
# cyan ring; thinking is the glance. The blinking eye is
# the standard header icon everywhere; these are its states
# while the room is live, not a second indicator.
ROOM_EYE_STATES = ("looking", "listening", "thinking")

# "Not important now" (Bunny, Q41/42/43): when told something is
# not important now, Wren asks what IS important now, or whether
# they want to talk about or do something else — in the BRAIN's own
# words, never a canned line (V40.7 Slice 2: the rotating fixed
# asks are gone). The decider only DETECTS the phrase (see
# is_not_important_now); the words come from the brain at delivery
# (room_tick_once carries a brain prompt for it). The board
# remembers nothing about the shape used — there is no shape any
# more.
_NOT_IMPORTANT_RE = re.compile(
    r"not important (right )?now|not important at the moment|"
    r"doesn'?t matter (right )?now|don'?t worry about that now",
    re.IGNORECASE)

# The brain only ever picks from a short list, never the
# whole room (design rule).
MAX_ROOM_CANDIDATES = 10
MAX_SCORED_CANDIDATES = 5

# Narration: a sight whose content matches the last sight
# spoken (content-word overlap over 70%) is the same sight,
# already said — repetition is prevented by content, not the
# clock (the 24-hour cooldown is gone, Bunny Nov 13 ~21:53).
REPEAT_OVERLAP = 0.7

# How long recency keeps paying, in seconds: a fresh message
# earns the full recency points, decaying to nothing over
# half an hour.
RECENCY_WINDOW_SECONDS = 30 * 60


def default_weights():
    """The design's starting numbers (decision 40, proposed —
    the owner can change any of them). They live in a file,
    not in the model."""
    return {
        "direct_address": 50,       # addressed to Wren by name
        "owner_speaking": 30,       # the owner is the one talking
        "question": 20,             # it asks something
        "current_thread": 10,       # about what is being talked about now
        "recency_full": 10,         # fresh — decays to 0 over 30 minutes
        "same_author_just_answered": -25,
        "same_topic_just_covered": -15,
        "browser_job": 20,          # approved work, already gated allow
        "threshold": 40,            # a candidate must clear this to win
    }


def _self_dir(base=None):
    return Path(base) / "self" if base else SELF_DIR


def _load_json(path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    if not isinstance(data, dict):
        return default
    return data


def _save_json(path, data):
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def load_weights(base=None):
    """The scorer weights: the file when it is readable, the
    design defaults when it is missing or broken. A bad file
    never breaks the decider — it reads as the defaults."""
    data = _load_json(_self_dir(base) / WEIGHTS_FILE, {})
    weights = default_weights()
    for key, value in data.items():
        if key in weights:
            try:
                weights[key] = float(value)
            except (TypeError, ValueError):
                continue
    return weights


def save_weights(weights, base=None):
    """Write the weights file. Returns False instead of raising."""
    data = {k: v for k, v in (weights or {}).items()
            if k in default_weights()}
    return _save_json(_self_dir(base) / WEIGHTS_FILE, data)


# --- Room eye + "not important now" (Stage 3 S3-7) ---------------

def room_eye_state(listening=False, thinking=False, speaking=False):
    """The room eye's state: one indicator, three states.
    Listening wins (the cyan ring), then thinking or
    speaking (the glance / the pulse — speaking is Wren
    thinking out loud, so it shows as thinking), then
    looking — Wren watching the room. The caller only shows
    the indicator while the room is live; this function
    just names the state. Pure function, never raises."""
    try:
        if listening:
            return "listening"
        if thinking or speaking:
            return "thinking"
        return "looking"
    except Exception:
        return "looking"


def is_not_important_now(text):
    """Is this message telling Wren something is not
    important now? Plain words, never guessed: the phrase
    itself, or its near neighbours. Never raises."""
    try:
        return bool(_NOT_IMPORTANT_RE.search(text or ""))
    except Exception:
        return False


# --- Candidates ------------------------------------------------------

def _topic_of(text):
    """The topic of a message, for the cooldowns: the first
    few words, lowercased — the same shape as the looker's
    sight topic."""
    words = (text or "").strip().lower().split()
    return " ".join(words[:4])


def room_candidate(message, current_thread=None):
    """One live-room message as a decider candidate. ``message``
    is a live_room row (author, role, text, received_at)."""
    message = message or {}
    text = (message.get("text") or "").strip()
    return {
        "kind": "room_message",
        "id": message.get("id"),
        "author": (message.get("author") or "someone").strip(),
        "role": (message.get("role") or "general").lower(),
        "text": text,
        "topic": _topic_of(text),
        "thread": current_thread,
        "direct": "wren" in text.lower(),
        "is_question": text.endswith("?"),
        "received_at": message.get("received_at"),
    }


def thought_candidate(thought):
    """One think-tick thought as a candidate. Thoughts are
    low-score by shape: they carry no direct address and no
    owner voice, so they only win when nothing else is
    waiting. The delivery shape rides along (V40.7):
    ``needs_brain`` / ``spark`` / ``facts`` — context for
    the brain, never words to read out."""
    thought = thought or {}
    text = (thought.get("text") or "").strip()
    cand = {
        "kind": "thought",
        "id": thought.get("interest_id"),
        "author": "wren",
        "role": "general",
        "text": text,
        "topic": (thought.get("topic") or _topic_of(text)),
        "thread": None,
        "direct": False,
        "is_question": bool(thought.get("is_question")),
        "received_at": None,
        "source": thought.get("source") or "thought",
        "trace": thought.get("trace") or "",
        "needs_brain": bool(thought.get("needs_brain")),
        "spark": thought.get("spark") or "",
        "facts": thought.get("facts"),
    }
    return cand


def browser_job_candidate(job, step):
    """One unfinished browser step as a candidate. The job is
    a plan Wren drafted on its own; the step is the browser step
    that still needs doing. The permission gate decides it
    before it can be scored."""
    job = job or {}
    step = step or {}
    text = (step.get("text") or "").strip()
    return {
        "kind": "browser_job",
        "id": job.get("id"),
        "author": "owner",
        "role": "owner",
        "text": text,
        "topic": _topic_of(text),
        "thread": None,
        "direct": False,
        "is_question": False,
        "received_at": None,
        "action": {"tool": step.get("tool") or "browser",
                   "text": text,
                   "target": step.get("target") or ""},
        "job_id": job.get("id"),
        # The job type is the job's project (or "plan") — the
        # same derivation the gate uses, so a job's browser
        # steps get the unattended verdict instead of asking
        # when the switch is on.
        "job_type": job.get("project") or "plan",
    }


def sight_candidate(sight):
    """One sight (camera look or screen change) as a
    candidate. Sights are judged by the narration filter,
    not by points — a sight the filter passes becomes a
    THOUGHT for the brain, which decides whether to say
    anything about it, in its own words (V40.7: change ->
    think -> maybe speak; a sight never speaks by itself).
    ``facts`` and ``needs_brain`` ride along when the sight
    carries them (a visual trigger's facts, for example)."""
    sight = sight or {}
    text = (sight.get("text") or sight.get("description") or "").strip()
    # The source rides along so sight memory knows where the
    # sight came from (V40.7): screen, or camera for a look /
    # visual trigger / describe.
    kind = (sight.get("kind") or "").strip().lower()
    source = sight.get("source") or (
        "screen" if kind == "screen" else "camera")
    cand = {
        "kind": "sight",
        "id": None,
        "author": "wren",
        "role": "general",
        "text": text,
        "source": source,
        "topic": (sight.get("topic") or _topic_of(text)),
        "thread": None,
        "direct": False,
        "is_question": False,
        "received_at": sight.get("at"),
        "changed": bool(sight.get("changed", True)),
        "brushed_off": bool(sight.get("brushed_off", False)),
        # A sight is context for the brain, never words to
        # read out: the brain phrases anything said about it.
        "needs_brain": True,
    }
    if isinstance(sight.get("facts"), dict):
        cand["facts"] = dict(sight["facts"])
    return cand


def visual_trigger_candidate(trigger):
    """One camera-aware room trigger as a decider
    candidate (Stage 5 S6). A visual trigger is a sight:
    the decider judges it through the narration filter,
    never by points — it becomes a thought for the brain
    only when nothing else is waiting, never while anyone
    is talking, never with master off. The topic is the
    trigger kind plus its face label, so the content dedupe
    is per face, not per kind — Face 3 entering an hour
    after Face 2 is still news. A trigger carries facts
    (kind, label, display name), never a sentence: the
    brain reacts in its own words. The ``text`` is a plain
    fact note for the filter and the dedupe, never words
    to read out."""
    trigger = trigger or {}
    text = (trigger.get("text") or "").strip()
    label = (trigger.get("label") or "").strip()
    kind = (trigger.get("kind") or "visual").strip()
    topic = ((kind + " " + label).strip().lower()
             if label else kind.lower())
    cand = {
        "kind": "sight",
        "id": None,
        "author": "wren",
        "role": "general",
        "text": text,
        "topic": topic,
        "thread": None,
        "direct": False,
        "is_question": False,
        "received_at": trigger.get("at"),
        "changed": True,
        "brushed_off": False,
        "needs_brain": True,
    }
    if isinstance(trigger.get("facts"), dict):
        cand["facts"] = dict(trigger["facts"])
    return cand


# --- Scorer (pure function) ------------------------------------------

def score_candidate(candidate, board_state=None, weights=None,
                    now=None):
    """Score one candidate. Pure: no model, no I/O, no
    waiting. Returns a number (rounded to one decimal), or 0
    for a candidate that is not worth scoring at all.
    ``board_state`` is the board's plain state dict (or a
    Board); it supplies the last-answered author and topic
    for the penalties, and the current thread."""
    candidate = candidate or {}
    text = (candidate.get("text") or "").strip()
    if not text:
        return 0
    weights = weights or default_weights()
    now = now if now is not None else time.time()
    state = board_state or {}
    if hasattr(state, "state"):
        state = state.state
    score = 0.0
    kind = candidate.get("kind") or "room_message"
    if kind == "browser_job":
        score += float(weights.get("browser_job", 20))
    if candidate.get("direct"):
        score += float(weights.get("direct_address", 50))
    if (candidate.get("role") or "") == "owner":
        score += float(weights.get("owner_speaking", 30))
    if candidate.get("is_question"):
        score += float(weights.get("question", 20))
    current_thread = state.get("current_thread")
    if current_thread and candidate.get("thread") == current_thread:
        score += float(weights.get("current_thread", 10))
    received = candidate.get("received_at")
    if received:
        try:
            age = max(0.0, now - float(received))
        except (TypeError, ValueError):
            age = RECENCY_WINDOW_SECONDS
        if age < RECENCY_WINDOW_SECONDS:
            score += float(weights.get("recency_full", 10)) * (
                1.0 - age / RECENCY_WINDOW_SECONDS)
    last_author = (state.get("last_answered") or {}).get("author")
    if last_author and candidate.get("author") == last_author:
        score += float(weights.get("same_author_just_answered", -25))
    last_topic = (state.get("last_answered") or {}).get("topic")
    if last_topic and candidate.get("topic") == last_topic:
        score += float(weights.get("same_topic_just_covered", -15))
    return round(score, 1)


# --- Narration filter (four layers) -----------------------------------

def narration_filter(sight, board_state=None, switches=None,
                     busy=False, now=None, hour=None, snoozed=False):
    """The four-layer filter for a sight: did anything
    change? Is it new? Is it worth thinking about? Is now a
    good time? Returns (think, reason) — the reason is plain
    words either way. A sight that passes does NOT speak: it
    becomes a THOUGHT for the brain (V40.7: change -> think
    -> maybe speak). The brain decides whether anything is
    worth saying, in its own words — the filter only decides
    whether the sight is worth the brain's attention. Built
    on the looker's ``has_something_to_say`` gate: a
    description that says nothing real never becomes a
    thought, whatever else is true. NO quiet hours and NO
    30-minute gap (Bunny, Nov 13 ~21:53, ~23:11): a sight
    becomes a thought when it is new and worth thinking
    about and now is a good time — the clock does not
    decide. ``hour`` is accepted and ignored (kept so
    older callers still work)."""
    sight = sight or {}
    now = now if now is not None else time.time()
    state = board_state or {}
    if hasattr(state, "state"):
        state = state.state
    switches = switches or {}
    if busy:
        return False, "busy — speaking, listening, thinking, or typing"
    if snoozed:
        return False, "staying quiet for a while"
    # Layer 1 — did anything change?
    if not sight.get("changed", True):
        return False, "nothing changed — the screen just being a screen"
    # Layer 2 — is it new? The same sight, already said, stays
    # silent: content-word overlap over 70% with the last
    # spoken sight text. Content, not the clock.
    last_spoken_text = state.get("last_spoken_sight_text")
    if last_spoken_text:
        try:
            from tools import senses_stream as streammod
            if streammod.content_overlap(
                    sight.get("text") or "", last_spoken_text) \
                    > REPEAT_OVERLAP:
                return False, "already talked about this — same scene"
        except Exception:
            pass
    if sight.get("brushed_off"):
        return False, "brushed off before — never brought up again"
    # Layer 3 — is it interesting?
    try:
        from tools import looker as _looker
        worth = _looker.has_something_to_say(sight.get("text") or "")
    except Exception:
        text = (sight.get("text") or "").strip().lower()
        worth = bool(text) and not text.startswith(
            ("i could not", "no camera", "the camera",
             "nothing", "i cannot"))
    if not worth:
        return False, "nothing worth saying in this view"
    return True, ""


# --- Board (data) ------------------------------------------------------

class Board:
    """The shared state board. Plain data, saved to
    ``self/board.json``. One writer per field: the decider
    tick is the only writer of decisions; sights and jobs
    arrive as candidates, never by writing the board
    directly."""

    def __init__(self, state=None, base=None):
        self.base = base
        state = state or {}
        self.state = {
            "mode": "sequential",
            "current_thread": state.get("current_thread"),
            "last_answered": dict(state.get("last_answered") or {}),
            "seen_topics": dict(state.get("seen_topics") or {}),
            "last_spoken_at": state.get("last_spoken_at"),
            "last_spoken_sight_text":
                state.get("last_spoken_sight_text"),
            "activity": list(state.get("activity") or [])[-100:],
            "decisions": dict(state.get("decisions") or {}),
            # Stage 3 S3-7: the eye state the last room tick
            # showed. (The "not important now" rotation used
            # to live here too — V40.7 removed the canned asks,
            # so there is no shape to remember any more.)
            "last_eye": state.get("last_eye") or "looking",
        }

    def to_state(self):
        return {"mode": self.state["mode"],
                "current_thread": self.state["current_thread"],
                "last_answered": dict(self.state["last_answered"]),
                "seen_topics": dict(self.state["seen_topics"]),
                "last_spoken_at": self.state["last_spoken_at"],
                "last_spoken_sight_text":
                    self.state.get("last_spoken_sight_text"),
                "activity": list(self.state["activity"]),
                "decisions": dict(self.state["decisions"]),
                "last_eye": self.state.get("last_eye") or "looking"}

    def save(self, base=None):
        return _save_json(_self_dir(base or self.base) / BOARD_FILE,
                          self.to_state())

    def note_decision(self, decision, now=None):
        """Write one decision to the activity log. The log
        keeps the last 100 decisions, newest last."""
        now = now if now is not None else time.time()
        decision = decision or {}
        entry = {"at": now, "action": decision.get("action") or "silent",
                 "kind": (decision.get("candidate") or {}).get("kind"),
                 "author": (decision.get("candidate") or {}).get("author"),
                 "score": decision.get("score"),
                 "reason": decision.get("reason") or ""}
        self.state["activity"].append(entry)
        self.state["activity"] = self.state["activity"][-100:]
        action = entry["action"]
        counts = self.state["decisions"]
        counts[action] = int(counts.get(action) or 0) + 1
        cand = decision.get("candidate") or {}
        if action in ("answer", "speak_thought", "think_sight"):
            self.state["last_answered"] = {
                "author": cand.get("author") or "",
                "topic": cand.get("topic") or "",
                "at": now}
            if cand.get("topic"):
                self.state["seen_topics"][cand["topic"]] = now
            if action == "think_sight":
                # The content dedupe reads this, not the clock.
                # A sight that became a thought is not raised
                # again — the brain already had its chance to
                # say something about it. Nothing was spoken,
                # so last_spoken_at does NOT move here: only
                # the brain speaking moves it (at delivery).
                self.state["last_spoken_sight_text"] = (
                    cand.get("text") or "")
            else:
                self.state["last_spoken_at"] = now

    def summary(self, pending_counts=None):
        """Plain lines about the board, for the CLI and the
        Review tab. Never raises."""
        try:
            lines = ["Decider — the chooser. Mode: sequential, "
                     "always, one thing at a time. No switch on the "
                     "decider itself: the parallel-mode switches "
                     "(Stage 3 S3-6 — one per capability plus a "
                     "master all-on, all default OFF) are wired for "
                     "the thinker; the decider still picks one thing "
                     "per tick."]
            if pending_counts:
                parts = ["%s %s" % (n, k) for k, n in sorted(
                    pending_counts.items()) if n]
                if parts:
                    lines.append("Waiting now: %s."
                                 % ", ".join(parts))
            last = (self.state["activity"] or [])[-1] \
                if self.state["activity"] else None
            if last:
                lines.append("Last decision: %s (%s)."
                             % (last.get("action") or "?",
                                last.get("reason") or "no reason given"))
            counts = self.state["decisions"] or {}
            if counts:
                lines.append("Decisions so far: %s."
                             % ", ".join("%s %s" % (n, k) for k, n
                                         in sorted(counts.items())))
            return "\n".join(lines)
        except Exception:
            return ("Decider — the chooser. Mode: sequential, "
                    "always, one thing at a time.")


def load_board(base=None):
    """Load the board from disk, or a blank one when the file
    is missing or broken. Never raises."""
    data = _load_json(_self_dir(base) / BOARD_FILE, {})
    try:
        return Board(data, base=base)
    except Exception:
        return Board({}, base=base)


# --- The decider tick ---------------------------------------------------

def _load_switches(switches):
    if switches is not None:
        return switches
    try:
        from tools import steps_engine as _se
        return _se.load_switches()
    except Exception:
        return {}


def _gate_browser_job(candidate, switches, base, job_id):
    """The S1 permission gate for one browser-job candidate.
    Returns ("allow"|"ask"|"deny", reason). An ask parks the
    question on the review list; a deny is already recorded
    as a refusal by the gate. The candidate's job type rides
    along so the job gets the unattended verdict when the
    switch is on; without one the gate asks exactly as
    before."""
    action = (candidate or {}).get("action") or {}
    try:
        from tools import permissions as _perm
        verdict = _perm.resolve(action, job_id=job_id,
                                switches=switches, base=base,
                                job_type=(candidate or {}).get(
                                    "job_type"))
    except Exception as e:
        return ("deny", "The permission gate could not be read "
                        "(%s) — nothing runs without a verdict."
                 % e.__class__.__name__)
    if verdict.get("verdict") == "allow":
        return "allow", verdict.get("reason") or ""
    if verdict.get("verdict") == "deny":
        return "deny", verdict.get("reason") or "Denied — never allowed."
    try:
        from tools import permissions as _perm
        _perm.ensure_review(
            "Browser job: %s" % (action.get("text") or "open a page"),
            "Left the browser step open and moved on — nothing "
            "was guessed.",
            "Your yes for this exact browser step, or a no and I "
            "will leave it open.",
            job_id=job_id, level="ASK", action=action, base=base)
    except Exception:
        pass
    return ("ask", verdict.get("reason")
            or "No standing scope covers that — it waits on the "
               "review list.")


def decide(board, candidates, switches=None, busy=False, now=None,
           base=None, hour=None, snoozed=None):
    """One decider tick: pick one thing, or stay silent.

    ``board`` is a Board (or a plain state dict, which is
    wrapped). ``candidates`` is a list of candidate dicts
    (see room_candidate / thought_candidate /
    browser_job_candidate / sight_candidate). ``busy`` is
    the S0 isBusy guard: speaking, listening, thinking, or
    typing. Returns {"action", "candidate", "score",
    "reason"} — action is one of "answer", "speak_thought",
    "think_sight", "wait", "silent". A sight never "narrates"
    any more (V40.7): a sight that passes the filter becomes
    a THOUGHT for the brain ("think_sight") — change -> think
    -> maybe speak — and the brain decides whether to say
    anything about it, in its own words. The board is updated
    and saved by the caller (see decider_tick); this function
    only writes the board's in-memory decision log. Never
    raises: an unexpected error falls back to silence with
    a plain reason, and the queue is untouched. A snooze
    ("stay quiet for a while", "that's enough") blocks
    sights and thoughts only — answering someone who is
    talking to Wren still answers. ``snoozed`` defaults to
    the shared proactive state (read from the tree's own
    self/ dir when a base is given).
    """
    now = now if now is not None else time.time()
    if snoozed is None:
        try:
            from tools import proactive_state as pstate
            from pathlib import Path as _Path
            state_path = (_Path(base) / "self" / "proactive_state.json"
                          if base else None)
            snoozed = pstate.is_quiet(now=now, path=state_path)
        except Exception:
            snoozed = False
    try:
        if not isinstance(board, Board):
            board = Board(board or {}, base=base)
        switches = _load_switches(switches)
        weights = load_weights(base)
        threshold = float(weights.get("threshold", 40))

        if not switches.get("master", True):
            decision = {"action": "silent", "candidate": None,
                        "score": 0,
                        "reason": "Master switch is OFF — nothing runs. Turn the Master switch on in the Switches tab."}
            board.note_decision(decision, now=now)
            return decision
        if busy:
            decision = {"action": "wait", "candidate": None,
                        "score": 0,
                        "reason": "busy — speaking, listening, "
                                  "thinking, or typing. Nothing was "
                                  "dropped; it waits for the next tick."}
            board.note_decision(decision, now=now)
            return decision
        cands = []
        for cand in candidates or []:
            if isinstance(cand, dict) and (cand.get("text") or "").strip():
                cands.append(cand)
        if not cands:
            decision = {"action": "silent", "candidate": None,
                        "score": 0,
                        "reason": "Nothing is waiting — the room is quiet."}
            board.note_decision(decision, now=now)
            return decision
        # Browser jobs go through the permission gate first.
        # Deny drops the candidate; ask parks it on the review
        # list and it waits for the next tick; allow proceeds.
        gated = []
        for cand in cands:
            if cand.get("kind") == "browser_job":
                verdict, reason = _gate_browser_job(
                    cand, switches, base, cand.get("job_id"))
                if verdict == "deny":
                    board.note_decision(
                        {"action": "silent", "candidate": cand,
                         "score": 0,
                         "reason": "Browser job denied by the "
                                   "permission gate: %s" % reason},
                        now=now)
                    continue
                if verdict == "ask":
                    board.note_decision(
                        {"action": "wait", "candidate": cand,
                         "score": 0,
                         "reason": "Browser job waits on the review "
                                   "list: %s" % reason},
                        now=now)
                    continue
            gated.append(cand)
        if not gated:
            decision = {"action": "silent", "candidate": None,
                        "score": 0,
                        "reason": "Everything waiting was held by the "
                                  "permission gate — nothing was picked."}
            board.note_decision(decision, now=now)
            return decision
        # Sights are judged by the narration filter, not by
        # points — and only when nothing else is waiting.
        room_jobs = [c for c in gated if c.get("kind") != "sight"]
        sights = [c for c in gated if c.get("kind") == "sight"]
        # Score at most the first few candidates, highest first
        # by the short list the brain would ever see: at most
        # 10 room messages in, at most 5 scored.
        room_jobs = room_jobs[:MAX_ROOM_CANDIDATES]
        scored = []
        for cand in room_jobs:
            scored.append((score_candidate(cand, board, weights, now),
                           cand))
        scored.sort(key=lambda kv: (-kv[0],
                                    0 if (kv[1].get("role") or "")
                                    == "owner" else 1,
                                    kv[1].get("received_at") or 0))
        scored = scored[:MAX_SCORED_CANDIDATES]
        clearing = [(s, c) for s, c in scored
                    if c.get("kind") != "thought" and s >= threshold]
        if clearing:
            pick_score, pick = clearing[0]
            reason = ("Scored %.1f — above the %.0f threshold."
                      % (pick_score, threshold))
            # Never answer the same person twice while others
            # wait: when the top scorer is the author just
            # answered and another clearing candidate is from
            # someone else, the turn goes to them instead. The
            # -25 is the score's expression of it; this is the
            # rule itself, because the owner's +30 would
            # otherwise outvote the penalty every time.
            last_author = (board.state.get("last_answered") or {}
                           ).get("author")
            if last_author and pick.get("author") == last_author:
                others = [(s, c) for s, c in clearing
                          if c.get("author") != last_author]
                if others:
                    pick_score, pick = others[0]
                    reason = ("Scored %.1f — above the %.0f "
                              "threshold. The same author was just "
                              "answered, so the turn went to someone "
                              "else while they wait."
                              % (pick_score, threshold))
            decision = {"action": "answer", "candidate": pick,
                        "score": pick_score, "reason": reason}
            board.note_decision(decision, now=now)
            return decision
        # Nothing cleared the threshold. A sight becomes a
        # THOUGHT when Wren is otherwise staying silent: a
        # below-threshold side conversation is not "something
        # else waiting" in a way that should kill a fresh
        # sight — Wren is not going to answer it, so a sight
        # that passes the filter becomes a thought for the
        # brain, which decides whether to say anything about
        # it. (A thought speaks only when nothing else is
        # waiting at all.) The sights are judged BEFORE the
        # side-conversation return, so a fresh sight is never
        # drained and then dropped unjudged with a reason
        # claiming nothing was dropped.
        for cand in sights:
            think, why = narration_filter(cand, board, switches,
                                          busy=busy, now=now, hour=hour,
                                          snoozed=snoozed)
            if think:
                decision = {"action": "think_sight", "candidate": cand,
                            "score": 0,
                            "reason": "The sight passed all four layers "
                                      "— it changed, it is new, it is "
                                      "worth thinking about, and now is "
                                      "a good time. It becomes a thought "
                                      "for the brain, which decides "
                                      "whether to say anything."}
                board.note_decision(decision, now=now)
                return decision
            board.note_decision(
                {"action": "silent", "candidate": cand, "score": 0,
                 "reason": "Sight held back: %s" % why}, now=now)
        if [c for c in room_jobs if c.get("kind") != "thought"]:
            decision = {"action": "silent", "candidate": None,
                        "score": (scored[0][0] if scored else 0),
                        "reason": "Side conversation — nothing scored "
                                  "above the threshold, so Wren stays "
                                  "silent. Nothing was dropped."}
            board.note_decision(decision, now=now)
            return decision
        for score, cand in scored:
            if cand.get("kind") == "thought":
                if snoozed:
                    # A snooze blocks thoughts too — answering
                    # someone is not speaking up, but a thought
                    # is. It waits for the next tick.
                    board.note_decision(
                        {"action": "silent", "candidate": cand,
                         "score": score,
                         "reason": "Staying quiet for a while — "
                                   "the thought waits."}, now=now)
                    continue
                decision = {"action": "speak_thought", "candidate": cand,
                            "score": score,
                            "reason": "Nothing else is waiting, so the "
                                      "thought speaks."}
                board.note_decision(decision, now=now)
                return decision
        decision = {"action": "silent", "candidate": None, "score": 0,
                    "reason": "Nothing is waiting — the room is quiet."}
        board.note_decision(decision, now=now)
        return decision
    except Exception as e:
        try:
            decision = {"action": "silent", "candidate": None,
                        "score": 0,
                        "reason": "The decider hit a problem (%s), so "
                                  "nothing was picked — the room is "
                                  "untouched." % e.__class__.__name__}
            if isinstance(board, Board):
                board.note_decision(decision, now=now)
            return decision
        except Exception:
            return {"action": "silent", "candidate": None, "score": 0,
                    "reason": "The decider hit a problem, so nothing "
                              "was picked — the room is untouched."}


def collect_candidates(base=None, switches=None, now=None):
    """Collect what is waiting, model-free: live-room messages,
    unfinished browser steps, and one genuine thought. A
    collection failure yields fewer candidates, never a crash
    and never an invented one. Returns a list of candidate
    dicts (room messages first, in queue order)."""
    now = now if now is not None else time.time()
    cands = []
    try:
        from tools import live_room as _live
        board = load_board(base)
        thread = board.state.get("current_thread")
        for msg in _live.pending(base and (Path(base) / "self"
                                           / "live_room.json")) \
                if base else _live.pending():
            cands.append(room_candidate(msg, current_thread=thread))
    except Exception:
        pass
    try:
        from tools import steps_engine as _eng
        # Jobs come from THIS tree's jobs dir, like the room
        # messages above — not the global one. In production
        # base is the real tree, so this is the same dir; in a
        # test with a tmp base, another test's leftover jobs in
        # the real self/ must not leak into this room's tick
        # (a day-runner test's unfinished "Fix the fence" jobs
        # scored 50 and made a silent-room test answer).
        jobs_dir = ((Path(base) / "self" / "steps_jobs")
                    if base else None)
        for job in _eng.find_unfinished_jobs(jobs_dir):
            for step in job.get("steps") or []:
                if step.get("status") in ("done", "verified"):
                    continue
                if (step.get("tool") or "") in ("open", "browser"):
                    cands.append(browser_job_candidate(job, step))
    except Exception:
        pass
    try:
        from tools import think as _think
        from tools import curiosity as _cur
        from tools import forever_memory as _fm
        cur = _cur.load_curiosities()
        rows = _fm.live_rows(_fm.load_memories())
        fus = []
        try:
            from tools import followups as _fu
            fus = _fu.due_followups()
        except Exception:
            fus = []
        ints = []
        try:
            from tools import interests as _int
            ints = _int.open_interests()
        except Exception:
            ints = []
        thought = _think.pick(curiosities=cur, memory_rows=rows,
                              followups=fus, interests=ints, now=now,
                              context={"thread": thread or ""})
        if thought:
            cands.append(thought_candidate(thought))
    except Exception:
        pass
    return cands


def consult_memory(candidates, switches=None, base=None,
                   store=None, people=None, contacts_root=None):
    """What the decider remembers that bears on this tick
    (Stage 3 S3-7, Bunny Nov 12 ~03:25 — the board/decider
    tick uses the thinker memory-read path, S3-6). The
    context is the waiting candidates' own words, so the
    decider consults memory on its own initiative during
    the tick. Returns the read_for_thinker result
    (memories / people / relationships / graph / killed_by).

    Master off reads NOTHING: the read
    is skipped entirely and the result says so in
    ``killed_by``. A failed read is empty lists, never a
    crash and never a made-up memory. The graph leg
    (Stage 3 S3-8) rides along inside read_for_thinker —
    the people the waiting words name, with their live
    facts and whether their edges are still valid now."""
    empty = {"memories": [], "people": [], "relationships": [],
             "thought": None, "killed_by": None}
    try:
        switches = switches or {}
        if switches.get("master") is False:
            out = dict(empty)
            out["killed_by"] = "Master switch is OFF"
            return out
        context = " ".join(
            (c.get("text") or "") for c in (candidates or [])
            if isinstance(c, dict))[:2000]
        from tools import thinker_memory as _tmem
        return _tmem.read_for_thinker(
            thought=None, context=context, switches=switches,
            store=store, people=people,
            contacts_root=contacts_root)
    except Exception:
        return dict(empty)


def dispatch_worker(board, task, research_fn=None,
                    switches=None, worker_fn=None):
    """Dispatch one research subtask to a sub-agent worker
    (Stage 3 S3-8). The board is the orchestrator: the
    dispatch is its own write, recorded on its activity
    log, and the worker only reads and reports — a worker
    that tries to write fails plainly. Workers ride the
    ``background_jobs`` gate, and run one at a time.
    Returns {"ok", "result", "reason"} from
    tools.workers.dispatch_from_board. Never raises."""
    try:
        if not isinstance(board, Board):
            board = Board(board or {})
        from tools import workers as _workers
        return _workers.dispatch_from_board(
            board, task, research_fn=research_fn,
            switches=switches, worker_fn=worker_fn)
    except Exception as e:
        return {"ok": False, "result": None,
                "reason": "The worker dispatch failed (%s) — "
                          "nothing was dispatched."
                          % e.__class__.__name__}


def decider_tick(base=None, switches=None, busy=False, now=None,
                 hour=None, extra_candidates=None, snoozed=None):
    """One full tick: load the board, collect what is waiting,
    decide, save the board. Returns the decision dict. Never
    raises — a tick that cannot run at all returns silence
    with a plain reason.

    Stage 3 S3-7: the decision also carries ``memory`` —
    what the thinker memory-read path found that bears on
    the waiting candidates (live rows, people, relationship
    record) — and ``eye`` — the room eye's state
    (looking / listening / thinking). Master off stays
    silent and reads nothing. ``extra_candidates`` is the
    injection point for candidates the collector does not
    find on its own — sights from screen watch, for the
    narration filter — appended after the collected ones,
    never invented by the tick itself. A snooze ("stay quiet
    for a while", "that's enough") blocks sights and
    thoughts only — answering someone who is talking to
    Wren right now is not speaking up unprompted, so it
    still answers. ``snoozed`` defaults to the shared
    proactive state (read from the tree's own self/ dir)."""
    now = now if now is not None else time.time()
    try:
        board = load_board(base)
        switches = _load_switches(switches)
        cands = collect_candidates(base=base, switches=switches,
                                   now=now)
        for cand in (extra_candidates or []):
            if isinstance(cand, dict) and (cand.get("text") or "").strip():
                cands.append(cand)
        decision = decide(board, cands, switches=switches,
                          busy=busy, now=now, base=base, hour=hour,
                          snoozed=snoozed)
        decision = dict(decision)
        # The memory consult: the store and people book for
        # this base (the live files when base is None), so a
        # tick in a test tree reads the test tree's memory,
        # never the real self/. The desk root is this base's
        # desk, for the same reason.
        store = people = None
        contacts_root = None
        if base:
            try:
                from tools import forever_memory as _fm
                store = _fm.load_memories(
                    Path(base) / "self" / "memories.json")
                people = _fm.load_people(
                    Path(base) / "self" / "people.json")
                contacts_root = Path(base) / "self" / "desk"
            except Exception:
                store = people = None
                contacts_root = None
        decision["memory"] = consult_memory(
            cands, switches=switches, base=base, store=store,
            people=people, contacts_root=contacts_root)
        decision["eye"] = room_eye_state(
            thinking=bool(busy))
        # Sight memory (V40.7): every sight handed to this
        # tick is persisted to forever memory — thought about
        # or not, judged or dropped by the answer path. A sight
        # Wren does not speak about is still remembered, so
        # "what did you see on my screen earlier?" can find
        # it. Master off writes nothing, like every other
        # memory write. Never breaks the tick: a failed
        # persist is silent, the decision still stands.
        try:
            if switches.get("master", True):
                sight_cands = [
                    c for c in cands
                    if isinstance(c, dict)
                    and c.get("kind") == "sight"
                    and (c.get("text") or "").strip()]
                if sight_cands:
                    from tools import forever_memory as _fm
                    mem_path = (Path(base) / "self" / "memories.json"
                                if base else None)
                    mem_store = store
                    if mem_store is None:
                        mem_store = _fm.load_memories(mem_path)
                    for cand in sight_cands:
                        _fm.store_sight(
                            mem_store, cand.get("text") or "",
                            source=cand.get("source") or "camera",
                            at=cand.get("received_at"))
                    _fm.save_memories(mem_store, mem_path)
        except Exception:
            pass
        try:
            board.save(base=base)
        except Exception:
            pass
        return decision
    except Exception as e:
        return {"action": "silent", "candidate": None, "score": 0,
                "reason": "The decider tick could not run (%s) — "
                          "nothing was picked."
                 % e.__class__.__name__,
                "memory": {"memories": [], "people": [],
                           "relationships": [], "thought": None,
                           "killed_by": None},
                "eye": "looking"}


def room_tick_once(base=None, switches=None, busy=False, now=None,
                   hour=None, listening=False, thinking=False,
                   handler=None, extra_candidates=None):
    """One live-room tick (Stage 3 S3-7): run the decider
    tick, then do the tick's own jobs.

    - The eye state for this tick is recorded on the board
      (``last_eye``) and carried on the decision as
      ``eye`` — looking / listening / thinking.
    - A picked room message is marked handled ONLY when a
      reply handler is given: ``handler(decision)`` returns
      the reply words (the brain in production, a stub in
      tests), and the message is marked handled with them.
      With no handler the pick is recorded on the board
      and the message stays unanswered, waiting for the
      chat turn or an explicit reply — the tick only picks,
      it never invents words.
    - A picked "not important now" message is answered by
      the BRAIN, in its own words: what IS important now,
      or whether they want to talk about or do something
      else. The tick carries the facts and a brain prompt
      (``brain_prompt``) and NO canned words — with a
      handler the handler phrases it (the brain in
      production, a stub in tests) and the message is
      marked handled with those words; with no handler the
      decision goes back unhandled, for the caller to
      phrase and mark handled. Nothing is ever answered
      with a fixed line.

    Returns the decision dict (with ``eye`` and, when a
    handler answered, ``reply``). Never raises: a tick
    that cannot run at all returns silence with a plain
    reason, and the queue is untouched."""
    now = now if now is not None else time.time()
    try:
        decision = decider_tick(base=base, switches=switches,
                                busy=busy, now=now, hour=hour,
                                extra_candidates=extra_candidates)
        decision = dict(decision)
        eye = room_eye_state(listening=listening,
                             thinking=thinking or bool(busy))
        decision["eye"] = eye
        try:
            board = load_board(base)
            board.state["last_eye"] = eye
            board.save(base=base)
        except Exception:
            pass
        cand = decision.get("candidate") or {}
        if decision.get("action") != "answer":
            return decision
        if cand.get("kind") != "room_message":
            return decision
        msg_id = cand.get("id")
        if msg_id is None:
            return decision
        # "Not important now" — the brain phrases the ask, in
        # its own words: what IS important now, or whether
        # they want to talk about or do something else. No
        # canned line anywhere on this path. With a handler
        # the handler's words are the reply and the message
        # is marked handled with them; with no handler the
        # decision goes back with the facts and a brain
        # prompt, unhandled, for the caller to phrase.
        if is_not_important_now(cand.get("text") or ""):
            try:
                from tools import say_it as _say
                facts = ("%s said %r is not important now."
                         % (cand.get("author") or "someone",
                            (cand.get("text") or "").strip()))
                brain_prompt = _say.phrase_prompt(
                    "not_important", facts)
            except Exception:
                facts = "something is not important now."
                brain_prompt = ""
            decision = dict(decision)
            decision["action"] = "ask_what_matters"
            decision["reply"] = None
            decision["facts"] = facts
            decision["brain_prompt"] = brain_prompt
            decision["reason"] = (
                "Told that is not important now — the brain "
                "asks what is important now instead, in its "
                "own words.")
            try:
                board = load_board(base)
                board.note_decision(
                    {"action": "ask_what_matters", "candidate": cand,
                     "score": decision.get("score"),
                     "reason": "Told that is not important now."},
                    now=now)
                board.save(base=base)
            except Exception:
                pass
            if handler is None:
                decision["reply_reason"] = (
                    "No reply words were given yet — the brain "
                    "phrases the ask, and the message stays "
                    "unanswered until then.")
                return decision
            try:
                reply = (handler(decision) or "").strip()
            except Exception as e:
                decision["reply_reason"] = (
                    "The reply words could not be made (%s) — "
                    "nothing was sent, nothing was marked handled."
                    % e.__class__.__name__)
                return decision
            if not reply:
                decision["reply_reason"] = (
                    "No reply words came back — nothing was sent, "
                    "nothing was marked handled.")
                return decision
            decision["reply"] = reply
            try:
                from tools import live_room as _live
                path = (Path(base) / "self" / "live_room.json"
                        if base else None)
                _live.mark_handled(msg_id, reply=reply, path=path)
            except Exception:
                pass
            return decision
        if handler is None:
            decision["reply_reason"] = (
                "Picked, but no reply words were given — the "
                "message stays unanswered, waiting for the "
                "chat turn or an explicit reply.")
            return decision
        try:
            reply = (handler(decision) or "").strip()
        except Exception as e:
            decision["reply_reason"] = (
                "The reply words could not be made (%s) — "
                "nothing was sent, nothing was marked handled."
                % e.__class__.__name__)
            return decision
        if not reply:
            decision["reply_reason"] = (
                "No reply words came back — nothing was sent, "
                "nothing was marked handled.")
            return decision
        decision["reply"] = reply
        try:
            from tools import live_room as _live
            path = (Path(base) / "self" / "live_room.json"
                    if base else None)
            _live.mark_handled(msg_id, reply=reply, path=path)
        except Exception:
            pass
        return decision
    except Exception as e:
        return {"action": "silent", "candidate": None, "score": 0,
                "reason": "The room tick could not run (%s) — "
                          "nothing was picked, nothing was marked "
                          "handled." % e.__class__.__name__,
                "memory": {"memories": [], "people": [],
                           "relationships": [], "thought": None,
                           "killed_by": None},
                "eye": "looking"}


def run_room_loop(base=None, switches=None,
                  interval_seconds=DECIDER_TICK_SECONDS,
                  max_ticks=None, busy_fn=None, listening_fn=None,
                  thinking_fn=None, handler=None, sleep_fn=None,
                  on_tick=None, stop_fn=None, now=None, hour=None,
                  extra_candidates=None):
    """The live tick loop (Stage 3 S3-7): run
    ``room_tick_once`` every ``interval_seconds`` (5 s
    starting value) while the room is live. One pick per
    tick, at most — the decider still picks one thing per
    tick, and a busy tick waits and drops nothing.

    ``max_ticks`` caps the run (None = run until
    ``stop_fn`` says stop); ``on_tick(tick_no, decision)``
    is called after each tick; ``sleep_fn`` defaults to
    ``time.sleep`` (a stub in tests, so the loop proves
    without waiting). Returns the list of decisions.
    Never raises — a tick that fails is one silent tick,
    and the loop carries on."""
    decisions = []
    sleep = sleep_fn or time.sleep
    tick_no = 0
    try:
        interval = float(interval_seconds)
    except (TypeError, ValueError):
        interval = float(DECIDER_TICK_SECONDS)
    if interval <= 0:
        interval = float(DECIDER_TICK_SECONDS)
    while True:
        if max_ticks is not None and tick_no >= max_ticks:
            break
        if stop_fn is not None:
            try:
                if stop_fn():
                    break
            except Exception:
                pass
        tick_no += 1
        try:
            busy = bool(busy_fn()) if busy_fn else False
        except Exception:
            busy = False
        try:
            listening = bool(listening_fn()) if listening_fn else False
        except Exception:
            listening = False
        try:
            thinking = bool(thinking_fn()) if thinking_fn else False
        except Exception:
            thinking = False
        try:
            decision = room_tick_once(
                base=base, switches=switches, busy=busy, now=now,
                hour=hour, listening=listening, thinking=thinking,
                handler=handler, extra_candidates=extra_candidates)
        except Exception as e:
            decision = {"action": "silent", "candidate": None,
                        "score": 0,
                        "reason": "The room tick could not run "
                                  "(%s)." % e.__class__.__name__,
                        "eye": "looking"}
        decisions.append(decision)
        if on_tick is not None:
            try:
                on_tick(tick_no, decision)
            except Exception:
                pass
        if max_ticks is not None and tick_no >= max_ticks:
            break
        try:
            sleep(interval)
        except Exception:
            break
    return decisions


def status_summary(base=None):
    """One plain summary for the CLI and the Review tab:
    the board, plus what is waiting right now."""
    try:
        board = load_board(base)
        cands = collect_candidates(base=base)
        counts = {}
        for cand in cands:
            kind = cand.get("kind") or "?"
            counts[kind] = counts.get(kind, 0) + 1
        return board.summary(pending_counts=counts)
    except Exception:
        return ("Decider — the chooser. Mode: sequential, always, "
                "one thing at a time.")
