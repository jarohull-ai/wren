"""Last-turn questions (Phase 2 fix round, Nov 21, 2026) — "What did I
just ask you about?" and "What were we just talking about?"

The brain answered the first from stale memory rows (the
chicken-coop reflection rows) instead of the situation model, which
correctly said the sand question — and it did the same for the
second (p4-04 live: the last turn was "What is my name?" and the
brain answered with the chicken-coop design). The retrieval for
such a question returns old project rows — the answer is not in
the rows at all, it is in the recorded conversation state — so no
retrieval tuning can fix it. A question about the last turn, or
about what the conversation was about, is answered here,
deterministically, from the situation record, before the brain ever
sees the turn. Same shape as the tasks door: forgiving matching
(politeness stripped, full-turn match so a topic object never
matches), plain replies, never raises.

The situation record only holds the last COMPLETED turn: a turn that
timed out never entered it, so after a timeout the answer is the
last completed turn — honest given Wren's own record. The reverse
shape ("what did YOU just say / tell me / ask me?") IS covered here
(V40.10): it asks after Wren's own reply, so it is answered from
the action ledger's latest entry with a ``said`` field, falling
back to the situation record's ``just_happened`` (Wren's last
reply) — never from the brain, and never from the owner's words.
When there is no recorded reply at all it falls through cleanly
(None), the same as the owner shapes on an empty situation.
"""

import re

_LAST_TURN_RES = (
    # "what did I just ask (you) (about)"
    re.compile(r"what did i just ask(?: you)?(?: about)?\??$", re.I),
    # "remind me what I just asked (you) (about)" — "remind me"
    # is not a stripped opener, and the form drops "did".
    re.compile(r"remind me what i just asked(?: you)?(?: about)?\??$",
               re.I),
    # "what did I ask (you) (about)" — no object; a topic ("about
    # the shelter") does not match, so it falls through to recall.
    re.compile(r"what did i ask(?: you)?(?: about)?\??$", re.I),
    # "what did I ask you last" / "what did I just ask last"
    re.compile(r"what did i (?:just )?ask(?: you)? last\??$", re.I),
    # "what have I just asked (you) (about)"
    re.compile(r"what have i just asked(?: you)?(?: about)?\??$", re.I),
    # "what was my last question" / "what was the last question"
    re.compile(r"what was (?:my|the) last question\??$", re.I),
    # "what did I just say"
    re.compile(r"what did i just say\??$", re.I),
    # "what was I (just) asking (about)"
    re.compile(r"what was i (?:just )?asking(?: about)?\??$", re.I),
)

# "What were we (just) talking about?" / "What are we talking
# about?" (D23, fix round, Nov 21): the same stale-rows failure
# as the last-turn question, one turn later — p4-04 live answered
# with the chicken-coop design when the last turn was "What is my
# name?". The answer is the situation record's last turn, in a
# sentence ("We were talking about: ..."). The "you" shape ("what
# were YOU talking about?") is not covered — that asks after
# Wren's own reply, a different record.
_TALKING_ABOUT_RES = (
    re.compile(r"what were we (?:just )?talking about\??$", re.I),
    re.compile(r"what are we talking about\??$", re.I),
    re.compile(r"what was i (?:just )?talking about\??$", re.I),
)

# Reverse shape (V40.10): "what did YOU just say / tell me /
# ask me?" — Wren's own last reply, not the owner's words.
# Full-turn match only, so a topic object ("what did you just
# say about the shelter?") never matches and falls through to
# recall. Each pattern is tagged with the verb it asks after:
# "say" and "tell" are answered "I just said: ...", "ask" is
# answered "I just asked: ...".
_WREN_SAID_RES = (
    ("say", re.compile(r"what did you (?:just )?say\??$", re.I)),
    ("say", re.compile(r"what have you just said\??$", re.I)),
    ("say", re.compile(r"what were you (?:just )?saying\??$", re.I)),
    ("say", re.compile(r"remind me what you (?:just )?said\??$",
                        re.I)),
    ("tell", re.compile(r"what did you (?:just )?tell me\??$",
                         re.I)),
    ("tell", re.compile(r"what have you just told me\??$", re.I)),
    ("tell", re.compile(r"what did you tell me\??$", re.I)),
    ("ask", re.compile(r"what did you (?:just )?ask me\??$", re.I)),
    ("ask", re.compile(r"what have you just asked me\??$", re.I)),
    ("ask", re.compile(r"what did you ask me\??$", re.I)),
)


def is_last_turn_question(text):
    """True when the whole turn asks what the owner just asked —
    no topic object, so a recall question never matches. Never
    raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return False
        return any(p.search(stripped) for p in _LAST_TURN_RES)
    except Exception:
        return False


def is_talking_about_question(text):
    """True when the whole turn asks what the conversation was
    about — "what were we (just) talking about", "what are we
    talking about", "what was I (just) talking about". A topic
    object ("about the shelter") never matches, so a recall
    question falls through. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return False
        return any(p.search(stripped) for p in _TALKING_ABOUT_RES)
    except Exception:
        return False


def is_wren_said_question(text):
    """True when the whole turn asks what WREN just said / told
    / asked — "what did you just say?", "what did you just tell
    me?", "what did you just ask me?". No topic object, so a
    recall question never matches. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return False
        return any(p.search(stripped) for _kind, p in _WREN_SAID_RES)
    except Exception:
        return False


def _wren_said_kind(text):
    """The verb the reverse question asks after: "say", "tell"
    or "ask" — or None when it is not a reverse question.
    Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        for kind, pattern in _WREN_SAID_RES:
            if pattern.search(stripped):
                return kind
        return None
    except Exception:
        return None


def _wren_last_said(base=None):
    """Wren's own last reply, deterministically: the action
    ledger's most recent entry with a ``said`` field, falling
    back to the situation record's ``just_happened``. "" when
    nothing is recorded. Never raises."""
    try:
        from tools import action_ledger as _ledger
        for entry in _ledger.recent(base, n=20):
            said = (entry.get("said") or "").strip()
            if said:
                return said
    except Exception:
        pass
    try:
        from tools import dialogue_state as _ds
        return (_ds.situation(base=base).get("just_happened")
                or "").strip()
    except Exception:
        return ""


def handle_chat_turn(text, base=None):
    """A last-turn question in chat: answered from the situation
    record ("You just asked: <last turn>"). A talking-about
    question is answered the same way ("We were talking about:
    <last turn>"). A reverse question ("what did you just say?")
    is answered from Wren's own last reply ("I just said:
    <reply>"), or "I just asked: <reply>" for the ask-me shape.
    Returns the plain reply, or None when the turn is none of
    these, or nothing is recorded. Never raises."""
    try:
        kind = _wren_said_kind(text)
        if kind is not None:
            said = _wren_last_said(base=base)
            if not said:
                return None
            if kind == "ask":
                return "I just asked: %s" % said
            return "I just said: %s" % said
        talking = is_talking_about_question(text)
        if not talking and not is_last_turn_question(text):
            return None
        from tools import dialogue_state as _ds
        sit = _ds.situation(base=base)
        what = (sit.get("what") or "").strip()
        if not what:
            return None
        if talking:
            return "We were talking about: %s" % what
        return "You just asked: %s" % what
    except Exception:
        return None
