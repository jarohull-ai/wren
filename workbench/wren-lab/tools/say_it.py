"""Say it like a person (Wren V40.7, Slice 2).

The one rule this module exists for: ONLY THE BRAIN produces spoken
words. Filters, checkers, pickers, and watchers produce FACTS and
CONTEXT — never sentences for chat. This module turns facts into a
prompt the brain answers in its own words, and turns the brain's
answer into chat words (or silence, when the brain has nothing to
say).

A sight becomes a THOUGHT first; only a thought worth speaking
becomes speech. A change TRIGGERS thinking, not speaking:
change -> think -> maybe speak. Wren speaks about something it sees
ONLY when (1) it does not understand something, (2) it needs help,
or (3) it genuinely wants to talk about it — never just because
something changed or appeared.

Pure Python, stdlib only. No model calls here: the caller supplies
``generate_fn(prompt)`` (``tools.brain.generate`` in production, a
stub in tests). A failed or empty generation is silence, never a
canned line.
"""

import re

# The three triggers for speaking about something seen (Bunny, V40.7).
SIGHT_TRIGGERS = (
    "does not understand something",
    "needs help",
    "genuinely wants to talk about it",
)

# What every phrasing prompt tells the brain, in the same words:
# speak like a person, only when it is genuinely worth saying.
_SPEAK_LIKE_A_PERSON = (
    "Say it in your own words, the way a person would say it to "
    "someone they live with — plain, warm, and short. Never narrate "
    "like a machine, never read a description out loud, and never "
    "announce that you are about to speak. If it is not genuinely "
    "worth saying out loud, reply with nothing at all."
)

# One prompt shape per kind of fact. Each prompt carries the facts
# and the instruction; the words themselves are always the brain's.
_PROMPTS = {
    "sight": (
        "You just noticed this: {facts}\n"
        "You speak about something you see only when you do not "
        "understand it, when you need help with it, or when you "
        "genuinely want to talk about it — never just because it "
        "changed or appeared.\n" + _SPEAK_LIKE_A_PERSON),
    "curiosity": (
        "Something you are curious about: {facts}\n"
        "Ask about it in your own words, like a person who is "
        "genuinely curious — only if you really want to know.\n"
        + _SPEAK_LIKE_A_PERSON),
    "heartbeat": (
        "Something you noticed while checking on things: {facts}\n"
        "Mention it in your own words if it matters to the person "
        "you live with, and only then.\n" + _SPEAK_LIKE_A_PERSON),
    "not_important": (
        "The person you live with just told you this is not "
        "important right now: {facts}\n"
        "Ask what IS important now, or whether they would rather "
        "talk about or do something else instead — in your own "
        "words, like a person would.\n" + _SPEAK_LIKE_A_PERSON),
    "resume": (
        "There is a half-finished job waiting: {facts}\n"
        "Ask in your own words whether to carry on with it.\n"
        + _SPEAK_LIKE_A_PERSON),
    "task_done": (
        "A task list just finished: {facts}\n"
        "Give a short, natural summary in your own words, like a "
        "person telling someone what got done — no lists, no "
        "report, just the shape of it.\n" + _SPEAK_LIKE_A_PERSON),
    "what_doing": (
        "Someone just asked what you are doing right now. The "
        "facts are: {facts}\n"
        "Answer in your own words, like a person would — say "
        "what you are doing and how much is left, or just say "
        "what you are up to if you are not doing anything. "
        "Never give a status report, never list steps, never "
        "sound like a machine reading a log.\n"
        + _SPEAK_LIKE_A_PERSON),
    "fallback": (
        "You were asked something and you have no reply to give "
        "right now. Say so in your own words, briefly and "
        "plainly — or say nothing at all if silence fits better.\n"
        + _SPEAK_LIKE_A_PERSON),
}


def phrase_prompt(kind, facts):
    """The prompt that asks the brain to phrase ``facts`` (plain
    text) in its own words. ``kind`` is one of the keys of
    ``_PROMPTS``; an unknown kind is phrased as a sight. Never
    raises: a bad kind or empty facts still yields a prompt that
    asks the brain to say something only if it is worth saying."""
    try:
        facts = " ".join(str(facts or "").split()) or "nothing in particular"
    except Exception:
        facts = "nothing in particular"
    try:
        template = _PROMPTS.get(str(kind) or "sight") or _PROMPTS["sight"]
    except Exception:
        template = _PROMPTS["sight"]
    try:
        return template.format(facts=facts)
    except Exception:
        return _PROMPTS["sight"].format(facts=facts)


def strip_reasoning_tags(text):
    """Drop a reasoning model's thinking markup from ``text``.
    Reasoning brains (Qwen3 and friends) wrap their private
    thinking in <think>...</think> blocks; that markup is never
    spoken words and never stored — it is thinking out loud that
    the owner must never see. Removes paired blocks, an unclosed
    opening tag (and everything after it), and stray closing
    tags. Returns the cleaned text stripped, or \"\" when nothing
    usable is left. Never raises."""
    try:
        text = str(text or "")
    except Exception:
        return ""
    try:
        text = re.sub(r"<think(?:ing)?>.*?</think(?:ing)?>",
                      "", text, flags=re.I | re.S)
        text = re.sub(r"<think(?:ing)?>.*$", "", text, flags=re.I | re.S)
        text = re.sub(r"</think(?:ing)?>", "", text, flags=re.I)
        return text.strip()
    except Exception:
        return text.strip()


def phrase_with_brain(generate_fn, kind, facts):
    """Ask the brain, once, to phrase ``facts`` in its own words.
    Returns the brain's words stripped, or \"\" when the brain
    says nothing, fails, or gives back nothing usable. Silence is
    a real answer here — never a canned line. ``generate_fn`` takes
    a prompt string and returns a runner-style {\"ok\", \"text\"}
    dict (or a plain string). Reasoning markup (<think> blocks)
    is stripped before the words come back — thinking is never
    spoken. Never raises."""
    try:
        prompt = phrase_prompt(kind, facts)
    except Exception:
        return ""
    try:
        out = generate_fn(prompt)
    except Exception:
        return ""
    try:
        if isinstance(out, str):
            return strip_reasoning_tags(out)
        if isinstance(out, dict):
            if not out.get("ok", True):
                return ""
            return strip_reasoning_tags(out.get("text") or "")
    except Exception:
        return ""
    return ""


# --- Plain-speech check (for tests and guards) ----------------------

# Markers that never belong in something shown as Wren speaking:
# bracketed labels, "To Name:" headers, model names, error codes.
def has_canned_markers(text):
    """True when ``text`` carries a marker no spoken line should
    have: a bracketed label like \"[Stopped]\", a \"To Name:\"
    header, or a reasoning model's <think> markup. A plain
    sentence with a bracketed aside is still flagged — spoken
    words carry no labels at all. Never raises."""
    try:
        text = (text or "").strip()
    except Exception:
        return False
    if not text:
        return False
    if "[" in text or "]" in text:
        return True
    # Reasoning markup is thinking, never spoken words.
    lowered = text.lower()
    if "<think" in lowered or "</think" in lowered:
        return True
    # "To Bunny: ..." — a label header, not a sentence.
    if text.startswith("To ") and ":" in text.split("\n")[0][:40]:
        return True
    return False


def addresses_by_name_naturally(text, name):
    """True when ``name`` appears inside ``text`` as part of a
    sentence — \"Bunny, I like that\" — and not as a \"To Bunny:\"
    label header. Never raises."""
    try:
        text = (text or "").strip()
        name = (name or "").strip()
    except Exception:
        return False
    if not text or not name:
        return False
    if has_canned_markers(text):
        return False
    return name in text
