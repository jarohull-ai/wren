"""Past-talk relevance guard for Wren PC (V15, #23).

"What did we talk about?" is answered only from a memory row
relevant to the question — a named topic must share a real
topic word with the row; a topic-less question only reaches
rows from the last 48 hours; "I don't know" when nothing
qualifies. Never an unrelated recent row, never a guess.

Same shape as NS Android's PastTalk: topic-word match + 48h
window. Pure logic over the JSON store. Never raises.
"""

import re
from datetime import date, timedelta

STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "is", "it",
        "i", "you", "do", "what", "that", "did", "we", "talk", "talked",
        "talking", "about", "say", "said", "told", "tell", "remember"}
PAST_TALK_RE = re.compile(
    r"\bwhat\s+did\s+we\s+talk\s+about\b", re.I)
TOPIC_RE = re.compile(
    r"\bwhat\s+did\s+we\s+talk\s+about\s+(.+?)\s*\??\s*$", re.I)

WINDOW_HOURS = 48


def is_past_talk_question(text):
    """True when the turn asks what we talked about. Forgiving
    (Nov 14): politeness around the question lands, and a
    negation before it refuses it ("don't tell me what we
    talked about" is not a question)."""
    from tools import phrase_match as _pm
    stripped = _pm.strip_politeness(text or "")
    m = PAST_TALK_RE.search(stripped)
    if not m:
        return False
    return not _pm.negated_before(stripped, m.start())


def named_topic(text):
    """The topic named in the question, or "" when none."""
    from tools import phrase_match as _pm
    stripped = _pm.strip_politeness_keep_case(text or "")
    m = TOPIC_RE.search(stripped)
    if not m:
        return ""
    if _pm.negated_before(stripped, m.start()):
        return ""
    topic = m.group(1).strip()
    if topic.lower() in ("", "today", "yesterday", "recently"):
        return ""
    return topic


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
            if len(w) > 2 and w not in STOP}


def is_relevant(row, topic, today=None):
    """A row is relevant when it shares a real topic word with
    the named topic — or, when no topic is named, when the row
    is from the last 48 hours."""
    if not isinstance(row, dict):
        return False
    row_text = (row.get("text") or "") + " " + (row.get("topic") or "")
    if topic:
        topic_words = _words(topic)
        if not topic_words:
            return False
        return bool(topic_words & _words(row_text))
    # Topic-less: only rows from the last 48 hours.
    day = today or date.today().isoformat()
    try:
        today_d = date.fromisoformat(day)
    except ValueError:
        return False
    created = (row.get("created") or row.get("valid_from") or "")[:10]
    try:
        row_d = date.fromisoformat(created)
    except ValueError:
        return False
    return (today_d - row_d) <= timedelta(hours=WINDOW_HOURS)


def filter_relevant(rows, text, today=None):
    """The rows that may answer a past-talk question, newest
    first. Empty when nothing qualifies."""
    topic = named_topic(text)
    out = [r for r in (rows or []) if is_relevant(r, topic, today)]
    out.sort(key=lambda r: (r.get("created") or "", r.get("id", 0)),
             reverse=True)
    return out


def answer_past_talk(store, text, today=None, top_k=3):
    """Answer a past-talk question from relevant rows only.
    Returns {"answer", "rows"} — the answer is "I don't know"
    when nothing qualifies."""
    if not isinstance(store, dict):
        return {"answer": "I don't know.", "rows": []}
    rows = [r for r in store.get("rows", [])
            if r.get("status") == "live"]
    relevant = filter_relevant(rows, text, today)
    if not relevant:
        topic = named_topic(text)
        if topic:
            return {"answer": ("I don't know — we haven't talked "
                               "about %s that I can find." % topic),
                    "rows": []}
        return {"answer": ("I don't know — nothing from the last "
                           "two days stands out to me."),
                "rows": []}
    lines = ["We talked about:"]
    for row in relevant[:top_k]:
        lines.append("- %s" % (row.get("text") or ""))
    return {"answer": "\n".join(lines), "rows": relevant[:top_k]}
