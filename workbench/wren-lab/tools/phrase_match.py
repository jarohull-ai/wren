"""Forgiving plain-word matching for Wren PC (Nov 14, 2026).

Bunny's order: Wren must understand her way of saying things, not
only the exact command words — a phrase may sit ANYWHERE in the
turn ("talk to me more don't be so quiet", "can you open notepad
for me"), with the protections that exist for a reason kept:

- NEGATION: a negation word in the SAME clause BEFORE the phrase
  refuses it ("don't talk more" is the opposite of "talk more";
  "don't be so quiet, talk to me more" still fires — the negation
  is in the other clause; "talk to me more don't be so quiet"
  still fires — the negation is AFTER the phrase).
- TOPIC: a phrase followed by "about X" in the same clause is
  chat about a topic, not a command ("talk more about the fence"
  stays chat).
- SINGLE WORDS ("enough", "stop", "quiet", "next"): must be the
  whole clause (after politeness is stripped) or end the clause —
  "we have enough food", "stop the music" and "what's next" must
  NOT fire. A bare word mid-clause is chat, not a command.

Politeness ("please", "can you", "could you", "for me", "thanks")
is stripped before exact matching, so "read that again please"
and "can you teach you ..." still land.

Stdlib only. Never raises — a bad input reads as no match.
"""

import re

# Polite openers / closers, longest first. Stripped only at the
# very start / very end of the turn, never from the middle.
_POLITE_OPENERS = (
    "please can you ", "please could you ", "please would you ",
    "can you please ", "could you please ", "would you please ",
    "please ", "can you ", "could you ", "would you ", "will you ",
    "hey wren ", "hey ", "wren ", "okay ", "ok ",
)
_POLITE_CLOSERS = (
    " please", " for me", " thanks", " thank you",
    " if you can", " if you don't mind", " if you dont mind",
)

# A word that negates the phrase that follows it in the same
# clause. "no" is in here on purpose: "no talk more" is a
# refusal, while a bare "no" answering something else sits in
# its own clause ("no, talk to me more") and never reaches the
# phrase's clause.
_NEGATIONS = (
    "don't", "dont", "do not", "never", "not", "no",
    "can't", "cant", "cannot",
)

_CLAUSE_SPLIT_RE = re.compile(r"[,;]|\s+but\s+", re.I)

# Compound requests (Nov 14): the edges a turn splits on when
# it holds more than one ask — commas, semicolons, " and ",
# " then ", " but ". Only the door chain splits here; the
# negation/topic guards above keep their own, narrower edges.
_COMMAND_SPLIT_RE = re.compile(
    r"[,;]|\s+and\s+|\s+then\s+|\s+but\s+", re.I)

# Self-corrections (Nov 15): editing phrases that mark a
# repair — "open Chrome — no wait, Firefox" means Firefox,
# never Chrome. A bare ", no," mid-turn counts too ("open
# Chrome, no, Firefox"); a leading "no" does not ("no, open
# Chrome" is a refusal + a command, not a correction).
_CORRECTION_MARKERS = (
    "no wait", "no, wait", "wait no", "i mean", "no, i meant",
    "i meant", "actually", "sorry", "oops", "scratch that",
    "rather",
)
_CORRECTION_NO_RE = re.compile(r",\s*no\s*,\s*", re.I)

# A comma right after a correction marker belongs to the
# correction ("no wait, the news"), never to a compound
# split — split_commands masks it before splitting.
_CORRECTION_COMMA_RE = re.compile(
    r"(no wait|no, wait|wait no|i mean|no, i meant|i meant|"
    r"actually|sorry|oops|scratch that|rather)\s*,\s*", re.I)

# A date question ("what day is it today?", "what is today's
# date?", "what's the date?") — NOT a calendar question. The
# paraphrase layer used to hear it as "what's on today"
# (same content words) and answer "Nothing on today"
# (bug-hunt, Nov 16). The calendar door answers date
# questions exactly; the paraphrase layer leaves them alone.
DATE_QUESTION_RE = re.compile(
    r"\bwhat\s+(?:day|date)\s+is\s+(?:it|today)\b"
    r"|\bwhat(?:'s| is)\s+(?:the\s+)?date\b"
    r"|\bwhat(?:'s| is)\s+today'?s\s+date\b", re.I)

# A time question ("what time is it?", "what's the time?") —
# NOT a calendar question, and NOT a question for the brain:
# the brain is given today's DATE in its prompt (persona
# today_line) but no clock, so without a door it would invent
# a time exactly as it once invented a date (bug-hunt, Nov 16).
# The calendar door answers it exactly, like the date.
TIME_QUESTION_RE = re.compile(
    r"\bwhat\s+time\s+is\s+it\b"
    r"|\bwhat\s+time\s+it\s+is\b"
    r"|\bwhat(?:'s| is)\s+the\s+time\b"
    r"|\btell me the time\b", re.I)

# Verbs whose trailing slot a bare repair can replace:
# "open Chrome — no wait, Firefox" is the same intent
# (open) with a different slot (Firefox), so the repair is
# the verb + the new slot. Anything else is left alone.
_REPAIR_VERBS = (
    re.compile(r"^(open|launch|start)\b", re.I),
    re.compile(r"^(look up|search(?: the web)? for|google)\b",
               re.I),
)


def _damerau(a, b):
    """Optimal-string-alignment distance: Levenshtein plus
    one adjacent transposition counts as one edit, so
    "quite" is one away from "quiet" (a swap), not two.
    Words here are short; clarity beats speed. Never raises."""
    try:
        la, lb = len(a), len(b)
        if a == b:
            return 0
        if not la:
            return lb
        if not lb:
            return la
        rows = [list(range(lb + 1))]
        for i in range(1, la + 1):
            row = [i] + [0] * lb
            for j in range(1, lb + 1):
                cost = 0 if a[i - 1] == b[j - 1] else 1
                row[j] = min(row[j - 1] + 1, rows[i - 1][j] + 1,
                             rows[i - 1][j - 1] + cost)
                if (i > 1 and j > 1 and a[i - 1] == b[j - 2]
                        and a[i - 2] == b[j - 1]):
                    row[j] = min(row[j], rows[i - 2][j - 2] + 1)
            rows.append(row)
        return rows[la][lb]
    except Exception:
        return 99


def _fuzzy_word_distance(heard, want):
    """The edit distance from a heard word to a phrase word,
    or None when it is not a plausible garble of it. The
    rules are the anti-false-positive half of fuzzy matching:
    the word must be at least 3 letters, the FIRST letter
    must match (voice garbles rarely change the first sound —
    and this is what stops "walk more" firing as "talk
    more"), and the distance is at most 2. The distance is
    the confidence band, not just a gate: 1 means act on it,
    2 means confirm it first ("Did you mean ...?") — "tock"
    is 2 away from "talk" (o->a, c->l), and so is "take",
    so a distance-2 match never acts without a yes. Never
    raises."""
    try:
        heard, want = (heard or "").lower(), (want or "").lower()
        if heard == want:
            return 0
        if len(want) < 3 or len(heard) < 3:
            return None
        if heard[0] != want[0]:
            return None
        d = _damerau(heard, want)
        if 1 <= d <= 2:
            return d
        return None
    except Exception:
        return None


def _clause_words(chunk):
    """[(word, start, end)] for the words in one clause."""
    return [(m.group(0), m.start(), m.end())
            for m in re.finditer(r"[a-z']+", chunk)]


def find_phrase_fuzzy(text, phrases, topic_guard=False):
    """The fuzzy half of phrase matching (Nov 15, garbled
    voice): the first phrase that matches with at most TWO
    words garbled and a total distance of 3 or less, or None.
    Exact matches are NOT tried here — call find_phrase
    first; this is the fallback when nothing exact landed.
    The guards are the same as the exact path: a negation
    before the span refuses it, and "about X" right after it
    (topic_guard) makes it chat. Returns (phrase, start, end,
    distance) or None, where distance is 1 (act on it) or 2
    (confirm it first — the caller decides the band). A single
    garbled word keeps its own distance (1 acts, 2 asks);
    two garbled words always ask, whatever their total —
    garbled voice mangles whole turns ("tock mor" is "talk
    more" with both words bent), and asking first is the safe
    band for that. A leading article ("the avatir") never
    blocks a single-word match. Never raises."""
    try:
        t = normalize(text)
        if not t:
            return None
        ordered = sorted((p for p in (phrases or ()) if p),
                         key=lambda p: (-len(p.split()), -len(p)))
        for phrase in ordered:
            words = phrase.split()
            for chunk, cs, _ce in clauses(t):
                cwords = _clause_words(chunk)
                if len(words) == 1:
                    # A single garbled word must BE the clause
                    # (after politeness), never one word of a
                    # longer turn — "quite" alone is "quiet",
                    # "quite tired" is not. A leading article
                    # ("the avatir") never blocks the match —
                    # it is dropped before the length check, so
                    # the garbled name itself is what is judged.
                    stripped = strip_politeness(chunk)
                    swords = _clause_words(stripped)
                    if swords and swords[0][0] in ("the", "a", "an"):
                        swords = swords[1:]
                    if len(swords) != 1:
                        continue
                    d = _fuzzy_word_distance(swords[0][0], words[0])
                    if d is None:
                        continue
                    s, e = swords[0][1], swords[0][2]
                    if _negated_before(chunk, s):
                        continue
                    return phrase, cs + s, cs + e, d
                for i in range(len(cwords) - len(words) + 1):
                    window = cwords[i:i + len(words)]
                    fuzzy = 0
                    dist = 0
                    ok = True
                    for (w, _s, _e), want in zip(window, words):
                        if w == want:
                            continue
                        d = _fuzzy_word_distance(w, want)
                        if d is None:
                            ok = False
                            break
                        fuzzy += 1
                        dist += d
                    # One garbled word is the usual case; two is
                    # garbled voice mangling the whole turn
                    # ("tock mor" is "talk more" with both words
                    # bent) — allowed only when the total stays
                    # small (3 or less), and it always asks
                    # first (dist 2), never acts on the spot.
                    if not ok or fuzzy < 1 or fuzzy > 2 or dist > 3:
                        continue
                    if fuzzy == 2:
                        dist = 2
                    s, e = window[0][1], window[-1][2]
                    if _negated_before(chunk, s):
                        continue
                    if topic_guard and _topic_after(chunk, e):
                        continue
                    return phrase, cs + s, cs + e, dist
        return None
    except Exception:
        return None


def correct_turn(text):
    """The self-correction pre-pass (Nov 15): split on the
    LAST editing phrase and keep the repair, never the
    reparandum. "Open Chrome — no wait, Firefox" becomes
    "open Firefox"; "look up the weather — no wait, the
    news" becomes "look up the news"; a bare repair after
    the same intent's verb ("open Chrome, no, Firefox")
    becomes the verb + the new slot. Returns
    (corrected_text, discarded_text_or_None): the discarded
    text is the original instruction, kept so the dialogue
    state can offer "the other one" later. When there is no
    correction, or the repair is not a command, the text is
    returned unchanged with None. Never raises."""
    try:
        t = strip_politeness_keep_case(text or "")
        if not t:
            return text or "", None
        low = t.lower()
        # A teaching turn is not a correction: "when I say
        # X I mean Y" teaches a phrasing — the "I mean" in
        # it is the teaching, not an edit. The teaching
        # doors own it; the pre-pass must leave it whole.
        if low.startswith("when i say ") or \
                low.startswith("no, when i say "):
            return text or "", None
        # Last editing marker wins — a turn can correct
        # itself twice ("open Chrome — no wait, Firefox —
        # no wait, Edge").
        best = None
        for marker in _CORRECTION_MARKERS:
            idx = low.rfind(marker)
            if idx > 0:
                end = idx + len(marker)
                if best is None or idx > best[0]:
                    best = (idx, end)
        m = None
        for _nm in _CORRECTION_NO_RE.finditer(low):
            if _nm.start() > 0:
                m = _nm
        if m is not None:
            if best is None or m.start() > best[0]:
                best = (m.start(), m.end())
        if best is None:
            return text or "", None
        before = t[:best[0]].strip(" \t,;:\u2014-")
        after = t[best[1]:].strip(" \t,;:\u2014-")
        if not before or not after:
            return text or "", None
        # A turn can correct itself twice: the discarded
        # instruction is the one the LAST repair replaced,
        # so resolve the earlier correction first ("open
        # Chrome — no wait, Firefox — no wait, Edge"
        # discards "open Firefox", not the whole chain).
        discarded, _d = correct_turn(before)
        if looks_like_command(after):
            return after, discarded
        for pat in _REPAIR_VERBS:
            vm = pat.match(before)
            if vm:
                return vm.group(1) + " " + after, discarded
        return text or "", None
    except Exception:
        return text or "", None


def split_commands(text):
    """The turn split into command parts, in the owner's own
    case, empties dropped. Politeness around the whole turn
    ("please, open Chrome and look up the weather") is
    stripped first, so it never becomes a part of its own.
    One part means no compound — the caller runs the turn
    whole. A comma right after a correction marker ("no
    wait, the news") belongs to the correction, not to the
    split — it is masked before splitting and restored
    after, so "open Chrome and look up the weather — no
    wait, the news" stays two parts and the repair survives
    to the correction pre-pass. Never raises."""
    try:
        t = strip_politeness_keep_case(text or "")
        if not t:
            return []
        t = _CORRECTION_COMMA_RE.sub(
            lambda m: m.group(1) + " \x01 ", t)
        parts = [p.strip(" \t,;:").replace("\x01", ",")
                 for p in _COMMAND_SPLIT_RE.split(t)]
        return [p for p in parts if p]
    except Exception:
        return []


# Compound requests (Nov 14): a part only counts as a command
# when it starts with a word that begins a real door phrase —
# a verb ("open", "remind", "make") or a question word
# ("what", "how"). "dad", "30 minutes" and "a dog" never do,
# so "remind me tonight to call mum and dad" and "quiet for
# 2 hours and 30 minutes" are never split — they run whole.
# The list is deliberately tight: a word here only earns the
# part an ATTEMPT, never a match — the doors still decide.
_COMMAND_LEAD_WORDS = frozenset((
    "open", "launch", "start", "look", "search", "google",
    "show", "list", "tell", "make", "draw", "create",
    "generate", "compose", "paint", "back", "remind", "add",
    "put", "set", "update", "stay", "talk", "quiet", "be",
    "stop", "never", "cancel", "don't", "dont", "forget",
    "teach", "practice", "prove", "find", "tidy", "draft",
    "run", "test", "check", "scan", "write", "translate",
    "play", "listen", "read", "blind", "give", "turn",
    "switch", "enable", "disable", "press", "type", "click",
    "close", "send", "what", "how", "when", "where", "which",
    "who", "why", "is", "are", "do", "does", "can", "could",
    "would", "should", "move", "copy", "delete", "rename",
    "change", "edit", "sort", "organise", "organize", "undo",
    "restore", "automate", "fix", "handle", "arrange",
    "build",
))


def looks_like_command(text):
    """True when the part starts with a word that begins a
    real door phrase (see _COMMAND_LEAD_WORDS). Never raises."""
    try:
        t = strip_politeness_keep_case(text or "")
        if not t:
            return False
        first = t.split(None, 1)[0].lower().strip(",;:")
        return first in _COMMAND_LEAD_WORDS
    except Exception:
        return False


# A follow-on (V36, doing test, Nov 18): a part that is only
# a bare verb plus a pronoun ("run it", "do that", "try it
# again") or a report-me clause ("tell me what it says",
# "show me") — it refers to what the earlier part just did,
# never a command of its own. "run the backup" and "tell me
# about Sam" name a real thing, so they are NOT follow-ons.
_FOLLOW_ON_RE = re.compile(
    r"^\s*(?:(?:run|do|try|test|check)\s+(?:it|that|them|this)"
    r"(?:\s+(?:first|again|now))?|(?:tell|show)\s+me"
    r"(?:\s+what\s+(?:it|they)\s+say(?:s)?)?)\s*$",
    re.IGNORECASE)


def is_follow_on(text):
    """True when the part is only a follow-on to what just
    ran (see _FOLLOW_ON_RE). Never raises."""
    try:
        t = strip_politeness_keep_case(text or "")
        return bool(t and _FOLLOW_ON_RE.match(t))
    except Exception:
        return False


def normalize(text):
    """Lowercased, one space between words, trailing .!? gone.
    Commas and semicolons survive — they mark clause edges."""
    t = (text or "").lower().replace("\u2019", "'").replace("\u2018", "'")
    t = re.sub(r"[.!?]+$", "", t.strip())
    return " ".join(t.split())


def clauses(text):
    """The turn split into clauses on commas, semicolons and
    " but " — so a negation in one clause never swallows a
    command in the next. Returns [(clause, start, end)]."""
    t = normalize(text)
    out = []
    start = 0
    for m in _CLAUSE_SPLIT_RE.finditer(t):
        chunk = t[start:m.start()].strip()
        if chunk:
            out.append((chunk, start, start + len(chunk)))
        start = m.end()
    chunk = t[start:].strip()
    if chunk:
        out.append((chunk, start, start + len(chunk)))
    return out


def strip_politeness(text):
    """Leading openers and trailing closers gone, repeated
    until nothing is left to strip. The middle is untouched.
    A comma or colon after an opener ("please, how do I ...")
    is eaten with it — it is punctuation, not a word."""
    t = normalize(text)
    changed = True
    while changed:
        changed = False
        t = t.strip(" \t,;:")
        for opener in _POLITE_OPENERS:
            base = opener.rstrip()
            if t.startswith(opener):
                t = t[len(opener):].strip(" \t,;:")
                changed = True
                break
            if t.startswith(base + ",") or t.startswith(base + ":"):
                t = t[len(base) + 1:].strip(" \t,;:")
                changed = True
                break
        for closer in _POLITE_CLOSERS:
            if t.endswith(closer):
                t = t[:-len(closer)].strip(" \t,;:")
                changed = True
                break
    return t.strip(" \t,;:")


def _phrase_span(clause, phrase):
    """Whole-word span of phrase inside one clause, or None.
    "open" never matches inside "opened"; "talk" never
    matches inside "talking"."""
    m = re.search(r"\b" + re.escape(phrase) + r"\b", clause)
    if not m:
        return None
    return m.start(), m.end()


def _negated_before(clause, start):
    """A negation word anywhere before this position in the
    same clause — "don't talk more", "never be quiet", "I'm
    not asking you to talk more"."""
    before = clause[:start]
    for neg in _NEGATIONS:
        if re.search(r"\b" + re.escape(neg) + r"\b", before):
            return True
    return False


def _topic_after(clause, end):
    """The words right after the phrase start with "about" —
    the phrase names a topic, not a command."""
    after = clause[end:].strip()
    return after.startswith("about ") or after == "about"


def strip_politeness_keep_case(text):
    """strip_politeness without lowercasing — for capturing
    names and arguments in the owner's own case ("teach you
    how to Make Tea" keeps "Make Tea"). Never raises."""
    try:
        t = " ".join((text or "").split())
        t = re.sub(r"[.!?]+$", "", t.strip())
        changed = True
        while changed:
            changed = False
            t = t.strip(" \t,;:")
            low = t.lower()
            for opener in _POLITE_OPENERS:
                base = opener.rstrip()
                if low.startswith(opener):
                    t = t[len(opener):].strip(" \t,;:")
                    changed = True
                    break
                if low.startswith(base + ",") or low.startswith(
                        base + ":"):
                    t = t[len(base) + 1:].strip(" \t,;:")
                    changed = True
                    break
            low = t.lower()
            for closer in _POLITE_CLOSERS:
                if low.endswith(closer):
                    t = t[:-len(closer)].strip(" \t,;:")
                    changed = True
                    break
        return t.strip(" \t,;:")
    except Exception:
        return text or ""


def negated_before(text, start):
    """A negation word before this position in the same
    clause — "don't open notepad", "never press enter".
    A negation in another clause ("don't be quiet, open
    notepad") never reaches this one. Never raises."""
    try:
        for chunk, cs, ce in clauses(text):
            if cs <= start < ce:
                before = chunk[:start - cs]
                for neg in _NEGATIONS:
                    if re.search(r"\b" + re.escape(neg) + r"\b",
                                 before):
                        return True
                return False
        return False
    except Exception:
        return False


def tail_after(text, end):
    """The rest of the clause after position ``end`` in the
    normalized turn, stripped — so a command can require the
    phrase to be the end of what was said ("stop listening"
    with nothing after it, or only "please"), and refuse it
    when more content follows ("stop listening to me" is
    about the person, not the mode). Never raises."""
    try:
        t = normalize(text)
        for chunk, cs, ce in clauses(t):
            if cs <= end <= ce:
                return chunk[end - cs:].strip()
        return t[end:].strip()
    except Exception:
        return ""


def find_phrase(text, phrases, topic_guard=False,
                single_word="whole"):
    """The first phrase found in the turn, longest phrase
    first, or None. Multi-word phrases match anywhere in the
    turn. Single words follow ``single_word``:
    - "whole" (default): the phrase must be the whole clause
      (after politeness) — "what's next", "stop the music" and
      "we have enough food" never fire.
    - "final": the phrase must be the whole clause or end it —
      the original endswith behaviour for "enough", so "I've
      had enough" fires and "we have enough food" does not.
    - "anywhere": the word may sit anywhere (used only when a
      duration in the same turn already names the command,
      e.g. "to quiet ... for a few hours").
    Guards: negation before the phrase in the same clause
    refuses it; "about X" right after it (topic_guard) makes
    it chat, not a command. Returns (phrase, start, end) or
    None. Never raises."""
    try:
        t = normalize(text)
        if not t:
            return None
        ordered = sorted((p for p in (phrases or ()) if p),
                         key=lambda p: (-len(p.split()), -len(p)))
        cls = clauses(t)
        for phrase in ordered:
            words = phrase.split()
            if len(words) == 1:
                for chunk, cs, _ce in cls:
                    if single_word == "anywhere":
                        span = _phrase_span(chunk, phrase)
                        if span is None:
                            continue
                        if _negated_before(chunk, span[0]):
                            continue
                        return phrase, cs + span[0], cs + span[1]
                    stripped = strip_politeness(chunk)
                    if stripped == phrase:
                        return phrase, cs, _ce
                    if single_word == "final":
                        m = re.search(r"\b" + re.escape(phrase) + r"$",
                                      chunk)
                        if m and not _negated_before(chunk, m.start()):
                            return phrase, cs, _ce
                continue
            for chunk, cs, _ce in cls:
                span = _phrase_span(chunk, phrase)
                if span is None:
                    continue
                s, e = span
                if _negated_before(chunk, s):
                    continue
                if topic_guard and _topic_after(chunk, e):
                    continue
                return phrase, cs + s, cs + e
        return None
    except Exception:
        return None


def match_command(text, phrases, topic_guard=False,
                  single_word="whole"):
    """True when find_phrase finds one. Never raises."""
    return find_phrase(text, phrases, topic_guard=topic_guard,
                       single_word=single_word) is not None


def match_exact(text, phrases):
    """True when the turn, politeness stripped, EQUALS one of
    the phrases — for short state-gated commands ("that's
    right", "prove it", "stop") where a longer turn is a
    correction or ordinary chat, never the command. Never
    raises."""
    try:
        t = strip_politeness(text)
        return t in set(phrases or ())
    except Exception:
        return False


# --- Greetings and knowledge questions (mis-routing fix, Nov 20) ---
# Found live on NS Android V20/V21 and measured the same in
# Wren PC (real MiniLM embedder, models/):
#   * "how are you today" embedded day=0.203 / ground=0.188 —
#     above the do-channel's 0.15 floor — so a greeting was
#     shortlisted for the day-runner / screen actions instead
#     of a plain reply. The Nov 17 note that "a plain greeting
#     tops out ~0.14" is no longer true of the live scores
#     ("hi" grounds at 0.159, "how are you doing today" days
#     at 0.305). The word "today" is not the trigger on its
#     own; the shortlist itself cannot tell a greeting from an
#     ask at these magnitudes.
#   * "how to cook eggs" parsed as a skill request
#     (skill_learning HOW_RE) and embedded plan=0.181 /
#     workbench=0.175 — so a question the brain can answer
#     from what it knows was routed to build-a-capability
#     paths instead, and every rephrase re-routed the same
#     way (the stuck loop).
# Bunny's rule: look at the model first — if it knows how to
# make an egg, it answers; only if it does not know does Wren
# offer to look it up / learn / be taught. So a greeting and
# a knowledge "how to" are plain talk: they shortlist nothing
# and parse as no skill request, and the brain answers in its
# own words. No new canned reply is added anywhere here —
# these functions only say "not a route", and the brain talks.
# The boundary, kept deliberately narrow: a "how to" that
# names a build or a computer task (a program/tool to write,
# a file to convert/sort/rename, a website to make) is NOT
# knowledge — it stays on the skill/task routing, exactly as
# "how do I convert pdf to text?" is pinned to do. A "how
# to" about an everyday thing (cook, boil, tie, change a
# tire, make pancakes, how a refrigerator works) is
# knowledge. "Teach me how to ..." is an instruction to
# teach, not a question, so it is left alone too.

_GREETING_RES = (
    re.compile(r"^(hi|hello|hey|howdy|yo|good morning|good "
               r"afternoon|good evening|good day)"
               r"(\s+(there|today|wren|friend))?$"),
    re.compile(r"^how are you(\s+doing)?(\s+today)?$"),
    re.compile(r"^how are you feeling(\s+today)?$"),
    re.compile(r"^how'?s it going(\s+today)?$"),
    re.compile(r"^how is it going(\s+today)?$"),
    re.compile(r"^how are things(\s+going)?(\s+today)?$"),
    re.compile(r"^how'?s your day(\s+going)?$"),
    re.compile(r"^what'?s up$"),
)

# A word that makes a "how to" a build / computer task, never
# a knowledge question. Kept narrow on purpose: "make" is
# NOT in here ("how do I make pancakes" is knowledge),
# "change" is NOT in here ("how do I change a tire" is
# knowledge), and bare "web"/"search" are NOT in here ("how
# do I use the web search" is a question for the brain — it
# can explain a feature from the capabilities in its prompt,
# and web search is not a tool to find or install).
_BUILD_WORDS = frozenset((
    "program", "programme", "tool", "app", "script", "software",
    "plugin", "extension", "macro", "workflow", "bot",
))
_DIGITAL_VERBS = frozenset((
    "convert", "rename", "sort", "merge", "split", "extract",
    "download", "install", "upload", "compress", "resize",
    "crop", "backup", "restore", "sync", "export", "import",
    "zip", "unzip", "print", "scan", "transcribe", "format",
    "parse",
))
_DIGITAL_OBJECTS = frozenset((
    "pdf", "file", "photo", "picture", "image", "document",
    "spreadsheet", "csv", "xlsx", "docx", "txt", "video",
    "audio", "song", "folder", "directory", "email", "password",
    "account", "website", "webpage", "link", "url", "playlist",
    "contact", "calendar",
))

_HOW_START_RE = re.compile(
    r"^(how to|how do i|how can i|how does|how do you|"
    r"how would you|how would i|how could i|how might i|"
    r"how should i|how will i|how did|how come)\b")
_HOW_ANYWHERE_RE = re.compile(
    r"\b(how to|how do i|how can i|how would you|how would i|"
    r"how could i|how might i|how do you|how does)\b")
_IF_YOU_WERE_RE = re.compile(
    r"^if you were (going to|to|supposed to)\b")


def _leading_filler_stripped(text):
    """strip_politeness plus a leading discourse filler
    ("well", "so") — the owner rephrasing mid-thought."""
    try:
        t = strip_politeness(text)
        t = re.sub(r"^(well|so|alright|right)[, ]+", "", t).strip()
        return t
    except Exception:
        return ""


def is_greeting(text):
    """True when the turn is only a greeting — "how are you
    today", "how are you", "hi", "hello", "good morning",
    "hey how's it going" — even with "today" in it. A
    greeting is a greeting, never a search or a task. "How
    are you going to ..." is a plan question, not a greeting,
    and never matches: the turn must end after the greeting
    words. Never raises."""
    try:
        t = _leading_filler_stripped(text)
        if not t:
            return False
        return any(p.match(t) for p in _GREETING_RES)
    except Exception:
        return False


def is_knowledge_howto(text):
    """True when the turn asks the brain to TELL something it
    may know — a knowledge "how to" ("how to cook eggs",
    "how do I boil an egg", "how does a refrigerator work",
    "if you were going to cook eggs how would you do it?").
    False for a greeting (checked first), for a negated turn,
    for "teach me how to ..." (an instruction to teach, left
    to its own routing), and for any "how to" that names a
    build or a computer task ("how do I convert pdf to
    text", "how do I make a website", "how do I sort my
    photos") — those stay skill/task routing. Never raises."""
    try:
        if is_greeting(text):
            return False
        t = _leading_filler_stripped(text)
        if not t:
            return False
        if t.startswith(("don't ", "dont ", "do not ", "never ",
                         "not ")):
            return False
        if t.startswith("teach me"):
            return False
        words = set(re.split(r"[^a-z']+", t))
        if words & _BUILD_WORDS:
            return False
        if words & _DIGITAL_VERBS:
            return False
        if words & _DIGITAL_OBJECTS:
            return False
        if _HOW_START_RE.match(t):
            return True
        if _HOW_ANYWHERE_RE.search(t):
            return True
        if _IF_YOU_WERE_RE.match(t) and re.search(
                r"\b(how would you|what would you)\b", t):
            return True
        return False
    except Exception:
        return False


# --- Social / emotional questions (mis-routing fix, Nov 20) ---
# Third example, same shape as the eggs bug: "will you be my
# friend?" must get a plain reply from the brain, as a person
# would answer it — there is no program to write for being a
# friend. Measured in Wren PC before the fix:
#   * "do you like me?" / "do you love me?" parsed as
#     make-a-way turns (make_a_way treats any turn starting
#     with the doing verb "do" as a task — "do you ..." is a
#     question, not a command). The relationship door shields
#     those two exact phrases in the full chat path (it claims
#     them first, by design), but the misclassification
#     underneath would fire the program offer for any variant
#     it does not claim ("do you think I'm nice?").
#   * "can we talk?" embedded recall (above the 0.15 floor)
#     and "I feel sad" embedded ground — so a social turn
#     could be shortlisted for a memory search / screen read
#     instead of a plain reply.
#   * "will you be my friend?", "are you happy?", "I love
#     you", "I'm sad", "tell me something nice" shortlisted
#     nothing already — the gate below makes that
#     deterministic instead of embedder luck.
# The boundary, kept narrow: only person-directed social
# shapes ("be my friend", "do you like me", "are you happy",
# "can we talk", "I love you", "I'm sad", "tell me something
# nice"). "Do you like pizza" is not gated (the object is not
# a person); "will you remind me ..." is not gated (the
# politeness strip leaves "remind me ...", a real task);
# "are you able to ..." is not gated ("able" is not a
# feeling word). Feeling questions Wren PC answers from its
# own record ("do you like me?" — relationship, Stage 5 S1)
# are left to that door; this gate only keeps them off the
# skill / program / web-search paths.

_SOCIAL_FRIEND_RES = (
    re.compile(r"^be my (best friend|friend|friends|boyfriend|"
               r"girlfriend|partner|buddy|pal)\b"),
    re.compile(r"^(will|would|can|could) you be my (best friend|"
               r"friend|friends|boyfriend|girlfriend|partner|"
               r"buddy|pal)\b"),
    re.compile(r"^are you my (best friend|friend)\b"),
)
_SOCIAL_RES = (
    re.compile(r"^do you (like|love|hate|miss|enjoy|care about) "
               r"(me|us|him|her|them)\b"),
    re.compile(r"^are you (happy|sad|lonely|ok|okay|fine|tired|"
               r"bored|excited|angry|upset|well|good|alright|"
               r"there|awake|asleep|busy)\b"),
    re.compile(r"^can we (talk|chat|speak)\b"),
    re.compile(r"^(can|could|may) i (talk to you|chat|"
               r"ask you something)\b"),
    re.compile(r"^i (love|like|miss|hate|adore) you\b"),
    re.compile(r"^i'?m (sad|happy|lonely|tired|bored|angry|"
               r"upset|scared|worried|excited|fine|ok|okay|"
               r"good|bad|depressed|anxious|stressed|sick|ill|"
               r"well|great|awful|terrible|wonderful)\b"),
    re.compile(r"^i'?m feeling (sad|happy|lonely|tired|bored|"
               r"angry|upset|scared|worried|excited|fine|ok|"
               r"okay|good|bad|depressed|anxious|stressed|"
               r"sick|ill|well|great|awful|terrible|"
               r"wonderful)\b"),
    re.compile(r"^i feel (sad|happy|lonely|tired|bored|angry|"
               r"upset|scared|worried|excited|fine|ok|okay|"
               r"good|bad|depressed|anxious|stressed|sick|"
               r"ill|well|great|awful|terrible|wonderful)\b"),
    re.compile(r"^(tell|say) me something (nice|kind|good|"
               r"funny|sweet|happy)\b"),
    re.compile(r"^say something (nice|kind|good|funny|sweet)\b"),
)


def is_social(text):
    """True when the turn is a social / emotional question or
    telling for the brain to answer as a person would — "will
    you be my friend?", "do you like me?", "are you happy?",
    "can we talk?", "I love you", "I'm sad", "tell me
    something nice". Never a skill request, never a web
    search, never a program to write. Never raises."""
    try:
        t = _leading_filler_stripped(text)
        if not t:
            return False
        if t.startswith(("don't ", "dont ", "do not ", "never ",
                         "not ")):
            return False
        return any(p.match(t) for p in
                   _SOCIAL_FRIEND_RES + _SOCIAL_RES)
    except Exception:
        return False


# --- Plain chat the embedder keeps shortlisting (mis-routing fix,
# Nov 20) ---
# The 0.15 embed floor cannot tell these from asks — measured
# live with the real MiniLM embedder: "what are you doing"
# grounds at 0.275 and days at 0.27, "what did you do today"
# days at 0.373, "I got a new job" plans at 0.403 (the plan
# description said "a job with several steps"), "what should I
# do today" days at 0.328, "tell me a story" recalls at 0.183,
# "can you see me" grounds at 0.244. Every one of them is plain
# talk — a question about Wren or the owner, news being shared,
# an opener — never an action ask, so they shortlist nothing
# and the brain answers. The boundary is deliberately narrow
# and whole-turn: "what are you doing with that file" and
# "how was your day at work" do NOT match (there is more to the
# turn than the chat shape), and an "I got ..." turn with a
# second ask in it ("and ...", a comma) does NOT match either —
# it keeps its routing. "Can you see me" is matched on the
# unstripped turn, because politeness stripping eats the
# "can you" the pattern needs.
_PLAIN_CHAT_RES = (
    re.compile(r"^how was your day(\s+today)?(\s+going)?$"),
    re.compile(r"^what did you do today$"),
    re.compile(r"^what are you doing(\s+right now)?$"),
    re.compile(r"^what should i do\b"),
    re.compile(r"^guess what$"),
    re.compile(r"^tell me a (story|joke)$"),
    # Weather small talk ("nice weather today") — a statement
    # about the weather, never a lookup. The bare ask ("weather
    # today", "what's the weather today") has no adjective in
    # front of it, so it never matches here.
    re.compile(r"^(it'?s )?(nice|lovely|awful|terrible|great|"
               r"beautiful|gorgeous|horrible|wonderful)"
               r" weather(\s+today|\s+tomorrow)?$"),
)


# A creative piece Wren can write in its own words — a poem, a
# story, a song, a letter — never a program to write
# (mis-routing fix, Nov 20): "can you write me a poem" is the
# brain's work, not a make-a-way turn and never a plan /
# workbench shortlist. "Write a program / script" stays a task:
# those name code, never a creative piece. Shared by the
# make-a-way door and the do-channel gate, so the rule is one
# place, not two.
_CREATIVE_WRITE_RE = re.compile(
    r"\b(write|compose)\b.{0,24}\b(poem|poetry|story|song|lyrics|"
    r"letter|essay|haiku|limerick|joke|riddle|speech|toast|novel|"
    r"play|screenplay|sonnet|verse|tale|fable|rap)\b")


def is_creative_writing(text):
    """True when the turn asks Wren to write a creative piece —
    "can you write me a poem", "write me a story", "compose a
    song for me". The brain writes it in its own words; no door
    owns it and no action is shortlisted for it. Never raises."""
    try:
        t = _leading_filler_stripped(text)
        if not t:
            return False
        return bool(_CREATIVE_WRITE_RE.search(t))
    except Exception:
        return False


def is_plain_chat(text):
    """True when the turn is plain chat the embedder mistakes
    for an ask — "how was your day", "what did you do today",
    "what are you doing", "what should I do today", "can you
    see me", "I got a new job", "guess what", "tell me a
    story". Never an action, never a skill request, never a
    web search. Never raises."""
    try:
        t = _leading_filler_stripped(text)
        if not t:
            return False
        if any(p.match(t) for p in _PLAIN_CHAT_RES):
            return True
        if re.match(r"^can you (see|hear) me$",
                    normalize(text or "")):
            return True
        # News being shared ("I got a new job") — a whole-turn
        # statement with no second ask in it. A comma, a
        # semicolon, or " and ..." means there is more to the
        # turn, so it keeps its routing.
        if t.startswith("i got ") and "," not in t \
                and ";" not in t and " and " not in t:
            return True
        return False
    except Exception:
        return False
