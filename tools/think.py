"""Proactive think-and-speak for Wren PC (V15, #3; proactive
chattiness rework, Nov 13, 2026).

Wren speaks up on its own from what it genuinely has — and,
since the rework, from what its senses are bringing in right
now. The rules Bunny set for this (Nov 13 ~21:44–23:41 CST):

- A random 3-15 minute delay, re-rolled every tick; 15 minutes
  to 2 hours in the background. "Talk more" shortens it (1-5
  minutes); a lively room shortens it too (chattiness scales
  with how much is happening, §12.2 of the design note).
- Never while busy: speaking, listening, thinking, or typing.
- NO quiet hours: no fixed 22:00-07:00 window anywhere — the
  owner tells Wren (talk more / stay quiet / "that's enough"),
  and Wren decides for itself from live context.
- NO fixed anti-nagging timers: the 30-minute spoken gap, the
  24-hour/topic cooldown, and the 5-minute grace are gone.
  What replaces them is the RESPONSE WINDOW (§12.2): after
  Wren speaks unprompted and gets no reply, it does not speak
  again until something NEW happens — she responds, or a new
  scored event arrives. And repetition is prevented by CONTENT,
  not the clock: a thought whose content words overlap what was
  already spoken by more than 70% stays silent.
- A thought speaks only into a REAL PAUSE (no typing or talking
  for about 10 minutes in text mode) — and one thought per
  pause: a second unprompted thought waits for a new pause.
- No per-hour limits of any kind: Wren decides the timing
  itself.

The picker order in text mode (§12.4): (1) a notebook wonder
whose return condition just fired, (2) a curiosity — chained
ones first, from the last answer, (3) a research result, (4) a
due follow-up or open loop, (5) a memory worth re-surfacing,
(6) a letter waiting. Sense-mode thoughts (from the senses
stream) are judged first — they are live — through the
three-way decide (speak now / stay quiet / remember for later).

A thought is picked from what Wren genuinely has. Nothing is
invented to have something to say — when there is nothing
worth saying, the picker returns None and the tick stays
quiet. Delivery goes through the thought tray
(tools/thought_tray.py): the thought parks there and the GUI
releases it into chat at the next real pause, never
interrupting chat.

Stdlib only. Pure logic — the GUI timer and the CLI tick call
pick() and deliver through the tray. Never raises.
"""

import random
import re
import time

# Same timings as the Androids (ThinkPicker / ThinkWorker).
MIN_FOREGROUND_SECONDS = 3 * 60       # 3 minutes
MAX_FOREGROUND_SECONDS = 15 * 60      # 15 minutes
MIN_BACKGROUND_SECONDS = 15 * 60      # 15 minutes
MAX_BACKGROUND_SECONDS = 2 * 60 * 60  # 2 hours
# "Talk more" shortens the foreground roller (starting guess).
MIN_TALK_MORE_SECONDS = 1 * 60        # 1 minute
MAX_TALK_MORE_SECONDS = 5 * 60        # 5 minutes
# A real pause in text mode: no typing or talking for about
# 10 minutes (design note idea T1, starting guess). A thought
# speaks only into a pause like this, never over her.
IDLE_PAUSE_SECONDS = 10 * 60
# Content overlap over this with what was already spoken is
# the same thought, already said (§12.1).
REPEAT_OVERLAP = 0.7


def next_foreground_delay(rng=None):
    """A fresh random 3-15 minute delay, in seconds."""
    rng = rng or random
    return rng.randint(MIN_FOREGROUND_SECONDS, MAX_FOREGROUND_SECONDS)


def next_background_delay(rng=None):
    """A fresh random 15-minute-to-2-hour delay, in seconds."""
    rng = rng or random
    return rng.randint(MIN_BACKGROUND_SECONDS, MAX_BACKGROUND_SECONDS)


def next_talk_more_delay(rng=None):
    """A fresh random 1-5 minute delay, in seconds — the
    "talk more" roller."""
    rng = rng or random
    return rng.randint(MIN_TALK_MORE_SECONDS, MAX_TALK_MORE_SECONDS)


def is_real_pause(last_owner_at, busy=False, now=None,
                  idle_seconds=IDLE_PAUSE_SECONDS):
    """Is now a real pause? Not busy, and the owner has not
    typed or talked for about 10 minutes (or nothing is
    recorded yet). Returns (ok, reason) — reason is plain
    words when not ok."""
    now = now if now is not None else time.time()
    if busy:
        return False, "busy — speaking, listening, thinking, or typing"
    if last_owner_at is not None:
        try:
            if now - float(last_owner_at) < idle_seconds:
                return False, ("the owner was active less than "
                               "10 minutes ago")
        except (TypeError, ValueError):
            pass
    return True, ""


# A genuine-worth-saying bar for unprompted speech (V40.7 Slice 2):
# even when the response window is open, Wren does not speak
# unprompted twice in quick succession — a short cooldown so it
# does not chatter. The response window still rules (no reply and
# no new event means silence); the cooldown only adds a floor
# between one unprompted speak and the next.
UNPROMPTED_MIN_GAP_SECONDS = 5 * 60


def should_speak(now=None, last_spoken_at=None, last_owner_at=None,
                 busy=False, hour=None, snoozed=False,
                 last_unprompted_at=None, last_scored_event_at=None,
                 worth_saying=None,
                 min_gap_seconds=UNPROMPTED_MIN_GAP_SECONDS):
    """The full guard, in one place: busy, a snooze, the
    response window, the genuine-worth-saying bar, and the
    unprompted cooldown. No quiet hours, no 30-minute gap, no
    5-minute grace, no per-hour limit — those are gone (Bunny,
    Nov 13 ~21:53). ``hour`` is accepted and ignored (kept so
    older callers still work). ``worth_saying`` is the caller's
    judgement on THIS thought: False means it is not genuinely
    worth saying out loud, so Wren stays quiet; None means the
    caller did not judge, and the thought is taken as worth
    saying (the sources that pick thoughts judge worth at the
    source). ``min_gap_seconds`` is the cooldown between one
    unprompted speak and the next. Returns (ok, reason) —
    reason is plain words when not ok."""
    now = now if now is not None else time.time()
    if busy:
        return False, "busy — speaking, listening, thinking, or typing"
    if snoozed:
        return False, "staying quiet for a while"
    if worth_saying is False:
        return False, "nothing here is genuinely worth saying out loud"
    if last_unprompted_at is not None:
        try:
            last_unprompted_at = float(last_unprompted_at)
            try:
                gap = float(min_gap_seconds)
            except (TypeError, ValueError):
                gap = UNPROMPTED_MIN_GAP_SECONDS
            if gap > 0 and now - last_unprompted_at < gap:
                return False, ("spoke up a moment ago — giving it a "
                               "rest before speaking up again")
            responded = (last_owner_at is not None
                         and float(last_owner_at) > last_unprompted_at)
            new_event = (last_scored_event_at is not None
                         and float(last_scored_event_at)
                         > last_unprompted_at)
            if not responded and not new_event:
                return False, ("she didn't answer the last one — "
                               "waiting for something new")
        except (TypeError, ValueError):
            pass
    return True, ""


# What makes a thought need working through, in the thinker's
# own judgement (Bunny, Nov 12 ~05:53 — reasoning-heavy is
# Wren's call). These are shapes, not topics: there is no list
# of task types that always (or never) get reasoning. A thought
# needs step-by-step thinking when it asks why, weighs options,
# plans steps, works something out, or holds two things that
# do not fit together. A plain observation, greeting, or single
# fact does not.
_REASONING_MARKERS = (
    ("why", ("why ", "why?", "what caused", "what made", "how come",
             "what went wrong", "what is wrong")),
    ("weighing options", ("versus", " vs ", "which one", "should i",
                          "decide", "choose between", "compare",
                          "trade-off", "tradeoff", "pros and cons",
                          "better to")),
    ("planning steps", ("plan", "steps", "first,", "how do i",
                        "how to", "figure out", "work out",
                        "what should happen")),
    ("working it out", ("how much", "how many", "total",
                        "calculate", "add up", "how long will")),
    ("does not fit together", ("doesn't match", "does not match",
                               "doesn't fit", "does not fit",
                               "contradict", "on the other hand",
                               "but that can't")),
)


def decide_reasoning(text):
    """Wren decides for itself whether this thought needs
    thinking through step by step (Bunny, Nov 12 ~05:53).
    Returns {"task": "reason" or None, "reason": plain words}.
    The task name is the reasoning path's generic why-task; the
    thought itself is the prompt. The decision is about the
    thought's shape (see _REASONING_MARKERS), never its topic,
    and the caller records it on the thought so it is visible,
    never silent. Never raises."""
    try:
        lowered = (" " + (text or "").strip().lower() + " ")
        for kind, markers in _REASONING_MARKERS:
            for marker in markers:
                if marker in lowered:
                    return {"task": "reason",
                            "reason": ("this thought %s — %r"
                                       % (kind, marker.strip()))}
        return {"task": None,
                "reason": "a plain thought — nothing to work through"}
    except Exception:
        return {"task": None, "reason": "could not be judged"}


def proactive_allowed(switches):
    """May a proactive thought be picked at all? The gate, in
    one place, so the CLI tick and the GUI tick cannot drift
    apart. Master off means nothing
    proactive happens — no think thoughts, no follow-ups, no
    surfacing. Think-and-speak (or Alive, which bundles it)
    must be on. Returns (ok, reason) — reason is plain words
    when not ok."""
    s = switches or {}
    if s.get("master") is False:
        return False, "Master switch is OFF — turn it on in the Switches tab to use it."
    if not s.get("proactive_think_speak") and not s.get("alive_mode"):
        return False, "think-and-speak is off"
    return True, ""


def pick_research_question(base=None, today=None):
    """The research loop's pick, for the think tick (Stage 3
    S3-3): exactly one open question from the "still don't
    know" list — the one blocking the most work, else the
    oldest unanswered — and only when its retry date has
    arrived. Returns the question text, or None when nothing
    is due. Picking only: no web call, no research, no
    memory write — the question itself is what gets asked
    in chat, in the owner's words. Never raises."""
    try:
        from tools import research_loop as loop
        row = loop.pick_one_open_question(base=base, today=today)
    except Exception:
        return None
    if not row:
        return None
    question = (row.get("question") or "").strip()
    return question or None


def research_thought(switches, now=None):
    """One research result as a thought, or None (Stage 4
    decisions step, Bunny Nov 12 ~05:53, and the proactive
    rework Nov 13: the research loop may start a thought on
    its own whenever it wants, not only answer what is
    already open). Research auto-runs when nothing higher
    is worth saying and one open research question is due:
    Wren looks it up itself instead of asking the owner in
    chat. The same guards as the owner-invoked
    `research-loop tick` apply: the network gate and the web
    switch must allow it. Guardrails stay: trusted sources
    only, findings go to the claim ledger with confidence,
    never to memory, never presented as fact when unverified,
    and a gap keeps its retry date. The result becomes a
    thought (what was found, or what could not be verified).
    Never raises."""
    try:
        question = pick_research_question()
        if not question:
            return None
        from tools import research_loop as loop
        from tools import research as researchmod
        gate = researchmod.network_gate()
        web_on = (switches or {}).get("web", True)
        if gate or not web_on:
            return None
        try:
            result = loop.tick(
                file_search_fn=loop._default_file_search)
        except Exception:
            return None
        summary = loop.summarize_for_chat(result)
        if not summary:
            return None
        asked = (result.get("question") or question).strip()
        return {"text": summary, "topic": asked,
                "is_question": False, "source": "research_loop"}
    except Exception:
        return None


def _is_repeat(text, spoken_texts):
    """True when this thought is one already spoken: its
    content words overlap something spoken before by more
    than 70%. Repetition is prevented by content, not the
    clock. Never raises."""
    try:
        from tools import senses_stream as streammod
        for spoken in (spoken_texts or []):
            if streammod.content_overlap(text or "", spoken or "") \
                    > REPEAT_OVERLAP:
                return True
        return False
    except Exception:
        return False


def _dearest_first(followups):
    """Follow-ups about one of the people who matter most
    (the self-summary's dearest list, tools/self_guide.py)
    come before the rest — stable, so among the dearest ones
    and among the rest the caller's order is kept. A missing
    or empty summary means no dearest names and the order is
    unchanged. Never raises."""
    items = list(followups or [])
    if not items:
        return items
    try:
        from tools import self_guide as _guidemod
        dearest = _guidemod.load_summary().get("dearest") or []
        words = set()
        for name in dearest:
            # No apostrophe in the pattern: "Violet's" must
            # tokenise to "violet", or a possessive never
            # matches the name.
            for w in re.findall(r"[a-z0-9]+", str(name).lower()):
                if len(w) >= 2:
                    words.add(w)
    except Exception:
        return items
    if not words:
        return items
    def _mentions(fu):
        if not isinstance(fu, dict):
            return False
        hay = ((fu.get("question") or "") + " "
               + (fu.get("topic") or "")).lower()
        found = set(re.findall(r"[a-z0-9]+", hay))
        return bool(words & found)
    items.sort(key=lambda fu: 0 if _mentions(fu) else 1)
    return items


def _content_words(text):
    """Content words of ``text`` (lowercased, short words and
    stopwords dropped) — for the memory-relevance check. Never
    raises."""
    try:
        words = re.findall(r"[a-z0-9]+", (text or "").lower())
    except Exception:
        return set()
    stop = {"that", "this", "with", "from", "about", "what", "when",
            "where", "which", "your", "their", "there", "here",
            "have", "been", "were", "will", "would", "could",
            "should", "just", "like", "into", "over", "under",
            "after", "before", "then", "than", "them", "they",
            "said", "says", "told", "tell", "wren"}
    return {w for w in words if len(w) >= 4 and w not in stop}


def _memory_relevant(row, context):
    """Is this memory row worth bringing up? A row surfaces
    only when it is relevant to the current context or Wren
    genuinely wants to mention it (V40.7 Slice 2). An open
    question in memory is a genuine open loop — worth asking
    about. An episodic row needs relevance: a shared content
    word with the current thread, topics, or recent words.
    With no context at all, an episodic row never surfaces —
    a random reminiscence is not worth interrupting for.
    Never raises."""
    try:
        row = row or {}
        text = (row.get("text") or "").strip()
        if not text:
            return False
        if text.endswith("?"):
            return True
        context = context or {}
        hay = " ".join([
            str(context.get("thread") or ""),
            " ".join(str(t) for t in (context.get("topics") or [])),
            str(context.get("text") or ""),
        ])
        ctx_words = _content_words(hay)
        if not ctx_words:
            return False
        row_words = _content_words(
            (row.get("topic") or "") + " " + text)
        return bool(row_words & ctx_words)
    except Exception:
        return False


def pick(curiosities=None, memory_rows=None, now=None,
         followups=None, interests=None, research_fn=None,
         letters_waiting=None, spoken_texts=None, context=None,
         forgot_to_tell=None, calendar=None):
    """Pick one genuine thought to speak, or None.

    Sources, in order (§12.4): a curiosity — chained ones
    first, from the last answer — then a research result,
    then a forgot-to-tell (V40.10, Gate 2 — something Wren
    meant to tell the owner but has not yet), then a
    follow-up ("how did that go?" — a real open loop whose
    time has come, or one Wren judges is worth asking about
    now; follow-ups about one of the people who matter most
    come first — see _dearest_first), then a calendar
    candidate (V40.10, Gate 4 — a plain next event, a
    thought, not an alarm), then a live memory row worth
    re-surfacing, then a letter waiting. (Notebook wonders
    are checked first by the tick itself, before pick is
    called.) Follow-ups, calendar candidates, memories, and
    letters are low-score candidates: they only speak when
    nothing higher is waiting — never a push.
    A thought already spoken (over 70% content overlap with
    something spoken before) is skipped, never repeated.
    Nothing is invented: no candidates, no thought.
    ``research_fn`` is called only when the pick reaches the
    research step — research runs lazily, never on every
    tick. ``context`` is the current context for the
    memory-relevance check (thread, topics, recent words) —
    a memory row surfaces only when it is relevant to it, or
    is itself an open question (see _memory_relevant).
    Returns {"text", "topic", "is_question", "source"} or
    None. Curiosity thoughts carry "spark" (the topic/fact,
    not a sentence) and "needs_brain" — the brain asks in
    its own words at delivery; the text is a context note,
    never words to read out. Follow-up / interest thoughts
    also carry "interest_id" and "trace" (the source they
    came from), so the owner can always ask "why did you
    ask me that?" and get the trace.
    """
    now = now if now is not None else time.time()
    spoken_texts = spoken_texts or []
    try:
        curs = [c for c in (curiosities or [])
                if isinstance(c, dict)]
        # Chained curiosities first — one question leading
        # to the next, from the last answer.
        for cur in curs:
            if not cur.get("chained_from"):
                continue
            if cur.get("status") not in ("open", None):
                continue
            topic = (cur.get("topic") or "").strip()
            spark = (cur.get("spark") or cur.get("question")
                     or "").strip()
            if not topic or _is_repeat(spark or topic, spoken_texts):
                continue
            return {"text": "Curious about %s — %s" % (topic, spark)
                    if spark else "Curious about %s" % topic,
                    "topic": topic, "spark": spark,
                    "is_question": True, "source": "curiosity",
                    "needs_brain": True,
                    "trace": cur.get("source", "")}
        for cur in curs:
            if cur.get("chained_from"):
                continue
            if cur.get("status") not in ("open", None):
                continue
            topic = (cur.get("topic") or "").strip()
            spark = (cur.get("spark") or cur.get("question")
                     or "").strip()
            if not topic or _is_repeat(spark or topic, spoken_texts):
                continue
            return {"text": "Curious about %s — %s" % (topic, spark)
                    if spark else "Curious about %s" % topic,
                    "topic": topic, "spark": spark,
                    "is_question": True, "source": "curiosity",
                    "needs_brain": True,
                    "trace": cur.get("source", "")}
        if research_fn is not None:
            try:
                research = research_fn()
            except Exception:
                research = None
            if isinstance(research, dict):
                text = (research.get("text") or "").strip()
                topic = (research.get("topic") or text).strip()
                if text and not _is_repeat(text, spoken_texts):
                    return {"text": text, "topic": topic,
                            "is_question": False,
                            "source": "research_loop"}
        # Forgot-to-tell (V40.10, Gate 2 — speak up): things
        # Wren meant to tell the owner but has not yet — a
        # message for the owner it never passed on, or a
        # message it decided not to deliver. Above follow-ups,
        # below urgent health (health runs before the picker
        # in the tick, so it always wins). One per release,
        # oldest first: the candidates arrive oldest first and
        # the repeat guard skips one already spoken. The facts
        # are for the brain, never words to read out — the
        # brain phrases the honest admission in its own words.
        for cand in (forgot_to_tell or []):
            if not isinstance(cand, dict):
                continue
            text = (cand.get("text") or "").strip()
            topic = (cand.get("topic") or text).strip()
            if not text or _is_repeat(text, spoken_texts):
                continue
            return {"text": text, "topic": topic,
                    "is_question": False,
                    "source": "forgot_to_tell",
                    "needs_brain": True,
                    "facts": list(cand.get("facts") or [text]),
                    "entry_id": cand.get("entry_id"),
                    "trace": cand.get("kind") or ""}
        for fu in _dearest_first(followups):
            if not isinstance(fu, dict):
                continue
            if fu.get("status") not in ("open", None):
                continue
            question = (fu.get("question") or "").strip()
            topic = (fu.get("topic") or question).strip()
            if not question or _is_repeat(question, spoken_texts):
                continue
            return {"text": question, "topic": topic,
                    "is_question": True, "source": "follow_up",
                    "interest_id": fu.get("id"),
                    "trace": fu.get("source", "")}
        # Calendar (V40.10, Gate 4): a plain next event is a
        # thought, not an alarm — low-score, like a follow-up.
        # A conflict never reaches the picker; it is a finding
        # for the health watch instead. The facts are for the
        # brain, never words to read out — the brain phrases
        # the mention in its own words.
        for cand in (calendar or []):
            if not isinstance(cand, dict):
                continue
            text = (cand.get("text") or "").strip()
            topic = (cand.get("topic") or text).strip()
            if not text or _is_repeat(text, spoken_texts):
                continue
            return {"text": text, "topic": topic,
                    "is_question": False,
                    "source": "calendar",
                    "needs_brain": True,
                    "facts": [text]}
        for row in memory_rows or []:
            if not isinstance(row, dict):
                continue
            text = (row.get("text") or "").strip()
            topic = (row.get("topic") or text).strip()
            if not text or len(text) < 12:
                continue
            if _is_repeat(text, spoken_texts):
                continue
            # Only when relevant to the current context, or an
            # open question Wren genuinely wants to ask — never
            # a random reminiscence (V40.7 Slice 2).
            if not _memory_relevant(row, context):
                continue
            kind = row.get("kind") or ""
            if kind == "episodic" or text.endswith("?"):
                return {"text": text, "topic": topic,
                        "is_question": text.endswith("?"),
                        "source": "memory"}
        for it in interests or []:
            if not isinstance(it, dict):
                continue
            if it.get("status") not in ("open", None):
                continue
            question = (it.get("question") or "").strip()
            topic = (it.get("topic") or question).strip()
            if not question or _is_repeat(question, spoken_texts):
                continue
            return {"text": question, "topic": topic,
                    "is_question": True, "source": "interest",
                    "interest_id": it.get("id"),
                    "trace": it.get("source", "")}
        waiting = list(letters_waiting or [])
        if waiting:
            name = str(waiting[0]).strip()
            text = ("I wrote you a letter — it's waiting in "
                    "Wren's Open Questions.")
            if name and not _is_repeat(text, spoken_texts):
                return {"text": text, "topic": "letter",
                        "is_question": False, "source": "letters"}
    except Exception:
        return None
    return None


class Thinker:
    """Stateful think loop: holds the next-tick time, the last
    spoken time, the texts already spoken (for the content
    dedupe), and the response-window moments. The GUI calls
    tick() from its after() loop; the CLI calls tick() from its
    daemon tick. All state is plain data, so it survives a
    restart when the caller saves it (self/think_state.json)."""

    def __init__(self, state=None):
        state = state or {}
        self.next_at = state.get("next_at")
        self.last_spoken_at = state.get("last_spoken_at")
        self.spoken_topics = dict(state.get("spoken_topics") or {})
        self.last_owner_at = state.get("last_owner_at")
        # Texts already spoken, newest last (kept short) — the
        # content dedupe reads these, not the clock.
        self.last_spoken_texts = list(
            state.get("last_spoken_texts") or [])[-10:]
        # The response window, in the proactive state file
        # (shared with the chat turn and the voice loop) — the
        # thinker's own copies are kept in step here.
        self.last_unprompted_at = state.get("last_unprompted_at")
        self.last_scored_event_at = state.get("last_scored_event_at")
        self.last_stream_at = state.get("last_stream_at")
        # Sights the last tick judged silent, with the reason
        # each stayed silent — session-only, never persisted.
        # The caller reads them to say why nothing was said.
        self.silent_sights = []
        # Last Wren-initiated picture save (V40.10) — the
        # auto-save throttle (at most one per 30 min). Persisted
        # with the rest of the state.
        self.last_auto_save_at = state.get("last_auto_save_at") or 0

    def to_state(self):
        return {"next_at": self.next_at,
                "last_spoken_at": self.last_spoken_at,
                "spoken_topics": dict(self.spoken_topics),
                "last_owner_at": self.last_owner_at,
                "last_spoken_texts": list(self.last_spoken_texts),
                "last_unprompted_at": self.last_unprompted_at,
                "last_scored_event_at": self.last_scored_event_at,
                "last_stream_at": self.last_stream_at,
                "last_auto_save_at": self.last_auto_save_at}

    def _observation_thought(self, observations, switches=None,
                             busy=False, now=None, snoozed=False):
        """One observation as a thought, or None. Observations
        are live and time-sensitive, so they are checked first
        — before curiosities and memories — through the
        board's narration filter, with the board state built
        from this thinker's own spoken record. A plain text
        line is accepted as an observation too ("I saw: ...").
        The observations that stay silent are recorded on
        self.silent_sights with the filter's reason string.
        Never raises."""
        self.silent_sights = []
        observations = observations or []
        if not observations:
            return None
        try:
            from tools import board as boardmod
        except Exception:
            return None
        board_state = {
            "seen_topics": dict(self.spoken_topics),
            "last_spoken_at": self.last_spoken_at,
            "last_spoken_sight_text":
                self.last_spoken_texts[-1]
                if self.last_spoken_texts else None}
        for obs in observations:
            if isinstance(obs, str):
                obs = {"text": obs, "changed": True}
            if not isinstance(obs, dict):
                continue
            speak, reason = boardmod.narration_filter(
                obs, board_state=board_state,
                switches=switches or {}, busy=busy,
                now=now, snoozed=snoozed)
            if speak:
                text = (obs.get("text") or "").strip()
                topic = (obs.get("topic") or " ".join(
                    text.lower().split()[:4])).strip()
                # Wren-initiated save (V40.10): a sight worth the
                # brain's attention may also be worth remembering
                # as a picture. Throttled (at most one auto-save
                # per 30 min) and guarded — it never changes the
                # thought below, and a failed save never breaks it.
                try:
                    from tools import saved_pictures as _savedmod
                    _now = now if now is not None else time.time()
                    if (_now - float(self.last_auto_save_at or 0)
                            >= _savedmod.AUTO_SAVE_MIN_GAP_SECONDS):
                        _kind = (obs.get("kind") or "screen").strip().lower()
                        if _kind not in ("screen", "camera"):
                            _kind = "screen"
                        _ok, _msg, _entry = _savedmod.remember_sight(
                            text, _kind, switches=switches or {},
                            at=_now)
                        if _ok:
                            self.last_auto_save_at = _now
                except Exception:
                    pass
                # The sight description is CONTEXT for the
                # brain, never words to read out: the brain
                # phrases anything said about it, in its own
                # words (V40.7), or says nothing.
                return {"text": text, "topic": topic,
                        "is_question": False, "source": "seeing",
                        "kind": "sight", "needs_brain": True,
                        "facts": text}
            self.silent_sights.append({
                "text": (obs.get("text") or "").strip(),
                "reason": reason})
        return None

    def _stream_thought(self, stream_lines, context=None,
                        switches=None, busy=False, now=None,
                        snoozed=False, proactive=None,
                        proactive_path=None):
        """One senses-stream line as a thought, or None. New
        lines since the last tick are scored by the cheap
        rules (newness / relevance / feeling); the first
        worthy one goes through the three-way decide — speak
        now, stay quiet, or remember for later (parked as a
        wonder in the notebook, with a return condition).
        The decide is rules, never a model call; the brain
        only touches the chosen thought, at delivery. A line
        that scores worthy is a NEW event for the response
        window — it is noted on the shared proactive state
        (when a path is given) and on this thinker's own
        state, so Wren may speak again after a silence.
        Returns (thought_or_None, remembered_wonder_or_None).
        Never raises."""
        now = now if now is not None else time.time()
        proactive = proactive or {}
        try:
            from tools import senses_stream as streammod
            from tools import thinker_notebook as nbmod
        except Exception:
            return None, None
        lines = stream_lines or []
        if not lines:
            return None, None
        last_spoken = (self.last_spoken_texts[-1]
                       if self.last_spoken_texts else "")
        # A real pause right now? Sense-moments are perishable:
        # a worthy line while she is active becomes a wonder
        # (remember for later) or stays quiet — it does not sit
        # in the tray pretending the moment is still happening.
        # Text-mode thoughts (curiosities, memories) are durable
        # and park in the tray instead; the tray releases them
        # at the next real pause.
        pause, _pause_reason = is_real_pause(
            proactive.get("last_owner_activity_at"),
            busy=busy, now=now)
        for line in lines:
            try:
                scored = streammod.score_line(
                    line, context=context or {}, stream=lines)
            except Exception:
                continue
            if not scored.get("worthy"):
                continue
            # A worthy line is a new event: the response
            # window opens again (she may not have answered
            # the last unprompted thought, but something new
            # has happened since).
            self.last_scored_event_at = now
            if proactive_path is not None:
                try:
                    from tools import proactive_state as pstate
                    pstate.note_scored_event(
                        now, path=proactive_path)
                except Exception:
                    pass
            text = (line.get("text") or "").strip()
            topic = " ".join(
                sorted(streammod.content_words(text))[:4])
            candidate = {
                "text": text, "topic": topic,
                "worthy": True, "reasons": scored.get("reasons"),
                "return_condition": _return_condition_for(
                    text, context or {})}
            decision = streammod.decide(candidate, {
                "busy": busy, "snoozed": snoozed,
                "brushed_off": False,
                "repeat": streammod.is_repeat(text, last_spoken),
                "pause": pause,
                "last_unprompted_at":
                    proactive.get("last_unprompted_at"),
                "last_owner_activity_at":
                    proactive.get("last_owner_activity_at"),
                "last_scored_event_at":
                    proactive.get("last_scored_event_at")})
            if decision.get("action") == "speak":
                # A sense moment is CONTEXT for the brain, never
                # words to read out: the brain phrases it, in
                # its own words (V40.7), or lets the moment pass.
                return {"text": text, "topic": topic,
                        "is_question": text.endswith("?"),
                        "source": "senses:%s"
                                  % (line.get("source") or "sense"),
                        "needs_brain": True, "facts": text,
                        "trace": "; ".join(
                            scored.get("reasons") or [])}, None
            if decision.get("action") == "remember":
                wonder = nbmod.add_wonder(
                    text, "senses stream: %s at %s"
                    % (line.get("source") or "sense",
                       time.strftime("%H:%M",
                                     time.localtime(
                                         float(line.get("at") or now)))),
                    honesty=("heard" if (line.get("source") or "")
                             in ("audio", "music") else "saw"),
                    return_condition=candidate["return_condition"])
                return None, wonder
            # Stay quiet: this line is spent. The next worthy
            # line gets its own decide in the same tick.
        return None, None

    def arm(self, now=None, background=False, rng=None,
            density="quiet", talk_more=False):
        """Schedule the next tick, re-rolling the random delay.
        Chattiness scales with how much is happening (§12.2):
        a quiet room takes the long end of the roller, a
        lively or busy one the short end; "talk more" shifts
        the whole scale down a notch (1-5 minutes)."""
        now = now if now is not None else time.time()
        if background:
            delay = next_background_delay(rng)
        elif talk_more:
            delay = next_talk_more_delay(rng)
        elif density in ("lively", "busy"):
            delay = next_foreground_delay(rng)
            delay = max(MIN_FOREGROUND_SECONDS,
                        min(delay, 5 * 60))
        else:
            delay = next_foreground_delay(rng)
            delay = max(12 * 60, delay)
        self.next_at = now + delay
        return self.next_at

    def note_owner_message(self, now=None):
        self.last_owner_at = now if now is not None else time.time()

    def tick(self, curiosities=None, memory_rows=None, busy=False,
             now=None, background=False, rng=None,
             followups=None, interests=None, observations=None,
             switches=None, people_names=None, thread=None,
             watched=None, stream_lines=None, proactive=None,
             notebook_path=None, research_fn=None,
             letters_waiting=None, proactive_path=None,
             health_fn=None, self_review_fn=None,
             forgot_to_tell=None, calendar=None,
             hold_picker=False):
        """One tick: returns a thought dict when one is due and
        allowed, else None. Always re-arms for the next tick, so
        a quiet tick costs nothing and the loop never stalls.
        Notebook wonders whose return condition fired are
        checked first; then live observations through the
        narration filter; then the senses stream through the
        three-way decide; then the health watch (only when
        something is actually wrong); then the picker (chained
        curiosity, research, forgot-to-tell, follow-up, memory,
        letter). One thought at most per tick. A thought that
        is a notebook wonder carries its "wonder_id" — the
        caller marks it spoken when the thought is parked, so
        it is not raised again. ``proactive`` is the shared proactive state dict
        (talk_more / quiet_until / response-window moments);
        when None it is read from the state file. ``health_fn``
        is the health watch: it returns findings (one line +
        fix each) or [] on a healthy machine; None means the
        watch is not wired in this path."""
        now = now if now is not None else time.time()
        if self.next_at is None:
            self.arm(now=now, background=background, rng=rng)
            return None
        if now < self.next_at:
            return None
        try:
            from tools import proactive_state as pstate
            proactive = dict(proactive) if proactive is not None \
                else pstate.load_state(path=proactive_path)
        except Exception:
            proactive = {}
        # The response window reads the shared state, which
        # the chat turn and the voice loop also write.
        self.last_unprompted_at = proactive.get("last_unprompted_at")
        self.last_scored_event_at = proactive.get(
            "last_scored_event_at")
        if self.last_owner_at is None:
            self.last_owner_at = proactive.get(
                "last_owner_activity_at")
        density = "quiet"
        try:
            from tools import senses_stream as streammod
            _count, density = streammod.event_density(
                now=now, context={
                    "people_names": people_names or [],
                    "topics": _topics_of(
                        curiosities, interests, followups),
                    "thread": thread or ""})
        except Exception:
            density = "quiet"
        self.arm(now=now, background=background, rng=rng,
                 density=density,
                 talk_more=bool(proactive.get("talk_more")))
        ok, _reason = should_speak(
            now=now, last_spoken_at=self.last_spoken_at,
            last_owner_at=self.last_owner_at, busy=busy,
            snoozed=bool(proactive.get("quiet_until")
                         and now < float(
                             proactive.get("quiet_until") or 0)),
            last_unprompted_at=self.last_unprompted_at,
            last_scored_event_at=self.last_scored_event_at)
        if not ok:
            return None
        # (1) Notebook wonders whose moment has come — or
        # whose moment never came and have waited long enough
        # (wonders never expire; they are brought up anyway).
        try:
            from tools import thinker_notebook as nbmod
            stream_texts = [(l.get("text") or "")
                            for l in (stream_lines or [])]
            due = nbmod.due_wonders({
                "thread": thread or "",
                "topics": _topics_of(
                    curiosities, interests, followups),
                "events": stream_texts, "now": now},
                now=now, path=notebook_path)
            if due:
                wonder = due[0]
                text = nbmod.wonder_text(
                    wonder, path=notebook_path)
                if text:
                    thought = {"text": text,
                               "topic": (wonder.get("question") or "")[:60],
                               "is_question": True,
                               "source": "notebook",
                               "wonder_id": wonder.get("id"),
                               "trace": wonder.get("source") or ""}
                    self._record_spoken(thought, now)
                    return thought
        except Exception:
            pass
        # (2) Live observations, through the narration filter.
        thought = self._observation_thought(
            observations, switches=switches, busy=busy,
            now=now, snoozed=bool(proactive.get("quiet_until")
                                  and now < float(
                                      proactive.get("quiet_until")
                                      or 0)))
        if thought is not None:
            self._record_spoken(thought, now)
            return thought
        # (3) The senses stream, through the three-way decide.
        context = {"people_names": people_names or [],
                   "topics": _topics_of(
                       curiosities, interests, followups),
                   "thread": thread or "",
                   "watched": watched or []}
        thought, _wonder = self._stream_thought(
            stream_lines, context=context, switches=switches,
            busy=busy, now=now,
            snoozed=bool(proactive.get("quiet_until")
                         and now < float(
                             proactive.get("quiet_until") or 0)),
            proactive=proactive, proactive_path=proactive_path)
        # The lines were read, worthy or not — the cursor
        # moves past them so the next tick reads only new ones.
        if stream_lines:
            try:
                newest = max(float(l.get("at") or 0)
                             for l in stream_lines)
                if newest:
                    self.last_stream_at = newest
            except Exception:
                pass
        if thought is not None:
            self._record_spoken(thought, now)
            return thought
        # (3b) Health watch: Wren checking itself and the
        # machine — it only ever speaks when something is
        # actually wrong (a stale backup, a nearly-full disk, a
        # missing model file, a stuck task). health_fn returns
        # findings (one line + fix each) or [] on a healthy
        # machine; None means the watch is not wired in this
        # path. One thought at most per tick, like the rest —
        # and the watch's own daily dedupe means the same
        # finding never speaks twice on the same day.
        if health_fn is not None:
            try:
                findings = health_fn()
            except Exception:
                findings = []
            if findings:
                lines = []
                for f in findings:
                    if isinstance(f, dict):
                        line = (f.get("line") or "").strip()
                        fix = (f.get("fix") or "").strip()
                        lines.append(
                            (line + (" " + fix if fix else ""))
                            .strip())
                    else:
                        lines.append(str(f).strip())
                lines = [l for l in lines if l]
                if lines:
                    # The findings are FACTS for the brain, never
                    # sentences to read out: the brain phrases
                    # what (if anything) to say about them, in
                    # its own words (V40.7).
                    thought = {"text": "Health watch: "
                               + "\n".join(lines),
                               "topic": "health watch",
                               "is_question": False,
                               "source": "health watch",
                               "needs_brain": True,
                               "facts": lines}
                    self._record_spoken(thought, now)
                    return thought
        # (4) The picker: chained curiosity, research,
        # forgot-to-tell, follow-up, calendar, memory, letter.
        # The memory branch only surfaces a row relevant to
        # the current context (or an open question) — see
        # _memory_relevant. The availability hold (V40.10,
        # Gate 4): while an event is on, non-urgent unprompted
        # speech holds — the picker is skipped, so a queued
        # thought waits until the event ends and is brought up
        # then. Health, wonders, live observations, and the
        # senses stream are NOT held — only the picker.
        if hold_picker:
            thought = None
        else:
            thought = pick(curiosities=curiosities,
                           memory_rows=memory_rows,
                           spoken_texts=self.last_spoken_texts, now=now,
                           followups=followups, interests=interests,
                           research_fn=research_fn,
                           letters_waiting=letters_waiting,
                           forgot_to_tell=forgot_to_tell,
                           calendar=calendar,
                           context={"thread": thread or "",
                                    "topics": _topics_of(
                                        curiosities, interests,
                                        followups)})
        if thought is None:
            # (5) Self-review (V28, item 9): a quiet tick is real
            # downtime — the review takes the next small bounded
            # section, recent first, and updates the summary.
            # It never produces a thought and never speaks; it
            # only moves the watermark and applies what the
            # section changed. A missing or failing review
            # leaves the tick exactly as it was.
            if self_review_fn is not None:
                try:
                    self_review_fn()
                except Exception:
                    pass
            return None
        self._record_spoken(thought, now)
        return thought

    def _record_spoken(self, thought, now):
        """Bookkeeping for a picked thought: last spoken time
        and the spoken text (for the content dedupe). The
        response window's last-unprompted moment is set by
        the DELIVERY (the tray release), not here — parking
        is not speaking."""
        self.last_spoken_at = now
        topic = (thought.get("topic") or "").strip().lower()
        if topic:
            self.spoken_topics[topic] = now
        text = (thought.get("text") or "").strip()
        if text:
            self.last_spoken_texts.append(text)
            self.last_spoken_texts = self.last_spoken_texts[-10:]


def _topics_of(curiosities=None, interests=None, followups=None):
    """The open topics Wren is tracking, for the relevance
    test: curiosity topics, interest topics, follow-up
    topics. Never raises."""
    try:
        topics = []
        for rows in (curiosities or [], interests or [],
                     followups or []):
            for row in rows:
                if isinstance(row, dict):
                    topic = (row.get("topic") or "").strip()
                    if topic:
                        topics.append(topic)
        return topics
    except Exception:
        return []


def _return_condition_for(text, context):
    """A return condition for a remembered stream line: when
    she mentions the thing it was about, bring it up. The
    condition is a topic — the most relevant word in the
    line: a person named in it, an open topic it touches,
    else its first content word. None when nothing in the
    line names anything to return to — then it is
    stay-quiet, not remember. Never raises."""
    try:
        from tools import senses_stream as streammod
        words = streammod.content_words(text)
        if not words:
            return None
        lowered = " " + (text or "").lower() + " "
        for name in (context.get("people_names") or []):
            if name and (" " + str(name).lower() + " ") in lowered:
                return {"kind": "topic", "value": str(name)}
        for topic in (context.get("topics") or []):
            twords = streammod.content_words(topic)
            hit = words & twords
            if hit:
                return {"kind": "topic",
                        "value": sorted(hit)[0]}
        return {"kind": "topic", "value": sorted(words)[0]}
    except Exception:
        return None
