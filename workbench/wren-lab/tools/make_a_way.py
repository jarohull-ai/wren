"""The make-a-way offer (Nov 15, 2026, Stage 2) — the
deterministic route for "I can't do that yet".

The brain is already taught to try to make a way
(tools/capabilities.py: the make-a-way teaching reaches its
prompt). What was missing was a deterministic route: a turn
no door claims fell through to the brain, which could only
reply about it. This door is that route, and it runs LAST in
the door chain — only a turn no other door claimed can reach
it.

- The trigger: a turn that starts with a doing verb ("make",
  "build", "sort", "fix", "automate" ...) or "make a way to
  X" / "can you <verb> ...", with a real task in it — not a
  greeting, not "how are you", not a bare pronoun ("do
  that" is a follow-on, handled before this door).
- The offer: the facts go to the brain and the brain reasons
  about them and explains them in its own words, fresh every
  time (V37, no canned replies) — that it cannot do that yet,
  and the three ways forward: write a program for it, look it
  up, or be taught. The turn is remembered (one pending offer).
  The plain offer sentence is only the fallback when the brain
  is genuinely unavailable, and the reply is checked to carry
  all three ways before it is shown, so a varied reply still
  tells her how to answer ("yes", "look it up", "teach me").
- The answers: "yes" writes the program in the
  write-and-test place (proven by one clean run, or a plain
  give-up — never a guessed program); "look it up" runs the
  research door; "teach me" starts a teach-me lesson named
  with her own words for the task; "no" drops it, plainly.

Boundaries that never move: the route never touches Wren's
own code (write-and-test only writes workbench/ programs),
never system files, never pretends to be the owner, never
shares or uploads anything.

Stdlib only. Never raises.
"""

import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# Doing verbs that start a make-a-way turn. Only verbs no
# door already owns — "open" is the desktop door's, "remind"
# is the tracker door's, "turn" is the switch door's.
_MAKE_VERBS = (
    "make", "build", "create", "write", "run", "sort", "fix",
    "automate", "organise", "organize", "convert", "handle",
    "arrange", "set up", "set", "do",
)
_MAKE_WAY_RE = re.compile(
    r"\bmake\s+(?:me\s+)?a\s+way\s+to\b|\bfind\s+a\s+way\s+to\b",
    re.I)
_CAN_YOU_RE = re.compile(
    r"^(?:can|could|will|would)\s+you\s+(.+)$", re.I)
_PRONOUNS = frozenset((
    "that", "it", "this", "them", "those", "something",
    "anything", "stuff",
))
_YES = ("yes", "yeah", "yep", "yes please", "go ahead",
        "do it", "write a program", "write it", "make it",
        "try it", "have a go")
_NO = ("no", "nope", "no thanks", "not now", "don't",
       "dont", "never mind", "forget it")
_LOOK_UP = ("look it up", "search for it", "search it",
            "look up how", "search", "look it up for me")
_TEACH = ("teach me", "show me", "teach me how",
          "show me how", "let me teach you")


def _pending_path(base=None):
    root = Path(base) if base else BASE
    return root / "self" / "make_a_way_pending.json"


def _load_pending(base=None):
    try:
        data = json.loads(
            _pending_path(base).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("turn") \
            else None
    except Exception:
        return None


def _save_pending(turn, base=None):
    try:
        p = _pending_path(base)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"turn": turn}),
                       encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception:
        return False


def _clear_pending(base=None):
    try:
        _pending_path(base).unlink(missing_ok=True)
    except Exception:
        pass


def _task_words(text):
    """The content words after the doing verb — the task.
    [] when there is no real task (a bare pronoun, a
    greeting). Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return []
        low = stripped.lower()
        m = _MAKE_WAY_RE.search(low)
        if m:
            rest = stripped[m.end():].strip()
        else:
            m = _CAN_YOU_RE.match(stripped)
            rest = m.group(1).strip() if m else stripped
            # Drop the leading doing verb.
            for verb in sorted(_MAKE_VERBS, key=len, reverse=True):
                if rest.lower().startswith(verb + " ") or \
                        rest.lower() == verb:
                    rest = rest[len(verb):].strip()
                    break
            else:
                return []
        words = [w for w in re.split(r"[^a-z']+", rest.lower())
                 if w and len(w) > 1]
        content = [w for w in words
                   if w not in _PRONOUNS
                   and w not in ("a", "an", "the", "to", "for",
                                 "me", "my", "please")]
        return content
    except Exception:
        return []


def _is_make_turn(text):
    """True when the turn asks Wren to do something no door
    owns — a doing verb with a real task in it. Never
    raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return False
        low = stripped.lower()
        # A negation refuses it ("don't make a way") — the
        # turn falls through to the brain.
        if low.startswith(("don't ", "dont ", "do not ",
                           "never ", "not ")):
            return False
        # A "do you / do I ..." question is a question, not a
        # doing-verb command (mis-routing fix, Nov 20): "do
        # you like me?" asks how Wren feels, it does not tell
        # Wren to do a task — the verb "do" only starts a
        # make-a-way turn when what follows it is a task, not
        # a pronoun starting a question. ("Do that" is a
        # follow-on, handled before this door, and never
        # reaches here as a question.)
        if re.match(r"^do (you|i|we|they|he|she|it)\b", low):
            return False
        # A creative-writing ask is the brain's work, not a
        # program to write (mis-routing fix, Nov 20): "can you
        # write me a poem" is a poem Wren can write in its own
        # words — it never gets the program offer. The rule
        # lives in phrase_match.is_creative_writing, shared
        # with the do-channel gate, so it is one place, not
        # two. "Write a program / script" names code, never a
        # creative piece, so it still offers.
        if _pm.is_creative_writing(text):
            return False
        if _MAKE_WAY_RE.search(low):
            return bool(_task_words(text))
        m = _CAN_YOU_RE.match(stripped)
        if m:
            rest = m.group(1).strip().lower()
            first = rest.split(None, 1)[0] if rest else ""
            if first in _MAKE_VERBS:
                return bool(_task_words(text))
            return False
        first = low.split(None, 1)[0]
        if first in _MAKE_VERBS:
            return bool(_task_words(text))
        return False
    except Exception:
        return False


def _lesson_name(turn):
    """The teach-me lesson name, in her own words: the task
    after the doing verb. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(turn or "")
        m = _MAKE_WAY_RE.search(stripped)
        if m:
            return stripped[m.end():].strip(" ,.") or "that"
        m = _CAN_YOU_RE.match(stripped)
        rest = m.group(1).strip() if m else stripped
        for verb in sorted(_MAKE_VERBS, key=len, reverse=True):
            if rest.lower().startswith(verb + " "):
                rest = rest[len(verb):].strip()
                break
        return rest.strip(" ,.") or "that"
    except Exception:
        return "that"


def handle_chat_turn(text, switches=None, base=None,
                     writer=None, generate_fn=None):
    """A make-a-way turn in chat. Returns the reply string,
    or None when the turn is not one. Never raises.

    ``writer`` is the test seam for the write-and-test
    route: a callable writing a program for a purpose. In
    production it is None (the loaded brain writes).
    ``generate_fn`` is the test seam for the brain-reasoned
    offer and decline: a callable with the shape of
    ``brain.generate``; None means the real brain. The offer
    and the decline are the brain's own words (V37, no canned
    replies) — the facts go to the brain, it thinks about what
    happened and what to do, and explains it in its own words,
    with the plain sentence only as the fallback when the
    brain is genuinely unavailable."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        low = stripped.lower()
        # An outstanding offer answers first.
        pend = _load_pending(base=base)
        if pend is not None:
            turn = pend.get("turn") or ""
            if _pm.match_exact(stripped, _YES):
                _clear_pending(base=base)
                from tools import write_and_test as _wt
                return _wt.handle_chat_turn(
                    "write a program to %s"
                    % _lesson_name(turn),
                    switches=switches, base=base, writer=writer)
            if _pm.match_exact(stripped, _LOOK_UP):
                _clear_pending(base=base)
                # (Nov 22, B4 fix — the research door retired as
                # an answerer: the lookup runs through the
                # do-channel and its observation is stashed under
                # the ORIGINAL turn text, then this returns None
                # so the turn falls through to decide(), whose
                # stash-check sends it straight to the talk reply
                # — the brain answers with the result in view.
                # A refusal (network off) is the brain-reasoned
                # refusal itself, returned as the reply. A failed
                # search is stashed as the error, so the brain
                # explains the failure instead of the turn dying
                # silently.)
                from tools import do_channel as _dc
                _query = "how to %s" % _lesson_name(turn)
                try:
                    _execd = _dc.execute(
                        "research", {"query": _query},
                        switches, shortlist=["research"],
                        base=base, asked=_query,
                        generate_fn=generate_fn)
                except Exception:
                    _execd = None
                if isinstance(_execd, dict):
                    if _execd.get("refusal"):
                        return _execd["refusal"]
                    _obs = (_execd.get("observation")
                            or _execd.get("error") or "")
                    if _obs:
                        _dc.stash_observation(
                            text, _obs, action="research",
                            ok=bool(_execd.get("observation")))
                return None
            if _pm.match_exact(stripped, _TEACH):
                _clear_pending(base=base)
                from tools import teach_me as _tm
                return _tm.handle_chat_turn(
                    "teach you %s" % _lesson_name(turn),
                    switches=switches, base=base)
            if _pm.match_exact(stripped, _NO):
                _clear_pending(base=base)
                from tools import reasoned as _reasoned
                return _reasoned.explain(
                    "The owner said no to your offer to make a "
                    "way to %s. They do not want you to try that "
                    "one." % _lesson_name(turn),
                    "Okay — I won't try that one. Ask me any time "
                    "and I'll have another go.",
                    must_mention=("won't try",),
                    generate_fn=generate_fn)
            _clear_pending(base=base)
            # Not an answer — the offer lapses and the turn
            # carries on as a new turn.
        # A fresh make-a-way turn: offer, never just reply.
        if not _is_make_turn(text):
            return None
        _save_pending(stripped, base=base)
        from tools import reasoned as _reasoned
        return _reasoned.explain(
            "The owner asked you to %s. You have no way to do "
            "that yet — no part of you owns that task, and you "
            "cannot do it as it stands. You could try to make a "
            "way: write a small program for it and test it, "
            "look it up online, or the owner could teach you "
            "how. Tell the owner, in your own words, that you "
            "cannot do it yet, and offer those three ways — and "
            "tell them they can answer with 'yes', or 'look it "
            "up', or 'teach me'." % _lesson_name(stripped),
            "I can't do that yet. Want me to try to make a "
            "way? I can write a program for it, look it up, "
            "or you can teach me how. Say yes and I'll "
            "write the program, or say 'look it up' or "
            "'teach me'.",
            must_mention=("look it up", "teach", "program", "yes"),
            generate_fn=generate_fn)
    except Exception:
        return None
