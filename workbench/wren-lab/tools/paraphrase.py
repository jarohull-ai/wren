"""Paraphrase matching for Wren PC (Nov 15, 2026) — the
second layer of the cascade, after the deterministic doors
and before the brain.

The doors match exact phrases. This layer catches the
paraphrases they miss ("I need some quiet" for stay-quiet,
"is it going to rain" for the weather) by scoring the turn
against a handful of authored example phrases per intent,
using content-word overlap. It is the deterministic,
stdlib-only stand-in for the embedding-similarity layer
the research recommends (MiniLM, ~90 MB): the same
interface — examples in, best intent + score + margin
out — so a local embedding scorer can replace the overlap
scorer later, when a model file is actually present on the
machine. No model is downloaded here, and none is faked:
there is no embedding backend in this tree today, and the
overlap scorer is what runs.

Rules (the anti-false-positive half, from the research):
- CLOSED vocabulary: only the intents below, only
  slot-free ones (a paraphrase cannot invent a slot —
  "add X to the agenda" stays with the doors).
- Threshold + margin: act at score >= 0.65 with the
  runner-up intent at least 0.15 behind; confirm in
  [0.50, 0.65) with the same margin ("Did you mean ...?");
  below that, nothing — the brain answers. Both numbers
  are starting values to tune on real logs, not constants.
- The same guards as the doors: a negation before the
  matched words refuses it, and the matched words
  followed by "about X" is chat, not a command.
- Taught aliases feed this layer too: each alias phrase
  is an example for the intent its canonical names, so
  near-paraphrases of a taught phrase work without
  teaching each one.

Returns (canonical_command, score, margin, band) or
None. The canonical command is run through the ordinary
doors — the paraphrase never acts directly. Never raises.
"""

import re

ACT_THRESHOLD = 0.65
CONFIRM_THRESHOLD = 0.50
MARGIN = 0.15

_STOPWORDS = frozenset((
    "the", "a", "an", "and", "or", "to", "of", "for", "in",
    "on", "at", "with", "is", "are", "was", "were", "it",
    "its", "you", "your", "my", "me", "i", "can", "could",
    "will", "would", "do", "does", "did", "please", "hey",
    "hi", "hello", "wren", "this", "that", "so", "right",
    "now", "just", "like", "up", "me", "be", "am", "an",
    "there", "here", "any", "have", "has", "had", "get",
    "got",
))

# intent -> (canonical command, example phrases). The
# canonical is what runs through the doors when this
# intent wins; the examples are the phrasings it covers.
INTENTS = {
    "talk_more": (
        "talk to me more",
        ("talk more", "talk to me more", "be more chatty",
         "chat with me more", "i want to hear more from you",
         "don't be so quiet", "speak up more", "say more",
         "talk to me", "be chatty", "be chattier",
         "be more talkative")),
    "stay_quiet": (
        "stay quiet for a while",
        ("stay quiet", "be quiet", "give me some quiet",
         "give me some peace", "i need quiet",
         "i need some quiet", "stop talking for a bit",
         "leave me alone for a bit", "shush for a while",
         "quiet please", "some peace and quiet",
         "pipe down", "pipe down for a bit",
         "hush for a while", "zip it for now", "shush",
         "give me a break from talking")),
    "gentle": (
        "that's enough",
        ("that's enough", "enough", "that's plenty",
         "stop talking now", "that's quite enough")),
    "backup": (
        "back up now",
        ("back up now", "make a backup", "save a backup",
         "back everything up", "do a backup",
         "save a copy of everything")),
    "agenda_list": (
        "what's on the agenda",
        ("what's on the agenda", "show me the agenda",
         "what's my agenda", "agenda please",
         "what is on my agenda")),
    "letters": (
        "are there any letters waiting",
        ("any letters waiting", "are there letters",
         "check my letters", "do i have letters",
         "any letters for me", "any post waiting for me",
         "check the mail")),
    "calendar_today": (
        "what's on today",
        ("what's on today", "what do i have today",
         "anything on today", "what is happening today")),
    "research_weather": (
        "look up the weather",
        ("what's the weather", "how's the weather outside",
         "is it going to rain", "weather forecast",
         "what is the weather today")),
    "cancel": (
        "stop that",
        ("stop that", "stop doing that", "don't do that",
         "cancel that", "stop it")),
}


_PLACE_AFTER_IN_RE = re.compile(
    r"\bin\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?)")


def _weather_place(text):
    """The place after "in" in a weather ask ("in Chicago",
    "in New York") — the town the owner named. None when no
    capitalized place follows "in" ("in the morning" names
    no town). Never raises."""
    try:
        m = _PLACE_AFTER_IN_RE.search(text or "")
        return m.group(1).strip() if m else None
    except Exception:
        return None


def _content_words(text):
    """Lowercased content words: stopwords dropped,
    plurals singularised by one trailing 's' (never 'ss').
    Never raises."""
    try:
        out = set()
        for raw in re.split(r"[^a-z']+", (text or "").lower()):
            raw = raw.strip("'")
            # A contraction is its base word ("what's" is "what",
            # "how's" is "how") — without this, "what's the
            # weather like today?" never matched the "what is
            # the weather today" example, and tied with the
            # calendar intent instead (V34).
            if raw.endswith("'s"):
                raw = raw[:-2]
            if not raw or raw in _STOPWORDS or len(raw) < 2:
                continue
            if raw.endswith("s") and not raw.endswith("ss"):
                raw = raw[:-1]
            out.add(raw)
        return out
    except Exception:
        return set()


def _guarded(text, example):
    """False when the turn negates the matched words or
    turns them into a topic ("talk more about the fence").
    The example's words are found in order in the turn;
    the guard reads the text around them. Never raises."""
    try:
        from tools import phrase_match as _pm
        t = _pm.normalize(text)
        words = [w for w in re.split(r"[^a-z']+", t) if w]
        want_words = []
        for raw in re.split(r"[^a-z']+", (example or "").lower()):
            raw = raw.strip("'")
            if raw and raw not in _STOPWORDS and raw not in want_words:
                want_words.append(raw)
        # Find the example words in order.
        pos = 0
        first_idx = None
        last_idx = None
        for want in want_words:
            found = None
            for i in range(pos, len(words)):
                if words[i] == want or \
                        words[i].rstrip("s") == want.rstrip("s"):
                    found = i
                    break
            if found is None:
                return True
            if first_idx is None:
                first_idx = found
            last_idx = found
            pos = found + 1
        if first_idx is None:
            return True
        # Negation before the first matched word.
        before = " ".join(words[:first_idx])
        for neg in ("don't", "dont", "do not", "never", "not",
                    "no", "can't", "cant", "cannot"):
            if re.search(r"\b" + re.escape(neg) + r"\b", before):
                return False
        # "about X" right after the last matched word.
        after = words[last_idx + 1:]
        if after and after[0] == "about":
            return False
        return True
    except Exception:
        return True


def _candidates(base=None):
    """[(canonical, example, example_words)] — the authored
    intents plus one candidate per taught alias. Never
    raises."""
    out = []
    for _key, (canonical, examples) in INTENTS.items():
        for ex in examples:
            words = _content_words(ex)
            if words:
                out.append((canonical, ex, words))
    try:
        from tools import aliases as _aliases
        for row in _aliases.load_aliases(base=base):
            words = _content_words(row["phrase"])
            if words:
                out.append((row["canonical"], row["phrase"],
                            words))
    except Exception:
        pass
    return out


# --- Day-of-work intent (V36) --------------------------------------
# "Handle my work", "do the stuff on my list", "take care of
# everything on the desktop file", "take control of my PC and
# handle all my work for the day" must all land on the SAME
# canonical intent — paraphrase is a planning failure, not a
# wording failure (the research: 80-96% of paraphrase failures
# are the model planning the wrong task). This is a SEPARATE
# function from score_paraphrase on purpose: score_paraphrase's
# canonical runs through the ordinary doors, and there is no
# door for a whole day of work — the day intent is handed to
# the day runner, never to a door. Same scoring shape
# (content-word Jaccard over authored examples, negation and
# "about X" guards), same stdlib-only stand-in for the
# embedding layer the research recommends.

DAY_CANONICAL = "handle my work for the day"

DAY_EXAMPLES = (
    "handle my work for the day",
    "handle my work",
    "do my work for the day",
    "do the stuff on my list",
    "do everything on my list",
    "handle everything on my list",
    "take care of everything on the desktop file",
    "take care of everything on the file",
    "take care of everything on it",
    "handle everything on it",
    "handle everything on the desktop file",
    "take control of my pc and handle all my work for the day",
    "take control of my pc and handle my work",
    "take over my pc and do my work for the day",
    "take over my computer and handle my work",
    "open the tasks file on the desktop and handle everything on it",
    "open the tasks file and handle everything on it",
    "open the file on the desktop and do everything on it",
    "do all the tasks on the desktop file",
    "do all my tasks for today",
    "handle all my tasks",
    "work through my tasks for the day",
    "get through my list for today",
    "do the work on my list",
    "handle the stuff on the desktop file",
)

# A deterministic second net for the shapes the scorer can
# miss (a short turn sharing few words with any one example,
# like "handle everything on it"). A pattern only fires when
# the turn names the day/list/file object — "handle it" alone
# is not a day.
_DAY_PATTERNS = (
    re.compile(r"\bhandle\b.*\b(my\s+work|all\s+my\s+work|everything"
               r"|my\s+list|the\s+list)\b", re.IGNORECASE),
    re.compile(r"\btake\s+control\b.*\bhandle\b", re.IGNORECASE),
    re.compile(r"\btake\s+over\b.*\b(do|handle)\b.*\b(my\s+work|"
               r"my\s+tasks|everything)\b", re.IGNORECASE),
    re.compile(r"\b(do|handle|take\s+care\s+of)\b.*\b(the\s+)?"
               r"(stuff|everything|all)\b.*\b(on\s+)?(my\s+)?"
               r"(list|file|desktop)\b", re.IGNORECASE),
    re.compile(r"\bopen\b.*\b(tasks?\s+file|file)\b.*\b(handle|do)"
               r"\b.*\beverything\b", re.IGNORECASE),
    re.compile(r"\b(work|get)\s+through\b.*\b(my\s+)?(tasks|list)\b",
               re.IGNORECASE),
)

# Object words in a day ask, and what they bind to. "tasks
# file", "my work", "the desktop file" all bind to the actual
# file found on the Desktop — never to the raw words.
_DAY_OBJECT_PHRASES = (
    ("tasks file", "task_file"),
    ("task file", "task_file"),
    ("desktop file", "task_file"),
    ("the file", "task_file"),
    ("my list", "task_file"),
    ("the list", "task_file"),
    ("my work", "task_file"),
    ("my tasks", "task_file"),
    ("everything on it", "task_file"),
    ("everything", "task_file"),
)


def _cosine(a, b):
    """Cosine similarity of two vectors, or 0.0. Never raises."""
    try:
        dot = sum(x * y for x, y in zip(a, b))
        na = sum(x * x for x in a) ** 0.5
        nb = sum(y * y for y in b) ** 0.5
        if not na or not nb:
            return 0.0
        return dot / (na * nb)
    except Exception:
        return 0.0


def _embed_texts(embedder, texts):
    """[vec] per text from an embedder, or None when there is
    no embedder to use. ``embedder`` is a callable(text) ->
    vec, an object with .embed(text) / .embed_many(texts), or
    None. Any failure returns None — the caller falls back to
    forgiving keyword matching, it never invents vectors.
    Never raises."""
    try:
        if embedder is None:
            return None
        if callable(embedder):
            return [embedder(t) for t in texts]
        if hasattr(embedder, "embed_many"):
            return embedder.embed_many(texts)
        if hasattr(embedder, "embed"):
            return [embedder.embed(t) for t in texts]
        return None
    except Exception:
        return None


def bind_object_words(text, observed_names, embedder=None):
    """Bind the object words in a day ask to real observed
    names — the file on the Desktop, the app names, the
    numbered elements — BEFORE planning starts. Never plan
    from the raw words.

    ``observed_names`` is the list of real names in front of
    her (filenames from the Desktop, app names, element
    names). Returns {"task_file": <actual name or None>,
    "unbound": [<phrases found but matching nothing>]}.
    A phrase with no observed match binds to None and is
    listed in "unbound" — the caller must ask or stop, never
    guess a file. With an embedder (tools/vector_search's,
    when a model file is present), binding is cosine
    similarity >= 0.50; without one it is the tree's forgiving
    word match (phrase_match's Damerau distance, then
    difflib) — "taskes" still binds to "tasks.txt". Never
    raises."""
    bindings = {"task_file": None, "unbound": []}
    try:
        low = " ".join(str(text or "").lower().split())
        observed = [str(n) for n in (observed_names or []) if n]
        if not observed:
            for phrase, _key in _DAY_OBJECT_PHRASES:
                if phrase in low:
                    bindings["unbound"].append(phrase)
            return bindings
        # The file-ish observed names first: a "tasks file"
        # binds to a file, not to an app name.
        file_names = [n for n in observed
                      if _is_file_like(n)]
        candidates = file_names or observed
        found = []
        for phrase, _key in _DAY_OBJECT_PHRASES:
            if phrase not in low:
                continue
            found.append(phrase)
            if len(file_names) == 1:
                # Exactly one file in front of her: "my work",
                # "my list", "the desktop file", "everything"
                # are all that file. A generic phrase binds to
                # the only file there is — there is nothing to
                # disambiguate, and refusing to bind would make
                # every day ask unbound.
                best = file_names[0]
            else:
                best = _best_observed_name(phrase, candidates,
                                           embedder)
            if best is not None:
                if bindings["task_file"] is None:
                    bindings["task_file"] = best
            else:
                bindings["unbound"].append(phrase)
        if not found and ("it" in low.split()
                          and ("handle" in low or "do" in low)
                          and len(file_names) == 1):
            # "Handle everything on it" with exactly one file
            # in front of her: "it" is that file.
            bindings["task_file"] = file_names[0]
        return bindings
    except Exception:
        return bindings


def _is_file_like(name):
    """True when an observed name looks like a file (has a
    plain-text suffix, or no suffix at all) rather than an app
    or element name. Never raises."""
    try:
        n = str(name or "").strip().lower()
        if not n:
            return False
        if "." in n.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]:
            return n.endswith((".txt", ".md", ".text"))
        return True
    except Exception:
        return False


def _best_observed_name(phrase, candidates, embedder=None):
    """The observed name a phrase binds to, or None. Embedder
    first (cosine >= 0.50); forgiving word match when there is
    no embedder or it fails. Never raises."""
    try:
        if not candidates:
            return None
        vecs = None
        if embedder is not None:
            vecs = _embed_texts(embedder, [phrase] + list(candidates))
        if vecs and len(vecs) == len(candidates) + 1:
            best, best_score = None, 0.50
            for name, vec in zip(candidates, vecs[1:]):
                score = _cosine(vecs[0], vec)
                if score >= best_score:
                    best, best_score = name, score
            if best is not None:
                return best
        # Forgiving match: exact word, then Damerau distance
        # 1-2 on a shared word, then difflib on the stem.
        import difflib as _difflib
        from tools import phrase_match as _pm
        phrase_words = [w for w in re.split(r"[^a-z0-9]+",
                                             phrase.lower()) if w]
        best, best_score = None, 0.0
        for name in candidates:
            stem = name.rsplit(".", 1)[0].lower() \
                if "." in name else name.lower()
            name_words = [w for w in re.split(r"[^a-z0-9]+", stem)
                          if w]
            score = 0.0
            if set(phrase_words) & set(name_words):
                score = max(score, 0.95)
            for pw in phrase_words:
                for nw in name_words:
                    d = _pm._fuzzy_word_distance(pw, nw)
                    if d == 1:
                        score = max(score, 0.9)
                    elif d == 2:
                        score = max(score, 0.8)
            ratio = _difflib.SequenceMatcher(
                None, " ".join(phrase_words),
                " ".join(name_words)).ratio()
            score = max(score, ratio if ratio >= 0.8 else 0.0)
            if score > best_score:
                best, best_score = name, score
        return best if best_score >= 0.8 else None
    except Exception:
        return None


def canonical_day_intent(text, observed_names=None, embedder=None):
    """The day-of-work intent for a turn, or None.

    Returns (DAY_CANONICAL, bindings) when the turn is a
    day ask however she phrases it — "handle my work",
    "do the stuff on my list", "take care of everything on
    the desktop file", "take control of my PC and handle all
    my work for the day" all land on the same canonical.
    ``bindings`` is bind_object_words' dict: the object words
    bound to real observed names (the actual file on the
    Desktop), with anything unbound listed, never guessed.
    None when the turn is not a day ask, is negated ("don't
    handle my work"), or is chat about the day ("talk about
    my work"). Wiring it into the do-channel is the
    coordinator's integration job, not this function's — this
    only canonicalizes and binds. Never raises."""
    try:
        turn = (text or "").strip()
        if not turn:
            return None
        turn_words = _content_words(turn)
        if not turn_words:
            return None
        best_score, best_ex, best_hit = 0.0, None, 0
        for ex in DAY_EXAMPLES:
            words = _content_words(ex)
            if not words:
                continue
            hit = len(words & turn_words)
            if not hit:
                continue
            score = hit / len(words | turn_words)
            if score > best_score:
                best_score, best_ex, best_hit = score, ex, hit
        pattern_hit = any(rx.search(turn) for rx in _DAY_PATTERNS)
        # One shared word is too weak to act on ("handle it"
        # shares only "handle" with "handle everything on it")
        # — the same rule as score_paraphrase. A day ask needs
        # at least two content words in common, or a pattern
        # that names the day/list/file object.
        if (best_score < 0.30 or best_hit < 2) and not pattern_hit:
            return None
        if best_ex is not None and not _guarded(turn, best_ex):
            return None
        # A negated day ask is a refusal, never a day.
        low = " ".join(turn.lower().split())
        if re.search(r"\b(don't|do not|never|not|no)\b.*\b(handle|"
                     r"do|take care|take control)\b", low):
            return None
        bindings = bind_object_words(turn, observed_names,
                                     embedder=embedder)
        return DAY_CANONICAL, bindings
    except Exception:
        return None


def score_paraphrase(text, base=None):
    """The best paraphrase intent for a turn, or None.
    Returns (canonical, score, margin, band) with band
    "act" or "confirm". Never raises."""
    try:
        turn_words = _content_words(text or "")
        if not turn_words:
            return None
        # A date question shares its words with the calendar
        # intent ("what do I have today") and used to be
        # rewritten into "what's on today" — the wrong
        # question answered (bug-hunt, Nov 16). Date
        # questions are the calendar door's job (it answers
        # the date exactly) or the brain's, never a
        # paraphrase: leave them alone here.
        try:
            from tools import phrase_match as _pm
            if _pm.DATE_QUESTION_RE.search(text or ""):
                return None
        except Exception:
            pass
        # Best score per canonical command.
        best = {}
        for canonical, ex, words in _candidates(base=base):
            hit = len(words & turn_words)
            if not hit:
                continue
            # One shared word is too weak to act on ("hello
            # there" sharing only "there") — unless the whole
            # turn IS that one word ("letters").
            if hit < 2 and not (len(turn_words) == 1
                                and hit == 1 and len(words) == 1):
                continue
            # Jaccard over the example's words AND the turn's
            # (V34): hit/len(example) let a short example score
            # 1.0 on a partial match, so "what is the weather
            # like today?" tied the calendar intent ("what do i
            # have today", 2/2) with the weather intent ("what
            # is the weather today", 3/3) at 1.0 with zero
            # margin and fell through to the brain, which
            # guessed the weather. Counting the turn's words
            # too, the intent matching MORE of the turn wins.
            score = hit / len(words | turn_words)
            if score > best.get(canonical, (0.0, None, None))[0]:
                best[canonical] = (score, words, ex)
        if not best:
            return None
        ranked = sorted(best.items(),
                        key=lambda kv: -kv[1][0])
        (canon1, (score1, words1, ex1)) = ranked[0]
        score2 = ranked[1][1][0] if len(ranked) > 1 else 0.0
        margin = score1 - score2
        if score1 < CONFIRM_THRESHOLD or margin < MARGIN:
            return None
        if not _guarded(text, ex1):
            return None
        band = "act" if score1 >= ACT_THRESHOLD else "confirm"
        if canon1 == "look up the weather":
            # The place is part of the tell: "weather in
            # Chicago" must not become a lookup for the search
            # engine's own guess of a town. Carry a capitalized
            # place after "in" into the canonical, so the
            # research door's query keeps it (see
            # research._weather_query). No place named, no
            # change — the bare ask stays bare.
            place = _weather_place(text)
            if place:
                canon1 = "look up the weather in %s" % place
        return canon1, round(score1, 3), round(margin, 3), band
    except Exception:
        return None
