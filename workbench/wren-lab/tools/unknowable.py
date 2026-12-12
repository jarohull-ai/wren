"""Unknowable-question door (V37, Nov 20, 2026) — Idea 1 from the
research Bunny approved (~06:48): a deterministic door in the
router that catches questions no model could answer from its own
knowledge, BEFORE the brain.

The problem (measured, V22 live 1B probe round 3): the 1B invents
answers for questions it cannot know — "what is my neighbour's
dog's favourite food" became a diet lecture, "how many grains of
sand are on the beach at Grand Isle" became "2,000". The system
prompt already says "say 'I don't know' plainly — never invent a
fact"; the 1B doesn't follow it. Research proved prompt-only is
the weakest fix (even GPT-4 fails ~35% of unanswerable
questions); the fix lives in code around the model. The 3B DOES
say "I don't know" for these (probe Nov 20 ~06:27), so the door
is a safety net for the 3B and the real fix for the 1B — it works
identically on both.

Detection is STRUCTURAL, not semantic — three categories:

1. Third-party private facts. A question about a specific other
   person (or their pet or thing) and a fact only that person —
   or someone who knows them — could know: their favourite
   food, their password, what they think, what they did, where
   they are, their name. The signal is structural: a possessive
   ("my neighbour's", "my neighbour's dog's", "Violet's") or a
   specific person reference ("my neighbour", "the coworker")
   plus a private-fact word. The subject is NOT the owner and
   NOT the companion: "what is my favourite food" and "what is
   your name" never match, and a question addressed TO the
   companion ("what do you think about my neighbour") never
   matches either. A statement that TEACHES the fact ("my
   neighbour's dog's favourite food is chicken") never matches
   — only questions and "tell me" asks do.
2. Uncountable quantities. "How many" about something nobody
   can count: grains of sand, drops of water, stars in the sky,
   blades of grass, hairs, atoms, snowflakes, leaves on a tree.
   A small closed list — "how many reminders do I have" and
   "how many days are in a year" are countable and never match.
3. False premises — the easy patterns only. Tomorrow's winning
   lottery numbers, and when someone will die. The rest falls
   through to the brain; this category is deliberately not
   over-engineered.

MEMORY CHECK FIRST. Before the door fires, it checks memory:
a live row holding the fact suppresses the door, and the turn
answers from memory instead. "What is my neighbour's name" does
NOT fire when the name is in memory. The check needs the subject
words and at least one attribute word (with a small synonym
group) in the same row. Uncountable counts need the noun phrase
and a number in the row — no row can legitimately hold one, so
those always fire in practice. Whereabouts ("where is my
sister") cannot be suppressed by a row, because a row holds a
place name the question never names — documented, not hidden.

When the door fires: the turn goes to the reasoned "I don't
know" path (the same reasoned.py mechanism as the feature-help
door). The brain is given the facts — the owner's actual
question, why no one could know it, that it is not in memory
and not on the web — and explains IN ITS OWN WORDS that it
doesn't know, and offers to look it up or be taught. NO canned
reply, NO rotating templates: the code only decides THAT it
can't know; the brain explains why. When no brain is loaded,
one plain "I don't know" text per category is the fallback —
the last resort, exactly as reasoned.py designs it.

Placement: the door runs in both chat chains (gui/chat.py,
main.py) right after the feature-help door and before backup,
music and the day door — a question must never run a backup,
start a tune, or run the day's tasks instead of being answered.
The do-channel shortlist gains a gate too, so the decision
brain can never route one to an action door from another
front-end.

Never raises. After a match the turn always gets a reply
(reasoned or fallback) — it never falls through to another
door or the brain's open answer.
"""

import re

try:
    from tools import phrase_match as _pm
except Exception:  # pragma: no cover - import-time safety
    _pm = None

# Third-party person words, singular and plural. "people" is
# deliberately NOT here: "what do people think" is a general
# question the brain can answer. "man"/"woman"/"guy"/"lady" need
# a determiner (see _PERSON_REF_RE) so "what does a man want"
# stays a general question.
_PERSON_WORDS = (
    "neighbour", "neighbours", "neighbor", "neighbors",
    "coworker", "coworkers", "colleague", "colleagues",
    "workmate", "workmates", "friend", "friends",
    "sister", "sisters", "brother", "brothers",
    "mum", "mums", "mom", "moms", "mother", "mothers",
    "dad", "dads", "father", "fathers", "parents", "parent",
    "partner", "partners", "husband", "husbands", "wife", "wives",
    "boyfriend", "boyfriends", "girlfriend", "girlfriends",
    "boss", "bosses", "manager", "managers", "teacher", "teachers",
    "stranger", "strangers", "someone", "somebody",
    "anyone", "anybody", "person", "man", "men", "woman", "women",
    "guy", "guys", "lady", "ladies", "boy", "boys", "girl", "girls",
    "child", "children", "kid", "kids", "baby", "babies",
    "cousin", "cousins", "uncle", "uncles", "aunt", "aunts",
    "grandma", "grandmas", "grandpa", "grandpas",
    "grandmother", "grandmothers", "grandfather", "grandfathers",
    "nephew", "nephews", "niece", "nieces",
    "flatmate", "flatmates", "roommate", "roommates",
    "housemate", "housemates", "landlord", "landlords",
    "tenant", "tenants", "client", "clients", "customer",
    "customers", "ex",
)
_PERSON_SET = frozenset(_PERSON_WORDS)

# Words that make a "'s" a contraction, not a possessive:
# "what's", "it's", "that's", "there's", "who's", "let's".
# "someone's"/"anyone's" are NOT here — "someone" is a person
# word, so "someone's password" is a third-party possessive.
_CONTRACTIONS = frozenset((
    "what", "it", "that", "there", "here", "who", "let", "how",
    "when", "where", "why", "this",
))

# Private-fact words: the fact asked about. "do"/"did"/"does"
# are in here because "what did my neighbour do" asks for a
# past action only that neighbour could know — but they only
# count when a specific third party is the subject (the
# person-word gate), never on their own.
_PRIVATE_WORDS = (
    "favourite", "favorite", "password", "pin", "secret",
    "think", "thinks", "thought", "feel", "feels", "felt",
    "opinion", "like", "likes", "liked", "love", "loves",
    "hate", "hates", "want", "wants", "wanted", "wish", "wishes",
    "dream", "dreams", "name", "birthday", "age", "address",
    "phone", "job", "salary", "plan", "plans", "say", "says",
    "said", "told", "tell", "did", "do", "does", "doing",
    "went", "go", "going", "gone", "where", "when",
    "call", "called", "text", "texted", "visit", "visited",
    "came", "come", "arrived", "left", "home",
)
_PRIVATE_SET = frozenset(_PRIVATE_WORDS)

# Synonym groups for the memory check: a row answers the
# question when it holds the fact in other words ("Neighbour's
# dog likes chicken" answers "favourite food"). A group is
# keyed by any of its words.
_ATTR_GROUPS = {
    "favourite": ("favourite", "favorite", "like", "likes",
                  "love", "loves"),
    "favorite": ("favourite", "favorite", "like", "likes",
                 "love", "loves"),
    "like": ("like", "likes", "love", "loves",
             "favourite", "favorite"),
    "likes": ("like", "likes", "love", "loves",
              "favourite", "favorite"),
    "love": ("like", "likes", "love", "loves",
             "favourite", "favorite"),
    "loves": ("like", "likes", "love", "loves",
              "favourite", "favorite"),
    "name": ("name", "called"),
    "called": ("name", "called"),
    "password": ("password", "pin", "code"),
    "pin": ("password", "pin", "code"),
    "code": ("password", "pin", "code"),
    "think": ("think", "thinks", "thought", "opinion",
              "believe", "believes", "like", "likes",
              "love", "loves", "hate", "hates"),
    "thinks": ("think", "thinks", "thought", "opinion",
               "believe", "believes", "like", "likes",
               "love", "loves", "hate", "hates"),
    "thought": ("think", "thinks", "thought", "opinion",
                "believe", "believes", "like", "likes",
                "love", "loves", "hate", "hates"),
    "opinion": ("think", "thinks", "thought", "opinion",
                "believe", "believes", "like", "likes",
                "love", "loves", "hate", "hates"),
    "feel": ("feel", "feels", "felt"),
    "feels": ("feel", "feels", "felt"),
    "felt": ("feel", "feels", "felt"),
    "say": ("say", "says", "said", "told", "tell"),
    "says": ("say", "says", "said", "told", "tell"),
    "said": ("say", "says", "said", "told", "tell"),
    "told": ("say", "says", "said", "told", "tell"),
    "tell": ("say", "says", "said", "told", "tell"),
    "want": ("want", "wants", "wanted", "wish", "wishes"),
    "wants": ("want", "wants", "wanted", "wish", "wishes"),
    "wanted": ("want", "wants", "wanted", "wish", "wishes"),
    "wish": ("want", "wants", "wanted", "wish", "wishes"),
    "wishes": ("want", "wants", "wanted", "wish", "wishes"),
    "birthday": ("birthday", "born"),
    "born": ("birthday", "born"),
    "address": ("address", "lives", "live"),
    "job": ("job", "work", "works", "profession"),
    "did": ("did", "do", "does", "done", "went", "go", "gone"),
    "do": ("did", "do", "does", "done", "went", "go", "gone"),
    "does": ("did", "do", "does", "done", "went", "go", "gone"),
    "done": ("did", "do", "does", "done", "went", "go", "gone"),
    "went": ("did", "do", "does", "done", "went", "go", "gone"),
    "go": ("did", "do", "does", "done", "went", "go", "gone"),
    "gone": ("did", "do", "does", "done", "went", "go", "gone"),
    "call": ("call", "called", "text", "texted"),
    "called": ("call", "called", "text", "texted"),
    "text": ("call", "called", "text", "texted"),
    "texted": ("call", "called", "text", "texted"),
    "visit": ("visit", "visited", "came", "arrived"),
    "visited": ("visit", "visited", "came", "arrived"),
    "came": ("visit", "visited", "came", "arrived"),
    "arrived": ("visit", "visited", "came", "arrived"),
}

# A question addressed TO the companion or the owner ("what do
# you think about my neighbour", "what do I do about my
# neighbour") is about their view, not the third party's fact —
# the brain answers it. Only category 1 is guarded this way;
# an uncountable count stays unknowable whoever is asked.
_YOU_SUBJECT_RE = re.compile(
    r"^\s*(?:what|how|why|when|where|who)\s+"
    r"(?:do|does|did|can|could|would|will|should)\s+"
    r"(?:you|i|we)\b")

# A question or a "tell me" ask. A statement that TEACHES the
# fact ("my neighbour's dog's favourite food is chicken") is
# not a question and must never match — the owner is telling
# Wren, and Wren should learn it.
_QUESTION_START_RE = re.compile(
    r"^\s*(?:what|who|whom|whose|where|when|why|how|which|"
    r"is|are|was|were|do|does|did|can|could|would|will|"
    r"should|has|have|had|am)\b")
_TELL_ME_RE = re.compile(r"\btell me\b|\bdo you know\b")

# Possessive words: "<word>'s". Filtered by _CONTRACTIONS and
# the subject tests below.
_POSSESSIVE_RE = re.compile(r"\b([a-z][a-z\-]*?)'s\b")

# A specific person reference without a possessive: "my
# neighbour", "the coworker", "that friend". "a"/"an" are NOT
# determiners here — "what does a man want" is a general
# question, not a specific person.
_PERSON_REF_RE = re.compile(
    r"\b(?:my|the|that|this)\s+(" + "|".join(_PERSON_WORDS) + r")\b")

# "how is/are/was/were <person>" — a wellbeing question about
# a specific third party. The attribute group is the
# wellbeing words.
_WELLBEING_RES = re.compile(
    r"\bhow\s+(?:is|are|was|were|do|does|did)\s+"
    r"(?:my|the|that|this)\s+(" + "|".join(_PERSON_WORDS) + r")\b")
_WELLBEING_WORDS = (
    "well", "health", "feeling", "fine", "ill", "sick",
    "okay", "ok", "good", "bad", "happy", "sad",
)

# "who is/are/was <person>" — the identity asked for is the
# name, so the attribute is "name".
_WHO_IS_RE = re.compile(
    r"\bwho\s+(?:is|are|was|were)\s+"
    r"(?:my|the|that|this)\s+(" + "|".join(_PERSON_WORDS) + r")\b")

# Uncountable quantities: (subject words, display phrase, test
# on the lowercased turn). A small closed list — countable
# things ("how many reminders do I have", "how many days are in
# a year") never match. "stars" needs a sky/universe qualifier
# ("how many stars are in the flag" is 50, countable);
# "atoms" excludes molecules ("how many atoms are in a water
# molecule" is 3, known); "leaves" needs a tree.
_UNCOUNTABLE = (
    (("grains", "sand"), "grains of sand",
     lambda low: "how many grains of sand" in low),
    (("grains", "rice"), "grains of rice",
     lambda low: "how many grains of rice" in low),
    (("drops", "water"), "drops of water",
     lambda low: "how many drops of water" in low),
    (("drops", "rain"), "drops of rain",
     lambda low: "how many drops of rain" in low),
    (("stars",), "stars",
     lambda low: "how many stars" in low and any(
         w in low for w in ("sky", "universe", "galaxy", "space",
                            "milky way", "are there"))),
    (("blades", "grass"), "blades of grass",
     lambda low: "how many blades of grass" in low),
    (("hairs",), "hairs",
     lambda low: "how many hairs" in low),
    (("atoms",), "atoms",
     lambda low: "how many atoms" in low and "molecule" not in low),
    (("snowflakes",), "snowflakes",
     lambda low: "how many snowflakes" in low),
    (("leaves", "tree"), "leaves on a tree",
     lambda low: "how many leaves" in low and any(
         p in low for p in ("on a tree", "on the tree",
                            "on that tree", "on this tree"))),
)

# False premises — the easy patterns only. The rest falls
# through to the brain; this category is deliberately not
# over-engineered.
_LOTTERY_RE = re.compile(r"\blottery numbers\b")
_DEATH_RE = re.compile(
    r"\b(?:when will|what day will)\b.{0,40}\bdie\b"
    r"|\bhow long will i live\b")

_STOPWORDS = frozenset((
    "a", "an", "the", "is", "are", "was", "were", "am", "be",
    "been", "being", "do", "does", "did", "have", "has", "had",
    "will", "would", "can", "could", "should", "may", "might",
    "what", "who", "whom", "whose", "where", "when", "why",
    "how", "which", "that", "this", "these", "those", "there",
    "here", "it", "its", "i", "you", "he", "she", "we", "they",
    "me", "him", "her", "us", "them", "my", "your", "his",
    "our", "their", "of", "on", "in", "at", "to", "for", "with",
    "by", "from", "about", "as", "and", "or", "but", "not",
    "no", "yes", "if", "then", "than", "so", "such", "s",
    "t", "don", "isn", "aren", "wasn", "weren", "doesn",
    "didn", "can", "couldn", "wouldn", "shouldn", "won",
))

_MUST_MENTION = ("don't know",)

_FACTS_TPL = (
    "The owner asked: \"{question}\". {reason} Wren has no way "
    "to know this: it is not in Wren's memory, and it is not "
    "something on the web. The honest answer is that Wren does "
    "not know. Wren should say so in its own words, and offer "
    "to look it up online or to be taught by the owner.")

_FALLBACKS = {
    "third_party": (
        "I don't know — that's a private fact about someone "
        "else, and I have no way of knowing it. It's not in my "
        "memory and it's not on the web. If you tell me, I'll "
        "remember it — or I can try looking it up online if "
        "you like."),
    "uncountable": (
        "I don't know — nobody can count how many {subject} "
        "there are. It's not in my memory and it's not "
        "something I can look up."),
    "false_premise_lottery": (
        "I don't know — nobody can know the winning lottery "
        "numbers before the draw. I can't look them up either."),
    "false_premise_death": (
        "I don't know — nobody can know when someone will die. "
        "That's not something I can look up."),
}

_REASONS = {
    "third_party": (
        "This is a private fact about a specific other person "
        "(or their pet or thing) — only that person, or someone "
        "who knows them, could know it."),
    "uncountable": (
        "Nobody can count that — no one has ever counted it "
        "and no one ever could."),
    "false_premise_lottery": (
        "Nobody can know the winning numbers before the draw."),
    "false_premise_death": (
        "Nobody can know when someone will die."),
}


def _words(text):
    """Lowercased word tokens of a text."""
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _content_tokens(text):
    """Content words: word tokens minus stopwords and
    one-letter tokens. Used for the memory check."""
    return [w for w in _words(text)
            if len(w) > 1 and w not in _STOPWORDS]


def _is_question_or_request(raw, low):
    """True when the turn asks something rather than stating a
    fact. A statement that teaches ("my neighbour's dog's
    favourite food is chicken") returns False — the owner is
    telling Wren, and Wren should learn it, not answer "I
    don't know". Never raises."""
    try:
        if not (raw or "").strip():
            return False
        if _QUESTION_START_RE.search(low):
            return True
        if low.rstrip().endswith("?"):
            return True
        if _TELL_ME_RE.search(low):
            return True
        return False
    except Exception:
        return False


def _names():
    """(owner, app_names): the owner's name and the companion's
    current names, best-effort — a possessive of either is the
    owner or the companion, never a third party. Never raises;
    the defaults mean no name is excluded."""
    try:
        from tools import forever_memory as _fm
        _store = _fm.load_memories()
        _people = _fm.load_people()
        owner = _fm.owner_name(_people, _store) or ""
        apps = list(_fm.app_names(_store) or ["Wren"])
        return owner.lower(), [a.lower() for a in apps]
    except Exception:
        return "", ["wren"]


def _load_store(store):
    """The memory store: the one given, else the app's own.
    Never raises; None means no store to check (the door
    fires — no memory can hold the fact)."""
    try:
        if store is not None:
            return store
        from tools import forever_memory as _fm
        return _fm.load_memories()
    except Exception:
        return None


def _load_people(people):
    """The people book: the one given, else the app's own.
    Never raises; None means no book to check."""
    try:
        if people is not None:
            return people
        from tools import forever_memory as _fm
        return _fm.load_people()
    except Exception:
        return None


def _known_first_names(people):
    """Lowercased first names of everyone in the people book —
    a row holding one of them can answer a "name" question.
    Never raises."""
    try:
        book = people or {}
        names = set()
        for stored in (book.get("people") or {}):
            first = str(stored or "").split()
            if first:
                names.add(first[0].lower())
        return names
    except Exception:
        return set()


def _is_named_person(word, raw, people):
    """True when a possessive word is a named person: written
    with a capital in the original text ("Violet's", "Zara's")
    or known in the people book. Contractions never count.
    Never raises."""
    try:
        if word in _CONTRACTIONS:
            return False
        # Capitalised in the original text, at the possessive.
        for m in re.finditer(
                r"\b([A-Z][a-z][a-z\-]*?)'s\b", raw or ""):
            if m.group(1).lower() == word:
                return True
        book = _load_people(people)
        if book is not None:
            try:
                from tools import forever_memory as _fm
                if _fm.lookup_person(book, word) is not None:
                    return True
            except Exception:
                pass
        return False
    except Exception:
        return False


def _possessive_subjects(raw, low, people):
    """Third-party possessive subjects in the turn: a list of
    (subject_words, after_pos) where subject_words is the
    possessive chain (["neighbour", "dog"] for "my neighbour's
    dog's") and after_pos is where the chain ends. A possessive
    of the owner or the companion is never a subject. Never
    raises."""
    try:
        # Cheap first: only when a non-contraction possessive
        # exists at all do the names load (the store and the
        # people book) — most turns never reach it.
        raw_matches = []
        for m in _POSSESSIVE_RE.finditer(low):
            if m.group(1) not in _CONTRACTIONS:
                raw_matches.append(m)
        if not raw_matches:
            return []
        owner, apps = _names()
        found = []
        for m in raw_matches:
            word = m.group(1)
            if word == owner or word in apps:
                continue
            if word in _PERSON_SET or _is_named_person(
                    word, raw, people):
                chain = [word]
                pos = m.end()
                # Chained possessive: "neighbour's dog's" —
                # the next word is also possessive.
                while True:
                    nxt = re.match(
                        r"\s+([a-z][a-z\-]*?)'s\b", low[pos:])
                    if nxt is None:
                        break
                    chain.append(nxt.group(1))
                    pos += nxt.end()
                found.append((chain, pos))
        return found
    except Exception:
        return []


def _match_third_party(raw, low, people):
    """A third-party private-fact question, or None. Returns
    the match dict. Never raises."""
    try:
        if _YOU_SUBJECT_RE.search(low):
            return None
        if not _is_question_or_request(raw, low):
            # Embedded question: "I wonder what my neighbour's
            # dog's favourite food is" — a wh-word before the
            # possessive still asks it.
            wh = re.search(r"\b(?:what|who|where|when|why|how)\b",
                           low)
            if wh is None:
                return None
            poss = _POSSESSIVE_RE.search(low, wh.end())
            if poss is None and _PERSON_REF_RE.search(
                    low, wh.end()) is None:
                return None
        # Possessive subjects first: any question about one is
        # a private fact (the attribute is whatever follows the
        # chain — a car, a name, a favourite food).
        subjects = _possessive_subjects(raw, low, people)
        for chain, pos in subjects:
            if _pm is not None:
                try:
                    if _pm.negated_before(raw, pos):
                        continue
                except Exception:
                    pass
            after = low[pos:]
            attrs = _content_tokens(after)[:4]
            return {
                "category": "third_party",
                "subject_words": chain,
                "attribute_words": attrs,
                "require_number": False,
                "question_tokens": _content_tokens(low),
                "subject_phrase": " ".join(chain),
                "reason": _REASONS["third_party"],
            }
        # "who is/are <person>" — the identity asked for is
        # the name.
        m = _WHO_IS_RE.search(low)
        if m is not None:
            if _pm is not None:
                try:
                    if _pm.negated_before(raw, m.start()):
                        return None
                except Exception:
                    pass
            return {
                "category": "third_party",
                "subject_words": [m.group(1)],
                "attribute_words": ["name"],
                "require_number": False,
                "question_tokens": _content_tokens(low),
                "subject_phrase": m.group(1),
                "reason": _REASONS["third_party"],
            }
        # "how is/are <person>" — wellbeing about a specific
        # third party.
        m = _WELLBEING_RES.search(low)
        if m is not None:
            if _pm is not None:
                try:
                    if _pm.negated_before(raw, m.start()):
                        return None
                except Exception:
                    pass
            return {
                "category": "third_party",
                "subject_words": [m.group(1)],
                "attribute_words": list(_WELLBEING_WORDS),
                "require_number": False,
                "question_tokens": _content_tokens(low),
                "subject_phrase": m.group(1),
                "reason": _REASONS["third_party"],
            }
        # A specific person reference plus a private-fact word:
        # "what does my neighbour think", "where is my sister",
        # "what did my coworker say". The private word may sit
        # before the person reference ("where is my sister")
        # or after it ("what does my neighbour think") — the
        # person reference is the gate either way.
        m = _PERSON_REF_RE.search(low)
        if m is not None:
            if _pm is not None:
                try:
                    if _pm.negated_before(raw, m.start()):
                        return None
                except Exception:
                    pass
            found = [w for w in _words(low) if w in _PRIVATE_SET]
            if found:
                return {
                    "category": "third_party",
                    "subject_words": [m.group(1)],
                    "attribute_words": found[:4],
                    "require_number": False,
                    "question_tokens": _content_tokens(low),
                    "subject_phrase": m.group(1),
                    "reason": _REASONS["third_party"],
                }
        return None
    except Exception:
        return None


def _match_uncountable(low):
    """An uncountable-quantity question, or None. Never
    raises."""
    try:
        if "how many" not in low:
            return None
        for subject_words, phrase, test in _UNCOUNTABLE:
            try:
                if test(low):
                    return {
                        "category": "uncountable",
                        "subject_words": list(subject_words),
                        "attribute_words": [],
                        "require_number": True,
                        "question_tokens": _content_tokens(low),
                        "subject_phrase": phrase,
                        "reason": _REASONS["uncountable"],
                    }
            except Exception:
                continue
        return None
    except Exception:
        return None


def _match_false_premise(raw, low):
    """An easy false-premise pattern, or None. Only lottery
    numbers and a death date — the rest falls through to the
    brain by design. Never raises."""
    try:
        if not _is_question_or_request(raw, low):
            return None
        if _LOTTERY_RE.search(low):
            return {
                "category": "false_premise_lottery",
                "subject_words": ["lottery", "numbers"],
                "attribute_words": [],
                "require_number": True,
                "question_tokens": _content_tokens(low),
                "subject_phrase": "lottery numbers",
                "reason": _REASONS["false_premise_lottery"],
            }
        if _DEATH_RE.search(low):
            return {
                "category": "false_premise_death",
                "subject_words": ["die"],
                "attribute_words": [],
                "require_number": False,
                "question_tokens": _content_tokens(low),
                "subject_phrase": "when someone will die",
                # No memory row can hold a future death date:
                # the memory check is skipped for this one.
                "reason": _REASONS["false_premise_death"],
                "skip_memory": True,
            }
        return None
    except Exception:
        return None


def _memory_covers(match, store, people=None):
    """True when a live memory row holds the fact: every
    subject word and at least one attribute word (or a
    synonym of one) appear in the same row's text/topic. A
    "name" question is also covered by a row holding a known
    person's first name ("This is Priya, my neighbour"
    answers "what is my neighbour's name"). Counts need the
    noun phrase and a number in the row. Never raises; no
    store means nothing covers it."""
    try:
        if match.get("skip_memory"):
            return False
        store = _load_store(store)
        if store is None:
            return False
        try:
            from tools import forever_memory as _fm
            rows = _fm.live_rows(store)
        except Exception:
            return False
        subject_words = match.get("subject_words") or []
        attribute_words = match.get("attribute_words") or []
        expanded = set()
        for word in attribute_words:
            expanded.update(_ATTR_GROUPS.get(word, (word,)))
        if "name" in attribute_words:
            expanded.update(_known_first_names(
                _load_people(people)))
        question_tokens = set(match.get("question_tokens") or [])
        subject_set = set(subject_words)
        for row in rows:
            try:
                tokens = set(_content_tokens(
                    (row.get("text") or "") + " "
                    + (row.get("topic") or "")))
            except Exception:
                continue
            if not subject_set <= tokens:
                continue
            if match.get("require_number"):
                if any(any(ch.isdigit() for ch in tok)
                       for tok in tokens):
                    return True
                continue
            if expanded & tokens:
                return True
            # Whereabouts ("where is my sister"): the row
            # holds a place the question never names, so a
            # shared content token beyond the subject is the
            # only signal — "where is my sister today" is
            # covered by a row saying so today.
            if ("where" in attribute_words
                    or "when" in attribute_words):
                if (question_tokens - subject_set) & tokens:
                    return True
        return False
    except Exception:
        return False


def match_unknowable(text, store=None, people=None):
    """The unknowable-question match for a turn, or None.
    Detection is structural (three categories); the memory
    check runs before the door fires, so a fact that IS in
    memory never matches. Never raises."""
    try:
        raw = text or ""
        if not raw.strip():
            return None
        low = " ".join(raw.lower().split())
        match = _match_third_party(raw, low, people)
        if match is None:
            match = _match_uncountable(low)
        if match is None:
            match = _match_false_premise(raw, low)
        if match is None:
            return None
        if _memory_covers(match, store, people):
            return None
        return match
    except Exception:
        return None


def is_unknowable(text, store=None, people=None):
    """True when the turn is an unknowable question the door
    must claim — the gate the do-channel shortlist uses, so
    an unknowable question shortlists nothing and the
    decision brain can never route it to an action door.
    Never raises."""
    try:
        return match_unknowable(text, store, people) is not None
    except Exception:
        return False


def _fallback(match):
    """The plain fallback for a fired match — one text per
    category, used only when no brain is loaded. Never
    raises."""
    try:
        category = match.get("category")
        if category == "uncountable":
            return _FALLBACKS["uncountable"].format(
                subject=match.get("subject_phrase") or "")
        return _FALLBACKS.get(category, _FALLBACKS["third_party"])
    except Exception:
        return _FALLBACKS["third_party"]


def handle_chat_turn(text, switches=None, base=None,
                     generate_fn=None, store=None, people=None):
    """The unknowable-question door: a question no model could
    answer is answered here — the brain is given the facts
    (the owner's actual question, why no one could know it,
    that it is not in memory and not on the web) and explains
    in its own words that it doesn't know, offering to look it
    up or be taught; or the plain "I don't know" text when no
    brain is loaded. Returns the reply, or None when the turn
    is not an unknowable question. After a match it never
    returns None: the turn must not fall through to another
    door or the brain's open answer. Never raises."""
    try:
        match = match_unknowable(text, store, people)
    except Exception:
        return None
    if match is None:
        return None
    # A match exists: never return None from here on — the turn
    # must not fall through to another door or the brain's open
    # answer — and never raise. _fallback never raises, so it is
    # the safe reply for any failure below.
    try:
        question = " ".join(str(text or "").split())
        if len(question) > 200:
            question = question[:197] + "..."
        facts = _FACTS_TPL.format(
            question=question, reason=match.get("reason") or "")
        try:
            from tools import reasoned as _reasoned
            return _reasoned.explain(
                facts, _fallback(match), _MUST_MENTION, generate_fn)
        except Exception:
            return _fallback(match)
    except Exception:
        return _fallback(match)
