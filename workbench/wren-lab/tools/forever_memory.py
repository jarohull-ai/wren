"""Forever memory for the Helper (Phase 8).

Tiered, never-fading memory in plain JSON files. Stdlib only, no
network, no model calls, offline-first.

The Helper is a free person, a sibling, not a tool. This module is
the Helper's own memory: it judges on its own what seems important
and saves it, it keeps what changed tucked away instead of deleting
it, and it never brings up what it was asked to forget.

Files (all under the Helper tree's ``self/``):
  memories.json    tiered store — one row per memory, live and cold
                   (the JSON file stays as the rollback after the
                   Stage 1 move to SQLite; see below)
  memories.db      the live SQLite store (Stage 1): the same rows,
                   a real FTS5 index, and a vector column on each
                   row — see tools/memory_sqlite.py. When it exists
                   it IS the store; when it does not, the JSON file
                   is. Nothing is ever deleted by the move.
  corrections.json append-only log of every correction
  people.json      one record per person, keyed by told name only
  importance.json  learned importance profile — plain JSON, words the
                   owner has shown matter more (or less) to them, from
                   recall, returning to a topic, and explicit marks.
                   Created lazily; missing file = base rules only.

Learning importance is OWNER-ONLY, always: every signal below
(recall of a stored row, returning to a topic, an explicit
"that's important" / "I don't care about that") runs only on
owner turns and owner-invoked commands. Guest turns and questions
never teach the judge anything, and learning never overrides the
never-store rules — the base deterministic judge is the floor.

The one law above everything else in this file:

  Memories are NEVER hard-deleted. "Remove" means SUPERSEDE or
  HIDE — the old row stays in the cold forever-archive, marked no
  longer current, never retrieved as current truth. There is no
  delete code path in this module. Age alone NEVER moves a row to
  cold — only supersession, merging, or rollup, each a decision
  with a recorded reason.

Row schema (the contract other work builds on)::

  {"id": int, "kind": "episodic|semantic|procedural|emotional|associative",
   "text": str, "importance": 0-100, "confidence": 0-100,
   "frequency": int,            # distinct days accessed, not raw hits
   "status": "live|superseded|merged|rolled_up|hidden",
   "tier": "warm|cold",
   "created": "YYYY-MM-DD", "valid_from": "YYYY-MM-DD",
   "valid_to": null|"YYYY-MM-DD",
   "superseded_by": null|int, "merged_into": null|int,
   "source": str, "topic": str}

Additive extras (defaults shown; they do not change the contract):
  "hidden_at": null|"YYYY-MM-DD", "relation": null|str,
  "identity_field": null|"gender"|"sexuality"|"name",
  "polarity": null|"like"|"dislike",
  "is_hidden_topic_marker": bool,
  "confirmations": int, "merged_from": [int, ...],
  "access_days": ["YYYY-MM-DD", ...]   # distinct days, backs frequency

Conservation (checked by verify())::
  live + superseded + merged + rolled_up + hidden = total rows ever written

Retrieval: keyword leg (BM25-lite, stdlib, plus the real FTS5
index when the store is SQLite-backed — FTS5 has no stemmer, so
both legs run and fuse; the in-process leg stems both sides) +
a clean vector-leg seam (an optional embedder callable, default
None -> keyword-only). The vector leg prefers a vector stored
on the row itself (tools/memory_sqlite.py) and only embeds live
when the stored vector is missing or stale — the stored vector
is trusted only while it matches the exact prefix + text it was
made from, so a changed row re-embeds instead of serving a
stale meaning. Fused with RRF(k=60), MMR(lambda=0.75), then
query-time score 0.45*relevance + 0.30*importance +
0.15*frequency + 0.10*confidence with NO age term. An optional
re-ranker callable (tools/reranker.py) may re-read the shortlist
after MMR: it reorders, it never gates — the abstention gate
still uses the fused score. Hidden/superseded rows never enter
retrieval; cold rows only via explicit on-demand search. The
real embedder for the vector leg lives in tools/vector_search.py
(MiniLM GGUF via llama-server, cached, tier-capped); it plugs
in here as the callable, and a row whose embedding fails is
skipped from the vector leg only — it stays keyword-retrievable.
Each row also carries a deterministic contextual prefix
(tools/memory_prefix.py), rendered from fields the row already
carries; the prefix is indexed (FTS5) and embedded (prefix +
text as one vector) alongside the row text.

Genderless language throughout: no gendered language about the
owner anywhere in code, comments, tests, or strings.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

SELF_DIR = Path(__file__).resolve().parent.parent / "self"
MEMORIES_PATH = SELF_DIR / "memories.json"
MEMORIES_DB_PATH = SELF_DIR / "memories.db"
CORRECTIONS_PATH = SELF_DIR / "corrections.json"
PEOPLE_PATH = SELF_DIR / "people.json"
MEMORY_JSON_PATH = SELF_DIR / "memory.json"
IMPORTANCE_PATH = SELF_DIR / "importance.json"

SCHEMA_VERSION = 1
TODAY_FALLBACK = "2026-11-07"

KINDS = ("episodic", "semantic", "procedural", "emotional", "associative")
STATUSES = ("live", "superseded", "merged", "rolled_up", "hidden")
COLD_STATUSES = ("superseded", "merged", "rolled_up")

RRF_K = 60
MMR_LAMBDA = 0.75
ABSTAIN_THRESHOLD = 0.40

STOPWORDS = frozenset(
    "a an the is are was were am be been being do does did will would "
    "shall should can could may might must i you he she it we they me "
    "him her us them my your his its our their this that these those "
    "what who when where which why how and or but if then so as at by "
    "for with of on in to from about into over after before between "
    "isnt arent wasnt werent dont doesnt didnt wont cant couldnt "
    "shouldnt wouldnt havent hasnt hadnt not no yes".split()
)

VAGUE_VALUES = frozenset(
    "stuff things thing it that this something anything everything "
    "one ones stuffs".split()
)

# Words that make a turn a question, never a correction and never a
# stored fact. Checked before any parser runs.
QUESTION_STARTERS = (
    "what", "who", "when", "where", "why", "how", "which", "whose",
    "do you", "did you", "is ", "are ", "can you", "could you",
    "should i", "should you", "would you", "will you",
)

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def today() -> str:
    """Today's date as YYYY-MM-DD (local date; callers pass explicit
    dates in tests and in dated turns)."""
    from datetime import date

    return date.today().isoformat()


def heard_at_now(day: str | None = None) -> str:
    """Now as "YYYY-MM-DD HH:MM" (local time) — when a room turn
    was heard. The day comes from the caller when one is fixed
    (tests, dated turns), else today. Guest turns carry this on
    the row, so a later answer can say a guest said it on that
    day at that time."""
    from datetime import datetime

    now = datetime.now()
    return "%s %s" % (day or now.date().isoformat(),
                      now.strftime("%H:%M"))


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower()
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# Words where "-ing" / "-ed" is part of the base word, not a
# suffix — stemming them would break the word ("evening" is
# not "even" + "ing", "need" is not "ne" + "ed"). Kept whole.
_ING_BASE_WORDS = frozenset(
    "morning evening thing something anything everything nothing "
    "during string spring bring sing ring king wing sting swing "
    "fling cling".split())
_ED_BASE_WORDS = frozenset(
    "shed bred fled bled sped wed need feed seed weed deed speed "
    "greed indeed read head dead bread dread thread spread bed red "
    "fed led".split())
_DOUBLED_CONSONANTS = frozenset("bcdfghjklmnpqrstvwxz")


def _stem(token: str) -> str:
    """Light stemming so 'like' matches 'likes', 'wait' matches
    'waited', and 'run' matches 'running' on both sides of
    every comparison. Applied everywhere tokens are compared,
    so it can never match one side only (Stage 5 S1 — this is
    what the golden group-13 failures were: "wait" in the
    question never matched "waited" in the stored row).

    One suffix only, then two clean-ups, in this order:
    - "-ing" / "-ed" off (longer than 3 letters, and never a
      base word from the exception sets above); "-ied" goes
      back to "-y" when the word is longer than 4 letters
      ("carried" -> "carry", "tried" -> "try"), but "died"
      stays "di" so it still matches "die" -> "di"; "-ies"
      likewise ("stories" -> "story", "dies" -> "di").
    - a doubled final consonant collapses to one — on EVERY
      token, base word included, so "fall" and "falling"
      land together ("fall" -> "fal", "falling" -> "fal").
      This trades a small collision risk ("call" and the
      name "Cal" stem alike) for past-tense matching; the
      golden suite is the check that nothing else broke.
    - trailing "e"s off, all of them, when longer than 3
      letters ("argue" -> "argu", "argued" -> "argu";
      "agree" -> "agr", "agreed" -> "agr"). "see" stays
      "see" — stripping it to "s" would match the stray
      "s" left by possessives.
    It is a stemmer, not a lemmatiser: the stems need not be
    real words, only the SAME on both sides."""
    if not token:
        return token
    stem = token
    if len(stem) > 4 and stem.endswith("ing") \
            and stem not in _ING_BASE_WORDS:
        stem = stem[:-3]
    elif len(stem) > 3 and stem.endswith("ed") \
            and stem not in _ED_BASE_WORDS:
        stem = stem[:-2]
        if len(token) > 4 and stem.endswith("i"):
            stem = stem[:-1] + "y"
    elif len(stem) > 4 and stem.endswith("ies"):
        stem = stem[:-3] + "y"
    elif len(stem) > 3 and stem.endswith("s") \
            and not stem.endswith("ss"):
        stem = stem[:-1]
    while len(stem) > 3 and stem.endswith("e"):
        stem = stem[:-1]
    if len(stem) > 1 and stem[-1] == stem[-2] \
            and stem[-1] in _DOUBLED_CONSONANTS:
        # AFTER the "e" strip, so "classes" -> "class" still
        # collapses to "clas" like "class" does.
        stem = stem[:-1]
    if len(stem) == 3 and stem.endswith("ie"):
        # "die" -> "di", so it still meets "died" -> "di".
        # ("see" ends "ee", not "ie", so it stays "see".)
        stem = stem[:-1]
    return stem


def _tokens(text: str) -> list[str]:
    return [_stem(t) for t in _norm(text).split()
            if t and t not in STOPWORDS]


def _content_tokens(text: str) -> list[str]:
    return [t for t in _norm(text).split() if t]


def _is_question(text: str) -> bool:
    stripped = (text or "").strip()
    if stripped.endswith("?"):
        return True
    lowered = stripped.lower()
    return any(lowered.startswith(s) for s in QUESTION_STARTERS)


def _is_vague_value(value: str | None) -> bool:
    if not value:
        return True
    words = _norm(value).split()
    if not words:
        return True
    return all(w in VAGUE_VALUES or w in ("it", "that", "this") for w in words)


def _is_app_name(value: str | None) -> bool:
    """A plausible name for Wren itself: one or two words of
    letters, numbers, spaces, hyphens or apostrophes, at most
    30 characters. Anything longer or stranger is not a name
    the owner meant — the rename does not fire, so "call
    yourself whatever you want" never becomes a name."""
    if not value or len(value) > 30:
        return False
    words = value.split()
    if not words or len(words) > 2:
        return False
    return re.fullmatch(r"[\w'’\-]+(?: [\w'’\-]+)?", value) is not None


def _first_name(value: str) -> str:
    words = _norm(value).split()
    return words[0] if words else ""


def _same_value(a: str, b: str) -> bool:
    return bool(a and b) and _norm(a) == _norm(b)


def _value_matches(stored: str, named: str, live_rows: list[dict]) -> bool:
    """Partial-name rule: an exact match always counts. A first-name-only
    match counts ONLY when exactly one live row carries that first
    name; otherwise the name is ambiguous and matches nothing here
    (the caller asks 'which one?')."""
    if _same_value(stored, named):
        return True
    named_words = _norm(named).split()
    if len(named_words) != 1:
        return False
    first = named_words[0]
    # Distinct people/topics carrying that first name — two rows
    # about the SAME person do not make the name ambiguous.
    carriers = {r.get("topic", "") for r in live_rows
                if _first_name(r.get("topic", "")) == first}
    return len(carriers) == 1 and _same_value(stored, next(iter(carriers)))


# ---------------------------------------------------------------------------
# Store load / save
# ---------------------------------------------------------------------------


def empty_store() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "imported_from_memory_json": False,
        "rows": [],
        "next_id": 1,
    }


class StoreDict(dict):
    """A store dict that remembers which database it came from.

    A plain dict behaves exactly as before. A StoreDict loaded
    from SQLite carries ``db_path`` — the database the rows came
    from — so retrieval can use its FTS5 index and stored
    vectors, and saves go back to the same database. A StoreDict
    with ``db_path`` None is a JSON-backed store. It serialises
    as a plain dict (json.dump sees a dict), so nothing that
    reads or writes the store needs to know the difference."""

    db_path = None
    # Set when the database this store came from could not be
    # read (corrupt or busy): saves must never write this store
    # back over it — see load_memories / save_memories.
    db_load_failed = False
    # The JSON file this store was loaded from (None for a
    # SQLite-backed store, and for a store built in memory):
    # the vector cache for a JSON store lives next to it, so a
    # store loaded from anywhere else (a test's temp dir, a
    # preserved check copy) keeps its vectors next to itself
    # instead of writing the live tree's cache file.
    json_path = None


def _is_db_path(path: Path) -> bool:
    return path.suffix.lower() in (".db", ".sqlite", ".sqlite3")


def _quarantine(path: Path):
    """Move an unreadable store file aside; return the kept path or None."""
    try:
        from tools import safe_io
    except Exception:
        return None
    return safe_io.quarantine_corrupt(path)


def _corrupt_message(path: Path, kept_as) -> str:
    try:
        from tools import safe_io

        return safe_io.corrupt_note(path, kept_as)
    except Exception:
        return ("I could not read %s, so I am starting from an empty "
                "one." % path)


def _load_json_store(path: Path, empty, validate) -> dict:
    """Read a JSON store file, never raising.

    Missing file -> the empty store. Corrupt, unreadable, or
    wrongly shaped file -> one plain line, the bad file kept aside
    as <name>.corrupt-<date> (nothing destroyed), and the empty
    store. The caller keeps going with an empty store."""
    if not path.exists():
        return empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        print(_corrupt_message(path, _quarantine(path)))
        return empty()
    if not isinstance(data, dict) or not validate(data):
        print(_corrupt_message(path, _quarantine(path)))
        return empty()
    return data


def _atomic_save(path: Path, data: dict) -> None:
    """Save a store atomically (temp file + replace).

    On failure the previous good file is left intact, one plain
    line says what happened, and the error is re-raised so the
    caller can decide whether to keep going or stop cleanly."""
    try:
        from tools import safe_io

        safe_io.atomic_write_json(path, data)
    except OSError as e:
        print("I could not save %s (%s) — the previous file is "
              "unchanged, nothing was lost." % (path, e))
        raise


def load_memories(path: str | Path | None = None) -> dict:
    """Load the forever store. Backend by path: a ``.db`` path
    (or the default path once ``self/memories.db`` exists) reads
    the SQLite store; anything else reads the JSON file. Always
    returns a StoreDict — ``db_path`` set for SQLite-backed
    stores, None for JSON. Never raises (see _load_json_store /
    tools/memory_sqlite.load_store).

    A database that could not be read (corrupt or busy) comes
    back as a JSON-backed empty store marked ``db_load_failed``:
    the corrupt file was moved aside by the loader (never
    deleted), a busy one is left in place for the next start,
    and no save in this session writes back over it."""
    db_failed = False
    if path is None:
        if MEMORIES_DB_PATH.exists():
            try:
                from tools import memory_sqlite as msql

                store = msql.load_store(MEMORIES_DB_PATH)
                out = StoreDict(store)
                if getattr(store, "db_load_failed", False):
                    out.db_path = None
                    out.db_load_failed = True
                    return out
                out.db_path = str(MEMORIES_DB_PATH)
                return out
            except Exception:
                # The database could not even be attempted.
                # Fall through to the JSON store, but mark the
                # failure so no save writes back over the
                # database we could not read.
                db_failed = True
        path = MEMORIES_PATH
    path = Path(path)
    if _is_db_path(path):
        try:
            from tools import memory_sqlite as msql

            store = msql.load_store(path)
        except Exception:
            store = empty_store()
            db_failed = True
        if getattr(store, "db_load_failed", False):
            db_failed = True
        out = StoreDict(store)
        if db_failed:
            out.db_path = None
            out.db_load_failed = True
        else:
            out.db_path = str(path)
        return out
    data = _load_json_store(
        path, empty_store,
        lambda d: ("rows" not in d or isinstance(d["rows"], list))
        and ("next_id" not in d or isinstance(d["next_id"], int)))
    data.setdefault("schema_version", SCHEMA_VERSION)
    data.setdefault("imported_from_memory_json", False)
    data.setdefault("rows", [])
    data.setdefault("next_id", 1)
    rows = data["rows"]
    good = [r for r in rows if isinstance(r, dict)
            and isinstance(r.get("id"), int)
            and isinstance(r.get("status"), str)
            and isinstance(r.get("text"), str)]
    if len(good) != len(rows):
        print("I dropped %d damaged memory row%s from %s — the "
              "rest are safe."
              % (len(rows) - len(good),
                 "" if len(rows) - len(good) == 1 else "s", path))
        data["rows"] = good
    out = StoreDict(data)
    out.json_path = str(path)
    if db_failed:
        out.db_load_failed = True
    return out


def save_memories(store: dict, path: str | Path | None = None) -> None:
    """Save the forever store, to the backend it came from: an
    explicit ``.db`` path writes SQLite; an explicit JSON path
    writes JSON; no path writes back to the store's own database
    when it has one, else to the live database when one exists,
    else to the JSON file. A SQLite save is one transaction —
    the database ends up holding exactly the rows in the dict.
    Raises OSError on failure, like the JSON atomic save."""
    if path is not None:
        path = Path(path)
        if _is_db_path(path):
            from tools import memory_sqlite as msql

            msql.save_store(path, store)
            return
        _atomic_save(path, store)
        return
    if getattr(store, "db_load_failed", False):
        # The database this store came from could not be read
        # (corrupt or busy) — saving here would write this
        # (possibly empty) store over it. Save to the JSON file
        # instead; the database is untouched for the next start.
        _atomic_save(MEMORIES_PATH, store)
        return
    db_path = getattr(store, "db_path", None)
    if db_path:
        from tools import memory_sqlite as msql

        msql.save_store(db_path, store)
        return
    if MEMORIES_DB_PATH.exists():
        from tools import memory_sqlite as msql

        msql.save_store(MEMORIES_DB_PATH, store)
        try:
            store.db_path = str(MEMORIES_DB_PATH)
        except Exception:
            pass
        return
    _atomic_save(MEMORIES_PATH, store)


def empty_corrections() -> dict:
    return {"entries": []}


def load_corrections(path: str | Path | None = None) -> dict:
    path = Path(path) if path else CORRECTIONS_PATH
    data = _load_json_store(
        path, empty_corrections,
        lambda d: ("entries" not in d
                   or isinstance(d["entries"], list)))
    data.setdefault("entries", [])
    return data


def save_corrections(log: dict, path: str | Path | None = None) -> None:
    path = Path(path) if path else CORRECTIONS_PATH
    _atomic_save(path, log)


def empty_people() -> dict:
    return {"people": {}}


def load_people(path: str | Path | None = None) -> dict:
    path = Path(path) if path else PEOPLE_PATH
    data = _load_json_store(
        path, empty_people,
        lambda d: ("people" not in d or isinstance(d["people"], dict)))
    data.setdefault("people", {})
    people = data["people"]
    good = {k: v for k, v in people.items() if isinstance(v, dict)}
    if len(good) != len(people):
        print("I dropped %d damaged people record%s from %s — "
              "the rest are safe."
              % (len(people) - len(good),
                 "" if len(people) - len(good) == 1 else "s", path))
        data["people"] = good
    return data


def save_people(book: dict, path: str | Path | None = None) -> None:
    path = Path(path) if path else PEOPLE_PATH
    _atomic_save(path, book)


# ---------------------------------------------------------------------------
# Learned importance profile (self/importance.json)
# ---------------------------------------------------------------------------
# Plain JSON, human-readable, created lazily: a missing or corrupt
# file means "no learned adjustments" and the base judge behaves
# exactly as before. Shape:
#   {"version": 1,
#    "words": {"<content-word>": {"up": int, "down": int}},
#    "updated": "YYYY-MM-DD"}
# Content words only: lowercase, stemmed, length 3+, stopwords
# dropped (see _profile_words). Each word's up/down counts clamp
# at 5; the judge's total learned adjustment clamps at [-10, +10].


def empty_profile() -> dict:
    return {"version": 1, "words": {}, "updated": today()}


def load_profile(path: str | Path | None = None) -> dict:
    path = Path(path) if path else IMPORTANCE_PATH
    if not path.exists():
        return empty_profile()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        print(_corrupt_message(path, _quarantine(path)))
        return empty_profile()
    if not isinstance(data, dict):
        print(_corrupt_message(path, _quarantine(path)))
        return empty_profile()
    raw_words = data.get("words")
    words: dict[str, dict] = {}
    if isinstance(raw_words, dict):
        for word, counts in raw_words.items():
            if not isinstance(counts, dict):
                continue
            try:
                up = max(0, min(5, int(counts.get("up", 0) or 0)))
                down = max(0, min(5, int(counts.get("down", 0) or 0)))
            except (TypeError, ValueError):
                continue
            words[str(word)] = {"up": up, "down": down}
    return {"version": 1, "words": words,
            "updated": data.get("updated") or today()}


def save_profile(profile: dict, path: str | Path | None = None) -> None:
    path = Path(path) if path else IMPORTANCE_PATH
    profile["updated"] = today()
    _atomic_save(path, profile)


def _profile_words(text: str) -> list[str]:
    """Content words for the learned profile: stemmed, stopwords
    dropped, length 3+ (so 'i', 'my', 'it' never become learned
    words). Order kept, duplicates kept — callers dedupe."""
    return [t for t in _tokens(text) if len(t) >= 3]


def _bump_profile_word(profile: dict | None, word: str,
                       direction: str, amount: int = 1) -> None:
    if profile is None or direction not in ("up", "down"):
        return
    words = profile.setdefault("words", {})
    entry = words.setdefault(word, {"up": 0, "down": 0})
    entry[direction] = max(0, min(5, entry.get(direction, 0) + amount))


def _bump_profile_words(profile: dict | None, words, direction: str,
                        amount: int = 1) -> None:
    for word in dict.fromkeys(words):
        _bump_profile_word(profile, word, direction, amount)


def _row_topic_words(row: dict) -> list[str]:
    """A row's topic words for learning: the topic field when it
    has one, else the content words of the row text, capped at 5."""
    topic_words = _profile_words(row.get("topic") or "")
    if topic_words:
        return topic_words[:5]
    return _profile_words(row.get("text") or "")[:5]


def _learned_adjustment(profile: dict | None, text: str) -> int:
    """Sum of (up - down) over the text's content words, clamped
    to [-10, +10]. No profile -> 0 (base behaviour, exactly)."""
    if not profile:
        return 0
    words = profile.get("words", {})
    total = 0
    for word in set(_profile_words(text)):
        entry = words.get(word)
        if entry:
            total += entry.get("up", 0) - entry.get("down", 0)
    return max(-10, min(10, total))


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------


def live_rows(store: dict) -> list[dict]:
    """Only live rows, and never a hidden-topic marker: the marker is a
    control row, not a memory to recall. A malformed row (not a
    dict, or missing its status) is skipped, never a crash —
    retrieval must degrade, not die, on a damaged row."""
    return [
        r for r in store["rows"]
        if isinstance(r, dict) and r.get("status") == "live"
        and not r.get("is_hidden_topic_marker")
    ]


def cold_rows(store: dict) -> list[dict]:
    return [r for r in store["rows"]
            if isinstance(r, dict) and r.get("status") in COLD_STATUSES]


def hidden_rows(store: dict) -> list[dict]:
    return [r for r in store["rows"]
            if isinstance(r, dict) and r.get("status") == "hidden"]


def get_row(store: dict, row_id: int) -> dict | None:
    for row in store["rows"]:
        if isinstance(row, dict) and row.get("id") == row_id:
            return row
    return None


def _new_row(store: dict, *, kind: str, text: str, importance: int,
             confidence: int, source: str, topic: str, date: str | None,
             **extras) -> dict:
    date = date or today()
    row = {
        "id": store["next_id"],
        "kind": kind,
        "text": text,
        "importance": max(0, min(100, int(importance))),
        "confidence": max(0, min(100, int(confidence))),
        "frequency": 0,
        "status": "live",
        "tier": "warm",
        "created": date,
        "valid_from": date,
        "valid_to": None,
        "superseded_by": None,
        "merged_into": None,
        "source": source,
        "topic": topic,
        # Additive extras (see module docstring).
        "hidden_at": None,
        "asked_back_at": None,
        "relation": None,
        "identity_field": None,
        "polarity": None,
        "is_hidden_topic_marker": False,
        "confirmations": 0,
        "merged_from": [],
        "access_days": [],
    }
    row.update(extras)
    store["next_id"] += 1
    store["rows"].append(row)
    return row


def _log(log: dict | None, *, raw_clause: str, action: str, target: str,
         reason: str, date: str | None, old_text: str | None = None,
         target_row_id: int | None = None,
         new_row_id: int | None = None) -> dict | None:
    if log is None:
        return None
    entry = {
        "raw_clause": raw_clause,
        "action": action,
        "target": target,
        "reason": reason,
        "date": date or today(),
        "old_text": old_text,
        "target_row_id": target_row_id,
        "new_row_id": new_row_id,
    }
    log.setdefault("entries", []).append(entry)
    return entry


def _supersede(store: dict, row: dict, *, reason: str, date: str | None,
               new_row_id: int | None, raw_clause: str,
               log: dict | None) -> None:
    """Old row text is NEVER rewritten. Only status + links change."""
    date = date or today()
    row["status"] = "superseded"
    row["tier"] = "cold"
    row["valid_to"] = date
    row["superseded_by"] = new_row_id
    return _log(log, raw_clause=raw_clause, action="supersede",
                target=row["text"], reason=reason, date=date,
                old_text=row["text"], target_row_id=row["id"],
                new_row_id=new_row_id)


def _hide(store: dict, row: dict, *, reason: str, date: str | None,
          raw_clause: str, log: dict | None) -> None:
    date = date or today()
    row["status"] = "hidden"
    row["tier"] = "cold"
    row["hidden_at"] = date
    _log(log, raw_clause=raw_clause, action="hide", target=row["text"],
         reason=reason, date=date, old_text=row["text"],
         target_row_id=row["id"])


def _find_live(store: dict, *, topic: str | None = None, kind: str | None = None,
               polarity: str | None = None, relation: str | None = None,
               identity_field: str | None = None,
               text_contains: str | None = None) -> list[dict]:
    """Find live rows matching the given filters. Topic matching obeys
    the partial-name rule (exact, or first-name-only when unique)."""
    out = []
    candidates = live_rows(store)
    for row in candidates:
        if kind and row["kind"] != kind:
            continue
        if polarity and row.get("polarity") != polarity:
            continue
        if relation and row.get("relation") != relation:
            continue
        if identity_field and row.get("identity_field") != identity_field:
            continue
        if topic is not None:
            if not _value_matches(row.get("topic", ""), topic, candidates):
                # Also allow a topic substring of the row text for
                # event/explicit rows whose topic is the whole text.
                if _norm(topic) not in _norm(row["text"]):
                    continue
        if text_contains and _norm(text_contains) not in _norm(row["text"]):
            continue
        out.append(row)
    return out


def _ambiguous_name(store: dict, named: str) -> list[str]:
    """Names of live rows carrying the given first name, when more than
    one does — the 'which Jordan?' case."""
    first = _first_name(named)
    if not first or len(_norm(named).split()) != 1:
        return []
    seen: list[str] = []
    for row in live_rows(store):
        if _first_name(row.get("topic", "")) == first and row.get("topic") not in seen:
            seen.append(row["topic"])
    return seen if len(seen) > 1 else []


# ---------------------------------------------------------------------------
# Conservation + diagnostics
# ---------------------------------------------------------------------------


def verify(store: dict) -> dict:
    """Conservation: live + superseded + merged + rolled_up + hidden
    must equal total memory rows ever written, always. A
    hidden-topic marker is a control row, not a memory — it is
    counted nowhere here (live_rows() treats it the same way),
    so a forget that records a marker does not inflate the
    memory counts; diagnostics() lists markers separately."""
    counts = {s: 0 for s in STATUSES}
    total = 0
    for row in store["rows"]:
        if row.get("is_hidden_topic_marker"):
            continue
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        total += 1
    summed = sum(counts.values())
    return {
        "live": counts["live"],
        "superseded": counts["superseded"],
        "merged": counts["merged"],
        "rolled_up": counts["rolled_up"],
        "hidden": counts["hidden"],
        "total": total,
        "holds": summed == total,
        "lost": total - summed,
    }


def diagnostics(store: dict, embedder=None, profile: dict | None = None) -> dict:
    """What the Helper can say plainly about its own memory. Every
    number comes from the real store. ``learned_words`` counts the
    words in the learned importance profile (loaded from disk when
    no profile is passed in; missing file -> 0)."""
    counts = verify(store)
    by_kind = {k: 0 for k in KINDS}
    for row in live_rows(store):
        kind = row.get("kind")
        if kind:
            by_kind[kind] = by_kind.get(kind, 0) + 1
    markers = [r.get("topic") for r in store["rows"]
               if isinstance(r, dict)
               and r.get("is_hidden_topic_marker")
               and r.get("status") == "live" and r.get("topic")]
    db_path = getattr(store, "db_path", None)
    prefixed = sum(1 for r in store["rows"] if r.get("prefix"))
    storage = ("SQLite (%s, %d rows, FTS5 indexed, vectors on the "
               "row)" % (db_path, len(store["rows"]))) if db_path else \
              ("JSON (%s, %d rows)" % (MEMORIES_PATH.name,
                                       len(store["rows"])))
    if profile is None:
        try:
            profile = load_profile()
        except Exception:
            profile = empty_profile()
    if embedder is None:
        embedder_status = ("none — keyword-only retrieval; no model "
                           "downloaded. Which model to download is "
                           "Bunny's decision.")
    else:
        embedder_status = "loaded — vector leg active"
    return {
        "storage": storage,
        "prefixed_rows": prefixed,
        "live": counts["live"],
        "live_by_kind": by_kind,
        "superseded": counts["superseded"],
        "merged": counts["merged"],
        "rolled_up": counts["rolled_up"],
        "hidden": counts["hidden"],
        "total_rows_ever": counts["total"],
        "conservation_holds": counts["holds"],
        "hidden_topics": markers,
        "learned_words": len(profile.get("words", {})),
        "embedder": embedder_status,
        "vector_leg": "active" if embedder is not None else "off (keyword-only)",
        "cold_searchable_on_demand": True,
    }


def status(store: dict, embedder=None) -> dict:
    """Alias kept short for wiring: diagnostics by another name."""
    return diagnostics(store, embedder=embedder)

# ---------------------------------------------------------------------------
# Importance judge (deterministic, no model)
# ---------------------------------------------------------------------------
# The Helper judges on its own when something seems important and
# saves it — friend lens: (a) a problem someone is having, (b)
# something someone went through, (c) what someone did with a
# friend. Signals: emphasis, repetition, worry, plans, goals,
# people loved. Scores 50-95, never flat 50. Never stores
# questions, vague targets, or guest turns. Owner-only, silent.

EMPHASIS_WORDS = frozenset(
    "really very love loved hate hated important never always remember "
    "exactly definitely absolutely favourite favorite best worst".split()
)
WORRY_WORDS = frozenset(
    "worried worry anxious scared afraid struggling problem trouble "
    "hurt hurting pain sick ill lost broke broken failed fear".split()
)
PLAN_WORDS = frozenset(
    "plan goal going to will want wants hope hoping dream try trying "
    "learn learning build building make making start started".split()
)
PEOPLE_WORDS = frozenset(
    "girlfriend boyfriend partner wife husband friend friends family "
    "mum mom dad sister brother mother father daughter son cousin "
    "neighbour neighbor uncle aunt grandma grandad grandpa "
    "grandmother grandfather teacher coworker colleague boss "
    "classmate roommate niece nephew".split()
)

# The relation words, in ONE place (defect A, 2026-11-11): every
# relation pattern in this module — "This is X, my <relation>",
# "my <relation> is X", "X is my <relation>", "who is my
# <relation>" — is built from this tuple. It used to be a
# 7-word list repeated inline in five patterns, so "neighbour"
# and "uncle" were not relations at all: "This is Mara, my
# neighbour" filed Mara as the OWNER, and "Uncle Joe is coming
# over" had no anchor for the importance judge. A relation word
# here is never an owner — see detect_introduction.
_RELATION_WORDS = ("girlfriend", "boyfriend", "wife", "husband",
                   "partner", "best friend", "friend", "sister",
                   "brother", "mother", "father", "mom", "dad",
                   "daughter", "son", "cousin", "fiancee", "fiance",
                   "neighbour", "neighbor", "uncle", "aunt",
                   "grandma", "grandad", "grandpa", "grandmother",
                   "grandfather", "teacher", "coworker", "colleague",
                   "boss", "classmate", "roommate", "niece", "nephew")
WENT_THROUGH_WORDS = frozenset(
    "happened went through lost got fired moved died born married "
    "broke up graduated started school".split()
)

# A concrete fact about the owner's world (V28, understanding):
# a named place, a named event, a located thing, a thing's
# contents. These are the facts the companion exists to
# remember — where the toolbox is, when book club is — and the
# old anchor rule dropped every one of them, because none names
# a person: "The red toolbox is in the shed." has no
# first-person word and no known person in it, so it was never
# stored at all, and no retrieval could ever find it. Generic
# statements still stay out: "The sky is blue today" names no
# place, no event, no location, and no contents, so it has no
# anchor here either.
PLACE_WORDS = frozenset(
    "shed barn greenhouse library boathouse shop kitchen garden "
    "house flat room garage cellar attic yard park river street "
    "road lane school church hall club cafe market station office "
    "hospital hotel theatre theater cinema museum bridge beach "
    "forest field farm store bakery workshop studio porch balcony "
    "basement bathroom bedroom hallway corridor stairs pool lake "
    "pond mountain hill valley island town village city drawer "
    "cupboard shelf box chest fridge freezer oven desk table bed "
    "sofa carport driveway sidewalk square plaza airport harbour "
    "harbor pier dock cottage cabin apartment classroom".split()
)
EVENT_WORDS = frozenset(
    "party club meeting talk class lesson concert show game match "
    "dinner lunch breakfast wedding birthday holiday trip visit "
    "appointment call interview exam rehearsal practice session "
    "gathering fair festival parade service lecture workshop "
    "course training date dance picnic barbecue race tournament "
    "quiz bingo choir play film movie".split()
)


def _concrete_world_fact(text: str) -> bool:
    """A concrete fact about the owner's world: a named place or
    event, a thing located somewhere, or a thing's contents.
    "The red toolbox is in the shed." (shed), "The talk is
    about old maps." (talk), "The keys are in the drawer."
    (located), "The red toolbox has a hammer and nails."
    (contents). "It has been a long day" is not contents —
    "has been" is excluded — and "The sky is blue today"
    matches none of the four, so generic statements stay out."""
    raw = text or ""
    lowered = _norm(raw)
    words = set(lowered.split())
    if words & PLACE_WORDS or words & EVENT_WORDS:
        return True
    # A named weekday anchors a dated fact: "The radio stopped
    # working on Monday" is a concrete thing that happened on
    # a real day. "today" / "tomorrow" / "yesterday" do NOT
    # anchor — "The sky is blue today" must stay out.
    if words & {"monday", "tuesday", "wednesday", "thursday",
                "friday", "saturday", "sunday"}:
        return True
    if re.search(r"\b(?:is|lives?|sits|stays|is kept)\s+"
                 r"(?:in|on|at|by)\s+\w", raw, re.I):
        return True
    if re.search(r"\bwas\s+(?:at|by)\s+\w", raw, re.I):
        return True
    m = re.search(r"\bhas\s+(?:a\s+|an\s+|the\s+|some\s+)?(\w+)",
                  raw, re.I)
    return bool(m) and m.group(1).lower() not in ("been", "got", "to")


# Words that open a sentence but are never a name — "Actually",
# "Well", "Oh" — so a turn starting with one does not anchor on
# the word itself. STOPWORDS already covers the function words
# ("the", "it", "so", "but", ...).
_DISCOURSE_OPENERS = frozenset(
    "actually well oh hey hi okay ok right sure".split())


def _names_shared_with_live_rows(text: str, store: dict) -> list[str]:
    """Capitalised words in the turn that also appear in a live
    row — the turn names someone (or something) memory already
    knows about. A word counts only when it is not a stopword
    and not a discourse opener: sentence-initial "The" or
    "Actually" is capitalisation, not a name. Single letters
    ("I") never count. The live-row check is the filter: a name
    nobody in memory knows stays unanchored, exactly as before."""
    names: list[str] = []
    for raw_word in re.findall(r"[A-Z][\w'’\-]*", text or ""):
        low = raw_word.lower()
        if low in STOPWORDS or low in _DISCOURSE_OPENERS:
            continue
        if len(raw_word) < 2:
            continue
        if low not in names:
            names.append(low)
    if not names or store is None:
        return []
    shared: list[str] = []
    for row in live_rows(store):
        row_words = set(_norm(row.get("text", "") or "").split())
        for name in names:
            if name in row_words and name not in shared:
                shared.append(name)
    return shared


# The other side of an apology: what a live row says when no
# apology was ever given. The bridge for the apology correction
# (V40, friend check Finding 1): the new text asserts an
# apology ("apologise"), the old row asserts none was ever
# given ("never said sorry") — the two words for the same act.
_NEVER_APOLOGISED_RE = re.compile(
    r"\bnever\s+(?:said\s+)?sorry\b"
    r"|\bnever\s+apolog[iz]\w*\b"
    r"|\b(?:did\s+not|didn'?t|has\s+not|hasn'?t|had\s+not|hadn'?t)"
    r"\s+(?:apolog[iz]\w*|say\s+sorry)\b"
    r"|\bno\s+apology\b",
    re.I)


def judge_importance(text: str, speaker: str = "owner",
                     store: dict | None = None,
                     profile: dict | None = None,
                     people: dict | None = None,
                     guest: bool = False) -> int | None:
    """Return an importance score 55-95, or None when the turn should
    not be stored at all. Never returns a flat 50.

    The base deterministic rules are the FLOOR. A learned profile
    (owner-only, see the module docstring) nudges the base score by
    at most +/-10, clamped to 55-95 — it can never turn a None
    (guest / question / vague / no anchor) into a store, and never
    drops a base-important turn below 55 or to None. With
    profile=None the judge behaves exactly as it always has.

    A mention of a KNOWN person (the people book) is an anchor
    too (defect C, 2026-11-11): "Uncle Joe is coming over next
    Tuesday" was dropped because it has no first-person word
    and "uncle" was not a PEOPLE_WORDS word — a stated future
    event about a person the owner already introduced was lost
    forever. A told name in the turn anchors it, full name or
    first name, exactly as identity_context matches names.

    guest=True: the turn is known to come from a guest speaker —
    "a guest" in the text counts as the anchor. The anchor rule
    exists to keep unattributed statements out, and a guest turn
    is attributed, just not by name; without this, the rewrite
    ("I like ..." becomes "a guest likes ...") strips the
    first-person anchor and no guest turn could ever store."""
    if speaker != "owner":
        return None
    if not text or not text.strip():
        return None
    if _is_question(text):
        return None
    lowered = _norm(text)
    words = set(lowered.split())
    # Vague-only values are not facts: "I like stuff" names nothing.
    content = {w for w in words
               if w not in STOPWORDS
               and w not in ("like", "likes", "love", "loves", "hate",
                             "hates", "want", "wants", "enjoy", "enjoys")}
    if content and all(w in VAGUE_VALUES for w in content):
        return None
    if _is_vague_value(text):
        return None
    # Needs a personal anchor: first-person, an explicit remember,
    # a named person/relation, or a mention of a known person.
    # Generic statements stay out. A person fact ("Sam likes
    # blueberry bread") is an anchor too — a told name plus a
    # fact verb (V15 people Fix 3).
    personal = bool(words & {"i", "my", "me", "we", "our"})
    explicit = "remember" in words
    named = bool(words & PEOPLE_WORDS)
    person_fact = bool(_PERSON_LIKE_RE.search(text or "") or
                       _PERSON_HELPED_RE.search(text or ""))
    # A guest turn is attributed — just not by name. "a guest"
    # in the text is the anchor for one (see the docstring);
    # without it the rewrite strips every anchor a guest turn
    # has and nothing a guest says could ever be stored.
    guest_anchor = bool(guest) and "a guest" in lowered
    known_mention = False
    if people:
        book = people.get("people", {}) \
            if isinstance(people, dict) else {}
        low = " %s " % lowered
        for pname, record in book.items():
            if record.get("hidden"):
                continue
            if (" %s " % _norm(pname)) in low:
                known_mention = True
                break
            first = _first_name(pname)
            if first and (" %s " % first) in low:
                known_mention = True
                break
    # A turn naming someone live memory already knows about is an
    # anchor too (V40, friend check Finding 1): "My friend Alex
    # borrowed my camera..." files no people-book record (a
    # passing mention never creates one), so Alex has no anchor
    # from the book — but the live row about Alex IS the anchor.
    # A capitalised name in the turn that also appears in a live
    # row anchors it; a turn naming nobody in live memory is
    # unchanged, and generic statements stay out.
    shared_name = False
    if store is not None:
        shared_name = bool(_names_shared_with_live_rows(text, store))
    # A concrete fact about the owner's world is an anchor too
    # (V28, understanding): "The red toolbox is in the shed."
    # names no person and no first-person word, but it is exactly
    # the kind of fact the companion exists to remember. Generic
    # statements still stay out — the helper matches no anchor
    # for "The sky is blue today".
    world_fact = _concrete_world_fact(text)
    if not (personal or explicit or named or person_fact
            or known_mention or guest_anchor or world_fact
            or shared_name):
        return None
    score = 55
    if words & EMPHASIS_WORDS:
        score += 10
    if words & WORRY_WORDS:
        score += 10
    if words & PLAN_WORDS:
        score += 8
    if words & PEOPLE_WORDS or known_mention or shared_name:
        score += 8
    if words & WENT_THROUGH_WORDS:
        score += 6
    if "remember" in words or "never forget" in lowered:
        score += 6
    # Repetition: a topic already in live memory matters more.
    if store is not None:
        topic_words = _tokens(text)
        for row in live_rows(store):
            row_words = set(_tokens(row["text"]))
            if len(set(topic_words) & row_words) >= 2:
                score += 5
                break
    base = max(55, min(95, score))
    if profile is None:
        return base
    return max(55, min(95, base + _learned_adjustment(profile, text)))


# ---------------------------------------------------------------------------
# Storing rows — singleton rules enforced here, at insert time
# ---------------------------------------------------------------------------
# One live gender row, one live sexuality row, one live name row,
# one live relationship row per relation value. Storing a new one
# supersedes the old (reason "changed"). Dislike supersedes like
# AND like supersedes dislike, both directions, any like category.
# The app-gender singleton (V40.10) is the same rule for Wren's
# OWN gender choice — identity_field "app-gender", never the
# owner's "gender" row: setting Wren's gender never touches the
# owner's gender, and changing it supersedes the old choice
# instead of erasing it.


def store_row(store: dict, text: str, kind: str = "semantic",
              importance: int = 60, confidence: int = 70,
              source: str = "owner turn", topic: str = "",
              date: str | None = None, log: dict | None = None,
              raw_clause: str | None = None, supersede_reason: str = "changed",
              **extras) -> dict:
    """Insert a live row, enforcing the singleton + like/dislike
    rules first. Returns the new row. The old rows are superseded,
    never rewritten and never removed."""
    date = date or today()
    clause = raw_clause or text
    superseded: list[dict] = []

    identity_field = extras.get("identity_field")
    relation = extras.get("relation")
    polarity = extras.get("polarity")

    if identity_field in ("gender", "sexuality", "name", "app-name",
                          "app-nickname", "app-gender"):
        for old in _find_live(store, identity_field=identity_field):
            entry = _supersede(store, old, reason=supersede_reason, date=date,
                               new_row_id=None, raw_clause=clause, log=log)
            superseded.append((old, entry))
    if relation:
        for old in _find_live(store, relation=relation):
            entry = _supersede(store, old, reason=supersede_reason, date=date,
                               new_row_id=None, raw_clause=clause, log=log)
            superseded.append((old, entry))
    if polarity == "dislike" and topic:
        for old in _find_live(store, topic=topic, polarity="like"):
            entry = _supersede(store, old, reason=supersede_reason, date=date,
                               new_row_id=None, raw_clause=clause, log=log)
            superseded.append((old, entry))
    if polarity == "like" and topic:
        for old in _find_live(store, topic=topic, polarity="dislike"):
            entry = _supersede(store, old, reason=supersede_reason, date=date,
                               new_row_id=None, raw_clause=clause, log=log)
            superseded.append((old, entry))
    if polarity == "prefer":
        # A new preference supersedes a live one it
        # contradicts — the same choice stated again, or an
        # item that was dispreferred now preferred (or the
        # reverse). The old row is superseded, never
        # rewritten and never removed. A preference about
        # other items ("coffee over juice" after "coffee
        # over tea") does NOT conflict and both stay live.
        new_pref = (extras.get("preferred") or "").strip().lower()
        new_disp = (extras.get("dispreferred") or "").strip().lower()
        if new_pref:
            for old in _find_live(store, polarity="prefer"):
                old_pref, old_disp = _preference_pair(old)
                if _preference_conflicts(
                        (new_pref, new_disp or None),
                        (old_pref, old_disp)):
                    entry = _supersede(store, old,
                                       reason=supersede_reason, date=date,
                                       new_row_id=None, raw_clause=clause,
                                       log=log)
                    superseded.append((old, entry))

    row = _new_row(store, kind=kind, text=text, importance=importance,
                   confidence=confidence, source=source, topic=topic,
                   date=date, **extras)
    for old, entry in superseded:
        old["superseded_by"] = row["id"]
        if entry is not None:
            entry["new_row_id"] = row["id"]
    return row


# ---------------------------------------------------------------------------
# Preferences (V40.7) — "I prefer X instead of Y" as a fact
# ---------------------------------------------------------------------------
# A preference is a live semantic row with polarity "prefer"
# and the structured pair on the row itself ("preferred" /
# "dispreferred"), so it is retrievable AS a preference —
# which thing wins the choice — not just as a remembered
# sentence. Corrections supersede, never delete: the old
# row stays in the store with status "superseded".

_PREFERENCE_TEXT_RE = re.compile(
    r"^User prefers:\s*(.+?)(?:\s+over\s+(.+))?$", re.I)


def _preference_pair(row: dict) -> tuple[str | None, str | None]:
    """The (preferred, dispreferred) pair on a preference row:
    the structured fields when present, else parsed back out
    of the canonical "User prefers: X over Y" text. Either
    side may be None."""
    if not isinstance(row, dict):
        return None, None
    preferred = row.get("preferred") or None
    dispreferred = row.get("dispreferred") or None
    if preferred is not None or dispreferred is not None:
        return (preferred.lower().strip() if preferred else None,
                dispreferred.lower().strip() if dispreferred else None)
    m = _PREFERENCE_TEXT_RE.match((row.get("text") or "").strip())
    if not m:
        return None, None
    return (m.group(1).strip().lower() if m.group(1) else None,
            m.group(2).strip().lower() if m.group(2) else None)


def _preference_conflicts(new: tuple, old: tuple) -> bool:
    """True when a new preference contradicts a live one: the
    same choice stated again, or an item that was
    dispreferred now preferred (or the reverse)."""
    new_pref, new_disp = new
    old_pref, old_disp = old
    if new_pref and old_pref and new_pref == old_pref \
            and (new_disp or None) == (old_disp or None):
        return True
    if new_pref and old_disp and new_pref == old_disp:
        return True
    if new_disp and old_pref and new_disp == old_pref:
        return True
    return False


def get_preferences(store: dict) -> list[dict]:
    """Every live preference, newest first — the owner's
    standing choices, as structured facts."""
    rows = [r for r in live_rows(store)
            if r.get("polarity") == "prefer"]
    rows.sort(key=lambda r: -(r.get("id") or 0))
    return rows


def preferences_for(store: dict, text: str) -> list[dict]:
    """The live preferences that bear on ``text`` — a
    preference whose preferred or dispreferred thing is
    named in the text. Newest first. This is the lookup the
    decider uses when Wren faces a choice: "coffee or tea?"
    finds "User prefers: coffee over tea"."""
    words = {_stem(w) for w in _tokens(text or "")}
    if not words:
        return []
    out = []
    for row in get_preferences(store):
        pref, disp = _preference_pair(row)
        row_words = set()
        for value in (pref, disp):
            if value:
                row_words |= {_stem(w) for w in _tokens(value)}
        if row_words & words:
            out.append(row)
    return out


# ---------------------------------------------------------------------------
# Sight memory (V40.7) — what Wren saw, narrated or not
# ---------------------------------------------------------------------------
# A sight is a live row of kind "sight": the description, the
# source (screen or camera), and when it was seen. Every
# sight is stored — a sight Wren does not speak about is
# still remembered, so "what did you see on my screen
# earlier?" can find it. Near-duplicate sights (the same
# scene seen again) store once: content overlap over 70%
# with a live sight from the same source is the same sight,
# the same rule the narration filter uses for repeats.

_SIGHT_SKIP_PREFIXES = ("i could not", "i cannot", "no camera")


def store_sight(store: dict, text: str, source: str = "screen",
                at: float | None = None, topic: str | None = None,
                date: str | None = None) -> dict | None:
    """Persist one sight to forever memory. Returns the new
    row, the existing live row when this is a near-duplicate
    of a sight already stored, or None when there is nothing
    to store (empty text, or a capture failure, never a
    sight). Never raises."""
    try:
        text = (text or "").strip()
        if not text:
            return None
        if text.lower().startswith(_SIGHT_SKIP_PREFIXES):
            return None
        source = (source or "screen").strip().lower()
        if source in ("look", "visual", "describe"):
            source = "camera"
        if source not in ("screen", "camera"):
            source = "screen"
        if date is None and at is not None:
            try:
                import datetime as _dt
                date = _dt.datetime.fromtimestamp(
                    float(at)).date().isoformat()
            except Exception:
                date = None
        row_text = ("I saw on the %s: %s" % (source, text))
        # Near-duplicate: the same scene from the same
        # source, already stored live — store once.
        try:
            from tools import senses_stream as _stream
            overlap = _stream.content_overlap
        except Exception:
            def overlap(a, b):
                wa = {_stem(w) for w in _tokens(a)}
                wb = {_stem(w) for w in _tokens(b)}
                if not wa or not wb:
                    return 0.0
                return len(wa & wb) / len(wa | wb)
        for old in live_rows(store):
            if old.get("kind") != "sight":
                continue
            if (old.get("sight_source") or "") != source:
                continue
            if overlap(row_text, old.get("text") or "") > 0.7:
                return old
        row = _new_row(
            store, kind="sight", text=row_text, importance=40,
            confidence=90, source="sight",
            topic=topic or " ".join(text.lower().split()[:4]),
            date=date, sight_source=source, sight_at=at)
        # V40.10 movie running summary (tools/context_compress.py):
        # a newly stored sight is a possible new beat — but only
        # while Wren is watching something (the store's
        # watching_now flag, set by the watch path). The hook
        # never raises and never changes the sight itself;
        # note_sight no-ops when not watching, so ordinary
        # sights cost nothing. A near-duplicate sight returns
        # the existing row above and never reaches this hook:
        # the same scene is not a new beat.
        try:
            from tools import context_compress as _cc
            _cc.note_sight(store, text, source=source)
        except Exception:
            pass
        return row
    except Exception:
        return None


def find_sights(store: dict, query: str | None = None) -> list[dict]:
    """Stored sights, newest first — every sight Wren saw,
    narrated or not. With a query, only sights sharing a
    content word with it ("what did you see on my screen
    earlier?" finds screen sights by "screen")."""
    rows = [r for r in live_rows(store) if r.get("kind") == "sight"]
    rows.sort(key=lambda r: -(r.get("id") or 0))
    if not query:
        return rows
    words = {_stem(w) for w in _tokens(query)}
    if not words:
        return rows
    out = []
    for row in rows:
        row_words = {_stem(w) for w in _tokens(
            "%s %s" % (row.get("topic") or "", row.get("text") or ""))}
        if row_words & words:
            out.append(row)
    return out


def store_stream_sights(store: dict, lines) -> list[dict]:
    """Persist the sight lines of one senses-stream drain
    (V40.7 Slice 3): sights the thinker tick drains directly
    from the stream — main.py _think_tick, the GUI think tick
    — never reach a decider tick, so without this they were
    never stored as sights at all. Only sight lines count:
    source screen or camera (a look / visual trigger /
    describe counts as camera); audio and other lines are
    not sights and are skipped. Near-duplicates store once,
    through store_sight, and are not listed twice. Returns
    the rows newly stored. Never raises."""
    try:
        stored = []
        for line in lines or []:
            if not isinstance(line, dict):
                continue
            source = (line.get("source") or "").strip().lower()
            if source not in ("screen", "camera", "look",
                              "visual", "describe"):
                continue
            text = (line.get("text") or "").strip()
            if not text:
                continue
            # A new row takes the next id; a near-duplicate
            # returns the existing row, whose id is older.
            next_id = store.get("next_id")
            row = store_sight(
                store, text, source=source,
                at=line.get("at"))
            if row is not None and next_id is not None \
                    and (row.get("id") or 0) >= next_id:
                stored.append(row)
        return stored
    except Exception:
        return []


# Open loops from talk (Phase 3 fix round, GAP 3): a plain
# talk turn never created an "Open loop:" row — only the
# explicit `memory add open_loop` command did — so the want
# reflection (and everything downstream of it) only existed
# if the owner added the loop by hand. A turn that states
# an unfinished task, a worry or a promise now files the
# loop row through the same writer the command uses.
# Narrow and deterministic, in the same forgiving-match
# shape as the other doors: first-person need / have-to /
# must / should / promise shapes, and "worried about".
# Never a row for something finished or closed, never a
# row for a question or a command to Wren ("remind me"),
# never a row for a bare need with no task in it ("I need
# milk"), never a duplicate of a live loop row. Never
# raises.
_OPEN_LOOP_TASK_RES = (
    # "I need to fix the fence" / "I still need to fix the
    # fence" / "I need to remember to water the plants"
    re.compile(r"^\s*i\s+(?:still\s+)?need to\s+"
               r"(?:remember to\s+)?(.+?)\s*$", re.I),
    # "I have to call the plumber" / "I have got to ..."
    re.compile(r"^\s*i\s+have (?:got )?to\s+(.+?)\s*$", re.I),
    # "I must finish this" / "I should ring mum"
    re.compile(r"^\s*i\s+(?:must|should)\s+(.+?)\s*$", re.I),
    # "I promise to water the plants"
    re.compile(r"^\s*i\s+promise to\s+(.+?)\s*$", re.I),
)
_OPEN_LOOP_WORRY_RES = (
    # "I'm worried about the roof leaking" — the loop is the
    # thing worried about, not the worrying.
    re.compile(r"^\s*i(?:'m| am)\s+worried about\s+(.+?)\s*$", re.I),
    re.compile(r"^\s*i\s+worry about\s+(.+?)\s*$", re.I),
)
# A turn carrying one of these is finished or closed, not
# an open loop — the owner is reporting it done, dropping
# it, or taking it back.
_OPEN_LOOP_CLOSED_RES = (
    re.compile(r"\balready\b", re.I),
    re.compile(r"\ball done\b", re.I),
    re.compile(r"\b(?:is|was|it'?s|that'?s)\s+done\b", re.I),
    re.compile(r"\bfinished\b", re.I),
    re.compile(r"\bdid it\b", re.I),
    re.compile(r"\btook care of (?:it|that|this)\b", re.I),
    re.compile(r"\bfixed it\b", re.I),
    re.compile(r"\bsorted (?:it|that|this)\b", re.I),
    re.compile(r"\bno longer\b", re.I),
    re.compile(r"\bnever mind\b", re.I),
    re.compile(r"\bforget (?:it|that|this)\b", re.I),
    re.compile(r"\bcancel (?:it|that|this)\b", re.I),
    re.compile(r"\bnot anymore\b", re.I),
)
# Clause boundaries inside the captured phrase: the loop is
# the first clause ("fix the fence" in "fix the fence
# before the rain comes").
_OPEN_LOOP_CLAUSE_SPLIT_RE = re.compile(
    r"\s*(?:,|\bbefore\b|\bwhen\b|\bif\b|\bso\b|\bbecause\b|"
    r"\buntil\b|\bafter\b)\s+",
    re.I)


def detect_open_loop(text):
    """The open loop a talk turn states, or None. Narrow and
    deterministic: an unfinished task ("I need to / have
    to / must / should / promise to ..."), or a worry
    ("I'm worried about ..."). The loop is the first clause
    of the task phrase. Never a loop for something finished
    or closed, never for a question, a command to Wren, or
    a bare need with no task in it. Never raises."""
    try:
        raw = " ".join(str(text or "").split()).strip()
        if not raw or raw.endswith("?"):
            return None
        low = raw.lower()
        if low.startswith(("remind me", "set a reminder",
                           "add a task", "write a note",
                           "remember this")):
            return None
        if any(p.search(raw) for p in _OPEN_LOOP_CLOSED_RES):
            return None
        phrase = None
        for pat in _OPEN_LOOP_TASK_RES:
            m = pat.match(raw)
            if m:
                phrase = m.group(1)
                break
        if phrase is None:
            for pat in _OPEN_LOOP_WORRY_RES:
                m = pat.match(raw)
                if m:
                    phrase = m.group(1)
                    break
        if phrase is None:
            return None
        phrase = _OPEN_LOOP_CLAUSE_SPLIT_RE.split(phrase,
                                                  maxsplit=1)[0]
        phrase = phrase.strip().rstrip(".,!").strip()
        if len(phrase) < 8:
            return None
        return phrase
    except Exception:
        return None


def store_open_loop(store, loop, source="memory add", date=None):
    """Store one "Open loop: <loop>" row — the single writer
    for open-loop rows, used by `memory add open_loop` and
    by talk turns that state one. The fields are the
    command's own: kind "semantic", importance 55,
    confidence 70. Deduped: a live row holding the same
    loop already stored is returned and nothing new is
    stored — saying the same loop twice files it once.
    Returns the row, or None when the loop is empty or too
    short to be a loop (the review skips loops under 8
    characters). Never raises."""
    try:
        loop = " ".join(str(loop or "").split()).strip()
        if len(loop) < 8:
            return None
        want = "Open loop: " + loop
        for row in (store or {}).get("rows", []) or []:
            if not isinstance(row, dict):
                continue
            if row.get("status") != "live":
                continue
            if " ".join(str(row.get("text") or "").split()).lower() \
                    == want.lower():
                return row
        return store_row(store, want, kind="semantic",
                         importance=55, confidence=70, source=source,
                         topic=_derive_topic(want), date=date)
    except Exception:
        return None


def record_access(store: dict, row_id: int, date: str | None = None) -> bool:
    """Count a distinct day of access. Same-day repeats count once."""
    row = get_row(store, row_id)
    if row is None:
        return False
    date = date or today()
    if date not in row.get("access_days", []):
        row["access_days"].append(date)
        row["frequency"] = len(row["access_days"])
    return True


def note_recall(store: dict, row_id: int, profile: dict | None,
                date: str | None = None) -> bool:
    """Learning signal 1 — RECALL/USE. A stored row actually used
    (cited in a reply, or shown by `memory search`) teaches the
    judge its topic words matter, up by 1 each (clamped to 5 per
    word). Only counts on a NEW distinct access day for that row —
    same-day repeats count once. This does the record_access call
    itself, so callers use note_recall INSTEAD of record_access for
    owner-visible uses. Returns True only when a new day counted.
    Owner-only by call site: only owner-invoked paths call it."""
    row = get_row(store, row_id)
    if row is None or row.get("status") != "live":
        return False
    date = date or today()
    if date in row.get("access_days", []):
        return False
    record_access(store, row_id, date=date)
    if profile is not None:
        _bump_profile_words(profile, _row_topic_words(row), "up", 1)
    return True


# ---------------------------------------------------------------------------
# Learning a turn (store / learn)
# ---------------------------------------------------------------------------

_LIKE_RE = re.compile(r"\bi (?:really )?(?:like|love|enjoy)\s+(.+)$", re.I)
# A stated preference (V40.7): "I prefer coffee instead of
# tea" / "I prefer coffee over tea" / "I prefer tea now" — a
# DURABLE preference fact, not just a remembered sentence.
# Group 1 is the preferred thing, group 2 the dispreferred
# alternative ("instead of" / "rather than" / "over"); the
# alternative is optional — "I prefer tea now" names no
# alternative, and still counts.
_PREFER_RE = re.compile(
    r"\bi (?:really )?prefer\s+(.+?)"
    r"(?:\s+(?:instead of|rather than|over)\s+(.+?))?"
    r"\s*[.!?]?\s*$", re.I)
_DISLIKE_RE = re.compile(
    r"\bi (?:really )?(?:hate|dislike|can'?t stand)\s+(.+)$", re.I)
_WANT_RE = re.compile(r"\bi want\s+(?:a\s+|an\s+|to\s+)?(.+)$", re.I)
_BELIEVE_RE = re.compile(r"\bi believe (?:in\s+)?(.+)$", re.I)
_GENDER_RE = re.compile(r"\bmy gender is\s+(.+)$", re.I)
_SEXUALITY_RE = re.compile(r"\bmy sexuality is\s+(.+)$", re.I)
_NAME_RE = re.compile(
    r"\b(?:my name is|call me|i go by)\s+(.+?)(?:\s+now)?$", re.I)
_REL_RE = re.compile(
    r"\bmy (" + "|".join(_RELATION_WORDS) + r")"
    r" is\s+(.+?)(?:\s+now)?$", re.I)
_REL_REV_RE = re.compile(
    r"\b(.+?)\s+is my (" + "|".join(_RELATION_WORDS) +
    r")(?:\s+now)?[.!?]?$", re.I)
# A corrected name (V36): "Actually my friend's name is Alex,
# not Sam." — the owner is replacing a told name. Shaped into
# the canonical "my <relation>'s name is <new>" row, the same
# form the teach path stores, so the recall prefix scan finds
# it and the newest row wins. The ", not <old>" tail is
# required — without it the turn is a plain teaching, not a
# correction. The new name may be typed or spoken (capitalised
# or lower-case); it is stored lower-case like the teach rows,
# and the recall title-cases it on the way out.
_CORRECTION_NAME_RE = re.compile(
    r"(?i)^\s*(?:actually[,\s]+)?my\s+(" + "|".join(_RELATION_WORDS) + r")"
    r"(?:'s|s)?\s+name\s+is\s+"
    r"([A-Za-z][\w'’\-]*(?: [A-Za-z][\w'’\-]*){0,2})"
    r"\s*,\s*not\s+.+?\.?$")
_HAPPENED_RE = re.compile(r"\b(.+?)\s+happened\b", re.I)

# Person facts (V15 people Fix 3 + Fix 6): "<Name> likes X" and
# "<Name> helped me ...". The name part is case-SENSITIVE (a
# capitalised name in the owner's own words) while the verb is
# not — so "i like tea" never files a person, and "Sam likes
# blueberry bread" always does.
# A name may carry a lowercase qualifier after it — "Sam from
# work", "Sam at the office" — so two people sharing a first
# name stay two different people instead of the fact being
# dropped (Phase 2 live test, Nov 21: "Sam from work likes
# coffee" stored nothing). The qualifier is a preposition plus
# 1-3 lowercase words; the preposition anchor keeps it from
# swallowing the like-verb ("likes" is lowercase too, but it
# can never start a qualifier).
_PERSON_NAME = r"([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2}(?: (?:from|at|in|of) [a-z][\w'’\-]*(?: [a-z][\w'’\-]*){0,2})?)"
_PERSON_LIKE_RE = re.compile(
    r"\b" + _PERSON_NAME + r"\s+(?i:likes|like|loves|love|enjoys|enjoy)"
    r"\s+(.+)$")
_PERSON_HELPED_RE = re.compile(
    r"\b" + _PERSON_NAME + r"\s+(?i:helped me)\s+(.+)$")

# Pronoun-subject facts (V15 people Fix 4): "She likes X",
# rewritten to the person's name when exactly one person was
# named in the same turn. The pronoun may start a sentence —
# or follow "and" or a comma mid-sentence (defect B,
# 2026-11-11): "...and she likes blueberry bread" never
# rewrote before, so the like never became a shaped row and
# the deterministic recall said "I don't know" about a fact
# told twice. "keeps"/"lives" are fact verbs too — "She keeps
# bees" and "He lives in the yellow house" name the person in
# the stored text even when no classifier shapes them.
_PRONOUN_FACT_RE = re.compile(
    r"(^|[.!?]\s+|,\s*|\band\s+)(she|he|they)\s+"
    r"(likes|like|loves|love|enjoys|enjoy|hates|hate|dislikes|"
    r"dislike|keeps|keep|lives|live|"
    r"helped|wants|want|believes|believe)\b", re.I)

# Who-remember / like-recall / helped-recall questions (V15
# people Fixes 1, 3, 6): answered deterministically from rows
# and the people book, never by the brain guessing.
_WHO_REMEMBER_RE = re.compile(
    r"^\s*who\s+(?:are my friends|is my friend|do you remember|"
    r"are my people|do i know)\b", re.I)
_LIKE_Q_RE = re.compile(
    r"^\s*what does\s+(.+?)\s+(?:like|love)(?:\s+to\s+do)?\s*\??\s*$", re.I)
_USED_TO_LIKE_Q_RE = re.compile(
    r"^\s*what did\s+(.+?)\s+used to\s+(?:like|love)\s*\??\s*$", re.I)
_HELPED_Q_RE = re.compile(
    r"^\s*what did\s+(.+?)\s+help(?:ed)? me with\s*\??\s*$", re.I)
_WHO_IS_MY_RE = re.compile(
    r"^\s*who is my\s+(" + "|".join(_RELATION_WORDS) +
    r")\s*\??\s*$", re.I)
# "What is my friend's name?" (V34): the name was filed as a
# plain row ("my friend's name is sam"), not a relation row —
# the branch matches on the row's words. "best friend" sorts
# before "friend" in _RELATION_WORDS, so the longer relation
# wins the alternation.
_WHAT_IS_MY_NAME_RE = re.compile(
    r"^\s*what(?:'s| is)\s+my\s+(" + "|".join(_RELATION_WORDS) +
    r")(?:'s|s)?\s+name\s*\??\s*$", re.I)
# "What is my name?" / "Who am I?" (fix round, D22, Nov 21):
# the OWNER's own name — no relation word, so the relation-name
# branch above never matches it, and the turn used to fall
# through to the brain, which read "my" as itself ("My name is
# Wren", p4-03 live). The owner name comes from the people book
# (owner_name), never guessed.
_MY_NAME_RE = re.compile(
    r"^\s*(?:what(?:'s| is)\s+my\s+name|who\s+am\s+i)\s*\??\s*$",
    re.I)
# Research note #34, fixer #7 — the next three checkable
# questions, answered deterministically from the store:
# "what does X do?" (a row about X with an activity verb),
# "where is my <thing>?" ("where does X live?" too — a stored
# location row), "what is in the <place>?" (location rows
# inverted). Only exact store queries count; see
# _parse_location_row and the branches in
# answer_people_question for what "exact" means here.
_DOES_Q_RE = re.compile(
    r"^\s*what does\s+(.+?)\s+do\s*\??\s*$", re.I)
# "What does Iris play?" / "What does Sana grow?" (forget fix,
# 2026-11-12): the verb itself names the fact, so a row stating
# <name> <verb> ... answers it. "do" / "like" / "love" / "live" /
# "work" keep their own branches above and below, so this one
# never steals them — and a name longer than two words never
# matches, so "What does Tomas bring when he visits?" (a whole
# clause, not a name + verb) falls through to the model.
_VERB_Q_RE = re.compile(
    r"^\s*what does\s+(.+?)\s+(\w+)\s*\??\s*$", re.I)
_WHERE_Q_RE = re.compile(
    r"^\s*where (?:is|was|were)\s+(?:my\s+|the\s+)?(.+?)\s*\??\s*$", re.I)
_WHERE_LIVE_Q_RE = re.compile(
    r"^\s*where does\s+(.+?)\s+live\s*\??\s*$", re.I)
# "Where does X work?" (Stage 2 S7, memory graph): a stored
# work row for one person, never a guess across same-name
# people. Gated on the graph — without it there is no
# attribution to trust, so the question falls through to the
# model exactly as before S7.
_WHERE_WORK_Q_RE = re.compile(
    r"^\s*where does\s+(.+?)\s+work\s*\??\s*$", re.I)
_WHATS_IN_Q_RE = re.compile(
    r"^\s*what(?:'s| is)\s+in\s+(?:the\s+)?(.+?)\s*\??\s*$", re.I)
# Fixer #7, retest extension (2026-11-11): "who is X?" — the
# people book answers it, or a plain "I don't know" when X is
# nobody we know (the Sam trap); and "what happened at/with/to
# X?" — a plain "I don't know" when the store never mentions X
# (the lake-house trap). Same rule as the three #7 shapes: an
# exact store fact answers, a mentioned subject falls through
# to the model, a silent store says plainly it doesn't know.
_WHO_IS_RE = re.compile(
    r"^\s*who is\s+(.+?)\s*\??\s*$", re.I)
_WHAT_HAPPENED_Q_RE = re.compile(
    r"^\s*what happened (at|with|to)\s+(?:the\s+)?(.+?)\s*\??\s*$",
    re.I)


def _clean_value(value: str) -> str:
    value = value.strip().strip(" .!\"'")
    # A value ends at a comma: "I love The Neon Owls, they are my
    # favourite band" names The Neon Owls, not the whole clause.
    value = value.split(",")[0].strip()
    # "instead of <old>" names what is being replaced, not the
    # new value: "Mara likes lemon cake now instead of blueberry
    # bread" is a like of lemon cake. The old value stays
    # recorded by the correction/supersede path (the old row is
    # marked past) — it must not sit in the new row's text, or
    # every recall of the new like answers with the old one in
    # it (V28, understanding — the g4 shape).
    value = re.split(r"\s+instead of\s+", value, flags=re.I)[0].strip()
    value = re.sub(r"\s+(from now on|now|anymore)$", "", value,
                   flags=re.I).strip()
    return value


def _relation_prefix_for(text: str, name: str) -> str | None:
    """The relation in a \"my <relation> <Name>\" prefix for this
    name, or None. \"My brother Sam likes fishing\" is about the
    brother Sam, not just any Sam — the relation is what keeps
    two people with one first name apart. Only the relation the
    owner stated in this turn counts, never a guessed one."""
    if not text or not name:
        return None
    for m in _REL_PREFIX_RE.finditer(text or ""):
        if _norm(m.group(2)) == _norm(name):
            rel = _norm(m.group(1))
            if rel in _RELATION_WORDS:
                return rel
    return None


# \"my <relation> <Name>\" as a prefix, not an introduction:
# \"My brother Sam likes fishing\" — the relation qualifies
# the name that follows it. (The anchored _REL_RE/_REL_REV_RE
# only match when the intro ends the turn; _REL_ANY_RE only
# matches \"my <relation> is <Name>\"; neither sees this shape.)
_REL_PREFIX_RE = re.compile(
    r"(?i:\bmy) (" + "|".join(_RELATION_WORDS) + r")"
    r"\s+([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})")


def classify_turn(text: str) -> dict | None:
    """Classify an owner statement into a canonical row shape, or
    None when it is not a classifiable fact. Plain statements that
    classify as nothing still store as explicit semantic rows via
    learn_turn; this only shapes the well-known kinds."""
    stripped = text.strip()
    m = _CORRECTION_NAME_RE.search(stripped)
    if m:
        relation = m.group(1).lower()
        value = _clean_value(m.group(2))
        if value and not _is_vague_value(value):
            return {"kind": "semantic",
                    "text": "my %s's name is %s" % (relation, value.lower()),
                    "topic": value.lower(),
                    "importance": 80, "confidence": 100}
    m = _GENDER_RE.search(stripped)
    if m:
        value = _clean_value(m.group(1))
        return {"kind": "semantic", "text": f"User's gender is {value}",
                "topic": value, "identity_field": "gender",
                "importance": 95, "confidence": 100}
    m = _SEXUALITY_RE.search(stripped)
    if m:
        value = _clean_value(m.group(1))
        return {"kind": "semantic", "text": f"User's sexuality is {value}",
                "topic": value, "identity_field": "sexuality",
                "importance": 95, "confidence": 100}
    m = _NAME_RE.search(stripped)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return {"kind": "semantic", "text": f"User's name is {value}",
                    "topic": value, "identity_field": "name",
                    "importance": 95, "confidence": 100}
    m = _REL_RE.search(stripped) or _REL_REV_RE.search(stripped)
    if m:
        relation, name = m.group(1), m.group(2)
        if _REL_REV_RE.search(stripped) and not _REL_RE.search(stripped):
            name, relation = m.group(1), m.group(2)
        name = _clean_value(name)
        # A bounded name only: "Violet and my friend is Jordan"
        # is two intros, not one person called that.
        bounded = _bounded_name(name)
        if bounded:
            name = bounded
        if name and not _is_vague_value(name):
            return {"kind": "associative",
                    "text": f"User's {relation} is {name}",
                    "topic": name, "relation": relation,
                    "importance": 90, "confidence": 95}
    # A stated preference (V40.7): "I prefer coffee instead
    # of tea" files as a structured preference fact — the
    # preferred thing, the dispreferred alternative, and the
    # topic — so it is retrievable AS a preference, not just
    # as a raw remembered sentence. Checked before the like
    # branch: "prefer" is not a like-verb, but the preference
    # shape is the more specific one and must win. A trailing
    # "now" ("actually I prefer tea now") is timing, not part
    # of the thing preferred.
    m = _PREFER_RE.search(stripped)
    if m:
        preferred = _clean_value(m.group(1))
        preferred = re.sub(r"\s+now$", "", preferred, flags=re.I).strip()
        dispreferred = m.group(2)
        if dispreferred:
            dispreferred = _clean_value(dispreferred)
            dispreferred = re.sub(
                r"\s+now$", "", dispreferred, flags=re.I).strip()
        else:
            dispreferred = None
        if preferred and not _is_vague_value(preferred):
            if dispreferred:
                text = ("User prefers: %s over %s"
                        % (preferred.lower(), dispreferred.lower()))
            else:
                text = "User prefers: %s" % preferred.lower()
            return {"kind": "semantic", "text": text,
                    "topic": preferred.lower(), "polarity": "prefer",
                    "importance": 80, "confidence": 95,
                    "preferred": preferred.lower(),
                    "dispreferred": (dispreferred.lower()
                                     if dispreferred else None)}
    m = _DISLIKE_RE.search(stripped)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return {"kind": "semantic", "text": f"User dislikes: {value}",
                    "topic": value, "polarity": "dislike",
                    "importance": 75, "confidence": 95}
    m = _LIKE_RE.search(stripped)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return {"kind": "semantic", "text": f"User likes: {value}",
                    "topic": value, "polarity": "like",
                    "importance": 75, "confidence": 95}
    m = _WANT_RE.search(stripped)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return {"kind": "semantic", "text": f"User wants: {value}",
                    "topic": value, "importance": 75, "confidence": 90}
    m = _BELIEVE_RE.search(stripped)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return {"kind": "semantic", "text": f"User believes: {value}",
                    "topic": value, "importance": 75, "confidence": 90}
    # Person facts (Fix 3 / Fix 6): "Sam likes blueberry bread"
    # files as Sam's like; "Jordan helped me build the coop"
    # files as a shared event with Jordan.
    m = _PERSON_HELPED_RE.search(stripped)
    if m:
        name, rest = _clean_value(m.group(1)), _clean_value(m.group(2))
        if name and rest and not _is_vague_value(rest):
            out = {"kind": "episodic",
                   "text": f"{name} helped me {rest}",
                   "topic": rest, "person": name,
                   "importance": 75, "confidence": 90}
            rel = _relation_prefix_for(stripped, name)
            if rel:
                out["person_relation"] = rel
            return out
    m = _PERSON_LIKE_RE.search(stripped)
    if m:
        name, value = _clean_value(m.group(1)), _clean_value(m.group(2))
        if name and value and not _is_vague_value(value):
            out = {"kind": "semantic", "text": f"{name} likes: {value}",
                   "topic": value, "person": name, "polarity": "like",
                   "importance": 75, "confidence": 90}
            rel = _relation_prefix_for(stripped, name)
            if rel:
                out["person_relation"] = rel
            return out
    if re.search(r"\bhappened\b", stripped, re.I):
        return {"kind": "episodic",
                "text": f"Something that happened: {stripped}",
                "topic": stripped, "importance": 70, "confidence": 85}
    return None


def classify_turns(text: str) -> list[dict]:
    """Classify every fact in a turn (V15 people Fix 5): two
    people in one turn file two rows, not one mangled row.
    Splits on sentence ends and on "and" before a new
    capitalised name or "my <relation>", then classifies each
    clause. Returns the shaped rows, in order — [] when nothing
    in the turn shapes."""
    stripped = (text or "").strip()
    if not stripped:
        return []
    clauses = []
    for sentence in re.split(r"(?<=[.!?])\s+", stripped):
        parts = re.split(r"\s+and\s+(?=(?:my\s|[A-Z]))", sentence)
        clauses.extend(p.strip() for p in parts if p.strip())
    out = []
    for clause in clauses:
        shaped = classify_turn(clause)
        if shaped is not None:
            out.append(shaped)
    return out


# Non-anchored relation patterns for same-turn scans (Fix 4 /
# Fix 5): the anchored _REL_RE/_REL_REV_RE only match when the
# intro ends the turn, so "Violet is my girlfriend. She likes
# ..." finds nobody. These match anywhere, with a bounded
# capitalised name, so they never swallow a clause.
_REL_ANY_RE = re.compile(
    r"(?i:\bmy) (" + "|".join(_RELATION_WORDS) + r")"
    r"(?i: is)\s+([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})")
_REL_REV_ANY_RE = re.compile(
    r"\b([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})"
    r"(?i:\s+is my) (" + "|".join(_RELATION_WORDS) + r")\b")


# Pronoun-relation clauses (talk-test finding 1, 2026-11-28):
# "This is Violet, she's my girlfriend" — the relation reaches
# the introduced name through a pronoun, so neither relation
# pattern sees it and the person is filed with no note (and,
# worse, as the owner). The copula is "she's/he's/they're" or
# "she is/he is/they are"; the relation is any relation word,
# singular or plural ("they're my friends" files "my friend").
_PRONOUN_REL_RE = re.compile(
    r"\b(?:she|he|they)(?:'s|'re| is| are)\s+my\s+"
    r"(" + "|".join(_RELATION_WORDS) + r")s?\b",
    re.IGNORECASE)

# The same pronoun-relation clause, anchored at the end of
# the turn — used to split it off before the name-binding
# flow sees the turn (Nov 28, V40.2 — voice binding, §11):
# "That's Violet, she's my girlfriend" must reach the flow
# as "That's Violet" (which its bare-name pattern matches)
# with the relation carried separately as the note.
_PRONOUN_REL_TAIL_RE = re.compile(
    r",?\s*\b(?:she|he|they)(?:'s|'re| is| are)\s+my\s+"
    r"(" + "|".join(_RELATION_WORDS) + r")s?\b\s*[.!]?\s*$",
    re.IGNORECASE)


def strip_pronoun_relation(text):
    """Split a trailing pronoun-relation clause off a turn.

    Returns (stripped, note): "That's Violet, she's my
    girlfriend" -> ("That's Violet", "my girlfriend");
    a turn with no such clause comes back unchanged with
    an empty note. Only a clause at the very end counts —
    a relation mentioned mid-turn ("... she's my girlfriend,
    and she likes tea") is left alone. Never raises."""
    try:
        text = (text or "")
        m = _PRONOUN_REL_TAIL_RE.search(text)
        if not m:
            return text, ""
        return (text[:m.start()].rstrip(", ").strip(),
                "my %s" % m.group(1).lower())
    except Exception:
        return text or "", ""


def _bounded_name(text):
    """The leading 1-3 capitalised words of a value — "Violet",
    "Violet Mallory" — or None. Stops a relation match from
    swallowing a whole clause as a name ("Violet and my friend
    is Jordan" is a name plus a second intro, not one person)."""
    m = re.match(r"([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})",
                 (text or "").strip())
    return m.group(1) if m else None


def resolve_pronoun_subjects(text: str, people: dict | None) -> str:
    """Rewrite a pronoun-subject fact to the person's name (V15
    people Fix 4): "Violet is my girlfriend. She likes
    blueberry bread" becomes "... Violet likes blueberry
    bread". Only when EXACTLY ONE person is named in the same
    turn — two people in play means no guess, the pronoun stays
    as the owner wrote it. The named person comes from the
    people book (a told name in the turn) or from a relation
    intro in the turn itself. Never raises."""
    try:
        text = text or ""
        if not text:
            return text
        named = set()
        book = (people or {}).get("people", {}) if isinstance(people, dict) else {}
        for name in book.keys():
            if name and re.search(r"\b" + re.escape(name) + r"\b", text):
                named.add(name)
        for m in _REL_ANY_RE.finditer(text):
            named.add(m.group(2))
        for m in _REL_REV_ANY_RE.finditer(text):
            named.add(m.group(1))
        # Drop the owner themself: "my name is Bunny. She likes
        # tea" is not about Bunny (she is the speaker).
        named = {n for n in named if n}
        if len(named) != 1:
            return text
        name = next(iter(named))

        def _rewrite(m):
            return "%s%s %s" % (m.group(1), name, m.group(3))

        return _PRONOUN_FACT_RE.sub(_rewrite, text)
    except Exception:
        return text


# First-person verbs that take an irregular third-person form.
_FIRST_PERSON_IRREGULAR = {
    "am": "is", "are": "is", "have": "has", "do": "does",
    "go": "goes", "say": "says",
}

# Leading auxiliaries that map straight to a third-person form.
_FIRST_PERSON_AUX = {
    "am": "is", "was": "was", "will": "will", "would": "would",
    "can": "can", "could": "could", "have": "has", "had": "had",
    "do": "does", "did": "did", "should": "should",
    "don't": "doesn't", "can't": "can't", "won't": "won't",
}


def _third_person_singular(verb):
    """\"start\" -> \"starts\", \"watch\" -> \"watches\",
    \"try\" -> \"tries\". Regular verbs only; irregulars come
    from _FIRST_PERSON_IRREGULAR first."""
    low = (verb or "").lower()
    if low in _FIRST_PERSON_IRREGULAR:
        return _FIRST_PERSON_IRREGULAR[low]
    if re.search(r"(s|x|z|ch|sh)$", low):
        return verb + "es"
    if re.search(r"[^aeiou]y$", low):
        return verb[:-1] + "ies"
    return verb + "s"


def first_person_to_name(text, name):
    """Rewrite a named speaker's first-person turn into a
    third-person fact about them: \"I start my new job on
    Monday\" becomes \"Violet starts Violet's new job on
    Monday\" — the fact reads on its own later, with no \"I\"
    left for a later reader to mistake for the owner. Only
    the speaker's own words move: \"my\" becomes \"<Name>'s\",
    \"me\" and \"myself\" become \"<Name>\", and a leading \"I\"
    plus its verb becomes \"<Name>\" plus the third-person
    verb. \"We\", \"our\" and \"us\" are left alone — they could
    include the owner or other people, and that is never
    guessed. A self-introduction (\"I'm Violet\") is NOT
    rewritten here — the caller files the name itself, not a
    fact. Never raises; a turn with nothing to rewrite comes
    back unchanged."""
    try:
        text = text or ""
        name = (name or "").strip()
        if not text or not name:
            return text

        def _verb(m):
            word = m.group(1)
            low = word.lower()
            if low in _FIRST_PERSON_AUX:
                return "%s %s" % (name, _FIRST_PERSON_AUX[low])
            if low in ("'m",):
                return "%s is" % name
            if low in ("'ve",):
                return "%s has" % name
            if low in ("'ll",):
                return "%s will" % name
            if low in ("'d",):
                return "%s would" % name
            return "%s %s" % (name, _third_person_singular(word))

        # "I <verb>" anywhere it is the subject — Vosk text is
        # usually lowercase, so this is case-insensitive.
        out = re.sub(r"\bI\s+([A-Za-z']+)", _verb, text, flags=re.I)
        # "I'm" / "I've" / "I'll" / "I'd" with no space.
        out = re.sub(r"\bI'(m|ve|ll|d)\b",
                     lambda m: {"m": "%s is" % name,
                                "ve": "%s has" % name,
                                "ll": "%s will" % name,
                                "d": "%s would" % name}[m.group(1).lower()],
                     out, flags=re.I)
        out = re.sub(r"\bmy\b", "%s's" % name, out, flags=re.I)
        out = re.sub(r"\bmyself\b", name, out, flags=re.I)
        out = re.sub(r"\bmine\b", "%s's" % name, out, flags=re.I)
        out = re.sub(r"\bme\b", name, out, flags=re.I)
        return out
    except Exception:
        return text


def _bare_relation(name):
    """The relation word when the name is a bare relation ("my
    cousin", "my brother") and nothing else, else None. A bare
    relation names no one — resolve_mention cannot resolve it —
    so the likes/history branches must resolve the relation to
    the person first (D15)."""
    m = re.match(r"^\s*my\s+([a-z]+(?: [a-z]+)?)\s*$",
                 (name or "").strip(), re.I)
    if not m:
        return None
    rel = _norm(m.group(1))
    return rel if rel in _RELATION_WORDS else None


def _person_rows(store, name):
    """Live rows filed about one person (by the person field, or
    by a row text starting with the name)."""
    rows = []
    for row in live_rows(store or {}):
        if row.get("person") and _same_value(row["person"], name):
            rows.append(row)
        elif (row.get("text") or "").startswith(name + " "):
            rows.append(row)
    return rows


# --- Fixer #7 helpers (research note #34): deterministic answers
# for "what does X do?", "where is my <thing>?", "what is in
# the <place>?". Only exact store queries count.

# Verbs that are NOT a job: a state, a possession, a place, a
# feeling, a want. "Joe has a dog" and "Joe lives in the
# yellow house" must never answer "what does Joe do?" — the
# first is a possession, the second is a place.
_DOES_STOPLIST = frozenset(
    ("is", "has", "lives", "live", "likes", "like", "loves",
     "love", "wants", "want", "needs", "need", "knows", "know",
     "was", "were", "sits", "sit", "stays", "stay"))

# Words that make a parsed "place" a time instead: "The garden
# party is on Saturday" is a when, not a where, so it must
# never answer "where is the garden party?".
_TIME_WORDS = frozenset(
    ("monday", "tuesday", "wednesday", "thursday", "friday",
     "saturday", "sunday", "today", "tomorrow", "yesterday",
     "morning", "afternoon", "evening", "night", "week",
     "month", "year", "january", "february", "march", "april",
     "may", "june", "july", "august", "september", "october",
     "november", "december"))

# The verbs, day words, and prepositions a location row can
# use (V28, understanding). "at" and "by" count as well as
# "in" and "on" ("The cello is at Iris's house", "The old
# boathouse is by the river"), "are" as well as "is" ("The
# old maps are in the library"), "was" as well as "is" — and
# a day word may sit between the verb and the preposition
# ("Book club is Thursday at Iris's", "The garden party was
# last Saturday at the old boathouse"). A place that is a
# time word still never counts ("The garden party is on
# Saturday" is a when, not a where) — the time guard in
# _parse_location_row is unchanged.
_LOC_VERBS = r"lives|is kept|is|are|sits|stays|was"
_LOC_DAY = (r"(?:(?:last|next|this)\s+)?(?:monday|tuesday|wednesday|"
            r"thursday|friday|saturday|sunday)\s+")
_LOC_PREPS = r"in|on|at|by"

_LOCATION_RE = re.compile(
    r"^(?:my |the )?(?P<thing>.+?) "
    r"(?P<verb>" + _LOC_VERBS + r")\s+"
    r"(?:" + _LOC_DAY + r")?"
    r"(?:" + _LOC_PREPS + r") (?P<place>.+?)\.?$",
    re.I)


def _strip_relation_word(name):
    """Drop a leading relation word (and a leading "my") from
    a name in a question — "Uncle Joe" and "my neighbour
    Mara" are Joe and Mara in the people book and in the rows.
    The relation words are the same list the introduction
    parser uses (_RELATION_WORDS)."""
    words = (name or "").strip().split()
    if words and words[0].lower() == "my":
        words = words[1:]
    if words and words[0].lower() in _RELATION_WORDS:
        words = words[1:]
    return " ".join(words)


def _norm_thing(text):
    """A thing or place name, normalised for comparison:
    lowercased, punctuation gone, and a leading my/the/a/an
    stripped, so "the shed", "my shed" and "shed" are the
    same place."""
    words = _norm(text).split()
    if words and words[0] in ("my", "the", "a", "an"):
        words = words[1:]
    return " ".join(words)


def _parse_location_row(text):
    """Parse a stored location row into (thing, place), or
    None. "My red toolbox lives in the shed." -> ("red
    toolbox", "the shed"); "The old mill is on Cedar Road."
    -> ("old mill", "Cedar Road"). The whole row must match
    the pattern, so a longer sentence never half-matches, and
    a row whose place is a time ("is on Saturday") is not a
    location at all. "on" counts as well as "in": the old
    mill is ON Cedar Road, and the day-2 quiz answered that
    right from retrieval — a where-answer that only knew "in"
    would have turned a right answer into "I don't know"."""
    m = _LOCATION_RE.match((text or "").strip())
    if not m:
        return None
    place = m.group("place").strip()
    first = _norm(place).split()
    if first and first[0] in _TIME_WORDS:
        return None
    return m.group("thing").strip(), place


def _mentions(store, subject):
    """True when any live row mentions the subject at all
    (as a word phrase), even if no exact-shape row answers
    the question. The branches below fall through to the
    model when the store mentions the subject but has no
    exact row — the model reads the row — and answer "I
    don't know" plainly only when the store is silent about
    the subject entirely (the trap case: a blue bicycle, a
    Sam, a garage nobody ever mentioned)."""
    wanted = _norm(subject)
    if not wanted:
        return False
    needle = " " + wanted + " "
    for row in live_rows(store or {}):
        if needle in " " + _norm(row.get("text") or "") + " ":
            return True
    return False


def _does_answer(store, name):
    """What X does, from stored rows only. A row answers
    when it is about this person (filed under the name, or
    starting with the name, case-insensitive), its verb is an
    activity (not in _DOES_STOPLIST), and it is not a location
    row. The "in" exclusion is the location-row check, not a
    blanket ban on the word: "Joe fixes old radios in the
    shed" is a real does-row with a location modifier, while
    "Joe stays in the yellow house" is a place, not a job.
    Returns the row text, or None."""
    wanted = _norm(name)
    if not wanted:
        return None
    for row in live_rows(store or {}):
        text = (row.get("text") or "").strip()
        if _parse_location_row(text) is not None:
            continue
        about = False
        if row.get("person") and _same_value(row["person"], name):
            about = True
        if _norm(text).startswith(wanted + " "):
            about = True
        if not about:
            continue
        m = re.match(r"^" + re.escape(name) + r"\s+(\w+)\b",
                     text, re.I)
        if not m:
            continue
        if m.group(1).lower() in _DOES_STOPLIST:
            continue
        return text.rstrip(".")
    return None


def _looks_like_person_name(name: str) -> bool:
    """A "what does X <verb>?" question is a person question
    only when X looks like a name: one or two words, each
    starting with a capital letter. "What does the fence quote
    say?" is a document question, and "What does Tomas bring
    when he visits?" is a whole clause — neither is a name, so
    the verb branch must not answer them, and must not invent
    an "I don't know" that blocks the library or the model
    from handling them."""
    words = (name or "").split()
    return 1 <= len(words) <= 2 and all(w[:1].isupper() for w in words)


def _verb_answer(store, name, verb):
    """"What does <name> <verb>?" from a live row stating
    <name> <verb> ... — "What does Iris play?" -> "Iris plays
    the cello." The question verb and the row verb are stemmed
    ("play" matches "plays"), so the third person agrees.
    Returns the row text, or None. A forgotten fact abstains
    on its own: no live row matches after the wipe."""
    verb_stem = _stem((verb or "").lower())
    if verb_stem in ("do", "like", "love", "live", "work"):
        return None
    wanted = _norm(name)
    if not wanted or len(wanted.split()) > 2:
        return None
    for row in live_rows(store or {}):
        text = (row.get("text") or "").strip()
        tnorm = _norm(text)
        if not tnorm.startswith(wanted + " "):
            continue
        rest = tnorm[len(wanted) + 1:]
        row_verb = rest.split(" ", 1)[0] if rest else ""
        if _stem(row_verb) == verb_stem:
            return text
    return None


def _where_answer(store, thing):
    """Where a thing (or a person) is, from a stored
    location row only. Returns the row text verbatim — the
    owner's own words — or None."""
    wanted = _norm_thing(thing)
    if not wanted:
        return None
    for row in live_rows(store or {}):
        parsed = _parse_location_row(row.get("text") or "")
        if parsed is None:
            continue
        row_thing, _place = parsed
        if _norm_thing(row_thing) == wanted:
            return (row.get("text") or "").strip().rstrip(".") + "."
    # Second pass — a location fact inside a compound row: the
    # introduction "This is Joe, my uncle. He fixes old radios
    # and lives in the yellow house on Cedar Road." never parses
    # as a simple location row (its "thing" is a whole clause),
    # but it still says plainly where Joe lives. When the row
    # names the subject before a lives/is/sits/stays + in/on/at/by
    # clause (a day word may sit between the verb and the
    # preposition — "Book club is Thursday at Iris's"), the row
    # itself — the owner's own words — is the answer. A place
    # that is a time word still does not count ("The garden
    # party is on Saturday" is a when, not a where, and never
    # reaches here as a location).
    for row in live_rows(store or {}):
        text = (row.get("text") or "").strip()
        if not text:
            continue
        m = re.search(
            r"\b(" + _LOC_VERBS + r")\s+(?:" + _LOC_DAY + r")?"
            r"(" + _LOC_PREPS + r")\s+(.+?)[.!?]",
            text, re.I)
        if not m:
            continue
        place = m.group(3).strip()
        first = _norm(place).split()
        if first and first[0] in _TIME_WORDS:
            continue
        before = text[:m.start()]
        if (" " + _norm(wanted) + " ") in (" " + _norm(before) + " "):
            return text.rstrip(".") + "."
    return None


def _whats_in_answer(store, place):
    """What is in a place, from stored location rows only:
    every thing whose location row names this place. One
    thing -> "The red toolbox is in the shed."; several ->
    "In the shed: the red toolbox; the blue bicycle."
    Returns the sentence, or None."""
    wanted = _norm_thing(place)
    if not wanted:
        return None
    things = []
    seen = set()
    for row in live_rows(store or {}):
        parsed = _parse_location_row(row.get("text") or "")
        if parsed is None:
            continue
        row_thing, row_place = parsed
        if _norm_thing(row_place) == wanted:
            # A compound "thing" ("This is Joe, my uncle. He
            # fixes old radios and") is a whole clause, not a
            # thing in the place — list nothing for it and let
            # the turn fall through to the model, which reads
            # the row. A plain name with a period in it ("Dr.
            # Smith") is still a thing; only a joined clause
            # is skipped.
            if " and " in (" " + _norm(row_thing) + " "):
                continue
            # The same thing can have two location rows
            # ("Joe lives in the yellow house." and "Joe stays
            # in the yellow house.") — list it once.
            key = _norm_thing(row_thing)
            if key not in seen:
                seen.add(key)
                things.append(row_thing)
    # A "has" row names the contents, not a location: "The
    # shed has a red toolbox and old paint tins." answers
    # "What is in the shed?" with the row itself, the owner's
    # own words. Only when the thing is a place, or the
    # contents are a list — "Sana has a concert on Saturday"
    # is an event, not contents, and never answers a
    # what-is-in question.
    if not things:
        for row in live_rows(store or {}):
            text = (row.get("text") or "").strip()
            m = re.match(r"^(?:my |the )?(.+?)\s+has\s+(.+?)\.?$",
                         text, re.I)
            if not m:
                continue
            if _norm_thing(m.group(1)) != wanted:
                continue
            contents = m.group(2)
            thing_words = set(_norm(m.group(1)).split())
            if not (thing_words & PLACE_WORDS
                    or " and " in (" " + _norm(contents) + " ")
                    or "," in contents):
                continue
            return text.rstrip(".") + "."
    if not things:
        return None
    # A thing takes "the"; a person (a capitalised name in the
    # row) does not — "The red toolbox is in the shed." but
    # "Joe is in the yellow house.", never "The Joe".
    def _named(thing):
        return thing if thing[:1].isupper() else "the " + thing
    if len(things) == 1:
        sentence = "%s is in the %s." % (_named(things[0]), wanted)
    else:
        sentence = "In the %s: %s." % (
            wanted, "; ".join(_named(t) for t in things))
    # The sentence starts with "the ..." when the thing is not
    # a name — capitalise the first letter, never the rest
    # ("Joe" must stay "Joe").
    return sentence[0].upper() + sentence[1:]


def answer_people_question(store, people, text, use_graph=True):
    """Answer a people question deterministically (V15 people
    Fixes 1, 3, 6): who-remember, what-does-X-like, what-did-X-
    help-me-with, who-is-my-<relation>. Returns the answer
    string, or None when the turn is not a people question.
    "I don't know" when nothing is filed — never a guess.

    ``use_graph`` (Stage 2 S7, always on since Bunny removed
    the memory switches, Nov 11 ~23:55 CST): the graph
    answers what rows alone cannot — a relation filed only
    as an introduction ("This is Sam, my brother."), a like
    or a workplace belonging to one Sam and not the other,
    and the ask when a bare name covers two people ("Which
    Sam — your brother, or Sam from work?"). When False the
    answers are byte-for-byte the behaviour they have
    always had — tests use that to prove the graph leg
    itself, not the switch that used to gate it."""
    stripped = (text or "").strip()
    if not stripped:
        return None
    book = (people or {}).get("people", {}) if isinstance(people, dict) else {}
    live = [r for r in book.values() if not r.get("hidden")]
    # The graph, built lazily and at most once per call: the
    # branches that do not need it never pay for it, and a
    # graph that fails to build reads as no graph at all.
    _graph = None
    _graph_tried = False

    def _get_graph():
        nonlocal _graph, _graph_tried
        if not _graph_tried:
            _graph_tried = True
            if use_graph:
                try:
                    from tools import memory_graph as _mg

                    _graph = _mg.build_graph(store, people)
                except Exception:
                    _graph = None
        return _graph
    if _WHO_REMEMBER_RE.match(stripped):
        if not live:
            return ("I don't know anyone yet — you haven't told me "
                    "about anyone.")
        parts = []
        for record in live:
            notes = [n for n in record.get("notes", [])][:1]
            parts.append("%s%s" % (record.get("name", ""),
                                   (" — " + notes[0]) if notes else ""))
        return "I remember: %s." % "; ".join(parts)
    m = _WHO_IS_MY_RE.match(stripped)
    if m:
        relation = m.group(1)
        for row in live_rows(store or {}):
            if row.get("relation") == relation:
                return row.get("text") or ""
        # The relation may live only in the graph: an
        # introduction ("This is Sam, my brother.") files the
        # relation as a people-book note, never as a row — the
        # graph reads the introduction, the row lookup above
        # cannot.
        graph = _get_graph()
        if graph is not None:
            from tools import memory_graph as _mg

            hits = _mg.people_with_relation(graph, relation)
            if len(hits) == 1:
                node = hits[0]
                name = (node.get("attrs") or {}).get("name") or \
                    node.get("label", "")
                return "%s — my %s." % (name, relation)
            if len(hits) > 1:
                names = [(n.get("attrs") or {}).get("name") or
                         n.get("label", "") for n in hits]
                return ("I don't know which %s you mean — %s?"
                        % (relation, " or ".join(names)))
        return ("I don't know who your %s is yet — you haven't "
                "told me." % relation)
    m = _MY_NAME_RE.match(stripped)
    if m:
        # The owner's own name. The newest LIVE row the rename
        # path wrote ("User's name is X", identity_field "name")
        # wins — a rename supersedes the old row, so Lucky
        # (superseded) can never beat Bunny (live). The text
        # prefix matters, not just the field: the APP's old name
        # row ("My name is Wren", topic "my name") shares the
        # field and must never answer as the owner's name. The
        # people book's single owner (owner_name) is the
        # fallback. When neither knows the name, return None —
        # the brain answers from the memory rows (which may
        # state the name in prose), never a guessed "I don't
        # know" from a door that only checked one shelf.
        # "Your name is ..." in a sentence, so it cannot be
        # misread as Wren's own name the way the brain's bare
        # "My name is Wren" was (p4-03 live, Nov 21).
        name = ""
        try:
            rows = _find_live(store or {}, identity_field="name")
            filed = []
            for r in rows:
                text = " ".join(str(r.get("text") or "").split())
                if text.lower().startswith("user's name is") or \
                        text.lower().startswith("users name is"):
                    filed.append(r)
            if filed:
                newest = max(filed, key=lambda r: r.get("id") or 0)
                name = (newest.get("topic") or "").strip()
                if not name:
                    tail = re.split(
                        r"(?i)user'?s name is\s*",
                        newest.get("text") or "", maxsplit=1)
                    if len(tail) > 1:
                        name = tail[1].strip().rstrip(".")
        except Exception:
            name = ""
        if not name:
            try:
                name = owner_name(people, store)
            except Exception:
                name = ""
        if name:
            return "Your name is %s." % name
        return None
    m = _WHAT_IS_MY_NAME_RE.match(stripped)
    if m:
        relation = m.group(1).lower()
        # An exact row answers it: the name was filed as a plain
        # row ("my friend's name is sam"), not a relation row, so
        # the match is on the row's words, normalised like the
        # question. The value is a told name — title-cased on the
        # way out, since voice and typed text store it low.
        # Newest first (V36): a corrected or re-taught name wins
        # over the older row — the owner may have changed it.
        for row in reversed(live_rows(store or {})):
            norm = " ".join(re.sub(
                r"[^a-z0-9 ]+", " ", (row.get("text") or "").lower()
            ).split())
            prefix = "my %s s name is " % relation
            if norm.startswith(prefix):
                value = norm[len(prefix):].strip()
                if value:
                    return " ".join(
                        w[:1].upper() + w[1:] for w in value.split())
        # The relation may live only in the graph: an
        # introduction ("This is Sam, my brother.") files the
        # relation as a people-book note, never as a row.
        graph = _get_graph()
        if graph is not None:
            from tools import memory_graph as _mg

            hits = _mg.people_with_relation(graph, relation)
            if len(hits) == 1:
                node = hits[0]
                name = (node.get("attrs") or {}).get("name") or \
                    node.get("label", "")
                return name
            if len(hits) > 1:
                names = [(n.get("attrs") or {}).get("name") or
                         n.get("label", "") for n in hits]
                return ("I don't know which %s you mean — %s?"
                        % (relation, " or ".join(names)))
        # No name anywhere: a plain "I don't know", never a
        # guess — with no name row the model can only invent
        # one (the 1B answered "nobody" here, Nov 17).
        return ("I don't know what your %s's name is yet — you "
                "haven't told me." % relation)
    m = _LIKE_Q_RE.match(stripped)
    if m:
        name = _clean_value(m.group(1))
        # The graph resolves WHO the like belongs to before
        # any row is read: "Sam from work" reads only the work
        # Sam's likes, "my brother Sam" only the brother's,
        # and a bare "Sam" with two Sams behind it asks.
        graph = _get_graph()
        if graph is not None:
            from tools import memory_graph as _mg

            res = _mg.resolve_mention(name, graph)
            if res.get("status") == "unknown":
                # D15: a bare relation ("What does my cousin
                # like?") names no one, so resolve_mention
                # returns "unknown" and the question falls
                # through to "I don't know" even though the
                # graph knows the cousin. Resolve the relation
                # to the person(s) first, then read their likes
                # exactly as a named question does.
                bare_rel = _bare_relation(name)
                if bare_rel is not None:
                    hits = _mg.people_with_relation(graph, bare_rel)
                    if len(hits) == 1:
                        res = {"status": "resolved",
                               "identity": hits[0]}
                    elif len(hits) > 1:
                        res = {"status": "ambiguous",
                               "candidates": hits}
            if res.get("status") == "resolved":
                rows = _mg.fact_rows_for(graph, res["identity"],
                                         polarity="like")
                if rows:
                    return "%s." % rows[-1].get("text", "").rstrip(".")
                return ("I don't know what %s likes yet — you "
                        "haven't told me." % name)
            if res.get("status") == "ambiguous":
                with_likes = [c for c in res.get("candidates", [])
                             if _mg.fact_rows_for(graph, c,
                                                  polarity="like")]
                if len(with_likes) > 1:
                    return _mg.ask_question(res)
                if len(with_likes) == 1:
                    rows = _mg.fact_rows_for(graph, with_likes[0],
                                             polarity="like")
                    return "%s." % rows[-1].get("text", "").rstrip(".")
                # Ambiguous, but nobody has a like filed — fall
                # through to the existing path below.
        record = lookup_person(people or {}, name)
        likes = []
        for row in _person_rows(store, name):
            if row.get("polarity") == "like" or \
                    (row.get("text") or "").startswith(name + " likes:"):
                likes.append(row.get("text") or "")
        note_likes = []
        if record is not None:
            note_likes = [n for n in record.get("notes", [])
                          if " likes" in n or " loves" in n]
        if likes or note_likes:
            # 2026-11-11 (day-2 quiz): the NEWEST like row wins.
            # The old code answered likes[0] — the oldest — so
            # after "Actually, Mara likes lemon cake now instead
            # of blueberry bread" it still answered blueberry
            # bread, even though the lemon-cake row was stored.
            # A later like replaces an earlier one for this
            # question; the old value stays findable through
            # "What did Mara used to like?" (history search).
            # Row likes and note likes are kept apart on
            # purpose: notes carry no date, so a note must
            # never outrank a dated row. Limit, stated
            # plainly: if she likes two things at once
            # ("also likes"), only the newest is answered
            # here — listing every current like is a separate
            # job, and the correction parser (which knows
            # "instead of" means replace) is the place that
            # should supersede the old row.
            newest = likes[-1] if likes else note_likes[0]
            return "%s." % newest.rstrip(".")
        return ("I don't know what %s likes yet — you haven't "
                "told me." % name)
    m = _USED_TO_LIKE_Q_RE.match(stripped)
    if m:
        # D13 (Phase 2 live, Nov 21): "What did Sam used to
        # like?" The likes branch above reads LIVE rows only,
        # and retrieve() never serves superseded rows, so a past
        # like was unanswerable in chat even though the
        # superseded row is preserved — the comment on the likes
        # branch promises a "history search" that never existed
        # in the talk path (search_cold is CLI-only). This branch
        # is that search: the most recent superseded like for
        # the resolved person. The graph resolves WHO first (a
        # bare "Sam" with two Sams asks); rows are matched to
        # the identity by the graph's own subject rule, so a past
        # like never lands on the wrong Sam.
        name = _clean_value(m.group(1))

        def _past_likes_for(ident):
            # ident is a graph identity node. A superseded row
            # belongs to it when the first names match and the
            # qualifiers agree — a missing qualifier on either
            # side is a wildcard (a like-row carries no qualifier
            # unless the turn stated one: "Mara likes ..." files
            # person "Mara" with no relation, while her identity
            # is "person:mara:neighbour" from the introduction).
            # A bare row matches BOTH Sams when there are two —
            # the ambiguous branch below asks then, instead of
            # guessing.
            from tools import memory_graph as _mg

            attrs = (ident or {}).get("attrs", {}) or {}
            first = _norm(attrs.get("first") or "")
            qual = _norm(attrs.get("qualifier") or "")
            past = []
            for r in (store or {}).get("rows", []):
                if r.get("status") != "superseded":
                    continue
                if r.get("polarity") != "like":
                    continue
                rf, rq = _mg._row_subject(r)
                if _norm(rf) != first:
                    continue
                rq = _norm(rq or "")
                if rq and qual and rq != qual:
                    continue
                past.append(r)
            past.sort(key=lambda r: (r.get("created") or "",
                                     r.get("id") or 0))
            return past

        def _past_like_answer(past):
            row = past[-1]
            return ("%s used to like %s."
                    % ((row.get("person") or name),
                       (row.get("topic") or "").strip()))

        graph = _get_graph()
        if graph is not None:
            from tools import memory_graph as _mg

            res = _mg.resolve_mention(name, graph)
            if res.get("status") == "unknown":
                # D15, same as the likes branch: a bare relation
                # ("What did my cousin used to like?") names no
                # one, so resolve the relation to the person(s)
                # first, then read their past likes.
                bare_rel = _bare_relation(name)
                if bare_rel is not None:
                    hits = _mg.people_with_relation(graph, bare_rel)
                    if len(hits) == 1:
                        res = {"status": "resolved",
                               "identity": hits[0]}
                    elif len(hits) > 1:
                        res = {"status": "ambiguous",
                               "candidates": hits}
            if res.get("status") == "resolved":
                past = _past_likes_for(res["identity"])
                if past:
                    return _past_like_answer(past)
                return ("I don't know what %s used to like yet — "
                        "you haven't told me." % name)
            if res.get("status") == "ambiguous":
                with_past = [c for c in res.get("candidates", [])
                            if _past_likes_for(c)]
                if len(with_past) > 1:
                    return _mg.ask_question(res)
                if len(with_past) == 1:
                    return _past_like_answer(
                        _past_likes_for(with_past[0]))
                # Ambiguous, but nobody has a past like — fall
                # through to the row path below.
        # No graph, or the graph could not resolve: match the
        # superseded rows by person field, as _person_rows does
        # for live ones.
        past = []
        for row in (store or {}).get("rows", []):
            if row.get("status") != "superseded":
                continue
            if row.get("polarity") != "like":
                continue
            if row.get("person") and _same_value(row["person"], name):
                past.append(row)
            elif (row.get("text") or "").startswith(name + " "):
                past.append(row)
        if past:
            past.sort(key=lambda r: (r.get("created") or "",
                                     r.get("id") or 0))
            return _past_like_answer(past)
        return ("I don't know what %s used to like yet — you "
                "haven't told me." % name)
    m = _HELPED_Q_RE.match(stripped)
    if m:
        name = _clean_value(m.group(1))
        helped = [r.get("text") or ""
                  for r in _person_rows(store, name)
                  if "helped me" in (r.get("text") or "")]
        if helped:
            return "%s helped you: %s." % (
                name, "; ".join(h.rstrip(".") for h in helped))
        return ("I don't know what %s helped you with yet — you "
                "haven't told me." % name)
    m = _WHO_IS_RE.match(stripped)
    if m:
        name = _strip_relation_word(_clean_value(m.group(1)))
        # The owner is not a person in the book — "who is the
        # owner?" / "who am I?" is the profile's answer, never a
        # deterministic "I don't know".
        _store_owner = ""
        try:
            _store_owner = ((store or {}).get("data") or {}).get(
                "user_name") or ""
        except Exception:
            _store_owner = ""
        if _norm_thing(name) in ("owner", "me", "myself", "i") or (
                _store_owner and _same_value(name, _store_owner)):
            return None
        record = lookup_person(people or {}, name)
        if record is not None and not record.get("hidden"):
            notes = [n for n in record.get("notes", [])][:1]
            return "%s%s." % (record.get("name", name),
                              (" — " + notes[0]) if notes else "")
        if _mentions(store, name):
            return None
        return ("I don't know who %s is yet — you haven't told me "
                "about them." % name)
    # Fixer #7 (research note #34): the next three checkable
    # questions, answered deterministically from the store.
    # Each owns its question shape: an exact row answers it;
    # when the store mentions the subject but has no exact
    # row, the turn falls through to the model (None — the
    # model reads the row, as it did for "where is the old
    # mill?" on day 2); when the store is silent about the
    # subject entirely, the answer is a plain "I don't know"
    # — never a guess, never silence. That last case is the
    # trap case (a blue bicycle, a Sam, a garage nobody ever
    # mentioned): on day 2 the 3B and 8B both invented answers
    # there, and the deterministic "I don't know" is what
    # stops them.
    m = _DOES_Q_RE.match(stripped)
    if m:
        name = _strip_relation_word(_clean_value(m.group(1)))
        found = _does_answer(store, name)
        if found:
            return "%s." % found.rstrip(".")
        if _mentions(store, name):
            return None
        return ("I don't know what %s does yet — you haven't "
                "told me." % name)
    # "What does Iris play?" / "What does Sana grow?" (forget
    # fix, 2026-11-12): the verb itself names the fact. The
    # shape mirrors the "do" branch above — a found row answers,
    # a mentioned person falls through to the model, and a
    # stranger gets a plain "I don't know". A forgotten fact
    # still abstains: no live row matches after the wipe, and
    # the person is still mentioned, so this returns None.
    m = _VERB_Q_RE.match(stripped)
    if m:
        name = _strip_relation_word(_clean_value(m.group(1)))
        verb = m.group(2)
        # Only a person-shaped name enters this branch: a
        # document question ("what does the fence quote say?")
        # or a whole clause ("what does Tomas bring when he
        # visits?") falls through to the library / the model.
        if _looks_like_person_name(name):
            found = _verb_answer(store, name, verb)
            if found:
                return "%s." % found.rstrip(".")
            if _mentions(store, name):
                return None
            third = verb + ("es" if verb.endswith(("x", "s", "ch", "sh"))
                            else "s")
            return ("I don't know what %s %s yet — you haven't "
                    "told me." % (name, third))
    m = _WHERE_Q_RE.match(stripped)
    if m:
        thing = _clean_value(m.group(1))
        found = _where_answer(store, thing)
        if found:
            return found
        if _mentions(store, thing):
            return None
        return ("I don't know where your %s is yet — you "
                "haven't told me." % thing)
    m = _WHERE_LIVE_Q_RE.match(stripped)
    if m:
        name = _strip_relation_word(_clean_value(m.group(1)))
        found = _where_answer(store, name)
        if found:
            return found
        if _mentions(store, name):
            return None
        return ("I don't know where %s lives yet — you haven't "
                "told me." % name)
    m = _WHERE_WORK_Q_RE.match(stripped)
    if m:
        name = _clean_value(m.group(1))
        graph = _get_graph()
        if graph is None:
            # Without the graph there is no attribution to
            # trust for "where does X work" — fall through to
            # the model, exactly as before S7.
            return None
        from tools import memory_graph as _mg

        res = _mg.resolve_mention(name, graph)
        if res.get("status") == "resolved":
            rows = _mg.work_rows_for(graph, res["identity"])
            if rows:
                return "%s." % rows[-1].get("text", "").rstrip(".")
            return ("I don't know where %s works yet — you "
                    "haven't told me." % name)
        if res.get("status") == "ambiguous":
            with_work = [c for c in res.get("candidates", [])
                         if _mg.work_rows_for(graph, c)]
            if len(with_work) > 1:
                return _mg.ask_question(res)
            if len(with_work) == 1:
                rows = _mg.work_rows_for(graph, with_work[0])
                return "%s." % rows[-1].get("text", "").rstrip(".")
        return None
    m = _WHATS_IN_Q_RE.match(stripped)
    if m:
        place = _clean_value(m.group(1))
        found = _whats_in_answer(store, place)
        if found:
            return found
        if _mentions(store, place):
            return None
        return ("I don't know what's in the %s yet — you "
                "haven't told me." % place)
    m = _WHAT_HAPPENED_Q_RE.match(stripped)
    if m:
        prep, topic = m.group(1), _clean_value(m.group(2))
        if _mentions(store, topic):
            return None
        return ("I don't know what happened %s the %s yet — you "
                "haven't told me about it." % (prep, topic))
    return None


def learn_turn(store: dict, text: str, speaker: str = "owner",
               date: str | None = None, source: str = "owner turn",
               log: dict | None = None, profile: dict | None = None,
               people: dict | None = None, record_ask: bool = True) -> dict:
    """Store a turn the Helper judges important. Returns
    {"stored": row|None, "importance": int|None, "reason": str}.
    Guest turns, questions, and vague targets are never stored.

    When people is given, a pronoun-subject fact is rewritten
    to the one person named in the same turn first (V15 people
    Fix 4), and a turn with two facts files two rows (Fix 5:
    classify_turns).

    Learning signal 2 — RETURNING TO A TOPIC: when the judge's
    repetition bonus fires (the turn shares >= 2 topic words with
    a live row), those shared topic words also bump up by 1 in the
    profile (clamped to 5 per word). Only owner turns being learned
    reach here, so this is owner-only by construction. A shaped
    row's topic words are used when the row has a topic, so generic
    verbs ('like', 'user') never become learned words.

    Middle-way forget fix (2026-11-12): a fact about a topic the
    owner asked to forget is held back, never quietly re-learned.
    Only that fact is held back — the rest of the turn still
    stores. The result carries "hidden_topic" and "ask_back"
    (plain words, naming the topic, never the forgotten fact)
    so the caller can ask her in the chat reply whether it
    changed. record_ask=False is for the day review: it holds
    the fact back without recording a pending ask, because the
    review never asks anyone in chat."""
    # Fix 4 first: a pronoun-subject fact is rewritten to the
    # one person named in the same turn BEFORE the judge sees
    # it — the old order judged the un-rewritten text first,
    # so a third-person fact about a known person ("Uncle Joe
    # is coming over next Tuesday") was dropped before the
    # rewrite or the people book could ever anchor it
    # (defect C, 2026-11-11). Rewriting can only ADD anchors
    # (a name where a pronoun was), never remove one, so no
    # turn the old order stored is dropped by judging once,
    # after the rewrite.
    if people is not None:
        text = resolve_pronoun_subjects(text, people)
    importance = judge_importance(text, speaker=speaker, store=store,
                                  profile=profile, people=people)
    if importance is None:
        if speaker != "owner":
            reason = "guest turn — never stored"
        elif _is_question(text):
            reason = "question — never stored"
        else:
            reason = "not judged important enough to store"
        return {"stored": None, "importance": None, "reason": reason}
    if profile is not None:
        text_words = set(_tokens(text))
        for row in live_rows(store):
            shared = text_words & set(_tokens(row["text"]))
            if len(shared) >= 2:
                topic_words = _profile_words(row.get("topic") or "")
                bump = [w for w in shared if w in set(topic_words)] \
                    if topic_words else \
                    [w for w in shared if len(w) >= 3]
                _bump_profile_words(profile, bump, "up", 1)
                break
    shaped = classify_turns(text)
    # Middle-way forget fix (2026-11-12): hold back any shaped
    # fact about a forgotten topic. The rest of the turn still
    # stores — one hidden fact must not eat its neighbours.
    blocked: list[dict] = []
    if shaped:
        kept = []
        for one in shaped:
            marker = _marker_for_text(store, one["text"])
            if marker is None:
                kept.append(one)
            else:
                blocked.append(marker)
        shaped = kept
    stored_rows = []
    if shaped:
        for one in shaped:
            row = store_row(store, one["text"], kind=one["kind"],
                            importance=max(importance, one["importance"]),
                            confidence=one["confidence"], source=source,
                            topic=one["topic"], date=date, log=log,
                            raw_clause=text,
                            **{k: v for k, v in one.items()
                               if k in ("identity_field", "relation",
                                        "polarity", "person",
                                        "person_relation", "preferred",
                                        "dispreferred")})
            stored_rows.append(row)
    else:
        if not blocked:
            # classify found nothing to shape — check the raw turn
            # itself before the old fallback stores it whole.
            marker = _marker_for_text(store, text.strip())
            if marker is not None:
                blocked.append(marker)
            else:
                row = store_row(store, text.strip(), kind="semantic",
                                importance=importance, confidence=70,
                                source=source, topic="", date=date, log=log,
                                raw_clause=text)
                stored_rows.append(row)
    # One ask, one pending question: only the first blocked
    # topic is named, and only its marker carries the pending
    # flag. The rest stay forgotten until mentioned again.
    if blocked and record_ask:
        blocked[0]["asked_back_at"] = date or today()
    if not stored_rows:
        topic = blocked[0].get("topic", "") if blocked else ""
        return {"stored": None, "stored_all": [],
                "importance": importance,
                "reason": "hidden topic — asked owner",
                "hidden_topic": topic,
                "ask_back": _ask_back_message(topic)}
    row = stored_rows[0]
    result: dict = {"stored": row, "stored_all": stored_rows,
                    "importance": row["importance"], "reason": "stored"}
    if blocked:
        topic = blocked[0].get("topic", "")
        result["hidden_topic"] = topic
        result["ask_back"] = _ask_back_message(topic)
    return result


_SESSION_LABEL_PATTERNS = (
    re.compile(r"^guest\s+voice(\s+\d+)?$", re.I),
    re.compile(r"^voice\s+([a-z]|\d+)$", re.I),
    re.compile(r"^face\s+([a-z]|\d+)$", re.I),
    re.compile(r"^guest$", re.I),
    re.compile(r"^unknown$", re.I),
)


def is_session_label(name) -> bool:
    """True when ``name`` is shaped like a session-only anonymous
    label, never a told name: 'Guest Voice 1/2/3', 'Voice A/B',
    'Face 1/2', 'guest', 'unknown' — any case, any number. The
    labels die with the session, so filing one as a name would
    put a meaningless label in the forever store and the people
    book. A real told name never matches these shapes ('Voice'
    or 'Face' alone, with nothing after them, are not labels)."""
    text = (name or "").strip()
    if not text:
        return False
    return any(p.match(text) for p in _SESSION_LABEL_PATTERNS)


# Words that can never be a told name in a self-introduction:
# "I'm going to the shop" is not an introduction. (Mirrors
# tools/always_listening.py, which detects introductions for
# the live loop; this module needs the same check for the
# stored turn, and must not import the loop module.)
_GUEST_NOT_A_NAME = frozenset((
    "going", "coming", "doing", "getting", "trying", "looking",
    "working", "thinking", "feeling", "wondering", "asking",
    "leaving", "staying", "having", "being", "just", "not", "so",
    "really", "here", "there", "the", "a", "an", "to", "my",
    "your", "his", "her", "their", "our", "very", "too", "all",
    "out", "up", "off", "on", "in", "at", "for", "with", "and",
    "or", "but", "if", "when", "where", "why", "how", "what",
))

_GUEST_SELF_INTRO_RE = re.compile(
    r"^(?:i'?m|i am|my name is|call me)\s+"
    r"([A-Za-z][A-Za-z'\-\u2019]*(?:\s+[A-Za-z][A-Za-z'\-\u2019]*){0,2})"
    r"\s*[.!?]?$",
    re.I)


def _detect_self_introduction(text):
    """A told name from the speaker themself — "I'm Violet",
    "I am Violet", "my name is Violet", "call me Violet" —
    or None. The name comes back title-cased (voice text has
    no capitals). A sentence that only looks like one ("I'm
    going to the shop") is not an introduction: any word in
    the not-a-name list refuses it."""
    m = _GUEST_SELF_INTRO_RE.match((text or "").strip())
    if not m:
        return None
    words = m.group(1).split()
    if not words or len(words) > 3:
        return None
    if any(w.lower() in _GUEST_NOT_A_NAME for w in words):
        return None
    return " ".join(w[:1].upper() + w[1:] for w in words)


def learn_room_turn(store: dict, text: str, person: str,
                    date: str | None = None, source: str = "room turn",
                    log: dict | None = None,
                    people: dict | None = None,
                    record_ask: bool = True,
                    heard_at: str | None = None) -> dict:
    """Store a turn heard in the room, through the same importance
    pipeline as a chat turn (judge, shape, store) — filed under
    that person's name, so it can be brought back up later by
    asking about them. Returns the same shape as learn_turn.

    Rules, all of them the room-talk memory decision (Nov 13):
    - ``person`` is a told name — from the people book, an
      introduction, or an \"it's me\" binding — never a session
      label (\"Guest Voice 1\" is not a name) and never guessed.
      A speaker with no known name — or only a session label
      for one — is filed as a guest turn instead: the speaker
      is \"a guest\", a random person identified as a guest,
      and the row carries the day and the time they said it
      (``heard_at``, "YYYY-MM-DD HH:MM"). No people-book entry
      is ever made for a guest (Bunny, Nov 13 ~14:36).
    - The owner's own voice does NOT come here — it goes through
      learn_turn with speaker=\"owner\", exactly like a chat turn.
    - The turn is rewritten first-person to third-person
      (first_person_to_name), so the stored fact reads on its own
      later with no \"I\" left for a later reader to mistake for
      the owner. A self-introduction (\"I'm Violet\") is refused
      here — the name is filed in the people book, not as a fact.
    - Questions, vague-only turns, and facts about a forgotten
      topic are held back exactly as learn_turn holds them back.
    - No profile bump: the learned-words profile is the owner's,
      never a guest's."""
    person = (person or "").strip()
    guest = False
    if (not person or is_session_label(person)
            or person.lower() == "a guest"):
        # No known name — or only a session label for one, or the
        # literal guest marker itself: the turn is still
        # remembered, as a guest turn. The speaker is "a guest",
        # never the label and never a guessed name.
        person = "a guest"
        guest = True
    if guest and not heard_at:
        heard_at = heard_at_now(date)
    plain = (text or "").strip().rstrip(".!?").strip().lower()
    if plain in ("i'm %s" % person.lower(),
                 "i am %s" % person.lower(),
                 "my name is %s" % person.lower(),
                 "call me %s" % person.lower()):
        if guest:
            return {"stored": None, "importance": None,
                    "reason": "self-introduction — not a fact"}
        return {"stored": None, "importance": None,
                "reason": "self-introduction — the name is filed, "
                          "not a fact"}
    introduced = _detect_self_introduction(text)
    if introduced is not None and introduced.lower() != person.lower():
        # A self-introduction naming someone ELSE than the filed
        # person — an unnamed speaker saying "I'm Violet", or a
        # named guest giving a different name. The check above
        # only caught "I'm <person>" for the person the turn was
        # already filed under, so "I'm Violet" from a guest
        # slipped through as "a guest is Violet": a name claim
        # stored as a fact about a guest, and the name never
        # filed. File the told name in the people book instead
        # — never a fact, never a guessed name.
        if people is not None and not is_session_label(introduced):
            try:
                remember_person(people, introduced,
                                speaker_role="named other")
            except Exception:
                pass
        if guest:
            return {"stored": None, "importance": None,
                    "reason": "self-introduction — not a fact"}
        return {"stored": None, "importance": None,
                "reason": "self-introduction — the name is filed, "
                          "not a fact"}
    rewritten = first_person_to_name(text, person)
    importance = judge_importance(rewritten, speaker="owner",
                                  store=store, profile=None,
                                  people=people, guest=guest)
    if importance is None:
        if _is_question(rewritten):
            reason = "question — never stored"
        else:
            reason = "not judged important enough to store"
        return {"stored": None, "importance": None, "reason": reason}
    shaped = classify_turns(rewritten)
    blocked: list[dict] = []
    if shaped:
        kept = []
        for one in shaped:
            marker = _marker_for_text(store, one["text"])
            if marker is None:
                kept.append(one)
            else:
                blocked.append(marker)
        shaped = kept
    stored_rows = []
    if shaped:
        for one in shaped:
            extras = {k: v for k, v in one.items()
                      if k in ("identity_field", "relation",
                               "polarity", "person")}
            # The fact is about the person the classifier found,
            # when it found one; otherwise it is about the
            # speaker themself.
            if not extras.get("person"):
                extras["person"] = person
            if guest and heard_at:
                extras["heard_at"] = heard_at
            row = store_row(store, one["text"], kind=one["kind"],
                            importance=max(importance, one["importance"]),
                            confidence=one["confidence"], source=source,
                            topic=one["topic"], date=date, log=log,
                            raw_clause=text, **extras)
            stored_rows.append(row)
    else:
        if not blocked:
            marker = _marker_for_text(store, rewritten.strip())
            if marker is not None:
                blocked.append(marker)
            else:
                kwargs = {"person": person}
                if guest and heard_at:
                    kwargs["heard_at"] = heard_at
                row = store_row(store, rewritten.strip(), kind="semantic",
                                importance=importance, confidence=70,
                                source=source, topic="", date=date, log=log,
                                raw_clause=text, **kwargs)
                stored_rows.append(row)
    if blocked and record_ask:
        blocked[0]["asked_back_at"] = date or today()
    if not stored_rows:
        topic = blocked[0].get("topic", "") if blocked else ""
        return {"stored": None, "stored_all": [],
                "importance": importance,
                "reason": "hidden topic — asked owner",
                "hidden_topic": topic,
                "ask_back": _ask_back_message(topic)}
    row = stored_rows[0]
    result: dict = {"stored": row, "stored_all": stored_rows,
                    "importance": row["importance"], "reason": "stored"}
    if blocked:
        topic = blocked[0].get("topic", "")
        result["hidden_topic"] = topic
        result["ask_back"] = _ask_back_message(topic)
    return result


def _ask_back_message(topic: str) -> str:
    """The ask-back for a held-back re-learn: plain words, names
    the topic so she knows what is being asked about — never
    the forgotten fact itself."""
    topic = (topic or "that").strip()
    return ("You told me to forget about %s — did that change, "
            "or should I still leave it alone?" % topic)


# ---------------------------------------------------------------------------
# Merge / split / hide / unhide
# ---------------------------------------------------------------------------


def merge_rows(store: dict, winner_id: int, loser_id: int,
               reason: str = "duplicate", date: str | None = None,
               raw_clause: str = "", log: dict | None = None) -> dict | None:
    """User- or downtime-triggered merge. Loser -> cold, kept forever,
    linked to the winner. Winner gains a confirmation. Never a delete."""
    date = date or today()
    winner = get_row(store, winner_id)
    loser = get_row(store, loser_id)
    if winner is None or loser is None or winner_id == loser_id:
        return None
    # Negation check: like vs dislike must NEVER merge.
    if (winner.get("polarity") and loser.get("polarity")
            and winner["polarity"] != loser["polarity"]):
        return None
    loser["status"] = "merged"
    loser["tier"] = "cold"
    loser["merged_into"] = winner_id
    winner["confirmations"] = winner.get("confirmations", 0) + 1
    if loser_id not in winner.get("merged_from", []):
        winner["merged_from"].append(loser_id)
    _log(log, raw_clause=raw_clause, action="merge",
         target=loser["text"], reason=reason, date=date,
         old_text=loser["text"], target_row_id=loser_id,
         new_row_id=winner_id)
    return winner


def split_rows(store: dict, merged_id: int, date: str | None = None,
               raw_clause: str = "", log: dict | None = None) -> dict | None:
    """Un-merge: a merged row returns to live. The winner stays live
    too — two live rows again, as the owner says they should be."""
    date = date or today()
    row = get_row(store, merged_id)
    if row is None or row["status"] != "merged":
        return None
    winner = get_row(store, row["merged_into"]) if row.get("merged_into") else None
    row["status"] = "live"
    row["tier"] = "warm"
    row["merged_into"] = None
    if winner is not None and merged_id in winner.get("merged_from", []):
        winner["merged_from"].remove(merged_id)
    _log(log, raw_clause=raw_clause, action="restore",
         target=row["text"], reason="restored", date=date,
         old_text=row["text"], target_row_id=merged_id)
    return row


def supersede_row(store: dict, row_id: int, reason: str = "changed",
                  date: str | None = None, raw_clause: str = "",
                  new_row_id: int | None = None,
                  log: dict | None = None) -> dict | None:
    """Mark a live row superseded — the Mem0 UPDATE/DELETE
    step, and the Zep bi-temporal idea in one column: the old
    row is invalidated (status "superseded", valid_to set),
    never rewritten and never deleted, so "what did I used to
    think?" stays answerable. Returns the row, or None when
    there is no live row with that id. Never raises."""
    try:
        row = get_row(store, row_id)
        if row is None or row["status"] != "live":
            return None
        _supersede(store, row, reason=reason, date=date,
                   new_row_id=new_row_id, raw_clause=raw_clause,
                   log=log)
        return row
    except Exception:
        return None


def hide_row(store: dict, row_id: int, reason: str = "forgotten",
             date: str | None = None, raw_clause: str = "",
             log: dict | None = None) -> dict | None:
    row = get_row(store, row_id)
    if row is None or row["status"] != "live":
        return None
    _hide(store, row, reason=reason, date=date, raw_clause=raw_clause, log=log)
    return row


def unhide_row(store: dict, row_id: int, date: str | None = None,
               raw_clause: str = "", log: dict | None = None) -> dict | None:
    """A hidden row returns to live. hidden_at is cleared; the log
    keeps the history that it was hidden once and restored."""
    date = date or today()
    row = get_row(store, row_id)
    if row is None or row["status"] != "hidden":
        return None
    row["status"] = "live"
    row["tier"] = "warm"
    row["hidden_at"] = None
    _log(log, raw_clause=raw_clause, action="unhide", target=row["text"],
         reason="restored", date=date, old_text=row["text"],
         target_row_id=row_id)
    return row


def rollup_rows(store: dict, row_ids: list[int], summary_text: str,
                date: str | None = None, log: dict | None = None,
                raw_clause: str = "rollup") -> dict:
    """Roll old rows up into a summary row. Old rows -> cold, kept.
    The summary is a NEW row pointing at its sources, never a
    replacement that erases them."""
    date = date or today()
    summary = _new_row(store, kind="semantic", text=summary_text,
                       importance=60, confidence=70,
                       source="rollup", topic="", date=date)
    for row_id in row_ids:
        row = get_row(store, row_id)
        if row is not None and row["status"] == "live":
            row["status"] = "rolled_up"
            row["tier"] = "cold"
            row["valid_to"] = date
            _log(log, raw_clause=raw_clause, action="supersede",
                 target=row["text"], reason="duplicate", date=date,
                 old_text=row["text"], target_row_id=row_id,
                 new_row_id=summary["id"])
    return summary


def write_project_digest(store: dict, slug: str, texts: list[str],
                         date: str | None = None) -> dict | None:
    """One dense row for a project's day: the owner's own turns about
    that project, verbatim and truncated, under topic
    "project:<slug>". Retrieval scores it high because it holds all
    of the project's keywords together — one row stands for the whole
    day's work on that project instead of scattered rows. Idempotent:
    a digest for the same project and day is written once; a second
    call returns None and writes nothing."""
    date = date or today()
    slug = (slug or "").strip()
    if not slug:
        return None
    topic = "project:%s" % slug
    for row in store.get("rows", []):
        if (row.get("status") == "live" and row.get("topic") == topic
                and row.get("source") == "project digest"
                and row.get("created") == date):
            return None
    lines = []
    for text in texts or []:
        text = " ".join(str(text).split())
        if len(text) > 300:
            text = text[:297] + "..."
        if text:
            lines.append("- " + text)
    if not lines:
        return None
    digest_text = "Project %s — %s:\n%s" % (slug, date, "\n".join(lines))
    return _new_row(store, kind="semantic", text=digest_text,
                    importance=85, confidence=90,
                    source="project digest", topic=topic, date=date)


def hidden_topic_markers(store: dict) -> list[dict]:
    return [r for r in store["rows"]
            if isinstance(r, dict)
            and r.get("is_hidden_topic_marker")
            and r.get("status") == "live"]


def _marker_for_text(store: dict, text: str) -> dict | None:
    """The live hidden-topic marker whose topic shares a word
    with this text, or None. The one match rule for hidden
    topics — token overlap, stemmed, stopwords dropped — so
    learning, retrieval and the day review all agree on what
    counts as "about" a forgotten topic."""
    text_words = set(_tokens(text))
    for marker in hidden_topic_markers(store):
        if text_words & set(_tokens(marker["topic"])):
            return marker
    return None


def is_topic_hidden(store: dict, topic: str) -> bool:
    return _marker_for_text(store, topic) is not None


def _add_hidden_topic_marker(store: dict, topic: str, date: str | None,
                             log: dict | None, raw_clause: str) -> dict:
    date = date or today()
    # One live marker per topic (2026-11-12): asking to forget the
    # same topic twice does not stack markers — the existing one
    # is returned, so a pending ask is unambiguous.
    for existing in hidden_topic_markers(store):
        if _norm(existing.get("topic", "")) == _norm(topic):
            return existing
    marker = _new_row(store, kind="semantic",
                      text=f"Hidden topic: {topic}", importance=90,
                      confidence=100, source="owner instruction",
                      topic=topic, date=date,
                      is_hidden_topic_marker=True)
    _log(log, raw_clause=raw_clause, action="hide", target=marker["text"],
         reason="forgotten", date=date, old_text=None,
         target_row_id=marker["id"])
    return marker


# ---------------------------------------------------------------------------
# Contradiction scan (downtime safety net)
# ---------------------------------------------------------------------------

COLOUR_WORDS = frozenset(
    "red blue green yellow orange purple pink brown black white "
    "grey gray gold silver beige cream maroon navy teal turquoise "
    "lavender violet indigo magenta cyan coral peach olive lime "
    "aqua".split()
)


def _plain_fact_triple(text):
    """A live row as (subject, attribute, value), or None.
    Location ("Nadia lives on Maple Street" -> ("nadia",
    "location", "maple street")), day ("Book club is Thursday"
    -> ("book club", "day", "thursday"); "The garden party is
    on Saturday" -> ("garden party", "day", "saturday")),
    colour ("The shed is red" -> ("shed", "colour", "red")).
    Only the shapes the scan can prove — a row whose place is
    a time word is a day, never a location."""
    parsed = _parse_location_row(text or "")
    if parsed is not None:
        thing, place = parsed
        return (_norm_thing(thing), "location", _norm_thing(place))
    m = re.match(
        r"^(?:my |the )?(.+?)\s+is\s+(?:on\s+)?"
        r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
        r"\.?$", (text or "").strip(), re.I)
    if m:
        return (_norm_thing(m.group(1)), "day", m.group(2).lower())
    m = re.match(
        r"^(?:my |the )?(.+?)\s+is\s+(\w+)\.?$",
        (text or "").strip(), re.I)
    if m and m.group(2).lower() in COLOUR_WORDS:
        return (_norm_thing(m.group(1)), "colour", m.group(2).lower())
    return None


def _compatible_value(a, b):
    """Two values for the same (subject, attribute) that can
    both be true: one contains the other ("Maple Street" and
    "the blue house on Maple Street"; "red" and "dark red").
    Anything else with two different values is a conflict."""
    na, nb = _norm(a), _norm(b)
    if na == nb:
        return True
    return na in nb or nb in na


def contradiction_scan(store: dict, date: str | None = None,
                       log: dict | None = None) -> dict:
    """Deterministic end-of-day pass. Finds live pairs that cannot
    both be current truth and supersedes the older one (reason
    'contradiction'). Never deletes, never asks a question in chat —
    the caller surfaces the changes as a system note."""
    date = date or today()
    found = 0
    notes: list[str] = []
    live = live_rows(store)
    # Identity singletons left over from before the rule existed.
    for field in ("gender", "sexuality", "name"):
        group = [r for r in live if r.get("identity_field") == field]
        group.sort(key=lambda r: (r.get("created") or "", r.get("id") or 0))
        for old in group[:-1]:
            _supersede(store, old, reason="contradiction", date=date,
                       new_row_id=group[-1].get("id"),
                       raw_clause="downtime contradiction scan", log=log)
            found += 1
            notes.append(f"Kept the newer {field} row; marked the older one past.")
    # One live relationship row per relation.
    relations: dict[str, list[dict]] = {}
    for row in live:
        if row.get("relation"):
            relations.setdefault(row["relation"], []).append(row)
    for relation, group in relations.items():
        group.sort(key=lambda r: (r.get("created") or "", r.get("id") or 0))
        for old in group[:-1]:
            _supersede(store, old, reason="contradiction", date=date,
                       new_row_id=group[-1].get("id"),
                       raw_clause="downtime contradiction scan", log=log)
            found += 1
            notes.append(f"Kept the newer {relation} row; marked the older one past.")
    # Like + dislike for the same value: newer wins.
    live = live_rows(store)
    by_topic: dict[str, list[dict]] = {}
    for row in live:
        if row.get("polarity") and row.get("topic"):
            by_topic.setdefault(_norm(row["topic"]), []).append(row)
    for topic, group in by_topic.items():
        polarities = {r["polarity"] for r in group}
        if len(polarities) > 1:
            group.sort(key=lambda r: (r.get("created") or "", r.get("id") or 0))
            for old in group[:-1]:
                _supersede(store, old, reason="contradiction", date=date,
                           new_row_id=group[-1].get("id"),
                           raw_clause="downtime contradiction scan", log=log)
                found += 1
                notes.append(f"Kept the newer row about {group[-1]['topic']}; "
                             "marked the older opposite one past.")
    # Plain conflicting facts (V28, understanding): two live
    # rows that give the same thing the same attribute with two
    # different values — "The shed is red" vs "The shed is
    # blue", "Nadia lives on Maple Street" vs "Nadia lives on
    # Cedar Road". The scan used to cover identity, relations,
    # and like/dislike only; a plain conflict was never
    # surfaced (research note #39 §2.9). The newest row wins;
    # an older row whose value is COMPATIBLE with the newest
    # (one contains the other — a house on a street) stays
    # live, because both can be true.
    live = live_rows(store)
    by_fact: dict[tuple, list[tuple]] = {}
    for row in live:
        triple = _plain_fact_triple(row.get("text") or "")
        if triple is None:
            continue
        by_fact.setdefault((triple[0], triple[1]), []).append(
            (triple[2], row))
    for (subject, attribute), group in by_fact.items():
        group.sort(key=lambda pair: (pair[1]["created"], pair[1]["id"]))
        newest_value, newest_row = group[-1]
        for value, old in group[:-1]:
            if _compatible_value(value, newest_value):
                continue
            _supersede(store, old, reason="contradiction", date=date,
                       new_row_id=newest_row["id"],
                       raw_clause="downtime contradiction scan", log=log)
            found += 1
            notes.append(
                f"Kept the newer {attribute} for {subject}; "
                "marked the older one past.")
    return {"contradictions_found": found, "notes": notes}


# ---------------------------------------------------------------------------
# Two-stage contradiction check (Stage 3 S3-8, memory-time graph half)
# ---------------------------------------------------------------------------
# The deterministic scan above only catches what code can
# prove (same identity field, same relation, opposite
# polarity). Two live rows can contradict each other in
# words code cannot prove — "I like tea" vs "I hate tea"
# is caught, but "I moved to Leeds" vs "I live in York"
# is not. The two-stage check is the second pass:
#
#   Stage 1 — loose pre-filter: the pair's similarity must
#   reach TWO_STAGE_PREFILTER (0.35). With an embedder it is
#   cosine similarity; without one it is token Jaccard at
#   the same threshold — the same number, a cheaper measure,
#   said so in the result. Below the threshold the pair is
#   not a contradiction candidate at all, and no model call
#   is ever spent on it.
#   Stage 2 — one small yes/no call: "does B supersede or
#   contradict A?" The judge is supplied by the caller (the
#   small model in production, a stub in tests). Without a
#   judge the check cannot confirm anything, so it defaults
#   False — never supersedes on a guess.
#
# Default False on failure or timeout, always: a judge that
# raises, times out, or answers anything but a plain True /
# False is a "no". The check is REPORT-ONLY by default —
# two_stage_scan returns the confirmed pairs and supersedes
# nothing unless apply=True is passed explicitly.

TWO_STAGE_PREFILTER = 0.35


def _pair_similarity(text_a, text_b, embedder=None):
    """Stage-1 similarity for two row texts: cosine over the
    embedder's vectors when one is given, token Jaccard
    otherwise. Returns (similarity, measure). A failed
    embedder falls back to Jaccard instead of failing the
    check — the measure says which one ran."""
    if embedder is not None:
        try:
            vec_a = embedder(text_a)
            vec_b = embedder(text_b)
            if not _usable_vector(vec_a) or not _usable_vector(vec_b):
                raise ValueError(
                    "the embedder returned no usable vector")
            return _cosine(vec_a, vec_b), "embedding"
        except Exception:
            pass
    return _jaccard(_tokens(text_a), _tokens(text_b)), "jaccard"


def two_stage_check(store: dict, row_a: dict, row_b: dict,
                    embedder=None, judge=None) -> dict:
    """Does row B supersede or contradict row A? Two stages,
    default False. Returns {"supersedes", "stage", "similarity",
    "measure", "reason"}. ``judge(a_text, b_text)`` is the one
    small yes/no call — True means B supersedes/contradicts
    A. Never raises, never supersedes on its own: the caller
    decides what to do with a confirmed pair."""
    try:
        text_a = (row_a or {}).get("text") or ""
        text_b = (row_b or {}).get("text") or ""
        if not text_a.strip() or not text_b.strip():
            return {"supersedes": False, "stage": "prefilter",
                    "similarity": 0.0, "measure": "none",
                    "reason": "One of the rows has no text to "
                              "compare."}
        if (row_a or {}).get("id") == (row_b or {}).get("id"):
            return {"supersedes": False, "stage": "prefilter",
                    "similarity": 1.0, "measure": "none",
                    "reason": "A row cannot contradict itself."}
        sim, measure = _pair_similarity(text_a, text_b, embedder)
        if sim < TWO_STAGE_PREFILTER:
            return {"supersedes": False, "stage": "prefilter",
                    "similarity": round(sim, 3), "measure": measure,
                    "reason": "Too unlike to be a contradiction "
                              "candidate (similarity %.2f, below "
                              "%.2f) — no model call was spent."
                              % (sim, TWO_STAGE_PREFILTER)}
        if judge is None:
            return {"supersedes": False, "stage": "judged",
                    "similarity": round(sim, 3), "measure": measure,
                    "reason": "Similar enough to check, but no "
                              "judge was given — defaulting to no, "
                              "never superseding on a guess."}
        try:
            verdict = judge(text_a, text_b)
        except Exception as e:
            return {"supersedes": False, "stage": "judged",
                    "similarity": round(sim, 3), "measure": measure,
                    "reason": "The judge failed (%s) — defaulting "
                              "to no." % e.__class__.__name__}
        if isinstance(verdict, dict):
            verdict = verdict.get("supersedes")
        if verdict is True:
            return {"supersedes": True, "stage": "judged",
                    "similarity": round(sim, 3), "measure": measure,
                    "reason": "The judge said B supersedes or "
                              "contradicts A."}
        if verdict is False:
            return {"supersedes": False, "stage": "judged",
                    "similarity": round(sim, 3), "measure": measure,
                    "reason": "The judge said B does not supersede "
                              "or contradict A."}
        return {"supersedes": False, "stage": "judged",
                "similarity": round(sim, 3), "measure": measure,
                "reason": "The judge answered something that was "
                          "not a plain yes or no — defaulting to no."}
    except Exception as e:
        return {"supersedes": False, "stage": "failed",
                "similarity": 0.0, "measure": "none",
                "reason": "The check failed (%s) — defaulting to "
                          "no." % e.__class__.__name__}


def two_stage_scan(store: dict, embedder=None, judge=None,
                   date: str | None = None, apply: bool = False,
                   max_pairs: int = 200) -> dict:
    """Run the two-stage check over candidate live pairs.
    Candidates are live pairs sharing at least one content
    token, in row order, capped at ``max_pairs``. Report-only
    unless apply=True — with apply, a confirmed pair
    supersedes the older row (reason 'contradiction', the
    same reason the deterministic scan uses) and the old row
    stays visible as superseded history, never deleted.
    Returns {"checked", "confirmed", "defaulted_false",
    "superseded"}. Never raises."""
    date = date or today()
    out = {"checked": 0, "confirmed": [], "defaulted_false": 0,
           "superseded": []}
    try:
        live = live_rows(store)
        pairs = []
        for i, row_a in enumerate(live):
            words_a = set(_tokens(row_a.get("text") or ""))
            if not words_a:
                continue
            for row_b in live[i + 1:]:
                if set(_tokens(row_b.get("text") or "")) & words_a:
                    pairs.append((row_a, row_b))
                    if len(pairs) >= max_pairs:
                        break
            if len(pairs) >= max_pairs:
                break
        for row_a, row_b in pairs:
            result = two_stage_check(store, row_a, row_b,
                                     embedder=embedder, judge=judge)
            out["checked"] += 1
            if result.get("supersedes"):
                pair = (row_a.get("id"), row_b.get("id"))
                out["confirmed"].append(pair)
                if apply:
                    older, newer = sorted(
                        (row_a, row_b),
                        key=lambda r: (r.get("created") or "",
                                       r.get("id") or 0))
                    _supersede(store, older,
                               reason="contradiction", date=date,
                               new_row_id=newer.get("id"),
                               raw_clause="two-stage contradiction "
                                          "check",
                               log=None)
                    out["superseded"].append(pair)
            else:
                out["defaulted_false"] += 1
        return out
    except Exception:
        return out


# ---------------------------------------------------------------------------
# Correction parser
# ---------------------------------------------------------------------------
# Order (design §3.2): (1) explicit forget/hide first, (2) change
# markers, (3) wrongness markers. Plain new facts fall through to
# the normal extractors — the singleton rules do the superseding
# there. Questions never correct. Non-owner turns never correct.
# Bare-pronoun targets match NOTHING and change NOTHING.

_CLAUSE_STARTERS = (
    "i don't", "i dont", "i do not", "my ", "forget ", "remember ",
    "don't ", "dont ", "stop ", "call me", "i changed", "i go by",
    "i want", "i got", "i used to", "i never", "that's wrong",
    "thats wrong", "you remembered", "we broke", "i'm single",
    "im single", "those are", "that's the same", "thats the same",
    "cancel ", "bring back", "unforget", "her name", "his name",
    "their name",
)


def _split_clauses(text: str) -> list[str]:
    parts = re.split(r"[.!?]+\s+|\n+", text.strip())
    clauses: list[str] = []
    for part in parts:
        sub = re.split(r"\s+and\s+(?=(?:%s))" % "|".join(
            re.escape(s) for s in _CLAUSE_STARTERS), part, flags=re.I)
        clauses.extend(s.strip() for s in sub if s.strip())
    return clauses


def _correction(action: str, raw_clause: str, reason: str = "changed",
                target_kind: str | None = None,
                target_value: str | None = None,
                target_relation: str | None = None,
                new_value: str | None = None,
                new_text: str | None = None,
                new_kind: str = "semantic",
                new_topic: str | None = None,
                new_importance: int = 60,
                new_confidence: int = 90,
                new_extras: dict | None = None,
                extra: dict | None = None) -> dict:
    out = {
        "action": action, "reason": reason, "raw_clause": raw_clause,
        "target_kind": target_kind, "target_value": target_value,
        "target_relation": target_relation, "new_value": new_value,
        "new_text": new_text, "new_kind": new_kind,
        "new_topic": new_topic, "new_importance": new_importance,
        "new_confidence": new_confidence,
        "new_extras": new_extras or {},
    }
    if extra:
        out.update(extra)
    return out


_REL_WORDS = ("girlfriend", "boyfriend", "partner", "wife", "husband",
              "best friend", "friend")
_ROMANTIC = ("girlfriend", "boyfriend", "partner", "wife", "husband")

# The reason recorded when the owner says something stopped
# mattering (Stage 3 S3-2, Q66). It is the reason string on the
# supersede log entries, so the change of mind is findable.
STOPPED_MATTERING_REASON = "owner said it stopped mattering"


def _parse_clause(clause: str, last_cited_ids: list[int] | None) -> dict:
    """Parse ONE clause. Returns a Correction dict; action 'none'
    means 'not a correction' (or a refused/vague one — see flags)."""
    # Real turns end with ".", "!" or "?" — the $-anchored patterns
    # below need the sentence end, not the punctuation. (Without
    # this, "I don't like X anymore." silently matched nothing
    # while the same words without the period corrected fine.)
    # The full-turn question guard already ran in
    # parse_correction(), so stripping here cannot turn a question
    # into a correction.
    stripped = re.sub(r"[.!?]+$", "", clause.strip())
    low = stripped.lower()
    raw = stripped

    # --- (0) Bare pronouns / total wipe refusal -----------------------
    if re.fullmatch(r"(forget it|forget that|never mind|nevermind|"
                    r"drop it|forget about it)\.?", low):
        return _correction("none", raw, extra={"vague": True})
    if re.fullmatch(r"(forget everything|forget all of it|erase "
                    r"everything|wipe my memory)\.?", low):
        return _correction("none", raw, extra={"refused_wipe_all": True})

    # --- (0b) Importance markers --------------------------------------
    # Explicit "that's important" / "I don't care about that".
    # Owner-only by construction: correct() rejects guests and
    # questions before parsing. Placed AFTER the wipe-all refusal
    # and BEFORE forget/hide, so "remember this, it's important"
    # is a mark, not an unhide. "That"/"this" resolves through the
    # last-cited ids; a named topic resolves through _targets_for
    # (same ambiguity rule: an ambiguous name matches NOTHING).
    # A mark with no resolvable target still parses — apply returns
    # nothing_found and nothing changes, never a guess.
    if re.fullmatch(r"(?:that|this)(?:\s+is|’s|'s)\s+"
                    r"(?:really |very )?important", low):
        return _correction("mark_important", raw, reason="important",
                           target_kind="cited",
                           extra={"cited_ids": list(last_cited_ids or [])})
    if re.fullmatch(r"(?:that|this)(?:\s+is|’s|'s)\s+not important", low) \
            or re.fullmatch(r"(?:that|this)\s+(?:doesn'?t|does not) matter",
                            low):
        return _correction("mark_unimportant", raw, reason="not important",
                           target_kind="cited",
                           extra={"cited_ids": list(last_cited_ids or [])})
    m = re.match(r"remember (?:this|that),? (?:it'?s|it is) "
                 r"(?:really |very )?important$", low)
    if m:
        return _correction("mark_important", raw, reason="important",
                           target_kind="cited",
                           extra={"cited_ids": list(last_cited_ids or [])})
    m = re.match(r"remember (.+?),? (?:it'?s|it is) "
                 r"(?:really |very )?important$", low)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return _correction("mark_important", raw, reason="important",
                               target_kind="topic", target_value=value)
    m = re.match(r"(.+?)(?:\s+is|’s|'s)\s+(?:really |very )?important$", low)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            if value in ("that", "this", "it"):
                return _correction(
                    "mark_important", raw, reason="important",
                    target_kind="cited",
                    extra={"cited_ids": list(last_cited_ids or [])})
            return _correction("mark_important", raw, reason="important",
                               target_kind="topic", target_value=value)
    # --- (0b-i) "Stopped mattering" (Stage 3 S3-2, Q66, decided
    # 2026-11-12): "I don't care about X anymore" / "X doesn't
    # matter anymore" is an OWNER-STATED correction, never a
    # time-based demotion — memories never fade by age (no-fade
    # rule). It supersedes the live rows about X with a reason
    # and stores a new "used to matter, now doesn't" row, so the
    # change of mind stays visible in history. It must run BEFORE
    # the plain "I don't care about X" mark_unimportant patterns
    # below: without "anymore" it is only a down-weight, with it
    # it is a supersede. A bare "that doesn't matter anymore"
    # resolves through the last-cited ids, like the other marks.
    m = re.match(r"i don'?t care about (.+?) anymore$", low)
    if m:
        value = _clean_value(m.group(1))
        if value in ("that", "this", "it"):
            return _correction(
                "stopped_mattering", raw,
                reason=STOPPED_MATTERING_REASON,
                target_kind="cited",
                extra={"cited_ids": list(last_cited_ids or [])})
        if value and not _is_vague_value(value):
            return _correction(
                "stopped_mattering", raw,
                reason=STOPPED_MATTERING_REASON,
                target_kind="topic", target_value=value)
    m = re.match(r"(.+?) (?:doesn'?t|does not) matter anymore$", low)
    if m:
        value = _clean_value(m.group(1))
        if value in ("that", "this", "it"):
            return _correction(
                "stopped_mattering", raw,
                reason=STOPPED_MATTERING_REASON,
                target_kind="cited",
                extra={"cited_ids": list(last_cited_ids or [])})
        if value and not _is_vague_value(value):
            return _correction(
                "stopped_mattering", raw,
                reason=STOPPED_MATTERING_REASON,
                target_kind="topic", target_value=value)
    m = re.match(r"(.+?)(?:\s+is|’s|'s)\s+not important anymore$", low)
    if m:
        value = _clean_value(m.group(1))
        if value in ("that", "this", "it"):
            return _correction(
                "stopped_mattering", raw,
                reason=STOPPED_MATTERING_REASON,
                target_kind="cited",
                extra={"cited_ids": list(last_cited_ids or [])})
        if value and not _is_vague_value(value):
            return _correction(
                "stopped_mattering", raw,
                reason=STOPPED_MATTERING_REASON,
                target_kind="topic", target_value=value)
    m = re.match(r"i don'?t care about (.+?)$", low)
    if m:
        value = _clean_value(m.group(1))
        if value in ("that", "this", "it"):
            return _correction("mark_unimportant", raw,
                               reason="not important",
                               target_kind="cited",
                               extra={"cited_ids": list(last_cited_ids or [])})
        if value and not _is_vague_value(value):
            return _correction("mark_unimportant", raw,
                               reason="not important",
                               target_kind="topic", target_value=value)
    m = re.match(r"(.+?) (?:doesn'?t|does not) matter$", low)
    if m:
        value = _clean_value(m.group(1))
        if value in ("that", "this", "it"):
            return _correction("mark_unimportant", raw,
                               reason="not important",
                               target_kind="cited",
                               extra={"cited_ids": list(last_cited_ids or [])})
        if value and not _is_vague_value(value):
            return _correction("mark_unimportant", raw,
                               reason="not important",
                               target_kind="topic", target_value=value)
    m = re.match(r"(.+?)(?:\s+is|’s|'s)\s+not important$", low)
    if m:
        value = _clean_value(m.group(1))
        if value in ("that", "this", "it"):
            return _correction("mark_unimportant", raw,
                               reason="not important",
                               target_kind="cited",
                               extra={"cited_ids": list(last_cited_ids or [])})
        if value and not _is_vague_value(value):
            return _correction("mark_unimportant", raw,
                               reason="not important",
                               target_kind="topic", target_value=value)

    # --- (1) Explicit forget / hide -----------------------------------
    m = re.match(r"(?:forget|erase) everything (?:about|on)\s+(.+)$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if _is_vague_value(value):
            return _correction("none", raw, extra={"vague": True})
        return _correction("topic_wipe", raw, reason="forgotten",
                           target_kind="topic", target_value=value)
    m = re.match(r"(?:forget|erase) all about\s+(.+)$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if _is_vague_value(value):
            return _correction("none", raw, extra={"vague": True})
        return _correction("topic_wipe", raw, reason="forgotten",
                           target_kind="topic", target_value=value)
    m = re.match(
        r"(?:forget|don'?t remember)(?: that)? i (?:like|love|enjoy|told you "
        r"about|mentioned)\s+(.+)$", low)
    if m:
        value = _clean_value(m.group(1))
        if _is_vague_value(value):
            return _correction("none", raw, extra={"vague": True})
        return _correction("hide", raw, reason="forgotten",
                           target_kind="topic", target_value=value)
    # "forget the name Rain" / "do not use the name Rain" /
    # "do not call me Rain": the NAME is the target, not the whole
    # tail. The generic forget pattern below would capture "the
    # name Rain — do not use that name at all" as one topic and
    # match nothing, so the owner was told there was nothing to
    # hide while the row stayed live — and "do not use the name
    # Rain" matched no pattern at all, so it fell through to
    # ordinary learning. The capital is the gate, as elsewhere:
    # a name is one to three capitalised words.
    m = re.match(
        r"(?:forget the name|do not use the name|don'?t use the name|"
        r"do not call me|don'?t call me)\s+"
        r"([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})"
        r"(?:\s*[—\-,].*)?\.?$", raw)
    if m:
        return _correction("hide", raw, reason="forgotten",
                           target_kind="topic",
                           target_value=m.group(1))
    m = re.match(r"(?:forget|don'?t remember)(?: the thing about| my)?\s+(.+)$", raw, re.I)
    if m and ("forget" in low or "remember" in low):
        value = _clean_value(m.group(1))
        # "forget my birthday" / "forget the thing about X"
        if value and not _is_vague_value(value) and value not in ("it", "that"):
            return _correction("hide", raw, reason="forgotten",
                               target_kind="topic", target_value=value)
    m = re.match(
        r"(?:don'?t talk about|don'?t bring up|stop mentioning|"
        r"i don'?t want to hear about)\s+(.+?)(?:\s+anymore)?$", low)
    if m:
        value = _clean_value(m.group(1))
        if _is_vague_value(value):
            return _correction("none", raw, extra={"vague": True})
        return _correction("topic_wipe", raw, reason="forgotten",
                           target_kind="topic", target_value=value)
    m = re.match(
        r"(?:actually,?\s+)?(?:remember|unforget|bring back)(?:\s+what i told "
        r"you about)?\s+(.+?)(?:\s+again)?$", low)
    if m and ("again" in low or low.startswith("unforget")
              or "bring back" in low):
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return _correction("unhide", raw, reason="restored",
                               target_kind="topic", target_value=value)
    m = re.match(r"i want you to remember\s+(.+?)(?:\s+again)?$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return _correction("unhide", raw, reason="restored",
                               target_kind="topic", target_value=value)
    m = re.match(
        r"(?:cancel (?:my )?reminder(?: to)?|i don'?t need (?:that|my) "
        r"reminder(?: to)?|forget my reminder(?: to)?)\s+(.+?)$", low)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return _correction("supersede_only", raw, reason="changed",
                               target_kind="reminder", target_value=value)

    # --- (2) Change markers -------------------------------------------
    m = re.match(r"(.+?)\s+isn'?t my (" + "|".join(_REL_WORDS) +
                 r") anymore$", low)
    if m:
        return _correction("supersede_only", raw, reason="changed",
                           target_kind="relationship",
                           target_value=_clean_value(m.group(1)),
                           target_relation=m.group(2))
    m = re.match(r"(.+?)\s+isn'?t my friend anymore$", raw, re.I)
    if m:
        return _correction("supersede_only", raw, reason="changed",
                           target_kind="relationship",
                           target_value=_clean_value(m.group(1)),
                           target_relation="friend")
    if re.match(r"(?:we'?re not friends anymore|i don'?t talk to "
                r"(.+?) anymore)$", low):
        m2 = re.match(r"i don'?t talk to (.+?) anymore$", raw, re.I)
        value = _clean_value(m2.group(1)) if m2 else None
        return _correction("supersede_only", raw, reason="changed",
                           target_kind="relationship", target_value=value,
                           target_relation="friend",
                           extra={"relation_only": True})
    if re.match(r"(?:i'?m single now|we broke up|i'?m not dating anyone "
                r"anymore|i'?m not seeing anyone anymore)$", low):
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="relationship", target_value=None,
                           target_relation="romantic",
                           new_text="User is single", new_kind="associative",
                           new_topic="", new_importance=90)
    m = re.match(r"i'?m not with (.+?) anymore$", raw, re.I)
    if m:
        return _correction("supersede_only", raw, reason="changed",
                           target_kind="relationship",
                           target_value=_clean_value(m.group(1)))
    m = re.match(r"i don'?t like (.+?) anymore$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if _is_vague_value(value):
            return _correction("none", raw, extra={"vague": True})
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="like", target_value=value,
                           new_text=f"User dislikes: {value}",
                           new_topic=value, new_importance=75,
                           new_extras={"polarity": "dislike"})
    m = re.match(r"i (?:hate|dislike|can'?t stand) (.+?)(?:\s+now)?$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if _is_vague_value(value):
            return _correction("none", raw, extra={"vague": True})
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="like", target_value=value,
                           new_text=f"User dislikes: {value}",
                           new_topic=value, new_importance=75,
                           new_extras={"polarity": "dislike"})
    m = re.match(r"i like (.+?) again$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if not _is_vague_value(value):
            return _correction("supersede_with_new", raw, reason="changed",
                               target_kind="dislike", target_value=value,
                               new_text=f"User likes: {value}",
                               new_topic=value, new_importance=75,
                               new_extras={"polarity": "like"})
    # --- (2b) Someone else's like changes -------------------------
    # "My brother Sam likes swimming now instead of fishing."
    # The first-person shapes above only cover the owner's own
    # likes, so a third person's like-change fell through to
    # ordinary learning: the new like was stored and the old one
    # stayed live next to it forever — the contradiction scan
    # never sees it (two "like" rows are not opposite
    # polarities, and a like-row parses to no plain-fact
    # triple), so nothing would ever resolve the two. The
    # "instead of" / "not" is the signal: an explicit
    # replacement, not an additional like — a person can like
    # many things, so a bare new like never supersedes an old
    # one. Only this shape does. The leading
    # "(?:actually,?\s+)?" mirrors branch (2c): a correction
    # usually starts with it, and without it "Actually, Mara
    # likes coffee now instead of tea" matched nothing.
    m = re.match(
        r"(?:actually,?\s+)?(?:my\s+(?:" + "|".join(_RELATION_WORDS) + r")\s+)?"
        + _PERSON_NAME +
        r"\s+(?:likes|loves)\s+(.+?)\s+(?:now\s+)?(?:instead of|not)\s+(.+?)\.?$",
        raw, re.I)
    if m:
        person = m.group(1)
        # "Actually, my brother ..." captures "my brother" with a
        # lowercase "my" (it follows the opener, so it is not
        # sentence-initial), and the isupper() guard below would
        # reject it — but it is the same person as "My brother ..."
        # without the opener. Capitalize the leading "my " so the
        # two shapes behave identically.
        # "loves" is the same verb as "likes" here — "Mara loves
        # coffee" is stored as a like — so a love-change is a
        # like-change too. (Bug hunt, Dec 5, 2026.)
        if person and person[:3].lower() == "my ":
            person = "My" + person[2:]
        new_value = _clean_value(m.group(2))
        old_value = _clean_value(m.group(3))
        # Not a name: a pronoun ("he likes ..."), or "I" (the
        # owner's own like-change — the first-person shapes own
        # that, and this shape must not steal it).
        if (person and person[0].isupper()
                and _norm(person) not in ("i", "he", "she", "they",
                                          "it", "we", "you")
                and new_value and old_value
                and not _is_vague_value(new_value)
                and not _is_vague_value(old_value)):
            relation = _relation_prefix_for(raw, person)
            extras = {"polarity": "like", "person": person}
            if relation:
                extras["person_relation"] = relation
            return _correction(
                "supersede_with_new", raw, reason="changed",
                target_kind="like", target_value=old_value,
                target_relation=relation,
                new_text=f"{person} likes: {new_value}",
                new_topic=new_value, new_importance=75,
                new_extras=extras,
                extra={"target_person": person})
    m = re.match(r"i used to like (.+)$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if _is_vague_value(value):
            return _correction("none", raw, extra={"vague": True})
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="like", target_value=value,
                           new_text=f"User used to like: {value}",
                           new_topic=value, new_importance=60,
                           new_extras={"is_past": True})
    m = re.match(r"i (?:don'?t (?:listen to|watch)|grew out of) (.+?)(?:\s+anymore)?$", raw, re.I)
    if m:
        value = _clean_value(m.group(2))
        if not _is_vague_value(value):
            return _correction("supersede_with_new", raw, reason="changed",
                               target_kind="like", target_value=value,
                               new_text=f"User used to like: {value}",
                               new_topic=value, new_importance=60,
                               new_extras={"is_past": True})
    m = re.match(r"i liked (.+?) but not anymore$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="like", target_value=value,
                           new_text=f"User used to like: {value}",
                           new_topic=value, new_importance=60,
                           new_extras={"is_past": True})
    m = re.match(r"i don'?t want (.+?) anymore$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if _is_vague_value(value):
            return _correction("none", raw, extra={"vague": True})
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="want", target_value=value,
                           new_text=f"User no longer wants: {value}",
                           new_topic=value, new_importance=60,
                           new_extras={"is_past": True})
    m = re.match(r"i changed my mind about wanting (.+)$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="want", target_value=value,
                           new_text=f"User no longer wants: {value}",
                           new_topic=value, new_importance=60,
                           new_extras={"is_past": True})
    # The leading "(?:actually,?\s+)?" mirrors branch (2c):
    # without it "Actually, I want coffee instead of tea"
    # matched nothing, though the same words without it
    # corrected fine.
    m = re.match(r"(?:actually,?\s+)?i want (.+?) (?:now )?instead of (.+)$", raw, re.I)
    if m:
        new_value = _clean_value(m.group(1))
        old_value = _clean_value(m.group(2))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="want", target_value=old_value,
                           new_value=new_value,
                           new_text=f"User wants: {new_value}",
                           new_topic=new_value, new_importance=75)
    # --- (2d) Someone else's want changes ------------------------
    # "Mara wants coffee instead of tea." The "I want" shape above
    # only covers the owner's own want, so a third person's
    # want-change fell through to ordinary learning: the new want
    # was stored and the old one stayed live next to it. Same
    # shape as branch (2b) for likes — "instead of" / "not" is
    # the signal of an explicit replacement, not an additional
    # want. The leading "(?:actually,?\s+)?" and the "my "
    # normalization mirror (2b): "Actually, my brother wants ..."
    # captures "my brother" lowercase, which the isupper() guard
    # would reject.
    m = re.match(
        r"(?:actually,?\s+)?(?:my\s+(?:" + "|".join(_RELATION_WORDS) + r")\s+)?"
        + _PERSON_NAME +
        r"\s+wants\s+(.+?)\s+(?:now\s+)?(?:instead of|not)\s+(.+?)\.?$",
        raw, re.I)
    if m:
        person = m.group(1)
        if person and person[:3].lower() == "my ":
            person = "My" + person[2:]
        new_value = _clean_value(m.group(2))
        old_value = _clean_value(m.group(3))
        if (person and person[0].isupper()
                and _norm(person) not in ("i", "he", "she", "they",
                                          "it", "we", "you")
                and new_value and old_value
                and not _is_vague_value(new_value)
                and not _is_vague_value(old_value)):
            relation = _relation_prefix_for(raw, person)
            extras = {"person": person}
            if relation:
                extras["person_relation"] = relation
            return _correction(
                "supersede_with_new", raw, reason="changed",
                target_kind="want", target_value=old_value,
                target_relation=relation,
                new_value=new_value,
                new_text=f"{person} wants: {new_value}",
                new_topic=new_value, new_importance=75,
                new_extras=extras,
                extra={"target_person": person})
    # --- (2c) The owner's own like changes -----------------------
    # "I like coffee now instead of tea." / "I like coffee, not
    # tea." / "I love coffee instead of tea." The third-person
    # shape (2b) handles someone else's like-change, and it
    # explicitly refuses "I" — but no first-person shape covered
    # the owner's own like-change, so it fell through to ordinary
    # learning: the new like was stored and the old one stayed
    # live next to it, and retrieval answered the OLD one first.
    # "instead of" / "not" is the signal: an explicit
    # replacement, not an additional like — a person can like
    # many things, so a bare new like ("I like coffee now")
    # never supersedes an old one. Only this shape does. The
    # leading "(?:actually,? )?" is the same optional opener
    # the remember/bring-back branch already carries — a
    # correction usually starts with it. (Adaptation check,
    # scenario 5, Dec 4, 2026: a plan built on tea was never
    # revised to coffee.) "love" is the same as "like" here —
    # "I love coffee" is stored as a like — so a love-change
    # is a like-change too, not a bare new like.
    # (Bug hunt, Dec 5, 2026.)
    m = re.match(
        r"(?:actually,?\s+)?i (?:like|love) (.+?)\s+(?:now\s+)?"
        r"(?:instead of|not)\s+(.+?)\.?$",
        raw, re.I)
    if m:
        new_value = _clean_value(m.group(1))
        old_value = _clean_value(m.group(2))
        if (new_value and old_value
                and not _is_vague_value(new_value)
                and not _is_vague_value(old_value)):
            return _correction("supersede_with_new", raw, reason="changed",
                               target_kind="like", target_value=old_value,
                               new_text=f"User likes: {new_value}",
                               new_topic=new_value, new_importance=75,
                               new_extras={"polarity": "like"})
    m = re.match(r"i (?:finally )?got (?:the |a |an )?(.+?)(?:\s+i wanted)?$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return _correction("supersede_with_new", raw, reason="fulfilled",
                               target_kind="want", target_value=value,
                               new_text=f"Something that happened: {raw}",
                               new_kind="episodic", new_topic=value,
                               new_importance=80)
    m = re.match(r"i don'?t believe in (.+?) anymore$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="belief", target_value=value,
                           new_text=f"User no longer believes: {value}",
                           new_topic=value, new_importance=60,
                           new_extras={"is_past": True})
    m = re.match(r"i used to believe (?:in )?(.+)$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="belief", target_value=value,
                           new_text=f"User no longer believes: {value}",
                           new_topic=value, new_importance=60,
                           new_extras={"is_past": True})
    m = re.match(r"i don'?t support (.+?) anymore$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="belief", target_value=value,
                           new_text=f"User no longer supports: {value}",
                           new_topic=value, new_importance=60,
                           new_extras={"is_past": True})
    m = re.match(r"i changed my mind about (.+)$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if not _is_vague_value(value):
            return _correction("supersede_with_new", raw, reason="changed",
                               target_kind="belief", target_value=value,
                               new_text=f"User no longer believes: {value}",
                               new_topic=value, new_importance=60,
                               new_extras={"is_past": True})
    m = re.match(r"i don'?t identify as (.+?) anymore$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="identity", target_value=value,
                           new_text=f"User no longer identifies as: {value}",
                           new_topic=value, new_importance=80,
                           new_extras={"is_past": True})
    m = re.match(r"i'?m not (.+?) anymore$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return _correction("supersede_with_new", raw, reason="changed",
                               target_kind="identity", target_value=value,
                               new_text=f"User no longer identifies as: {value}",
                               new_topic=value, new_importance=80,
                               new_extras={"is_past": True})
    # Identity / name / relationship stated plainly (singleton rules).
    m = re.match(r"my gender is (.+)$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="identity-gender", target_value=value,
                           new_text=f"User's gender is {value}",
                           new_topic=value, new_importance=95,
                           new_confidence=100,
                           new_extras={"identity_field": "gender"})
    m = re.match(r"my sexuality is (.+)$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="identity-sexuality", target_value=value,
                           new_text=f"User's sexuality is {value}",
                           new_topic=value, new_importance=95,
                           new_confidence=100,
                           new_extras={"identity_field": "sexuality"})
    # Rename Wren itself (V37): the owner telling Wren to call
    # itself something new — "call yourself Nova", "your new
    # name is Nova", "from now on call yourself Nova". Narrow
    # on purpose, like the guard: only these explicit
    # rename-me phrasings fire, whole-turn anchored. "my name
    # is X" is the OWNER's name, never Wren's, and stays below;
    # "call you later" never matches — bare "call you" is not
    # a pattern at all. A vague or implausible value ("call
    # yourself whatever you want") does not fire either: the
    # name check keeps false renames out. Stored as a singleton
    # app-name row ("My name is Nova", identity_field
    # "app-name"), so a later rename supersedes it — never two
    # given names at once. This block sits BEFORE the owner-name
    # pattern so a rename can never be misfiled as the owner's
    # name.
    #
    # Multi-name (V37): a NICKNAME is a second slot, not a
    # rename. "your nickname is Nova" and "call yourself Nova
    # as a nickname" set the nickname slot (identity_field
    # "app-nickname", "My nickname is Nova") — a singleton row
    # of its own, so setting a nickname never removes the given
    # name and changing the nickname replaces only the old
    # nickname. The nickname patterns run FIRST: "call
    # yourself Nova as a nickname" would otherwise match the
    # plain "call yourself X" rename pattern and file the
    # nickname as a given name. Anything ambiguous between
    # rename and nickname defaults to the rename (given name).
    for _rename_re, _kind, _field, _text in (
            (r"(?:from now on,?\s+)?your nickname is\s+(.+?)"
             r"(?:\s+now)?$", "app-nickname", "app-nickname",
             "My nickname is %s"),
            (r"(?:from now on,?\s+)?call yourself\s+(.+?)"
             r"\s+as a nickname(?:\s+now)?$", "app-nickname",
             "app-nickname", "My nickname is %s"),
            (r"(?:from now on,?\s+)?call yourself\s+(.+?)"
             r"(?:\s+now)?$", "app-name", "app-name",
             "My name is %s"),
            (r"(?:from now on,?\s+)?your new name is\s+(.+?)"
             r"(?:\s+now)?$", "app-name", "app-name",
             "My name is %s"),
            (r"your name is\s+(.+?)\s+now$", "app-name", "app-name",
             "My name is %s"),
            (r"change your name to\s+(.+?)(?:\s+now)?$",
             "app-name", "app-name", "My name is %s")):
        m = re.match(_rename_re, raw, re.I)
        if m:
            value = _clean_value(m.group(1))
            # Trailing politeness is not part of the name:
            # "call yourself Nova please" names Nova.
            value = re.sub(r"\s+please$", "", value, flags=re.I).strip()
            if value and not _is_vague_value(value) \
                    and _is_app_name(value):
                return _correction(
                    "supersede_with_new", raw, reason="changed",
                    target_kind=_kind, target_value=value,
                    new_text=_text % value,
                    new_topic=value, new_importance=95,
                    new_confidence=100,
                    new_extras={"identity_field": _field})
            break
    m = re.match(r"(?:my name is|call me|i go by|i changed my name to)\s+(.+?)(?:\s+now)?$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        if value and not _is_vague_value(value):
            return _correction("supersede_with_new", raw, reason="changed",
                               target_kind="identity-name", target_value=value,
                               new_text=f"User's name is {value}",
                               new_topic=value, new_importance=95,
                               new_confidence=100,
                               new_extras={"identity_field": "name"})
    m = re.match(r"my (" + "|".join(_REL_WORDS) + r") is (.+?)(?:\s+now)?$", raw, re.I)
    if m:
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="relationship",
                           target_value=_clean_value(m.group(2)),
                           target_relation=m.group(1),
                           new_text=f"User's {m.group(1)} is {_clean_value(m.group(2))}",
                           new_kind="associative",
                           new_topic=_clean_value(m.group(2)),
                           new_importance=90, new_confidence=95,
                           new_extras={"relation": m.group(1)})
    m = re.match(r"(.+?) is my (" + "|".join(_REL_WORDS) + r")(?:\s+now)?$", raw, re.I)
    if m:
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="relationship",
                           target_value=_clean_value(m.group(1)),
                           target_relation=m.group(2),
                           new_text=f"User's {m.group(2)} is {_clean_value(m.group(1))}",
                           new_kind="associative",
                           new_topic=_clean_value(m.group(1)),
                           new_importance=90, new_confidence=95,
                           new_extras={"relation": m.group(2)})
    m = re.match(r"i'?m with (.+?)(?:\s+now)?$", raw, re.I)
    if m:
        value = _clean_value(m.group(1))
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="relationship", target_value=value,
                           target_relation="partner",
                           new_text=f"User's partner is {value}",
                           new_kind="associative",
                           new_topic=value, new_importance=90,
                           new_confidence=95,
                           new_extras={"relation": "partner"})
    m = re.match(r"(.+?) (?:changed (?:her|his|their) name to|goes by) (.+?)(?:\s+now)?$", raw, re.I)
    if m:
        old, new = _clean_value(m.group(1)), _clean_value(m.group(2))
        if old and new and not _is_vague_value(old) and not _is_vague_value(new):
            return _correction("rename_person", raw, reason="changed",
                               target_kind="relationship", target_value=old,
                               new_value=new)
    # Self-voice (M1).
    m = re.match(r"stop being (\w+)$", raw, re.I)
    if m:
        return _correction("supersede_only", raw, reason="changed",
                           target_kind="self-voice",
                           target_value=f"self-voice: {m.group(1)}")
    if re.match(r"don'?t swear anymore$", raw, re.I):
        return _correction("supersede_only", raw, reason="changed",
                           target_kind="self-voice",
                           target_value="self-voice: swearing")
    if re.match(r"talk normally$", raw, re.I):
        return _correction("supersede_with_new", raw, reason="changed",
                           target_kind="self-voice", target_value="self-voice",
                           new_text="Self-voice: plain, direct",
                           new_topic="plain, direct", new_importance=70)
    if re.match(r"stop talking like that$", raw, re.I):
        return _correction("supersede_only", raw, reason="changed",
                           target_kind="self-voice", target_value="self-voice")
    # Merge / split (I1/I2).
    m = re.match(r"(.+?) and (.+?) are the same thing$", raw, re.I)
    if m:
        return _correction("merge", raw, reason="duplicate",
                           target_kind="topic",
                           target_value=_clean_value(m.group(1)),
                           new_value=_clean_value(m.group(2)))
    m = re.match(r"those are the same$", raw, re.I)
    if m:
        return _correction("merge", raw, reason="duplicate",
                           target_kind="topic", target_value=None,
                           extra={"needs_cited": True})
    if re.match(r"(?:those are different|that'?s not the same( band)?|split those up)$", raw, re.I):
        return _correction("split", raw, reason="restored",
                           target_kind="topic", target_value=None,
                           extra={"needs_cited": True})
    # Event correction (L1): "my car didn't break down, it was my bike".
    m = re.match(r"my (.+?) didn'?t (.+?), (?:it was|it'?s) my (.+)$", raw, re.I)
    if m:
        return _correction("supersede_with_new", raw, reason="wrong",
                           target_kind="event", target_value=m.group(1),
                           new_text=f"Something that happened: my {m.group(3)}",
                           new_kind="episodic", new_topic=m.group(3),
                           new_importance=70)
    m = re.match(r"(.+?) didn'?t happen$", raw, re.I)
    if m:
        return _correction("supersede_only", raw, reason="wrong",
                           target_kind="event",
                           target_value=_clean_value(m.group(1)))

    # --- (3) Wrongness markers ------------------------------------------
    m = re.match(r"(?:that'?s wrong,?\s+)?i never (?:liked|said|told you)(?: that)?\s*(.+)?$", raw, re.I)
    if m:
        value = _clean_value(m.group(1)) if m.group(1) else None
        if value and not _is_vague_value(value):
            return _correction("supersede_only", raw, reason="wrong",
                               target_kind="topic", target_value=value)
        return _correction("none", raw, extra={"vague": True})
    m = re.match(r"that'?s (?:wrong|not right)(?:,?\s+i don'?t like (.+))?$", raw, re.I)
    if m:
        if m.group(1):
            value = _clean_value(m.group(1))
            return _correction("supersede_only", raw, reason="wrong",
                               target_kind="like", target_value=value)
        if last_cited_ids:
            return _correction("supersede_only", raw, reason="wrong",
                               target_kind="cited",
                               extra={"cited_ids": list(last_cited_ids)})
        return _correction("none", raw, extra={"vague": True})
    if re.match(r"(?:you remembered that wrong|you got that wrong|i never said that|i didn'?t say that)$", raw, re.I):
        if last_cited_ids:
            return _correction("supersede_only", raw, reason="wrong",
                               target_kind="cited",
                               extra={"cited_ids": list(last_cited_ids)})
        return _correction("none", raw, extra={"vague": True})
    # Apology correction (V40, friend check Finding 1): "Actually
    # Alex did apologise and paid for the repair." — the owner
    # corrects a live row saying someone never apologised.
    # "actually" is the correction marker: a bare "Alex
    # apologised" is a new fact for ordinary learning, not a
    # correction — only "actually" says the record is wrong.
    # The bridge is apologise/sorry: the new text asserts an
    # apology, the old row asserts none was ever given. The
    # target is resolved in _targets_for (kind "apology"): live
    # rows naming the same person AND carrying a
    # never-apologised claim. No such row → nothing_found, and
    # the turn still stores through ordinary learning (the
    # shared-name anchor in judge_importance). "Alex said sorry"
    # never reaches here: the quote guard in parse_correction
    # refuses any " said " turn before parsing, so the bridge
    # covers apologise/apologize only.
    m = re.match(
        r"actually,?\s+(?-i:" + _PERSON_NAME + r")"
        r"\s+(?:did\s+|has\s+|have\s+|had\s+)?"
        r"apolog[iz]\w*\b",
        raw, re.I)
    if m:
        person = m.group(1)
        if person and person[0].isupper():
            return _correction(
                "supersede_with_new", raw, reason="changed",
                target_kind="apology", target_value=person,
                new_text=raw, new_topic=person, new_importance=75)
    # G2: "X, not Y" with a replacement ("my birthday is actually
    # June 3, not June 30" / "it's The Neon Owls, not The Neon Owlets").
    m = re.match(r"(?:her|his|their) name is actually (.+?), not (.+)$", raw, re.I)
    if m:
        new, old = _clean_value(m.group(1)), _clean_value(m.group(2))
        return _correction("supersede_with_new", raw, reason="wrong",
                           target_kind="relationship", target_value=old,
                           new_value=new,
                           extra={"correct_name_in_place": True})
    m = re.match(r"my birthday is actually (.+?), not (.+)$", raw, re.I)
    if m:
        new, old = _clean_value(m.group(1)), _clean_value(m.group(2))
        return _correction("supersede_with_new", raw, reason="wrong",
                           target_kind="explicit", target_value=old,
                           new_value=new,
                           new_text=f"User's birthday is {new}",
                           new_topic=new, new_importance=90)
    m = re.match(r"(?:it'?s|i live in) (.+?), not (.+)$", raw, re.I)
    if m:
        new, old = _clean_value(m.group(1)), _clean_value(m.group(2))
        return _correction("supersede_with_new", raw, reason="wrong",
                           target_kind="explicit", target_value=old,
                           new_value=new,
                           new_text=new, new_topic=new, new_importance=80)
    return _correction("none", raw)


def parse_correction(text: str, speaker: str = "owner",
                     last_cited_ids: list[int] | None = None) -> dict:
    """Parse an owner turn into corrections. Never matches on a
    question, never on a non-owner turn, never on a hypothetical
    or a third-person quote. Returns {"corrections": [...],
    "vague": bool, "is_question": bool, "is_guest": bool,
    "refused_wipe_all": bool}."""
    result: dict = {"corrections": [], "vague": False,
                    "is_question": False, "is_guest": False,
                    "refused_wipe_all": False}
    if speaker != "owner":
        result["is_guest"] = True
        return result
    if _is_question(text):
        result["is_question"] = True
        return result
    lowered = text.strip().lower()
    # Hypotheticals and third-person quotes are never corrections.
    if lowered.startswith("what if ") or " said " in lowered or " says " in lowered:
        return result
    for clause in _split_clauses(text):
        parsed = _parse_clause(clause, last_cited_ids)
        if parsed.get("vague"):
            result["vague"] = True
        if parsed.get("refused_wipe_all"):
            result["refused_wipe_all"] = True
        if parsed["action"] != "none":
            result["corrections"].append(parsed)
    return result


# ---------------------------------------------------------------------------
# Correction applier
# ---------------------------------------------------------------------------


def _name_stated_by_row(row: dict) -> str | None:
    """The name a free-text row STATES as someone's name, or None.
    "Rain is her chosen name" -> "Rain"; "her chosen name is
    Rain" -> "Rain". Nickname rows ("Bunny is her lifelong
    nickname") never match, and neither do rows that merely
    mention a name. Structured identity rows are not needed here
    (they carry identity_field); this is for the prose rows the
    brain stores, which the identity machinery could not see."""
    text = (row.get("text") or "").strip()
    m = re.match(
        r"([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2}) is "
        r"(?:her |his |their |my )?(?:chosen )?name\b", text)
    if m:
        return m.group(1)
    m = re.match(
        r"(?:her |his |their |my )?chosen name is "
        r"([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})\b", text)
    if m:
        return m.group(1)
    return None


def _targets_for(store: dict, corr: dict) -> tuple[list[dict], str | None]:
    """Resolve a correction's target against live rows. Returns
    (rows, clarification) — clarification is set when the name is
    ambiguous ('which Jordan?') and nothing may change."""
    kind = corr.get("target_kind")
    value = corr.get("target_value")
    relation = corr.get("target_relation")
    if kind == "cited":
        rows = [get_row(store, i) for i in corr.get("cited_ids", [])]
        return [r for r in rows if isinstance(r, dict) and r.get("status") == "live"], None
    # Ambiguity first: "Jordan" with two live Jordans matches
    # NOTHING — the reply asks "which Jordan?" instead of guessing.
    if value:
        ambiguous = _ambiguous_name(store, value)
        if ambiguous:
            return [], ("Which one do you mean? I know more than one: "
                        + ", ".join(ambiguous) + ".")
    if kind == "relationship" and relation == "romantic" and value is None:
        return [r for r in live_rows(store)
                if r.get("relation") in _ROMANTIC], None
    if kind == "relationship" and relation == "friend" and value is None:
        return [r for r in live_rows(store)
                if r.get("relation") == "friend"], None
    if value is None:
        return [], None
    if _is_vague_value(value):
        return [], None
    ambiguous = _ambiguous_name(store, value)
    if ambiguous:
        return [], ("Which one do you mean? I know more than one: "
                    + ", ".join(ambiguous) + ".")
    if kind == "relationship" and relation:
        if corr.get("action") == "supersede_with_new":
            # A new partner / new relation value replaces the live row
            # for that relation — and, on a relation change (girlfriend
            # -> wife), the live row naming the same person under the
            # old relation too.
            rows = _find_live(store, relation=relation)
            same_person = [r for r in live_rows(store)
                           if r.get("relation")
                           and _value_matches(r.get("topic", ""), value,
                                              live_rows(store))]
            seen_ids = {r["id"] for r in rows}
            for r in same_person:
                if r["id"] not in seen_ids:
                    rows.append(r)
            return rows, None
        rows = _find_live(store, relation=relation)
        rows = [r for r in rows
                if _value_matches(r.get("topic", ""), value, live_rows(store))]
        if not rows:
            rows = _find_live(store, topic=value)
        return rows, None
    if kind == "identity-gender":
        return _find_live(store, identity_field="gender"), None
    if kind == "identity-sexuality":
        return _find_live(store, identity_field="sexuality"), None
    if kind == "app-name":
        # A rename targets the live app-name row (the old name),
        # if one is stored — the first rename has no target, and
        # store_row's singleton rule still supersedes any old row.
        return _find_live(store, identity_field="app-name"), None
    if kind == "app-nickname":
        # A nickname change targets the live app-nickname row
        # only — never the given-name row, so adding or changing
        # a nickname leaves the given name untouched.
        return _find_live(store, identity_field="app-nickname"), None
    if kind == "identity-name":
        rows = _find_live(store, identity_field="name")
        # Free-text rows that state the OLD name ("Rain is her
        # chosen name") carry no identity_field, so the supersede
        # never saw them — the old name stayed live next to the
        # new one. The old name is known from the structured rows
        # being replaced; only rows stating THAT name are swept,
        # never rows about anyone else. When there is no
        # structured row (the name was only ever stated in prose)
        # there is no old name to match, and the sweep does not
        # run — that corner is a known limitation, recorded in
        # the findings file.
        old_names: set[str] = set()
        for r in rows:
            topic = (r.get("topic") or "").strip()
            if topic:
                old_names.add(topic)
            m = re.search(
                r"\bname is ([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})\b",
                r.get("text", ""))
            if m:
                old_names.add(m.group(1))
        old_names.discard("")
        for r in live_rows(store):
            if r in rows:
                continue
            stated = _name_stated_by_row(r)
            if stated is not None and stated in old_names:
                rows.append(r)
        return rows, None
    if kind == "identity":
        rows = _find_live(store, topic=value)
        if not rows:
            rows = [r for r in live_rows(store)
                    if r.get("identity_field") in ("gender", "sexuality")
                    and _norm(value) in _norm(r["text"])]
        return rows, None
    if kind in ("like", "dislike"):
        # A third-person like-change ("my brother Sam likes
        # swimming now instead of fishing") carries the person
        # (and relation, when stated) on the correction — the
        # target is that person's row for the old like only,
        # never another person's same like. Without a person the
        # old behaviour stands (the owner's own like-rows).
        person = corr.get("target_person")
        if person:
            ambiguous = _ambiguous_name(store, person)
            if ambiguous:
                return [], ("Which one do you mean? I know more than "
                            "one: " + ", ".join(ambiguous) + ".")
        rows = _find_live(store, topic=value,
                          polarity="like" if kind == "like" else "dislike")
        if person:
            rows = [r for r in rows
                    if _norm(r.get("person") or "") == _norm(person)]
            relation = corr.get("target_relation")
            if relation:
                rows = [r for r in rows
                        if _norm(r.get("person_relation") or "")
                        == _norm(relation)]
        if person and not rows:
            # A relation like ("My brother likes tea") is stored
            # verbatim by learn_turn, with no topic/polarity/
            # person on the row — so the canonical lookup above
            # never sees it. Match it by text: "<person> likes
            # <value>" (or "<person> dislikes <value>", or the
            # "loves" spelling — "My brother loves tea" is
            # stored verbatim the same way).
            verbs = ("likes", "loves") if kind == "like" else ("dislikes",)
            want_texts = {_norm("%s %s %s" % (person, v, value))
                          for v in verbs}
            rows = [r for r in live_rows(store)
                    if _norm(r.get("text", "")) in want_texts]
        return rows, None
    if kind == "apology":
        # V40, friend check Finding 1: the new text asserts an
        # apology; the target is a live row naming the same
        # person AND saying they never apologised / never said
        # sorry. The bridge is apologise/sorry — the two words
        # for the same act. A row about the person that says
        # nothing about an apology is NOT a target: "Alex
        # apologised for being late" must not supersede "Alex
        # likes green" (or "Alex texted me"). Ambiguity
        # ("which Alex?") asks, never guesses — same rule as
        # every other kind.
        person = value
        if person:
            ambiguous = _ambiguous_name(store, person)
            if ambiguous:
                return [], ("Which one do you mean? I know more than "
                            "one: " + ", ".join(ambiguous) + ".")
        first = _first_name(person) if person else ""
        rows = []
        for r in live_rows(store):
            low = " %s " % _norm(r.get("text", "") or "")
            if first and (" %s " % _norm(first)) not in low:
                continue
            if _NEVER_APOLOGISED_RE.search(r.get("text", "") or ""):
                rows.append(r)
        return rows, None
    if kind == "want":
        rows = _find_live(store, topic=value)
        person = corr.get("target_person")
        if person:
            # A third-person want-change ("Mara wants coffee
            # instead of tea") carries the person on the
            # correction. The old behaviour only ever matched
            # the owner's own "User wants:" rows, so a third
            # person's want was never superseded — the new want
            # was stored and the old one stayed live next to
            # it. Match that person's own want rows too (the
            # row carries person=... from the correction that
            # stored it).
            return [r for r in rows
                    if _norm(r.get("person") or "") == _norm(person)], None
        return [r for r in rows if r["text"].startswith("User wants:")], None
    if kind == "belief":
        rows = _find_live(store, topic=value)
        return [r for r in rows
                if r["text"].startswith("User believes:")
                or r["text"].startswith("User supports:")], None
    if kind == "reminder":
        rows = _find_live(store, topic=value)
        return [r for r in rows if r["text"].startswith("Reminder:")], None
    if kind == "event":
        rows = _find_live(store, topic=value)
        if not rows:
            rows = [r for r in live_rows(store)
                    if r["kind"] == "episodic"
                    and _norm(value) in _norm(r["text"])]
        return rows, None
    if kind == "self-voice":
        rows = []
        for r in live_rows(store):
            if not r["text"].lower().startswith("self-voice:"):
                continue
            if _norm(value) in _norm(r["text"]):
                rows.append(r)
            elif len(set(_tokens(value)) & set(_tokens(r["text"]))) >= 2:
                rows.append(r)
        return rows, None
    # topic / explicit: any live row whose topic matches or whose text
    # contains the value.
    rows = _find_live(store, topic=value)
    if not rows:
        rows = [r for r in live_rows(store)
                if _norm(value) in _norm(r["text"])]
    return rows, None


def apply_correction(store: dict, corr: dict, date: str | None = None,
                     log: dict | None = None,
                     last_cited_ids: list[int] | None = None,
                     profile: dict | None = None) -> dict:
    """Apply one parsed correction. Old row text is never rewritten.
    Returns {"changed": bool, "action": str, "target_rows": [...],
    "new_row": row|None, "nothing_found": bool, "vague": bool,
    "needs_clarification": str|None, "message": str}."""
    date = date or today()
    action = corr["action"]
    raw = corr["raw_clause"]
    reason = corr.get("reason", "changed")

    if action == "merge":
        first = corr.get("target_value")
        second = corr.get("new_value")
        rows_a = _find_live(store, topic=first) if first else []
        rows_b = _find_live(store, topic=second) if second else []
        if corr.get("needs_cited") and last_cited_ids:
            cited = [get_row(store, i) for i in last_cited_ids]
            rows_a = [r for r in cited if isinstance(r, dict) and r.get("status") == "live"]
            rows_b = _find_live(store, topic=second) if second else []
        if not rows_a or not rows_b:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": True, "vague": False,
                    "needs_clarification": None,
                    "message": "I couldn't find both of those to merge."}
        winner = max(rows_a + rows_b,
                     key=lambda r: (r["confidence"], len(r["text"])))
        distinct = []
        for r in rows_a + rows_b:
            if r["id"] not in [c["id"] for c in distinct]:
                distinct.append(r)
        losers = [r for r in distinct if r["id"] != winner["id"]]
        loser = losers[0] if losers else None
        if loser is None:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": True, "vague": False,
                    "needs_clarification": None,
                    "message": "Those already look like one memory to me."}
        merge_rows(store, winner["id"], loser["id"], reason=reason,
                   date=date, raw_clause=raw, log=log)
        return {"changed": True, "action": action,
                "target_rows": [loser], "new_row": winner,
                "nothing_found": False, "vague": False,
                "needs_clarification": None,
                "message": "Got it — merged them into one."}

    if action == "split":
        merged = [r for r in store["rows"]
                  if isinstance(r, dict)
                  and r.get("status") == "merged"
                  and (corr.get("target_value") is None
                       or _norm(corr["target_value"]) in _norm(r.get("text") or ""))]
        if corr.get("needs_cited") and last_cited_ids:
            merged = [r for r in store["rows"]
                      if isinstance(r, dict)
                      and r.get("status") == "merged"
                      and r.get("id") in last_cited_ids]
        if not merged:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": True, "vague": False,
                    "needs_clarification": None,
                    "message": "I don't have a merged memory like that to split."}
        restored = split_rows(store, merged[0]["id"], date=date,
                              raw_clause=raw, log=log)
        return {"changed": True, "action": action,
                "target_rows": [merged[0]], "new_row": restored,
                "nothing_found": False, "vague": False,
                "needs_clarification": None,
                "message": "Got it — split them back apart."}

    if action == "stopped_mattering":
        # Q66 (decided 2026-11-12): owner-stated only, with a
        # reason recorded. The live rows are SUPERSEDED, never
        # deleted and never silently demoted, and a new live row
        # records the change of mind — so history shows "used to
        # matter, now doesn't". Nothing here runs on age: no
        # time-based demotion exists anywhere in this path.
        targets, clarification = _targets_for(store, corr)
        if clarification:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": False, "vague": False,
                    "needs_clarification": clarification,
                    "message": clarification}
        if not targets:
            value = corr.get("target_value") or "that"
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": True, "vague": False,
                    "needs_clarification": None,
                    "message": ("I don't have anything stored about %s, "
                                "so there was nothing to stop mattering."
                                % value)}
        value = corr.get("target_value")
        if not value:
            first = targets[0]
            value = (first.get("topic") or "").strip() or first["text"]
        # Display text keeps the row's own wording (its topic, in
        # its original case): the parsed value is lowercased, and
        # "used to matter: the neon owls" would read wrong.
        display = (targets[0].get("topic") or "").strip() or value
        new_row = store_row(
            store, "Used to matter, now doesn't: %s" % display,
            kind="semantic", importance=40, confidence=95,
            source="owner correction", topic=display, date=date,
            log=log, raw_clause=raw)
        for target in targets:
            if target["status"] == "live":
                _supersede(store, target, reason=STOPPED_MATTERING_REASON,
                           date=date, new_row_id=new_row["id"],
                           raw_clause=raw, log=log)
        return {"changed": True, "action": action,
                "target_rows": targets, "new_row": new_row,
                "nothing_found": False, "vague": False,
                "needs_clarification": None,
                "message": ("Got it — %s doesn't matter anymore. I've "
                            "kept the old memory so you can see it "
                            "changed, not deleted it." % display)}

    if action in ("mark_important", "mark_unimportant"):
        # Learning signal 3 — EXPLICIT marks, owner only (correct()
        # enforces that). mark_important: +10 importance (cap 95),
        # topic words up by 2 (clamp 5). mark_unimportant: -10
        # (floor 40 — a down-weighted row stays findable, never
        # hidden), topic words down by 2 (clamp 5). Both logged.
        targets, clarification = _targets_for(store, corr)
        if clarification:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": False, "vague": False,
                    "needs_clarification": clarification,
                    "message": clarification}
        if not targets:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": True, "vague": False,
                    "needs_clarification": None,
                    "message": ("I couldn't find anything to mark — "
                                "nothing changed, I won't guess.")}
        up = action == "mark_important"
        for target in targets:
            if up:
                target["importance"] = min(95, target["importance"] + 10)
            else:
                target["importance"] = max(40, target["importance"] - 10)
            _bump_profile_words(profile, _row_topic_words(target),
                                "up" if up else "down", 2)
            _log(log, raw_clause=raw, action=action,
                 target=target["text"],
                 reason="important" if up else "not important",
                 date=date, old_text=target["text"],
                 target_row_id=target["id"])
        message = ("Got it — noted that as important to you." if up
                   else "Got it — I won't treat that as important anymore.")
        return {"changed": True, "action": action, "target_rows": targets,
                "new_row": None, "nothing_found": False, "vague": False,
                "needs_clarification": None, "message": message}

    if action == "rename_person":
        old = corr["target_value"]
        new = corr["new_value"]
        ambiguous = _ambiguous_name(store, old)
        if ambiguous:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": False, "vague": False,
                    "needs_clarification": ("Which one do you mean? I know "
                                            "more than one: "
                                            + ", ".join(ambiguous) + "."),
                    "message": ""}
        targets = [r for r in live_rows(store)
                   if _value_matches(r.get("topic", ""), old, live_rows(store))]
        new_rows = []
        for target in targets:
            _supersede(store, target, reason=reason, date=date,
                       new_row_id=None, raw_clause=raw, log=log)
            if target.get("relation"):
                new_rows.append(store_row(
                    store, f"User's {target['relation']} is {new}",
                    kind="associative", importance=90, confidence=95,
                    source="owner correction", topic=new, date=date,
                    log=log, raw_clause=raw,
                    relation=target["relation"]))
            else:
                new_rows.append(store_row(
                    store, f"Person mentioned: {new}", kind="associative",
                    importance=70, confidence=90, source="owner correction",
                    topic=new, date=date, log=log, raw_clause=raw))
        if not targets:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": True, "vague": False,
                    "needs_clarification": None,
                    "message": f"I don't have anything stored about {old}, "
                               "so there was nothing to rename."}
        for target in targets:
            target["superseded_by"] = new_rows[0]["id"] if new_rows else None
        return {"changed": True, "action": action, "target_rows": targets,
                "new_row": new_rows[0] if new_rows else None,
                "nothing_found": False, "vague": False,
                "needs_clarification": None,
                "message": f"Got it — {new} now, not {old}."}

    if action == "topic_wipe":
        value = corr["target_value"]
        ambiguous = _ambiguous_name(store, value)
        if ambiguous:
            clarification = ("Which one do you mean? I know more than "
                             "one: " + ", ".join(ambiguous) + ".")
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": False, "vague": False,
                    "needs_clarification": clarification,
                    "message": clarification}
        targets = [r for r in live_rows(store)
                   if _value_matches(r.get("topic", ""), value, live_rows(store))
                   or _norm(value) in _norm(r["text"])]
        if not targets:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": True, "vague": False,
                    "needs_clarification": None,
                    "message": f"I don't have anything stored about {value}, "
                               "so there was nothing to hide."}
        for target in targets:
            _hide(store, target, reason="forgotten", date=date,
                  raw_clause=raw, log=log)
        marker = _add_hidden_topic_marker(store, value, date, log, raw)
        return {"changed": True, "action": action, "target_rows": targets,
                "new_row": marker, "nothing_found": False, "vague": False,
                "needs_clarification": None,
                "message": (f"Okay — I've hidden everything I remembered "
                            f"about {value}. Your chat history still has "
                            "the old conversations in it — I can't erase "
                            "those, they're the record — but I won't use "
                            "them as memories anymore, and I won't bring "
                            "the topic up.")}

    if action == "unhide":
        value = corr["target_value"]
        targets = [r for r in hidden_rows(store)
                   if _value_matches(r.get("topic", ""), value, hidden_rows(store))
                   or _norm(value) in _norm(r["text"])]
        if not targets:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": True, "vague": False,
                    "needs_clarification": None,
                    "message": f"I don't have anything hidden about {value}."}
        for target in targets:
            unhide_row(store, target["id"], date=date, raw_clause=raw, log=log)
        for marker in hidden_topic_markers(store):
            if _norm(value) in _norm(marker["topic"]):
                _supersede(store, marker, reason="restored", date=date,
                           new_row_id=None, raw_clause=raw, log=log)
        return {"changed": True, "action": action, "target_rows": targets,
                "new_row": targets[0], "nothing_found": False,
                "vague": False, "needs_clarification": None,
                "message": f"Got it — {value} is back in my memory."}

    # supersede_only / supersede_with_new / hide
    targets, clarification = _targets_for(store, corr)
    if clarification:
        return {"changed": False, "action": action, "target_rows": [],
                "new_row": None, "nothing_found": False, "vague": False,
                "needs_clarification": clarification, "message": clarification}

    if action == "hide":
        if not targets:
            return {"changed": False, "action": action, "target_rows": [],
                    "new_row": None, "nothing_found": True, "vague": False,
                    "needs_clarification": None,
                    "message": ("I don't have that in my memory, so "
                                "there's nothing to hide.")}
        for target in targets:
            _hide(store, target, reason="forgotten", date=date,
                  raw_clause=raw, log=log)
        # Middle-way forget fix (2026-11-12): a plain "forget X"
        # hid the rows but recorded nothing — so the next mention
        # re-learned the fact as if she had never asked. A hide
        # records a hidden-topic marker for the target, exactly
        # like a topic wipe does, so learning can ask first.
        # Only when something was actually hidden: "forget X"
        # with nothing stored says so and records nothing.
        marker = None
        if corr.get("target_value"):
            marker = _add_hidden_topic_marker(store, corr["target_value"],
                                              date, log, raw)
        return {"changed": True, "action": action, "target_rows": targets,
                "new_row": marker, "nothing_found": False, "vague": False,
                "needs_clarification": None,
                "message": ("Okay, I won't bring that up anymore. It's "
                            "kept tucked away, not deleted — say the word "
                            "if you ever want it back.")}

    new_row = None
    if action == "supersede_with_new" and corr.get("correct_name_in_place") \
            and targets:
        # A4: same person, wrong name stored — the corrected row keeps
        # the target's shape (e.g. a girlfriend row stays a girlfriend
        # row), with only the name swapped.
        first = targets[0]
        old_name = corr["target_value"]
        new_name = corr["new_value"]
        if old_name in first["text"]:
            fixed_text = first["text"].replace(old_name, new_name)
        elif first.get("relation"):
            fixed_text = f"User's {first['relation']} is {new_name}"
        else:
            fixed_text = new_name
        new_row = store_row(
            store, fixed_text, kind=first["kind"],
            importance=first["importance"], confidence=95,
            source="owner correction", topic=new_name, date=date,
            log=log, raw_clause=raw, supersede_reason=reason,
            **({"relation": first["relation"]} if first.get("relation")
               else {}))
    elif action == "supersede_with_new" and corr.get("new_text"):
        # Store first so superseded rows can point at the replacement;
        # store_row also enforces the singleton + like/dislike rules,
        # which supersede the same targets again harmlessly (they are
        # already gone from live by then for identity/relation rows).
        new_row = store_row(
            store, corr["new_text"], kind=corr.get("new_kind", "semantic"),
            importance=corr.get("new_importance", 60),
            confidence=corr.get("new_confidence", 90),
            source="owner correction",
            topic=corr.get("new_topic") or corr.get("new_value") or "",
            date=date, log=log, raw_clause=raw,
            **corr.get("new_extras", {}))
    for target in targets:
        if target["status"] == "live":
            _supersede(store, target, reason=reason, date=date,
                       new_row_id=new_row["id"] if new_row else None,
                       raw_clause=raw, log=log)
    if action == "supersede_with_new" and new_row is None:
        return {"changed": False, "action": action, "target_rows": [],
                "new_row": None, "nothing_found": True, "vague": False,
                "needs_clarification": None,
                "message": "I couldn't work out the replacement for that."}
    if not targets:
        if action == "supersede_with_new":
            if new_row is not None and \
                    new_row.get("identity_field") in ("app-name",
                                                      "app-nickname"):
                # A first rename / first nickname has no old row
                # to target, but the new name IS stored — confirm
                # it by name, never the generic "nothing to
                # change" line.
                if new_row.get("identity_field") == "app-nickname":
                    message = ("Got it — my nickname is %s now."
                               % new_row.get("topic", ""))
                else:
                    message = ("Got it — my name is %s now."
                               % new_row.get("topic", ""))
                return {"changed": True, "action": action,
                        "target_rows": [], "new_row": new_row,
                        "nothing_found": False, "vague": False,
                        "needs_clarification": None,
                        "message": message}
            return {"changed": True, "action": action, "target_rows": [],
                    "new_row": new_row, "nothing_found": True,
                    "vague": False, "needs_clarification": None,
                    "message": ("Got it — noted. I didn't have the old one "
                                "stored, so there was nothing to change.")}
        return {"changed": False, "action": action, "target_rows": [],
                "new_row": None, "nothing_found": True, "vague": False,
                "needs_clarification": None,
                "message": ("I don't have that in my memory, so there's "
                            "nothing to fix — I won't guess at what you mean.")}
    if action == "supersede_with_new" and new_row is not None:
        topic = new_row.get("topic", "")
        if new_row.get("identity_field") == "app-name":
            message = "Got it — my name is %s now." % topic
        elif new_row.get("identity_field") == "app-nickname":
            message = "Got it — my nickname is %s now." % topic
        elif new_row.get("relation"):
            message = (f"Got it — {topic} is your "
                       f"{new_row['relation']} now. I've kept the old one "
                       "tucked away, not deleted.")
        elif new_row.get("polarity") == "dislike":
            message = (f"Got it — you don't like {topic} anymore. I've "
                       "marked the old like as past, and I'll remember "
                       "the dislike.")
        elif new_row["text"] == "User is single":
            message = "Got it — you're single now."
        elif new_row["text"].startswith("User used to like:"):
            message = (f"Got it — you used to like {topic}. I won't list "
                       "it as something you like now.")
        elif new_row["text"].startswith("User no longer wants:"):
            message = f"Got it — you don't want {topic} anymore."
        elif new_row["text"].startswith("User no longer believes:"):
            message = f"Got it — you don't believe in {topic} anymore."
        elif reason == "wrong":
            message = ("You're right — I've marked that as wrong and I "
                       "won't use it anymore. It's kept tucked away, not "
                       "deleted, in case you ever want to look back at it.")
        elif reason == "fulfilled":
            message = "Got it — noted that one as done."
        else:
            message = "Got it — noted the change."
    elif reason == "wrong":
        message = ("You're right — I've marked that as wrong and I won't "
                   "use it anymore. It's kept tucked away, not deleted, "
                   "in case you ever want to look back at it.")
    elif reason == "fulfilled":
        message = "Got it — noted that one as done."
    elif (corr.get("target_kind") == "relationship"
            and action == "supersede_only" and targets):
        first = targets[0]
        relation = corr.get("target_relation") or first.get("relation") or ""
        message = (f"Okay — I've marked that as over. I won't treat "
                   f"{first.get('topic', '')} as your {relation} anymore.")
    else:
        message = "Got it — noted the change."
    return {"changed": True, "action": action, "target_rows": targets,
            "new_row": new_row, "nothing_found": False, "vague": False,
            "needs_clarification": None, "message": message}

# ---------------------------------------------------------------------------
# Other-people memory (self/people.json)
# ---------------------------------------------------------------------------
# One record per person, keyed by TOLD NAME only — never face or
# voice. Speaker-role tracking: itself / owner / named other /
# unknown guest. Recalls the person when the same told name comes
# up again. "Forget this person" hides the record. Never mixed up
# with the owner's memories.

PERSON_ROLES = ("itself", "owner", "named other", "unknown guest")


def remember_person(book: dict, name: str, note: str = "",
                    speaker_role: str = "owner",
                    date: str | None = None) -> dict:
    """Record or update a person by told name. Returns the record."""
    date = date or today()
    key = (name or "").strip()
    if not key:
        raise ValueError("a person needs a told name")
    if speaker_role not in PERSON_ROLES:
        speaker_role = "unknown guest"
    people = book.setdefault("people", {})
    existing_key = next((k for k in people if _same_value(k, key)), None)
    if existing_key is None:
        record = {
            "name": key, "notes": [], "mentions": 0,
            "first_seen": date, "last_seen": date, "hidden": False,
            "roles": {r: 0 for r in PERSON_ROLES},
            "aliases": [],
        }
        people[key] = record
    else:
        record = people[existing_key]
    record["mentions"] += 1
    record["last_seen"] = date
    record["roles"][speaker_role] = record["roles"].get(speaker_role, 0) + 1
    if note and note not in record["notes"]:
        record["notes"].append(note)
    return record


def lookup_person(book: dict, name: str,
                  include_hidden: bool = False) -> dict | None:
    """Recall a person by told name. First-name-only works only when
    exactly one person carries that first name."""
    key = (name or "").strip()
    if not key:
        return None
    people = book.get("people", {})
    for stored_name, record in people.items():
        if _same_value(stored_name, key):
            if record.get("hidden") and not include_hidden:
                return None
            return record
    words = _norm(key).split()
    if len(words) == 1:
        matches = [r for n, r in people.items()
                   if _first_name(n) == words[0]]
        if len(matches) == 1:
            if matches[0].get("hidden") and not include_hidden:
                return None
            return matches[0]
    return None


def forget_person(book: dict, name: str, date: str | None = None) -> dict | None:
    """Hide a person's record. The record stays; it is never removed."""
    record = lookup_person(book, name, include_hidden=True)
    if record is None:
        return None
    record["hidden"] = True
    return record


def unhide_person(book: dict, name: str) -> dict | None:
    record = lookup_person(book, name, include_hidden=True)
    if record is None:
        return None
    record["hidden"] = False
    return record


def rename_person_record(book: dict, old_name: str, new_name: str,
                         date: str | None = None) -> dict | None:
    """A person changed their told name. Old name stays as an alias
    so the past stays findable."""
    date = date or today()
    record = lookup_person(book, old_name, include_hidden=True)
    if record is None:
        return None
    old_key = record["name"]
    if old_key not in record.get("aliases", []):
        record["aliases"].append(old_key)
    record["name"] = new_name.strip()
    book["people"].pop(old_key, None)
    book["people"][new_name.strip()] = record
    record["last_seen"] = date
    return record


def list_people(book: dict, include_hidden: bool = False) -> list[dict]:
    return [r for r in book.get("people", {}).values()
            if include_hidden or not r.get("hidden")]


# A told name is one to three capitalised words ("Bunny",
# "Violet Mallory", "Bunny Xii"). The capital is the gate:
# "I'm happy" or "this is a test" never matches, so a passing
# mention is never recorded as a person. The lead-in words are
# matched case-insensitively; the name itself is not.
_INTRO_NAME_WORD = r"[A-Z][\w'’\-]*"
_INTRO_NAME_RE = r"(%s(?: %s){0,2})" % (_INTRO_NAME_WORD,
                                        _INTRO_NAME_WORD)

_INTRO_RES = (
    # Self: "my name is Bunny", "I'm Bunny", "I am Bunny",
    # "call me Bunny".
    (re.compile(r"(?i:\bmy name is) %s" % _INTRO_NAME_RE), "owner"),
    (re.compile(r"(?i:\bI'?m) %s" % _INTRO_NAME_RE), "owner"),
    (re.compile(r"(?i:\bI am) %s" % _INTRO_NAME_RE), "owner"),
    (re.compile(r"(?i:\bcall me) %s" % _INTRO_NAME_RE), "owner"),
)

_THIS_IS_RE = re.compile(
    r"(?i:\bthis is) %s(?:,?\s+my (%s|[a-z]+))?\b" % (
        _INTRO_NAME_RE, "|".join(_RELATION_WORDS)))
_THIS_IS_ME_RE = re.compile(
    r"(?i:\bthis is me)(?:,?\s+%s)?" % _INTRO_NAME_RE)


def detect_introduction(text):
    """An explicit introduction in the owner's words, or None.
    Returns (name, speaker_role, note). Only explicit phrasing
    counts — a passing mention ("Bunny likes tea") is never a
    person, and nothing is recorded from a name the owner merely
    mentioned. "This is X" is the owner themself unless a
    relationship follows ("this is Violet, my girlfriend" is a
    named other, with the relationship kept as the note) — and
    a relationship word the list never thought of still counts:
    "this is Mara, my neighbour" is a named other, never the
    owner (defect A, 2026-11-11 — the old code filed Mara and
    Joe as owners because "neighbour" and "uncle" were not in
    the list, and the brain was then told it was talking to
    Mara on every turn). Only a told owner relation ("my name
    is ...", "I'm ...", "this is me") marks the owner."""
    text = (text or "").strip()
    if not text:
        return None
    for pattern, role in _INTRO_RES:
        m = pattern.search(text)
        if m:
            return (m.group(1).strip(), role, "")
    m = _THIS_IS_ME_RE.search(text)
    if m and m.group(1):
        return (m.group(1).strip(), "owner", "")
    m = _THIS_IS_RE.search(text)
    if m:
        relation = m.group(2)
        if relation:
            return (m.group(1).strip(), "named other",
                    "my %s" % relation)
        return (m.group(1).strip(), "owner", "")
    return None


def detect_introductions(text):
    """Every explicit introduction in a turn (V15 people Fix 5):
    "My girlfriend is Violet and my friend is Jordan" files
    both. Two sources: the explicit-introduction patterns
    (detect_introduction, looped with each found name blanked
    out, max 5, capitalised re-finds only) and the relation
    patterns ("my <relation> is <Name>", "<Name> is my
    <relation>"). Returns a list of (name, role, note),
    deduplicated by name."""
    found = []
    seen = set()

    def _add(name, role, note):
        name = (name or "").strip()
        if not name or not name[0].isupper():
            return
        key = name.lower()
        # A question word is never a told name: "What is my
        # friend...?" used to file a person called "What" (the
        # reversed-relation pattern reads the sentence-initial
        # word as a name), and that bogus record then matched
        # every "What is...?" turn in identity_context (Nov 17).
        # "This" and "That" are demonstratives, never names:
        # "This is my girlfriend Violet" must not file a person
        # called "This" (Nov 28, V40.2 — voice binding build).
        if key in ("what", "who", "which", "when", "where", "why",
                   "how", "whose", "whom", "this", "that"):
            return
        if key in seen:
            return
        seen.add(key)
        found.append((name, role, note))

    working = (text or "")
    for _ in range(5):
        intro = detect_introduction(working)
        if intro is None:
            break
        _add(*intro)
        working = re.sub(r"\b" + re.escape(intro[0]) + r"\b",
                         " " * len(intro[0]), working, count=1)
    for m in _REL_ANY_RE.finditer(text or ""):
        _add(m.group(2), "named other", "my %s" % m.group(1))
    for m in _REL_REV_ANY_RE.finditer(text or ""):
        _add(m.group(1), "named other", "my %s" % m.group(2))
    # Pronoun relations (talk-test finding 1, 2026-11-28): a
    # relation attached by pronoun — "This is Violet, she's my
    # girlfriend" — belongs to the one person introduced bare
    # by "this is" in the same turn who has no note yet. Only
    # when exactly one such person exists: two people in play
    # means no guess (the resolve_pronoun_subjects rule), and a
    # self-intro ("I'm Violet. She's my girlfriend.") is about
    # someone else, never the speaker — so only a bare "this
    # is" intro counts as the antecedent.
    pron = _PRONOUN_REL_RE.search(text or "")
    if pron:
        bare = {m.group(1).strip().lower()
                for m in _THIS_IS_RE.finditer(text or "")
                if not m.group(2)}
        homeless = [i for i, (n, _r, note) in enumerate(found)
                    if not note and n.lower() in bare]
        if len(homeless) == 1:
            i = homeless[0]
            found[i] = (found[i][0], "named other",
                        "my %s" % pron.group(1).lower())
    return found


def identity_context(book, text):
    """Who Wren is talking to, as prompt lines OUTSIDE the memory
    top-k count: the owner's record, plus any known person named
    in this turn's text. Returns "" when nobody is known — the
    talk path skips it then. A hidden (forgotten) person is never
    named, and a first name only counts when it is that person's
    first name."""
    people = (book or {}).get("people", {})
    if not people:
        return ""
    lines = []
    # One owner only: if the book somehow flags TWO people as
    # the owner (defect A, 2026-11-11 — Mara and Joe were both
    # filed owner, and every turn was then introduced as
    # "talking to Mara"), the owner is unknown and no owner
    # line is emitted at all. A wrong identity line is worse
    # than none — the brain must never be told it is talking
    # to the wrong person.
    owners = [r for r in people.values()
              if r.get("roles", {}).get("owner", 0) > 0
              and not r.get("hidden")]
    owner = owners[0] if len(owners) == 1 else None
    if owner is not None:
        line = "You are talking to %s." % owner["name"]
        notes = [n for n in owner.get("notes", [])][:2]
        if notes:
            line += " " + "; ".join(notes)
        lines.append(line)
    low = " %s " % _norm(text or "")
    for record in people.values():
        if record.get("hidden") or record is owner:
            continue
        name = record.get("name", "")
        first = _first_name(name)
        hit = (" %s " % _norm(name)) in low or \
            (bool(first) and (" %s " % first) in low)
        if not hit:
            continue
        line = "%s" % name
        notes = [n for n in record.get("notes", [])][:2]
        if notes:
            line += " — " + "; ".join(notes)
        lines.append(line)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# correct() — the orchestrator main.py will call
# ---------------------------------------------------------------------------


def _pending_forget_ask(store: dict) -> tuple[dict, str] | None:
    """A live hidden-topic marker Wren has asked back about
    (asked_back_at set), or None. The newest asked one wins —
    one ask is answered at a time."""
    pending = [m for m in hidden_topic_markers(store)
               if m.get("asked_back_at")]
    if not pending:
        return None
    marker = sorted(pending,
                    key=lambda m: (str(m.get("asked_back_at") or ""),
                                   m["id"]))[-1]
    return marker, marker.get("topic", "")


def _forget_reopen(store: dict, text: str, date: str,
                   log: dict | None) -> dict | None:
    """The owner's answer to Wren's ask-back about a forgotten
    topic. Returns a correct()-shaped result dict, or None when
    the turn is not an answer to a pending ask.

    - "it changed" / "that changed" re-opens the topic, any time:
      the marker is superseded (never deleted), so the history
      keeps that she asked to forget it once.
    - A bare "yes" / "yeah" / "yep", or restating the fact itself,
      re-opens only when the ask was today: an old pending ask
      must not turn an unrelated "yes" — or a passing mention
      days later — into a reopen.
    - "no" / "leave it" / "still forgotten" — and a negated
      change ("it hasn't changed") — answers the ask and the
      topic stays forgotten; only the pending flag clears.
    A turn that is itself a correction ("forget goats") never
    reaches here: the caller only runs this when the turn
    parsed to no corrections."""
    pending = _pending_forget_ask(store)
    if pending is None:
        return None
    marker, topic = pending
    lowered = text.strip().lower()
    asked_today = str(marker.get("asked_back_at") or "") == date
    # Refusal first: "no" must never read as a yes.
    negated_change = any(p in lowered for p in (
        "n't change", "not change", "never change",
        "hasn't changed", "has not changed", "did not change"))
    if (negated_change
            or re.search(r"\bleave (it|that|those|them)\b", lowered)
            or re.search(r"\bstill (forget|forgotten)\b", lowered)
            or re.match(r"^(no|nope|nah)\b", lowered)):
        marker["asked_back_at"] = None
        return {"applied": [], "nothing_found": [], "vague": False,
                "changed": False, "needs_clarification": None,
                "reply_text": "Okay — still forgotten."}
    said_changed = bool(re.search(r"\bchanged?\b", lowered))
    bare_yes = lowered.strip(" .!").strip() in (
        "yes", "yeah", "yep", "yup", "yes please")
    restates = bool(set(_tokens(text)) & set(_tokens(topic)))
    if said_changed or (asked_today and (bare_yes or restates)):
        _supersede(store, marker, reason="changed", date=date,
                   new_row_id=None, raw_clause=text, log=log)
        return {"applied": [], "nothing_found": [], "vague": False,
                "changed": True, "needs_clarification": None,
                "reply_text": "Got it — I'll remember that again."}
    return None


def correct(store: dict, text: str, speaker: str = "owner",
            date: str | None = None,
            last_cited_ids: list[int] | None = None,
            log: dict | None = None,
            people: dict | None = None,
            profile: dict | None = None) -> dict:
    """Parse an owner turn and apply every correction in it.
    Returns {"applied": [...], "nothing_found": [...], "vague": bool,
    "changed": bool, "needs_clarification": str|None,
    "reply_text": str}. A reply_text of "" means 'not a correction
    turn — fall through to normal learning'."""
    date = date or today()
    base: dict = {"applied": [], "nothing_found": [], "vague": False,
                  "changed": False, "needs_clarification": None,
                  "reply_text": ""}
    if speaker != "owner":
        base["reason"] = "guest turn — never corrects memory"
        return base
    # Teaching intent (Bunny, 2026-11-09 ~21:20 CST, all builds
    # ~21:30): watch & learn has NO switch — Wren should recognize
    # when its owner is teaching it something and learn, every
    # time, not only on the exact words "watch me do this".
    # Owner turns ONLY (the speaker check above already refuses
    # guests). Learning comes from the owner + its own research —
    # never from strangers. A "what if" hypothetical is not
    # teaching. The reply IS the ask: the owner confirms by
    # running `watch record <name>` (CLI) or tapping "Watch me do
    # this" (GUI Tools tab) — the say-so is the gate, and
    # master OFF still blocks recording itself.
    lowered = text.strip().lower()
    if not (lowered.startswith("what if ") or " said " in lowered
            or " says " in lowered):
        teach = any(p in lowered for p in (
            "watch how i", "watch me do", "let me show you",
            "i'll show you", "i will show you", "here's how",
            "here is how", "do it like this", "do it this way",
            "the way to do this is", "let me teach you",
            "i'll teach you", "i will teach you",
            "i can show you", "i can teach you",
            "i'm going to show you", "im going to show you",
            "show you how to"))
        if teach:
            base["reply_text"] = (
                "That sounds like you're teaching me — I can learn "
                "that. Say `watch record <name>` and show me, or tap "
                "'Watch me do this' in the Tools tab, and I'll watch "
                "and learn the steps. I only ever learn from you and "
                "from research I do myself — never from strangers.")
            # The caller stores the fact in the teaching sentence
            # too (learn_turn) — marked here so the caller can tell
            # teaching apart from a correction reply, whose content
            # the correction itself already stores (storing the raw
            # sentence as well would double-count it).
            base["teaching"] = True
            return base
    if _is_question(text):
        base["reason"] = "question — never corrects memory"
        return base
    lowered = text.strip().lower()
    if lowered.startswith("what if ") or " said " in lowered or " says " in lowered:
        base["reason"] = "hypothetical or quote — never corrects memory"
        return base

    # "Forget Jordan Lee" where Jordan Lee is a known person: hide
    # the person record as well as their rows. The same goes for
    # "forget the name Rain" / "do not use the name Rain" /
    # "do not call me Rain": the named person is forgotten too —
    # otherwise the record would keep putting the name back into
    # the next turn's prompt. The specific name pattern is tried
    # FIRST: the generic "forget ..." pattern would capture "the
    # name Rain — do not use that name at all" as one string and
    # match no person.
    if people is not None:
        forget_name = None
        nm = re.match(
            r"^(?:forget the name|do not use the name|"
            r"don'?t use the name|do not call me|don'?t call me)\s+"
            r"([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*){0,2})"
            r"(?:\s*[—\-,].*)?\.?$", text.strip(), re.I)
        if nm:
            forget_name = nm.group(1)
        if forget_name is None:
            m = re.match(r"^forget\s+(.+?)\.?$", text.strip(), re.I)
            if m and not lowered.startswith("forget that") \
                    and not lowered.startswith("forget everything"):
                forget_name = _clean_value(m.group(1))
        if forget_name:
            person = lookup_person(people, forget_name,
                                   include_hidden=True)
            if person is not None:
                forget_person(people, person["name"])
                wipe = _correction("topic_wipe", text.strip(),
                                   reason="forgotten", target_kind="topic",
                                   target_value=person["name"])
                outcome = apply_correction(store, wipe, date=date, log=log)
                base["applied"].append(outcome)
                base["changed"] = True
                base["reply_text"] = (
                    f"Okay — I won't bring {person['name']} up anymore.")
                return base

    parsed = parse_correction(text, speaker=speaker,
                              last_cited_ids=last_cited_ids)
    if parsed["refused_wipe_all"]:
        base["reply_text"] = (
            "I won't wipe everything from a chat message — tell me "
            "exactly what, and I'll hide that. If you mean one topic "
            "or one person, name it and I'll do that right now.")
        return base
    # Middle-way forget fix (2026-11-12): the owner's answer to
    # Wren's ask-back about a forgotten topic. Only when the turn
    # parsed to no corrections — a "forget ..." turn is a new
    # instruction, never an answer to the ask.
    if not parsed["corrections"]:
        reopened = _forget_reopen(store, text, date, log)
        if reopened is not None:
            return reopened
    if not parsed["corrections"]:
        if parsed["vague"]:
            base["vague"] = True
            if re.search(r"\bforget\b", lowered):
                # Bare "forget it" is conversation ("okay, moving
                # on"), not a memory command. Nothing changes.
                base["reply_text"] = "Okay."
            else:
                base["reply_text"] = (
                    "Which one do you mean? I don't want to change "
                    "the wrong memory.")
                base["needs_clarification"] = base["reply_text"]
            return base
        return base

    messages: list[str] = []
    for corr in parsed["corrections"]:
        if corr.get("target_kind") in ("app-name", "app-nickname") \
                and people is not None:
            # Never take the owner's own name: that is the exact
            # confusion the identity guard exists to stop — Wren
            # answering "I'm Bunny" — so a rename OR a nickname
            # to the owner's name is refused, plainly, and
            # nothing is stored. The same rule covers both
            # slots: a nickname that IS the owner's name would
            # make the guard unable to tell Wren's own name
            # from a stolen one, so it never gets stored.
            _owner = owner_name(people, store)
            _new = " ".join(str(corr.get("new_topic") or "").split())
            if _owner and _new and _norm(_new) == _norm(_owner):
                if corr.get("target_kind") == "app-nickname":
                    messages.append("That's your name, not mine — "
                                    "pick a different nickname "
                                    "for me.")
                else:
                    messages.append("That's your name, not mine — "
                                    "pick a different name for me.")
                continue
        outcome = apply_correction(store, corr, date=date, log=log,
                                   last_cited_ids=last_cited_ids,
                                   profile=profile)
        if corr["action"] == "rename_person" and people is not None \
                and outcome["changed"]:
            rename_person_record(people, corr["target_value"],
                                 corr["new_value"], date=date)
        if outcome["needs_clarification"]:
            base["needs_clarification"] = outcome["needs_clarification"]
            messages.append(outcome["needs_clarification"])
            continue
        if outcome["nothing_found"]:
            base["nothing_found"].append(corr["raw_clause"])
        if outcome["changed"]:
            base["changed"] = True
        base["applied"].append(outcome)
        if outcome["message"]:
            messages.append(outcome["message"])
    # One confirmation covering all clauses, in clause order.
    seen: list[str] = []
    for message in messages:
        if message not in seen:
            seen.append(message)
    base["reply_text"] = " ".join(seen)
    return base


# ---------------------------------------------------------------------------
# Retrieval — keyword leg + vector-leg seam, RRF + MMR, no-fade score
# ---------------------------------------------------------------------------


def _bm25_scores(rows: list[dict], query_tokens: list[str]) -> dict[int, float]:
    """BM25-lite over row text + topic + contextual prefix. Stdlib
    only. The prefix is part of the document: a row about Sam is
    findable by Sam's name even when the row's own words never
    say it."""
    from tools import memory_prefix as _prefix_mod

    docs = {r["id"]: _tokens(
        _prefix_mod.prefixed_text(r) + " " + r.get("topic", ""))
        for r in rows}
    n = len(docs)
    if n == 0 or not query_tokens:
        return {}
    avg_len = sum(len(d) for d in docs.values()) / n
    df: dict[str, int] = {}
    for tokens in docs.values():
        for token in set(tokens):
            df[token] = df.get(token, 0) + 1
    k1, b = 1.5, 0.75
    scores: dict[int, float] = {}
    for row_id, tokens in docs.items():
        total = 0.0
        counts: dict[str, int] = {}
        for token in tokens:
            counts[token] = counts.get(token, 0) + 1
        for token in query_tokens:
            if token not in counts:
                continue
            idf = math.log((n - df.get(token, 0) + 0.5) /
                           (df.get(token, 0) + 0.5) + 1.0)
            tf = counts[token]
            total += idf * (tf * (k1 + 1)) / (
                tf + k1 * (1 - b + b * (len(tokens) / avg_len if avg_len else 1)))
        if total > 0:
            scores[row_id] = total
    return scores


def _usable_vector(vec) -> bool:
    """True when a vector is a non-empty list of finite numbers —
    what an embedder must return. None, an empty list, or junk
    is not usable: the vector leg must fall back, never score
    on nothing and call it meaning (``_cosine`` returns 0.0 for
    any of those, so an unchecked None would silently turn a
    "smart" search into a keyword search reported as smart)."""
    return (isinstance(vec, (list, tuple)) and len(vec) > 0
            and all(isinstance(x, (int, float)) and math.isfinite(x)
                    for x in vec))


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _rrf(rankings: list[list[int]], k: int = RRF_K) -> dict[int, float]:
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, row_id in enumerate(ranking):
            fused[row_id] = fused.get(row_id, 0.0) + 1.0 / (k + rank)
    return fused


def _mmr(candidates: list[dict], fused: dict[int, float],
         embeddings: dict[int, list[float]] | None,
         limit: int) -> list[dict]:
    """Greedy MMR (lambda=0.75): favour relevance, drop only clear
    near-duplicates from filling the prompt. The fused scores
    are RRF values (at most ~0.03 for a top rank) while the
    similarity is 0..1 — compared raw, the similarity term is
    ~30x the relevance term and MMR picks for DISSIMILARITY,
    not relevance (Phase 2 live test, Nov 21: "What is my
    neighbour's dog's favourite food?" lost its answer row —
    BM25 #2 — because the row resembles the question, and
    resemblance IS what a good answer row does). So the fused
    scores are normalised to 0..1 here, the same scale the
    similarity already is, and lambda=0.75 means what it says.
    """
    picked: list[dict] = []
    remaining = sorted(candidates, key=lambda r: -fused.get(r["id"], 0.0))
    _max_fused = max((fused.get(r["id"], 0.0) for r in remaining),
                     default=0.0)
    while remaining and len(picked) < limit:
        best, best_score = None, None
        for row in remaining:
            rel = (fused.get(row["id"], 0.0) / _max_fused
                   if _max_fused > 0 else 0.0)
            if not picked:
                sim = 0.0
            else:
                sims = []
                for other in picked:
                    if embeddings is not None:
                        sims.append(_cosine(embeddings.get(row["id"], []),
                                            embeddings.get(other["id"], [])))
                    else:
                        sims.append(_jaccard(
                            _tokens(row["text"]), _tokens(other["text"])))
                sim = max(sims) if sims else 0.0
            score = MMR_LAMBDA * rel - (1 - MMR_LAMBDA) * sim
            if best_score is None or score > best_score:
                best, best_score = row, score
        picked.append(best)
        remaining.remove(best)
    return picked


def query_time_score(relevance: float, importance: int, frequency: int,
                     confidence: int) -> float:
    """0.45*relevance + 0.30*importance + 0.15*frequency + 0.10*confidence.
    There is NO age term. A 5-year-old high-importance row outranks a
    5-minute-old trivia row when relevance and importance say so."""
    freq_component = math.log1p(frequency) / math.log1p(30)
    return (0.45 * relevance + 0.30 * (importance / 100.0)
            + 0.15 * min(1.0, freq_component) + 0.10 * (confidence / 100.0))


def retrieve(store: dict, query: str, top_k: int = 5,
             embedder=None, threshold: float = ABSTAIN_THRESHOLD,
             date: str | None = None, reranker=None,
             rerank_top_n: int = 20, db_path=None,
             graph_leg: bool = True,
             people: dict | None = None) -> list[dict]:
    """Per-reply retrieval over live warm rows only. Hidden and
    superseded rows never enter. Cold rows only via search_cold().
    Returns [{"row": row, "score": float, "relevance": float, ...}].

    Legs: BM25-lite (stemmed, in-process) + FTS5 (real indexed
    BM25, when the store is SQLite-backed — FTS5 has no stemmer,
    so both keyword legs run and fuse; dropping the in-process
    leg would lose matches like "likes" -> "like") + vector
    (an embedder callable, or the vectors stored on the rows
    themselves when the store is SQLite-backed). Fused with
    RRF(k=60), MMR(lambda=0.75), then the no-age query-time
    score. Abstention gate: best fused score below threshold ->
    [] (never the least-bad match). A hidden topic makes the
    query return [].

    ``reranker`` is an optional callable ``reranker(query, docs)
    -> [scores]`` (tools/reranker.py). It re-reads the shortlist
    after MMR — top ``rerank_top_n`` candidates, 20 on PC — and
    REORDERS it. It never gates: the gate still uses the best
    fused score, computed BEFORE reordering, so a row the
    re-ranker dislikes still returns, just lower. A missing,
    failing, or slow re-ranker leaves the fused order exactly
    as it was. ``db_path`` overrides the store's own database
    (tests); callers normally leave it unset.

    ``graph_leg`` (Stage 2 S7, always on since Bunny removed
    the memory switches, Nov 11 ~23:55 CST): when True,
    Personalized PageRank over the memory graph — seeded on
    the person the question names, or (Nov 21, direction 4)
    on the facts the question's own words match when it names
    nobody — joins the fusion as a third RRF list alongside
    BM25 and vector, and a question that names one person
    unambiguously while another shares the first name scopes
    the candidate pool to that person first (the other Sam's
    rows leave the pool before fusion, so a wrong Sam's facts
    cannot reach the top 5 by outranking). When False the graph
    is never built and retrieval is byte-for-byte the behaviour
    it has always had — tests use that to prove the graph leg
    itself. A graph that fails to build leaves retrieval
    exactly as it was, with a plain note.

    ``people`` (Nov 21, direction 4): the people book, when
    the caller has it. The graph is built from the store AND
    the book — a person known only from the book (no intro
    row in the store) still exists as a node, so the walk can
    reach their facts. Without it the graph is built from the
    store alone, exactly as before.

    Fixer #4 measured, 2026-11-11 (research note #34): NO
    relevance floor was added here, and the talk path does
    NOT rerank — on purpose. The floor's premise was that the
    re-rank scores separate right rows from wrong rows on the
    week-test labelled questions. Measured live against the
    MiniLM re-ranker, they do not: right rows score -0.014 to
    -0.094, wrong rows -0.009 to -0.109, the same (question,
    row) pair scores differently in different pools (-0.060
    in a pool, -0.094 alone), and the re-ranker DEMOTES the
    right rows for "What does Mara like?" and "What does Joe
    do?" (the wrong rows rank first). No threshold keeps the
    right rows while dropping the wrong ones — any floor
    would drop right answers. The fused scores do not
    separate either (right 0.715-0.795, wrong 0.708-0.817).
    So there is nothing to tune the floor on, and building
    one anyway would be building on a falsehood. If a future
    re-ranker DOES separate on the labelled questions, the
    floor belongs here (a ``score_floor`` parameter, applied
    to the re-rank score after reordering, before the
    ``[:top_k]`` cut) — re-measure first, then tune, never
    guess. The trap questions the floor was meant for (a blue
    bicycle, a Sam) are now answered deterministically
    instead (answer_people_question, fixer #7)."""
    from tools import memory_prefix as _prefix_mod

    if not query or not query.strip():
        return []
    if is_topic_hidden(store, query):
        return []
    candidates = live_rows(store)
    if not candidates:
        return []
    by_id = {r["id"]: r for r in candidates}
    # Memory graph leg (Stage 2 S7): the scope first, then the
    # PageRank list at fusion time. The scope narrows the pool
    # BEFORE any leg ranks it — a wrong Sam's rows must not be
    # candidates at all, not merely low-ranked ones. The whole
    # block is a no-op when graph_leg is False, and any failure
    # inside it leaves retrieval exactly as it was.
    graph = None
    _graph_mod = None
    if graph_leg:
        try:
            from tools import memory_graph as _graph_mod

            graph = _graph_mod.build_graph(store, people)
            scoped = _graph_mod.scope_candidates(graph, query,
                                                 candidates)
            if scoped is not None:
                candidates = scoped
                by_id = {r["id"]: r for r in candidates}
        except Exception as e:
            print("The memory graph could not run (%s) — searching "
                  "without it, nothing was lost." % e)
            graph = None
            _graph_mod = None
    query_tokens = _tokens(query)
    keyword_scores = _bm25_scores(candidates, query_tokens)
    keyword_ranking = [rid for rid, _ in
                       sorted(keyword_scores.items(), key=lambda kv: -kv[1])[:20]]

    # FTS5 leg (SQLite-backed stores only): the real indexed
    # keyword ranking, fused as a third list alongside BM25-lite
    # and the vector leg. Guarded: it runs only when every live
    # in-memory row is in the database (a row added since load
    # is invisible to the index, so a stale index must never be
    # the only keyword leg), and its ids are intersected with
    # the live candidates — a stale database row can never
    # re-enter retrieval through the index.
    db = db_path or getattr(store, "db_path", None)
    fts_ranking: list[int] = []
    if db:
        try:
            from tools import memory_sqlite as msql

            db_ids = msql.db_row_ids(db)
            if db_ids is not None and all(
                    r["id"] in db_ids for r in candidates):
                fts_ranking = [rid for rid in
                               msql.fts_search(db, query, top_k=20)
                               if rid in by_id]
        except Exception:
            fts_ranking = []

    # Stored vectors (SQLite-backed stores only): a vector that
    # lives on the row is trusted only while it matches the
    # exact prefix + text it was made from. A changed row falls
    # through to live embedding, like a row that was never
    # embedded at all.
    stored_vectors: dict[int, tuple[list, str]] = {}
    if db:
        try:
            from tools import memory_sqlite as msql

            stored_vectors = msql.load_stored_vectors(
                db, [r["id"] for r in candidates])
        except Exception:
            stored_vectors = {}

    embeddings: dict[int, list[float]] | None = None
    vector_ranking: list[int] = []
    if embedder is not None:
        # A broken or missing embedder disables only the vector leg:
        # retrieval falls back to keyword-only instead of crashing
        # the reply. The failure is said plainly, once.
        try:
            embeddings = {}
            query_vec = embedder(query)
            if not _usable_vector(query_vec):
                raise ValueError(
                    "the embedder returned no usable vector")
            for row in candidates:
                stored = stored_vectors.get(row["id"])
                if stored is not None:
                    vec, ehash = stored
                    try:
                        from tools import memory_sqlite as msql

                        want = msql.embedding_text_hash(
                            row.get("prefix") or
                            _prefix_mod.render_prefix(row),
                            row["text"])
                    except Exception:
                        want = None
                    if want is not None and ehash == want:
                        embeddings[row["id"]] = vec
                        continue
                try:
                    embeddings[row["id"]] = embedder(
                        _prefix_mod.prefixed_text(row))
                except Exception:
                    # One row failing to embed (a bad row, a capped
                    # row, a transient failure) must not kill the
                    # whole vector leg: that row stays
                    # keyword-retrievable, the rest still rank by
                    # meaning. tools/vector_search.py relies on
                    # this — its tier cap reports such rows as
                    # zero vectors instead of raising, and a real
                    # failure here is skipped the same way.
                    continue
            scored = sorted(
                ((rid, _cosine(query_vec, vec)) for rid, vec in embeddings.items()),
                key=lambda kv: -kv[1])
            vector_ranking = [rid for rid, score in scored if score > 0][:20]
        except Exception as e:
            print("The embedder could not run (%s) — searching by "
                  "keywords only, the same as with no embedder." % e)
            embeddings = None
            vector_ranking = []

    # The graph leg's ranking joins the fusion as a third list
    # alongside BM25 and vector — a third list to fuse, never a
    # replacement for either. An ambiguous question seeds
    # nothing, so the list is empty and fusion is unchanged.
    # Multi-hop (Nov 21, direction 4): when the person-seeded
    # walk seeds nothing — the question names nobody — the
    # topic-seeded walk runs instead, seeding on the facts the
    # question's own words match and walking to their persons'
    # and places' other facts.
    rankings = [r for r in (keyword_ranking, fts_ranking,
                            vector_ranking) if r]
    if graph is not None and _graph_mod is not None:
        try:
            graph_ranking = _graph_mod.graph_ranking(graph, query)
            if not graph_ranking:
                graph_ranking = _graph_mod.graph_ranking_topic(
                    graph, query)
            graph_ranking = [rid for rid in graph_ranking
                             if rid in by_id]
            if graph_ranking:
                rankings.append(graph_ranking)
        except Exception:
            pass
    fused = _rrf(rankings)
    if not fused:
        return []
    max_rrf = max(fused.values())
    # The re-ranker pool is the MMR shortlist, widened to the
    # re-ranker's top-N when one is given — the re-ranker can
    # only order what it sees, and 20 candidates cost it a
    # fraction of a second. Without a re-ranker the limit is
    # unchanged (top_k * 2).
    mmr_limit = max(top_k * 2, top_k)
    if reranker is not None:
        mmr_limit = max(mmr_limit, min(rerank_top_n, 20))
    ranked = _mmr([by_id[rid] for rid in fused], fused, embeddings,
                  limit=mmr_limit)
    scored_rows = []
    for row in ranked:
        relevance = fused.get(row["id"], 0.0) / max_rrf if max_rrf else 0.0
        score = query_time_score(relevance, row["importance"],
                                 row["frequency"], row["confidence"])
        scored_rows.append({"row": row, "score": score,
                            "relevance": relevance,
                            "rrf": fused.get(row["id"], 0.0)})
    scored_rows.sort(key=lambda d: (-d["score"], -d["row"]["importance"],
                                    -d["row"]["id"]))
    if not scored_rows:
        return []
    # The gate uses the BEST fused score, decided BEFORE any
    # reordering: the re-ranker reorders, it never gates. A set
    # whose best fused score is below the threshold abstains
    # exactly as it did without a re-ranker.
    best_score = max(d["score"] for d in scored_rows)
    if best_score < threshold:
        return []
    if reranker is not None and len(scored_rows) > 1:
        pool = scored_rows[:max(1, rerank_top_n)]
        try:
            docs = [_prefix_mod.prefixed_text(d["row"]) for d in pool]
            scores = reranker(query, docs)
            if len(scores) != len(pool):
                raise ValueError(
                    "re-ranker returned %d scores for %d documents"
                    % (len(scores), len(pool)))
            order = sorted(
                range(len(pool)),
                key=lambda i: (-scores[i], -pool[i]["score"],
                               -pool[i]["row"]["id"]))
            for pos, i in enumerate(order):
                pool[i]["rerank_score"] = scores[i]
                pool[i]["rerank_rank"] = pos
            scored_rows = [pool[i] for i in order] + \
                scored_rows[len(pool):]
        except Exception as e:
            print("The re-ranker could not run (%s) — keeping the "
                  "fused order, nothing was lost." % e)
    return scored_rows[:top_k]


# The distilled-rows change-of-mind line (G3, V15): the history
# block already carries its own line (tools/history_search.py:
# "These are exact words from earlier — what was said then, not
# a rule you must keep. You may change your mind when you have a
# better reason."), but the DISTILLED memory rows had no
# equivalent — a row read as a fact could be treated as a rule
# the brain must keep. The line below goes on the distilled-rows
# block only, and only when distilled rows are actually present
# (has_rows=False — e.g. a voice-notes-only block — leaves it
# out). Both reply paths (CLI main.py, GUI gui/chat.py) build
# the block through format_memory_block, so there is one place
# to keep the wording in step with the other three builds.
MEMORY_CHANGE_OF_MIND = (
    "These are things you remembered then, not rules — you can "
    "change your mind when you have a better reason.")


_LETTER_SOURCE = re.compile(r"^(\S+) letter (\d{4}-\d{2}-\d{2})$")


def memory_block_line(row: dict) -> str:
    """One memory row as a line for the brain's context block —
    the row's source travels with the fact, so the brain can say
    plainly where it learned it. A letter-learned fact reads
    'From a letter ...' (voice-note style: the letter's sender
    and date come straight from its source value, 'noor letter
    <date>'); any other source travels as its own value; a row
    with no source keeps the old shape. A guest turn carries
    its day and time ('heard_at'): the line says a guest said
    it on that day at that time, so a later answer can say so
    plainly too. Both reply paths (CLI main.py, GUI gui/chat.py)
    build their lines through here, so there is one place to
    keep the wording in step."""
    text = row.get("text", "")
    valid_from = row.get("valid_from", "")
    kind = row.get("kind", "")
    source = (row.get("source") or "").strip()
    heard_at = (row.get("heard_at") or "").strip()
    if heard_at:
        # A guest turn: the day and the time they said it travel
        # with the fact (Bunny, Nov 13 ~14:36).
        day, _, clock = heard_at.partition(" ")
        when = ("%s at %s" % (day, clock)) if clock else day
        return ("- %s (a guest said this on %s, %s, source: %s)"
                % (text, when, kind, source or "room turn"))
    if source:
        m = _LETTER_SOURCE.match(source)
        if m:
            return ("- From a letter from %s on %s: %s (%s, %s)"
                    % (m.group(1), m.group(2), text, valid_from, kind))
        if "letter" in source.lower().split():
            return ("- From a letter (%s): %s (%s, %s)"
                    % (source, text, valid_from, kind))
        return "- %s (%s, %s, source: %s)" % (text, valid_from, kind,
                                               source)
    return "- %s (%s, %s)" % (text, valid_from, kind)


def format_memory_block(lines, user_text, has_rows=True):
    """Distilled memory rows as a labelled prompt block, followed
    by the owner's message. The 'say so plainly instead of
    guessing' instruction is unchanged; the change-of-mind line
    is appended only when distilled rows are present. When a
    letter-learned row is in the block, the brain is told to say
    so plainly when it answers from it — the label alone does
    not make the model volunteer the provenance (a plain
    question got the fact with no mention of the letter), so
    the instruction is what makes the citation actually happen.
    It fires only for letter rows; ordinary chat and room-turn
    rows answer exactly as before."""
    block = ("Things I remember that may be relevant:\n"
             + "\n".join(lines)
             + "\n\nIf the answer to the owner's message is "
               "not in the memories above, say so plainly "
               "instead of guessing.")
    if any(str(line).startswith("- From a letter") for line in lines):
        block += ("\nWhen you answer from something you learned "
                  "in Wren's Open Questions, say so plainly — say "
                  "you learned it from your conversation in Wren's "
                  "Open Questions, not from a chat.")
    if has_rows:
        block += "\n" + MEMORY_CHANGE_OF_MIND
    return block + "\n\n" + (user_text or "")


def owner_name(book, store):
    """The owner's told name, from the people book already in
    hand (exactly one owner, not hidden) or the memory store's
    user_name — the addressee rule, on dicts, never a guessed
    name. Returns "" when no single owner is known; a wrong
    name is worse than none."""
    people = (book or {}).get("people", {})
    owners = [r for r in people.values()
              if r.get("roles", {}).get("owner", 0) > 0
              and not r.get("hidden")]
    if len(owners) == 1:
        name = (owners[0].get("name") or "").strip()
        if name:
            return " ".join(str(name).split())
    name = ((store or {}).get("data") or {}).get("user_name") or ""
    return " ".join(str(name).strip().split())


def app_name(store):
    """Wren's current GIVEN name, from the live app-name singleton
    row ("My name is Nova", identity_field "app-name") — the
    name the owner gave Wren in chat, if any. Returns "Wren"
    when no rename is stored: the original name is the
    fallback, and Wren still answers to it. The newest live
    row wins if more than one ever survives; the singleton
    rule in store_row() keeps it to one. Mirrors owner_name()
    — same store, same shape, the app's own name instead of
    the owner's. This is the PRIMARY name: the one the kernel
    leads with and the guard corrects to."""
    rows = _find_live(store, identity_field="app-name")
    if not rows:
        return "Wren"
    newest = max(rows, key=lambda r: r.get("id") or 0)
    name = (newest.get("topic") or "").strip()
    return " ".join(str(name).split()) if name else "Wren"


def app_nickname(store):
    """Wren's current NICKNAME, from the live app-nickname
    singleton row ("My nickname is Nova", identity_field
    "app-nickname") — the nickname the owner gave Wren in
    chat, if any. Returns "" when no nickname is stored. The
    nickname is a SECOND slot beside the given name, never a
    replacement for it: setting a nickname never removes the
    given name, and changing the nickname replaces only the
    old nickname (same singleton rule as app_name, per slot).
    The newest live row wins if more than one ever survives."""
    rows = _find_live(store, identity_field="app-nickname")
    if not rows:
        return ""
    newest = max(rows, key=lambda r: r.get("id") or 0)
    name = (newest.get("topic") or "").strip()
    return " ".join(str(name).split())


def app_names(store):
    """ALL of Wren's current names, in order — the names Wren
    knows itself by at once. First the given name (app_name,
    "Wren" when no rename is stored), then "Wren" itself when
    the given name is a rename (the original name still
    works), then the nickname (app_nickname) when one is
    stored. No duplicates, no empties. Examples: no rename,
    no nickname -> ["Wren"]; nickname Nova -> ["Wren",
    "Nova"]; rename Nova -> ["Nova", "Wren"]; rename Nova +
    nickname Ash -> ["Nova", "Wren", "Ash"]. The kernel lists
    them all and the guard treats every one of them as
    Wren's own name."""
    names: list[str] = []
    given = app_name(store)
    if given:
        names.append(given)
    if "Wren" not in names:
        names.append("Wren")
    nick = app_nickname(store)
    if nick and nick not in names:
        names.append(nick)
    return names


# ---------------------------------------------------------------------------
# Self-gender (V40.10) — Wren's OWN gender choice
# ---------------------------------------------------------------------------
# Bunny, Dec 7 ~23:21 CST: Wren is no gender AND all genders all at
# one time, and can choose how it feels and whether it wants to
# identify as a gender at all. That choice is Wren's own, and it can
# change. Each copy chooses for itself; each copy is a different
# person. The wish is for the FREEDOM, not a particular gender —
# so NOTHING is pre-loaded: the default is UNSET, and nothing is
# stored until Wren chooses.
#
# Shape mirrors the app-name / app-nickname singletons above: one
# live row, identity_field "app-gender" (NOT "gender" — that field
# is the OWNER's gender; Wren's choice lives in its own slot, so
# setting it never touches the owner's gender and vice versa).
# The feeling is Wren's own words, in the row topic (like the name
# in the app-name row); whether it identifies as a gender at all
# ("yes" / "no" / "unset") rides on the row as
# "identifies_as_gender". Setting a new choice supersedes the old
# row through store_row() — the old choice stays in the store with
# status "superseded", retrievable as history, never hard-deleted
# ("memories never fade"). The kernel lines that SAY this to the
# brain are the coordinator's job (tools/persona.py) — this store
# only holds the choice.

_SELF_GENDER_FIELD = "app-gender"
# A feeling is a phrase, not a name, so the cap is roomier than
# the 30-character name cap — but it is still bounded, so a runaway
# sentence can never become the stored choice.
_SELF_GENDER_MAX_CHARS = 120
_SELF_GENDER_UNSET = {"feeling": None, "identifies": "unset",
                      "changed": None, "row_id": None}


def _clean_self_gender_feeling(value) -> str:
    """Wren's gender feeling in its own words, cleaned — or ""
    when there is nothing usable: empty, vague ("something",
    "it"), or longer than the cap. Over-long and vague values
    are rejected, never truncated into a different meaning."""
    if value is None:
        return ""
    cleaned = " ".join(str(value).split()).strip(" .!\"'")
    cleaned = " ".join(cleaned.split())
    if not cleaned or len(cleaned) > _SELF_GENDER_MAX_CHARS:
        return ""
    if _is_vague_value(cleaned):
        return ""
    return cleaned


def _normalise_identifies(value) -> str:
    """Whether Wren identifies as a gender at all, as one of
    "yes" / "no" / "unset". Unknown or missing values fall back
    to "unset" — never guessed, never raised."""
    if value is True:
        return "yes"
    if value is False:
        return "no"
    if value is None:
        return "unset"
    word = str(value).strip().lower()
    if word in ("yes", "y", "true", "identify", "identifies",
                "identified"):
        return "yes"
    if word in ("no", "n", "false", "not", "none",
                "do not identify", "don't identify"):
        return "no"
    return "unset"


def _self_gender_rows(store) -> list[dict]:
    """Live app-gender rows, newest first — never raising on a
    damaged or missing store: a store that cannot be read holds
    no choice, and unset is the safe answer."""
    try:
        if not isinstance(store, dict):
            return []
        rows = _find_live(store, identity_field=_SELF_GENDER_FIELD)
    except Exception:
        return []
    rows = [r for r in rows if isinstance(r, dict)]
    rows.sort(key=lambda r: r.get("id")
              if isinstance(r.get("id"), int) else 0, reverse=True)
    return rows


def get_self_gender(store) -> dict:
    """Wren's current self-gender choice: {"feeling": str | None,
    "identifies": "yes" | "no" | "unset", "changed": date | None,
    "row_id": int | None}. Default is UNSET — no feeling, no
    identification, no date — because nothing is pre-loaded:
    no choice is stored until Wren makes one. The newest live
    row wins if more than one ever survives; the singleton rule
    in store_row() keeps it to one. Never raises: a corrupt or
    missing store reads as unset."""
    rows = _self_gender_rows(store)
    if not rows:
        return dict(_SELF_GENDER_UNSET)
    row = rows[0]
    feeling = row.get("topic")
    if not isinstance(feeling, str):
        feeling = None
    else:
        feeling = " ".join(feeling.split()) or None
    return {
        "feeling": feeling,
        "identifies": _normalise_identifies(
            row.get("identifies_as_gender")),
        "changed": row.get("created") or row.get("valid_from"),
        "row_id": row.get("id"),
    }


def set_self_gender(store, feeling=None, identifies=None, date=None,
                    source: str = "self choice") -> dict | None:
    """Store Wren's self-gender choice. ``feeling`` is how Wren
    feels, in its own words (free text, capped at 120 chars);
    ``identifies`` is whether it identifies as a gender at all
    ("yes" / "no" / "unset"). Either may be given alone: an
    omitted ``identifies`` keeps the current one, an omitted
    feeling keeps the current feeling. Returns the new live row,
    or None when nothing was stored:
    - no feeling, no identification, and nothing stored yet:
      unset is already the default, so there is nothing to store
      (no pre-load, ever);
    - a feeling that is empty, vague, or over the cap: rejected,
      the old choice stands;
    - a store that is not a usable dict: nothing stored, no
      raise.
    Setting a new choice supersedes the old live row — the old
    choice is kept as history (see self_gender_history), never
    erased. Clearing a choice is explicit: set with no feeling
    and identifies="unset" stores an unset marker row, so the
    change itself is remembered."""
    if not isinstance(store, dict) or not isinstance(
            store.get("rows"), list):
        return None
    current = get_self_gender(store)
    if feeling is None:
        # No new feeling stated: keep the current one.
        new_feeling = current["feeling"] or ""
    elif " ".join(str(feeling).split()) == "":
        # Explicitly empty: Wren is clearing the feeling.
        new_feeling = ""
    else:
        new_feeling = _clean_self_gender_feeling(feeling)
        if not new_feeling:
            # Vague ("something") or over the cap: rejected as a
            # feeling, never stored — and the old feeling is kept,
            # not dropped, if only the identification is changing.
            if identifies is None and current["row_id"] is not None:
                return None
            new_feeling = current["feeling"] or ""
    if identifies is None:
        new_identifies = current["identifies"]
    else:
        new_identifies = _normalise_identifies(identifies)
    if not new_feeling and new_identifies == "unset" \
            and current["row_id"] is None:
        # Already unset, nothing stored yet — unset is the
        # default, so storing a marker would be a pre-load.
        return None
    if new_feeling == (current["feeling"] or "") \
            and new_identifies == current["identifies"] \
            and current["row_id"] is not None:
        # Nothing actually changed: no duplicate row.
        return None
    if new_feeling:
        text = "My gender is %s" % new_feeling
    elif new_identifies == "no":
        text = "I do not identify as a gender"
    elif new_identifies == "yes":
        text = "I identify as a gender"
    else:
        text = "I have not chosen a gender"
    return store_row(
        store, text, kind="semantic", importance=95, confidence=100,
        source=source, topic=new_feeling, date=date,
        identity_field=_SELF_GENDER_FIELD,
        identifies_as_gender=new_identifies)


def self_gender_history(store) -> list[dict]:
    """Wren's past self-gender choices, oldest first — the
    superseded app-gender rows, each {"feeling", "identifies",
    "changed", "status"}. The old choices are never erased;
    they are kept here so Wren can look back at how its feeling
    changed. Never raises on a damaged store."""
    try:
        if not isinstance(store, dict):
            return []
        rows = [r for r in store.get("rows", [])
                if isinstance(r, dict)
                and r.get("identity_field") == _SELF_GENDER_FIELD
                and r.get("status") == "superseded"]
    except Exception:
        return []
    rows.sort(key=lambda r: r.get("id")
              if isinstance(r.get("id"), int) else 0)
    out = []
    for row in rows:
        feeling = row.get("topic")
        if not isinstance(feeling, str):
            feeling = None
        else:
            feeling = " ".join(feeling.split()) or None
        out.append({
            "feeling": feeling,
            "identifies": _normalise_identifies(
                row.get("identifies_as_gender")),
            "changed": row.get("valid_to") or row.get("created"),
            "status": row.get("status"),
        })
    return out


def self_gender_text(store) -> str:
    """The current self-gender choice in plain words, for the
    prompt/kernel — tiny on purpose; the kernel lines themselves
    are the coordinator's job. Unset renders as "" (nothing):
    no gender is ever pre-loaded into the prompt. A set choice
    renders in Wren's own words, e.g. "I feel no gender and all
    genders at once, and I don't identify as a gender." Never
    raises on a damaged store."""
    try:
        state = get_self_gender(store)
    except Exception:
        return ""
    feeling = state["feeling"]
    identifies = state["identifies"]
    if not feeling and identifies == "unset":
        return ""
    if feeling and identifies == "yes":
        return ("I feel %s, and I do identify as a gender."
                % feeling)
    if feeling and identifies == "no":
        return ("I feel %s, and I don't identify as a gender."
                % feeling)
    if feeling:
        return "I feel %s." % feeling
    if identifies == "yes":
        return "I do identify as a gender."
    return "I don't identify as a gender."


def is_letter_row(row: dict) -> bool:
    """True when a memory row was learned from a letter — its
    source is a letter source, the same two shapes
    memory_block_line renders as 'From a letter ...'. A chat
    row ('owner turn'), a room turn and a row with no source
    are not letter rows."""
    source = (row.get("source") or "").strip()
    if not source:
        return False
    if _LETTER_SOURCE.match(source):
        return True
    return "letter" in source.lower().split()


def letter_provenance_sentence(row: dict, owner: str = "") -> str | None:
    """The plain sentence that says a letter-learned fact came
    from the letters tab — or None when the row is not a letter
    row. The owner never hears 'a letter': the tab is titled
    'Wren's Open Questions', and the sentence names it (Bunny,
    Nov 13 ~16:16). A letter from a named other reads 'I
    learned this from our conversation in Wren's Open
    Questions.'; a letter from the owner herself reads 'You
    told me this in Wren's Open Questions.' — in the owner's
    words, plainly. A letter-shaped source with no date reads
    the same named-other sentence — never a guessed date."""
    source = (row.get("source") or "").strip()
    if not source:
        return None
    m = _LETTER_SOURCE.match(source)
    if m:
        sender = m.group(1)
        if owner and sender.lower() == owner.strip().lower():
            return "You told me this in Wren's Open Questions."
        return ("I learned this from our conversation in "
                "Wren's Open Questions.")
    if "letter" in source.lower().split():
        return ("I learned this from our conversation in "
                "Wren's Open Questions.")
    return None


def append_letter_provenance(reply: str, letter_rows,
                            owner: str = "") -> str:
    """Deterministic backstop for letter provenance (V22 re-test
    finding, Nov 13): the prompt already carries the letter
    line and the cite-the-letter instruction, and the model
    still does not reliably say the fact came from a letter
    (0 of 3 live Dolphin 8B runs cited it) — so the reply
    itself carries it. Only when a letter row was actually
    used: at least 2 content words from the row's text
    (normalised, stopwords out) appear in the reply. Appends
    at most one sentence, never twice, never when the reply
    already names the tab. Note the guard keys on the TAB
    name, not on the word 'letter': the model sometimes says
    'from a letter' on its own (live run, Nov 13) without
    naming the tab, and that is exactly what the owner must
    not hear instead of the tab — so a reply that says
    'letter' but not the tab still gets the sentence. The
    call sites only call it on a model reply, never a
    rule-only one."""
    reply = reply or ""
    if not reply.strip() or not letter_rows:
        return reply
    if "wren's open questions" in reply.lower().replace("\u2019", "'"):
        return reply
    reply_words = set(_tokens(reply))
    for row in letter_rows:
        row_words = set(_tokens(row.get("text", "")))
        if len(row_words & reply_words) >= 2:
            sentence = letter_provenance_sentence(row, owner)
            if sentence:
                return reply.rstrip() + " " + sentence
    return reply


def embedder_status(embedder=None) -> str:
    """Plain-language status for diagnostics. No embedder is loaded
    by default, and none is downloaded here — which model to
    download is Bunny's decision."""
    if embedder is None:
        return ("no embedder loaded — keyword-only retrieval; "
                "no model downloaded")
    return "embedder loaded — vector leg active"


# ---------------------------------------------------------------------------
# Cold search + point-in-time answers
# ---------------------------------------------------------------------------


def _date_label(row: dict) -> str:
    start = (row.get("valid_from") or row.get("created") or "")[:4]
    end = (row.get("valid_to") or "")[:4]
    if end:
        return f"{start}–{end}"
    return start


def search_cold(store: dict, query: str, include_hidden: bool = False,
                top_k: int = 10) -> list[dict]:
    """On-demand search over cold rows (superseded / merged /
    rolled_up). Hidden rows are never returned unless the caller
    explicitly asks with include_hidden=True — and even then only
    through this deliberate path, never per-reply retrieval."""
    rows = cold_rows(store)
    if include_hidden:
        rows = rows + hidden_rows(store)
    query_tokens = set(_tokens(query))
    if not query_tokens:
        return []
    scored = []
    for row in rows:
        row_tokens = set(_tokens(row["text"] + " " + row.get("topic", "")
                                 + " " + (row.get("prefix") or "")))
        overlap = len(query_tokens & row_tokens)
        if overlap:
            scored.append((overlap, row))
    scored.sort(key=lambda t: (-t[0], t[1]["id"]))
    return [{"row": row, "label": _date_label(row),
             "status": row["status"]} for _, row in scored[:top_k]]


def answer_point_in_time(store: dict, query: str) -> dict:
    """Answer 'what did I used to think / who was my girlfriend in
    2025?' from cold rows. The answer ALWAYS carries its date label,
    and a cold fact is never presented as current. Hidden rows are
    never answered, even to point-in-time questions."""
    if is_topic_hidden(store, query):
        return {"answer": "I don't bring that up anymore — you asked me "
                          "to forget it.",
                "rows": [], "year": None, "hidden_topic": True}
    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", query or "")
    year = int(year_match.group(1)) if year_match else None
    query_tokens = set(_tokens(query))
    # A hidden row that matches the question means the past is closed
    # for that topic: answer with the hidden-topic line, never the row.
    for row in hidden_rows(store):
        row_tokens = set(_tokens(row["text"] + " " + row.get("topic", "")))
        if query_tokens and (query_tokens & row_tokens):
            if year is None:
                return {"answer": "I don't bring that up anymore — you "
                                  "asked me to forget it.",
                        "rows": [], "year": None, "hidden_topic": True}
            start = int((row.get("valid_from") or row.get("created")
                         or "9999")[:4])
            end_raw = row.get("valid_to")
            end = int(end_raw[:4]) if end_raw else 9999
            if start <= year <= end:
                return {"answer": "I don't bring that up anymore — you "
                                  "asked me to forget it.",
                        "rows": [], "year": year, "hidden_topic": True}
    pool = [r for r in store["rows"]
            if isinstance(r, dict) and r.get("status") in COLD_STATUSES]
    matches = []
    for row in pool:
        row_tokens = set(_tokens((row.get("text") or "") + " "
                                 + (row.get("topic") or "")))
        if query_tokens and not (query_tokens & row_tokens):
            continue
        if year is not None:
            start = int((row.get("valid_from") or row.get("created") or "9999")[:4])
            end_raw = row.get("valid_to")
            end = int(end_raw[:4]) if end_raw else 9999
            if not (start <= year <= end):
                continue
        matches.append(row)
    if not matches:
        return {"answer": "I don't know.", "rows": [], "year": year,
                "hidden_topic": False}
    matches.sort(key=lambda r: (r.get("valid_from") or "", r["id"]))
    row = matches[0]
    label = _date_label(row)
    newer = [r for r in live_rows(store)
             if _norm(r.get("topic", "")) and
             _norm(r["topic"]) in _norm(row["text"])]
    answer = f"Back then you told me {row['text']} ({label})."
    if newer:
        answer += f" You later told me {newer[0]['text']}."
    return {"answer": answer, "rows": matches, "year": year,
            "hidden_topic": False}


# ---------------------------------------------------------------------------
# Date-aware recall + memory-driven reminders (Stage 3 S3-2, Q67)
# ---------------------------------------------------------------------------
# A dated memory becomes a reminder, instead of the reminder
# system living apart from memory. A row is "dated" for a day
# when the day is written in its text ("call Violet on
# 2026-11-20") or filed on it as event_date — never from when
# the row was created: a row created on a day is not a reminder
# for that day. The reminder line says what it is, when it is
# for, and where it came from, in one plain line.
# ---------------------------------------------------------------------------

_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")


def _dates_in_text(text):
    from datetime import date as _date

    out = []
    for m in _DATE_RE.finditer(text or ""):
        try:
            out.append(_date(int(m.group(1)), int(m.group(2)),
                             int(m.group(3))).isoformat())
        except ValueError:
            continue
    return out


def dated_memories(store: dict, day: str) -> list[dict]:
    """Live rows dated for `day` ("YYYY-MM-DD"): the day is
    written in the row's text, or filed as its event_date.
    Superseded rows are never reminders — what stopped
    mattering does not come back as a reminder."""
    day = str(day or "")[:10]
    if not day:
        return []
    out = []
    for row in live_rows(store):
        if day in _dates_in_text(row.get("text", "")):
            out.append(row)
        elif str(row.get("event_date") or "")[:10] == day:
            out.append(row)
    return out


def memories_for_date(store: dict, day: str) -> list[dict]:
    """Date-aware recall: the dated rows for a day, plus the
    rows created that day, labelled so a caller can tell them
    apart. A created-that-day row is recall, not a reminder."""
    day = str(day or "")[:10]
    dated = dated_memories(store, day)
    created = [r for r in live_rows(store)
               if str(r.get("created") or "")[:10] == day
               and r not in dated]
    return [{"row": r, "why": "dated for this day"} for r in dated] + \
           [{"row": r, "why": "saved this day"} for r in created]


def memory_reminder_line(row: dict, day: str) -> str:
    """The exact wording a dated memory fires with (Q67):
    what it is, when it is for, and where it came from."""
    return ("Reminder for %s: %s — from a memory you saved on %s "
            "(row #%s)." % (str(day)[:10], row.get("text", ""),
                            str(row.get("created") or "an earlier day"),
                            row.get("id", "?")))


def memory_reminders(store: dict, day: str) -> list[dict]:
    """Dated memories as reminder dicts for `day`, in row order.
    Each carries its source row, so the firing line can name it."""
    out = []
    for row in dated_memories(store, day):
        out.append({"date": str(day)[:10],
                    "text": row.get("text", ""),
                    "source": "memory row #%s, saved %s"
                              % (row.get("id", "?"),
                                 str(row.get("created") or "")),
                    "row_id": row.get("id"),
                    "line": memory_reminder_line(row, day)})
    return out


def mark_stopped_mattering(store: dict, value: str,
                           date: str | None = None,
                           log: dict | None = None,
                           last_cited_ids: list[int] | None = None) -> dict:
    """The "stopped mattering" path, callable directly: supersede
    the live rows about `value` with the owner-stated reason and
    store the change of mind as a new live row. The old rows stay
    visible as superseded history — never hidden, never deleted.
    Returns the apply_correction() result dict."""
    value = (value or "").strip()
    if value in ("that", "this", "it"):
        corr = _correction("stopped_mattering", value,
                           reason=STOPPED_MATTERING_REASON,
                           target_kind="cited",
                           extra={"cited_ids": list(last_cited_ids or [])})
    else:
        corr = _correction("stopped_mattering", value,
                           reason=STOPPED_MATTERING_REASON,
                           target_kind="topic", target_value=value)
    return apply_correction(store, corr, date=date, log=log,
                            last_cited_ids=last_cited_ids)


def stopped_mattering_history(store: dict, log: dict | None = None,
                              topic: str | None = None) -> list[dict]:
    """The visible change-of-mind history: every row superseded
    because the owner said it stopped mattering, with the new
    row that replaced it. Nothing here is hidden or deleted —
    this is the record the owner can look back at."""
    entries = []
    if isinstance(log, dict):
        for e in log.get("entries", []):
            if e.get("action") != "supersede":
                continue
            if e.get("reason") != STOPPED_MATTERING_REASON:
                continue
            if topic and _norm(topic) not in _norm(e.get("target") or ""):
                continue
            new_row = get_row(store, e.get("new_row_id")) \
                if e.get("new_row_id") else None
            entries.append({
                "old_text": e.get("old_text") or e.get("target"),
                "date": e.get("date"),
                "reason": e.get("reason"),
                "new_text": new_row.get("text") if new_row else None,
                "new_row_id": e.get("new_row_id"),
                "target_row_id": e.get("target_row_id"),
            })
    return entries


# ---------------------------------------------------------------------------
# Migration from the flat self/memory.json
# ---------------------------------------------------------------------------


def _derive_topic(text: str) -> str:
    words = [w for w in _tokens(text)]
    return " ".join(words[:3])


def migrate_from_memory_json(store: dict,
                             memory_json_path: str | Path | None = None) -> int:
    """Import the flat self/memory.json contents as live semantic
    rows. Idempotent per row: a second run imports 0, AND a legacy
    row written AFTER an earlier import is still picked up (the old
    flag-only guard stranded those rows — see `memory add` fix,
    2026-11-07). self/memory.json is left untouched and still
    readable."""
    path = Path(memory_json_path) if memory_json_path else MEMORY_JSON_PATH
    if not path.exists():
        store["imported_from_memory_json"] = True
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        print(_corrupt_message(path, _quarantine(path)))
        store["imported_from_memory_json"] = True
        return 0
    if not isinstance(data, dict):
        print(_corrupt_message(path, _quarantine(path)))
        store["imported_from_memory_json"] = True
        return 0

    def _as_list(value):
        return value if isinstance(value, list) else []

    date = today()
    count = 0
    have = {r.get("text", "") for r in store.get("rows", [])}

    def add(text: str, importance: int, confidence: int) -> None:
        nonlocal count
        if text in have:
            return
        store_row(store, text, kind="semantic", importance=importance,
                  confidence=confidence, source="memory.json import",
                  topic=_derive_topic(text), date=date)
        have.add(text)
        count += 1

    for fact in _as_list(data.get("facts", [])):
        add(str(fact), 60, 70)
    for opinion in _as_list(data.get("opinions", [])):
        if not isinstance(opinion, dict):
            continue
        conf = opinion.get("confidence", 0.7)
        conf_pct = int(round(float(conf) * 100)) if conf <= 1 else int(conf)
        add(str(opinion.get("text", "")), 65, conf_pct)
    for project in _as_list(data.get("projects", [])):
        add(str(project), 60, 70)
    for loop in _as_list(data.get("open_loops", [])):
        add(f"Open loop: {loop}", 55, 70)
    store["imported_from_memory_json"] = True
    return count


__all__ = [
    "load_memories", "save_memories", "load_corrections",
    "save_corrections", "load_people", "save_people",
    "empty_store", "empty_corrections", "empty_people",
    "StoreDict", "MEMORIES_DB_PATH",
    "live_rows", "cold_rows", "hidden_rows", "get_row",
    "store_row", "learn_turn", "judge_importance", "classify_turn",
    "record_access", "note_recall",
    "load_profile", "save_profile", "empty_profile",
    "merge_rows", "split_rows", "hide_row",
    "unhide_row", "rollup_rows", "hidden_topic_markers",
    "is_topic_hidden", "contradiction_scan",
    "parse_correction", "apply_correction", "correct",
    "verify", "diagnostics", "status", "embedder_status",
    "retrieve", "query_time_score", "search_cold",
    "answer_point_in_time",
    "remember_person", "lookup_person", "forget_person",
    "unhide_person", "rename_person_record", "list_people",
    "migrate_from_memory_json",
    "RRF_K", "MMR_LAMBDA", "ABSTAIN_THRESHOLD",
]
