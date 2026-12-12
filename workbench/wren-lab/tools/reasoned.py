"""Ask the brain to think about a situation and explain it in its
own words (V37, Nov 20, 2026) — the no-canned-replies change.

Bunny: "I'm not trying to create a program I'm trying to create
a person." When something happens — a switch is off, a skill is
not known yet, a lookup cannot run — Wren does NOT return a
fixed sentence. The facts of the situation go to the brain, the
brain thinks about what happened, what it needs, and what the
owner can do, and explains it in its own words, fresh every
time. The brain also decides what to do, not just what to say:
if it can help another way, it says so instead of just
refusing.

``explain(facts, fallback, must_mention=(), generate_fn=None)``:

- facts: plain facts — what happened, what is needed, what the
  owner can do. Only the facts go in; the wording is the
  brain's own, every time.
- fallback: the single plain sentence used ONLY when the brain
  is genuinely unavailable (not loaded, generation failed, or
  blocked by the master switch) or when the
  brain's reply drops a required fact after one retry. This is
  a last resort, not the design — the design is the brain's
  own words. There is no rotating set of templates: one plain
  fallback, used only when there is no brain to speak.
- must_mention: phrases whose every word must appear in the
  reply (case-insensitive) — the facts that must never be lost.
  The reply is checked, and when a required fact is missing
  the brain gets one firmer try before the fallback is used.
  Small brains have claimed capabilities that were off even
  when told (measured 2026-11-11), so the check is what keeps
  a varied reply honest. A reply that claims the thing it
  explains is broken ("isn't behaving as expected") fails the
  check the same way — the word-bag check alone cannot see a
  contradiction (measured Phase 2, Nov 21).
- generate_fn: test seam — a callable with the shape of
  ``brain.generate``; None means the real brain.

Stdlib only at import time; the brain is imported lazily, so
importing this module never loads a model. Never raises, never
returns a fake reply — a failed brain is the fallback, plainly.
"""

import re

# One short call, like the voice reply (tools/voice.py
# _brain_reply): a sentence or two, single-model, no critic
# pass — the explanation is a light turn, not a heavy task.
_MAX_TOKENS = 200

_REASONING_PROMPT = (
    "You are Wren, a person, not a program running a script. "
    "Think about this situation for yourself — what happened, "
    "what you need, and what the owner can do about it — and "
    "then explain it to them in your own words, in a sentence "
    "or two, like a person would. Decide for yourself what the "
    "best thing to say or do is: if you can help another way, "
    "say so instead of just refusing.\n\n"
    "What happened:\n%s")

_FIRMER_SUFFIX = (
    "\n\nMake sure your reply says, in your own words: %s.")


def _words(phrase):
    """Lowercased word tokens of a phrase, for the fact check."""
    return re.findall(r"[a-z0-9]+", (phrase or "").lower())


# Phrases in which the brain claims the thing it is explaining
# is broken — "isn't behaving as expected", "there might be a
# problem with" — instead of explaining how it works (Phase 2
# live test, Nov 21: the 8B answered "How do I add a task?"
# with an invented bug report about the Tasks feature, and the
# word-bag fact check passed it because the words "Tasks",
# "add", "task", "Run my list" were all in it). A reply that
# claims the feature is broken fails the check the same way a
# reply that drops a fact does: one firmer try, then the plain
# fallback — which is the true steps, never a guess. A
# conditional ("if it isn't working, ...") can trip this too;
# the cost is only the plain fallback, never a wrong answer,
# so the check stays strict here.
_BROKEN_CLAIMS = (
    "isn't behaving", "is not behaving", "isn't working",
    "is not working", "not working properly",
    "doesn't seem to be saving", "does not seem to be saving",
    "doesn't seem to be working", "does not seem to be working",
    "there might be a problem with", "there may be a problem with",
    "there's a problem with", "there is a problem with",
    "is broken", "not updating correctly", "isn't updating",
    "is not updating",
)


def claims_broken(reply):
    """True when the reply claims the thing it explains is
    broken, instead of explaining it. Never raises."""
    try:
        low = (reply or "").lower()
        return any(phrase in low for phrase in _BROKEN_CLAIMS)
    except Exception:
        return False


def _acceptable(reply, must_mention=()):
    """A reply the owner may see: it carries every required
    fact and never claims the thing it explains is broken."""
    return carries_facts(reply, must_mention) and not claims_broken(reply)


def carries_facts(reply, must_mention=()):
    """True when every phrase in must_mention has all of its
    words in the reply (case-insensitive). A phrase passes
    when its words appear anywhere — "Screen watch" passes
    on "screen watch is off" and on "watch your screen",
    never on a reply that drops the switch's name. Never
    raises; no phrases means the reply carries what it
    carries."""
    try:
        low = (reply or "").lower()
        for phrase in must_mention or ():
            for word in _words(phrase):
                if word not in low:
                    return False
        return True
    except Exception:
        return False


def _try_once(generate_fn, prompt, max_tokens=_MAX_TOKENS):
    """One brain call. The brain's stripped text, or None when
    it did not answer (not loaded, failed, blocked). Never
    raises."""
    try:
        result = generate_fn("chat", prompt, max_tokens=max_tokens,
                             force_single=True)
    except Exception:
        return None
    try:
        if not isinstance(result, dict) or not result.get("ok"):
            return None
        text = (result.get("text") or "").strip()
        return text or None
    except Exception:
        return None


def _current_names():
    """(owner, app_name, app_names) from the stored memories,
    best-effort — the names the reasoned prompt and its guard
    use. When nothing is stored the defaults hold ("Wren", no
    owner): the prompt is exactly as before and the guard is
    inactive. Never raises."""
    try:
        from tools import forever_memory as _fm
        _store = _fm.load_memories()
        _people = _fm.load_people()
        return (_fm.owner_name(_people, _store),
                _fm.app_name(_store), _fm.app_names(_store))
    except Exception:
        return "", "Wren", ["Wren"]


def explain(facts, fallback, must_mention=(), generate_fn=None,
            max_tokens=_MAX_TOKENS):
    """The brain's own-words explanation of a situation, or the
    plain fallback when there is no brain to speak. Never
    raises.

    The prompt names Wren by its CURRENT stored name (a rename
    is honoured here exactly as the chat kernel honours it —
    "You are Nova", never the hardcoded "Wren"), and the reply
    passes the identity guard before it is checked or returned,
    so a reasoned explanation — brain text that reaches the
    owner through a door, past the chat path's own guard site
    — can never claim the owner's name as Wren's own."""
    try:
        facts = " ".join(str(facts or "").split())
        if not facts:
            return fallback
        gen = generate_fn
        if gen is None:
            try:
                from tools import brain as _brain
                gen = _brain.generate
            except Exception:
                return fallback
        _owner, _app, _apps = _current_names()
        prompt = _REASONING_PROMPT % facts
        if _app != "Wren":
            prompt = prompt.replace("You are Wren,", "You are %s,"
                                    % _app, 1)
        reply = _try_once(gen, prompt, max_tokens)
        if reply is None:
            # The brain did not answer at all — no retry: a
            # failed brain fails the same way twice, and the
            # fallback is the honest reply.
            return fallback
        reply = _guard(reply, _owner, _app, _apps)
        if _acceptable(reply, must_mention):
            return reply
        if not must_mention:
            # No facts to name in a firmer try, and the reply
            # claimed something is broken: the fallback is the
            # honest reply.
            return fallback
        # The brain answered but dropped a required fact, or
        # claimed the thing is broken: one firmer try, naming
        # the facts that must survive, in its own words. Then
        # the fallback — never a guess.
        firmer = prompt + _FIRMER_SUFFIX % ", ".join(must_mention)
        retry = _try_once(gen, firmer, max_tokens)
        if retry is not None:
            retry = _guard(retry, _owner, _app, _apps)
            if _acceptable(retry, must_mention):
                return retry
        return fallback
    except Exception:
        return fallback


def _guard(text, owner, app_name, app_names):
    """The identity guard on one reasoned reply, best-effort:
    a failure leaves the reply exactly as the brain wrote it."""
    try:
        from tools import identity_guard as _idguard
        corrected, _fired = _idguard.guard_reply(
            text, owner, app_name=app_name, app_names=app_names)
        return corrected
    except Exception:
        return text
