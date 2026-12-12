"""Full-history keyword search for the talk path (2026-11-09).

Wren saved every word of every conversation in runs/chat.jsonl,
but nothing in the talk path ever searched it — a talk turn only
ever retrieved distilled memory facts. So a fact that was never
pulled out as a memory row (or was pulled out worded differently)
was unreachable, however plainly it sat in the log. This module
is the look-back: when the owner asks about the past, or names a
known person or project, search the whole saved conversation for
the exact turns and hand a few of them to the brain as labelled
conversation — never as memory rows.

Ported natively from Android's ChatHistoryRecall (same word sets,
same discipline: a match needs a CONTENT word — pronouns,
question scaffolding and the question's own verbs are not topic
evidence, or "did we talk about madonna" matches a turn just
because both contain "did" / "talk" / "about"). One deliberate
divergence (2026-11-11): SCAFFOLD also holds "does" — it is the
same scaffolding as "did", and without it a "What does X ...?"
query matched every newer turn sharing only "does" and crowded
the topic turn out of the 3-turn block. The Android port needs
the same word added.

Pure logic, no brain, no file writes. The only file read is the
chat log itself, and a missing or corrupt log reads as empty —
never a crash, never a lost reply. The search is a keyword scan
over plain text: milliseconds even on thousands of turns, so a
false trigger costs nothing and the reply stays fast.
"""

import json
import re
from pathlib import Path

# Android's ChatHistoryRecall sets, ported exactly.
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "is", "it",
        "i", "you", "do", "what", "that"}
VERBS = {"like", "likes", "liked", "love", "loves", "favourite",
         "favorite", "remember", "told", "tell", "said", "say", "know",
         "user", "preference"}
PRONOUNS = {"my", "me", "mine", "your", "yours", "we", "us", "our",
            "ours", "he", "she", "they", "him", "her", "them", "his",
            "hers", "their"}
SCAFFOLD = {"did", "does", "talk", "talked", "talking", "about"}

# Android's one question definition (first word, or a trailing ?).
QUESTION_FIRST_WORDS = {
    "do", "does", "did", "is", "are", "was", "were", "can", "could",
    "what", "which", "who", "when", "where", "why", "how",
}
QUESTION_CONTRACTIONS = ("how's", "what's", "who's", "where's",
                         "when's", "why's")

# Words that make a question a question ABOUT THE PAST.
PAST_WORDS = {"remember", "said", "say", "told", "was", "were", "did",
              "when", "before", "earlier", "ago", "last", "yesterday",
              "used", "happened", "ever"}

# Time / event words: only a trigger inside a question — "last
# summer was hot" is a statement about now, not a look-back, and
# must not pay for a search on every turn that mentions a season.
TIME_WORDS = {"yesterday", "today", "tomorrow", "last", "week",
              "month", "year", "summer", "winter", "spring", "fall",
              "autumn", "morning", "night", "ago", "earlier", "before",
              "when"}

MAX_TURNS = 3          # a few turns, not one — and never the whole log
MAX_TURN_CHARS = 300   # one turn is quoted short, never a wall of text

_WORD_RE = re.compile(r"[a-z0-9]+")


def tokens(text):
    """Lowercase word tokens, single letters and stopwords dropped."""
    return [t for t in _WORD_RE.findall((text or "").lower())
            if len(t) > 1 and t not in STOP]


def content_words(text):
    """Real topic words: verbs, pronouns and question scaffolding stripped."""
    return {t for t in tokens(text)
            if t not in VERBS and t not in PRONOUNS and t not in SCAFFOLD}


def is_question(text):
    """Android's question definition: trailing ?, or a question first word."""
    lower = (text or "").strip().lower()
    if not lower:
        return False
    if lower.endswith("?"):
        return True
    first = lower.split(None, 1)[0]
    return (first in QUESTION_FIRST_WORDS
            or first.startswith(QUESTION_CONTRACTIONS))


def is_past_question(text):
    """A question about the past: a question shape plus a past word."""
    if not is_question(text):
        return False
    return bool(set(tokens(text)) & PAST_WORDS)


def names_mentioned(text, names):
    """Known names (people, projects) mentioned as whole words, not substrings.

    "Marisol" must not fire on "marisolate". A multi-word name
    ("Mary Jane") matches as a whole phrase.
    """
    lower = (text or "").lower()
    found = []
    for name in names or []:
        clean = (name or "").strip().lower()
        if not clean:
            continue
        if re.search(r"\b" + re.escape(clean) + r"\b", lower):
            found.append(name)
    return found


def should_search_history(text, people_names=None, project_names=None):
    """Does this turn warrant a look back through the whole conversation?

    Fires when the owner asks about the past, or names a known
    person or project (in any turn — the earlier turns about that
    person are relevant context for the reply, not just for
    questions), or mentions a time or event inside a question.
    Ordinary chat never fires: a greeting, a new question, small
    talk — the brain answers from memory rows and recent chat,
    and the log is never even opened.
    """
    if not (text or "").strip():
        return False
    if is_past_question(text):
        return True
    if names_mentioned(text, people_names):
        return True
    if names_mentioned(text, project_names):
        return True
    if is_question(text) and set(tokens(text)) & TIME_WORDS:
        return True
    return False


def load_turns(chat_log_path):
    """Every saved turn, oldest first. A missing or corrupt log reads as empty."""
    turns = []
    try:
        with open(chat_log_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    # A non-object line (a bare number, a string,
                    # a list) is not a turn — skipping it keeps
                    # one bad line from killing the whole look-back.
                    continue
                text = (row.get("text") or "").strip()
                if not text:
                    continue
                turns.append({
                    "date": row.get("date") or "",
                    "speaker": row.get("speaker") or "",
                    "text": text,
                })
    except OSError:
        return []
    return turns


def search_turns(turns, query, limit=MAX_TURNS):
    """The turns sharing the most content words with the query.

    Ranked by shared-word count, then newest first (a newer turn
    about the same thing is usually the one the owner means). The
    question itself is excluded — its own words are not evidence
    about the past. A turn with no shared content word never
    matches, however many pronouns or scaffolding words it shares.
    Returns at most `limit` turns, each capped at MAX_TURN_CHARS.
    """
    query_words = content_words(query)
    if not query_words:
        return []
    query_text = (query or "").strip()
    scored = []
    for i, turn in enumerate(turns or []):
        text = turn.get("text") or ""
        if text.strip() == query_text:
            continue
        shared = query_words & content_words(text)
        if not shared:
            continue
        scored.append((len(shared), i, turn))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    out = []
    for _shared, _i, turn in scored[:limit]:
        text = (turn.get("text") or "").strip()
        if len(text) > MAX_TURN_CHARS:
            text = text[:MAX_TURN_CHARS].rstrip() + "…"
        out.append({"date": turn.get("date") or "",
                    "speaker": turn.get("speaker") or "",
                    "text": text})
    return out


def format_history_block(turns):
    """The found turns as a labelled prompt block, or "" when none.

    Labelled as conversation — exact words from the chat log,
    never as memory rows — so the brain (and the owner, if the
    words are ever quoted back) can tell the two sources apart.
    """
    if not turns:
        return ""
    lines = ["From our earlier conversation (exact words, not memories):"]
    for turn in turns:
        who = "you" if turn.get("speaker") == "owner" else "me"
        when = turn.get("date") or ""
        lines.append("- [%s, %s] %s" % (when, who, turn.get("text") or ""))
    lines.append("If the answer to the owner's message is not in "
                 "these turns, say so plainly instead of guessing.")
    lines.append("These are exact words from earlier — what was said "
                 "then, not a rule you must keep. You may change your "
                 "mind when you have a better reason.")
    return "\n".join(lines)


def history_block_for_turn(text, people_names=None, project_names=None,
                           chat_log_path=None, limit=MAX_TURNS):
    """The whole look-back in one call: trigger, load, search, format.

    Returns "" when the turn does not warrant a search, when the
    log cannot be read, or when nothing matches — the caller just
    prepends the block when it is non-empty, and the reply path
    is unchanged otherwise. Never raises.
    """
    try:
        if not should_search_history(text, people_names, project_names):
            return ""
        if chat_log_path is None:
            return ""
        turns = load_turns(chat_log_path)
        found = search_turns(turns, text, limit=limit)
        return format_history_block(found)
    except Exception:
        return ""
