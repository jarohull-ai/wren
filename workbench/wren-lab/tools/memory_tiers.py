"""Tier memory for Wren PC (V15, #20) — pinned profile, weekly
promotion, entity index, cold/entity search.

Stable identity / preference / relationship facts are promoted
weekly into a pinned profile block that is always in the prompt,
fitted to a tier-scaled token cap, never split mid-sentence.
An entity index over rows lets a question reach the rows about
one person or thing directly. Cold rows (superseded, merged,
rolled up) are searchable on demand, never per-reply.

Pure data work on the JSON store. The weekly promotion pass
runs from the day-review path; the profile block goes into the
prompt assembly (main.py / gui/chat.py).

Stdlib only. Never raises.
"""

import re
from datetime import date, timedelta

# Token cap for the profile block, by hardware tier (characters
# are used as the rough token proxy: ~4 chars per token).
PROFILE_CHAR_CAPS = {"low": 800, "mid": 1600, "high": 3200}
PROMOTION_MIN_IMPORTANCE = 80
PROMOTION_KINDS = ("semantic", "associative", "episodic")

_ENTITY_WORD_RE = re.compile(r"[A-Za-z][\w'’\-]*")


def _words(text):
    return [w for w in _ENTITY_WORD_RE.findall(text or "")
            if len(w) > 2]


def extract_entities_for_row(row, people_names=()):
    """The entities a row is about: capitalised names, told
    people named in it, and its topic words."""
    text = (row or {}).get("text") or ""
    entities = set()
    for w in _words(text):
        if w[0].isupper():
            entities.add(w)
    for name in people_names or ():
        first = (name or "").split()[0] if name else ""
        if first and first.lower() in text.lower():
            entities.add(name)
    topic = (row or {}).get("topic") or ""
    for w in _words(topic):
        entities.add(w)
    return sorted(entities)


def build_entity_index(store, people_names=()):
    """{entity: [row ids]} over live rows."""
    index = {}
    if not isinstance(store, dict):
        return index
    for row in store.get("rows", []):
        if row.get("status") != "live":
            continue
        for ent in extract_entities_for_row(row, people_names):
            index.setdefault(ent, []).append(row.get("id"))
    return index


def entity_lookup(store, entity, people_names=()):
    """The live rows about one entity, newest first."""
    if not isinstance(store, dict) or not entity:
        return []
    index = build_entity_index(store, people_names)
    ids = set(index.get(entity, []))
    if not ids:
        # Case-insensitive fallback: "sam" finds "Sam".
        for key, val in index.items():
            if key.lower() == entity.lower():
                ids.update(val)
    rows = [r for r in store.get("rows", [])
            if r.get("id") in ids and r.get("status") == "live"]
    rows.sort(key=lambda r: (r.get("created") or "", r.get("id", 0)),
              reverse=True)
    return rows


def promotion_reason(row):
    """Why a row is (or is not) a promotion candidate, in plain
    words. Stable, high-importance identity/preference/
    relationship facts only — a one-off remark never promotes."""
    if not isinstance(row, dict):
        return None
    if row.get("status") != "live":
        return None
    if (row.get("importance") or 0) < PROMOTION_MIN_IMPORTANCE:
        return None
    if row.get("kind") not in PROMOTION_KINDS:
        return None
    text = (row.get("text") or "").lower()
    if any(k in text for k in ("user's name is", "user's gender is",
                               "user's sexuality is", "user's ",
                               "user likes", "user dislikes",
                               "user wants", "user believes")):
        return "stable identity/preference fact"
    if row.get("relation"):
        return "stable relationship fact"
    if row.get("kind") == "episodic":
        return "stable episodic fact"
    return None


def promote_to_profile(store, profile=None, today=None):
    """The weekly promotion pass: every promotable live row not
    already in the profile joins it, with its reason. Returns
    (promoted_texts, profile). The profile is the store's own
    profile dict (words + pinned list); callers save it."""
    profile = profile if isinstance(profile, dict) else {}
    pinned = profile.setdefault("pinned", [])
    have = {p.get("text") for p in pinned if isinstance(p, dict)}
    promoted = []
    if isinstance(store, dict):
        for row in store.get("rows", []):
            reason = promotion_reason(row)
            if reason is None:
                continue
            text = row.get("text") or ""
            if text in have:
                continue
            pinned.append({"text": text, "reason": reason,
                           "row_id": row.get("id"),
                           "promoted": today or date.today().isoformat()})
            promoted.append(text)
    return promoted, profile


def build_profile_block(profile, tier="mid"):
    """The pinned profile as a prompt block, fitted to the
    tier-scaled cap, never split mid-sentence. Returns "" when
    there is nothing pinned."""
    if not isinstance(profile, dict):
        return ""
    pinned = [p for p in profile.get("pinned", [])
              if isinstance(p, dict) and p.get("text")]
    if not pinned:
        return ""
    cap = PROFILE_CHAR_CAPS.get(tier, PROFILE_CHAR_CAPS["mid"])
    lines = ["About you (things that stay true):"]
    used = len(lines[0])
    for p in pinned:
        line = "- %s" % p["text"]
        if used + len(line) + 1 > cap:
            break
        lines.append(line)
        used += len(line) + 1
    if len(lines) == 1:
        return ""
    return "\n".join(lines)


# The user model as one inspectable block (Nov 21, 2026 —
# deeper understanding, direction 1): the parts of what
# Wren knows about the owner that do NOT already reach the
# prompt. The pinned profile (stable facts) is the profile
# block above; standing likes and trust have their own
# blocks — none of those are repeated here. What this block
# adds, assembled from the stores that already hold them:
# - relationships, from the people book (name + first note;
#   a hidden person is never named);
# - past misunderstandings and corrections, from the
#   corrections log (the reason, most recent first — what
#   Wren got wrong before, so it does not repeat it).
# Goals, habits and preferences live in the pinned profile
# and the standing-likes block; beliefs that may be wrong
# are flagged by the contradiction scan in the day review,
# not stored here. Fitted to the same tier cap, never split
# mid-sentence. Returns "" when there is nothing to say.
# Never raises.
USER_MODEL_MAX_PEOPLE = 12
USER_MODEL_MAX_CORRECTIONS = 5
USER_MODEL_MAX_UNCERTAIN = 3
USER_MODEL_MAX_WANT = 3


def _reflection_lines(store, ref_kind, limit):
    """The live reflection rows of one kind as prompt lines,
    most recent first, deduped on the text, capped — the
    shared shape for every reflection kind that surfaces in
    the user-model block. Never raises."""
    try:
        rows = [r for r in (store.get("rows") or [])
                if isinstance(r, dict)
                and r.get("status") == "live"
                and r.get("kind") == "reflection"
                and r.get("ref_kind") == ref_kind
                and (r.get("text") or "").strip()]
        rows.sort(key=lambda r: (str(r.get("created") or ""),
                                 r.get("id") or 0),
                  reverse=True)
        lines = []
        seen = set()
        for r in rows:
            text = " ".join(str(r.get("text") or "").split())
            if not text or text in seen:
                continue
            seen.add(text)
            lines.append("- %s" % text)
            if len(lines) >= limit:
                break
        return lines
    except Exception:
        return []


def build_user_model_block(people, corrections, tier="mid", store=None):
    """The user model as a prompt block: relationships + past
    corrections, from the people book and the corrections
    log, plus — when a store is passed — beliefs that may be
    wrong and things still open, flagged as such: the day
    reviews' "uncertain" reflections (a contradiction scan
    found the owner now feels the opposite about a topic)
    and "want" reflections (a live open loop the owner came
    back to). "" when there is nothing to say. Never
    raises."""
    try:
        cap = PROFILE_CHAR_CAPS.get(tier, PROFILE_CHAR_CAPS["mid"])
        sections = []
        # Relationships: name + first note, most-mentioned
        # first, hidden people never named.
        book = (people or {}).get("people") or {}
        if isinstance(book, dict) and book:
            entries = [v for v in book.values()
                       if isinstance(v, dict) and not v.get("hidden")
                       and (v.get("name") or "").strip()]
            entries.sort(key=lambda v: (-(v.get("mentions") or 0),
                                        str(v.get("name") or "")))
            lines = []
            for v in entries[:USER_MODEL_MAX_PEOPLE]:
                name = str(v.get("name") or "").strip()
                notes = [str(n) for n in (v.get("notes") or [])
                         if str(n or "").strip()]
                line = "- %s" % name
                if notes:
                    line += " — %s" % notes[0]
                lines.append(line)
            if lines:
                sections.append(
                    ["People who matter to the owner:"] + lines)
        # Past misunderstandings: the corrections log's
        # reasons, most recent first, deduped.
        log = (corrections or {}).get("entries") or []
        if isinstance(log, list) and log:
            seen = set()
            lines = []
            for entry in reversed(log):
                if not isinstance(entry, dict):
                    continue
                reason = " ".join(
                    str(entry.get("reason") or "").split())
                if not reason or reason in seen:
                    continue
                seen.add(reason)
                lines.append("- %s" % reason)
                if len(lines) >= USER_MODEL_MAX_CORRECTIONS:
                    break
            if lines:
                sections.append(
                    ["Things I got wrong before, so I do not "
                     "repeat them:"] + lines)
        # Beliefs that may be wrong (Nov 21, direction 3):
        # the day reviews' "uncertain" reflections, most
        # recent first — flagged as possibly changed, never
        # as facts. The row text already says so.
        if isinstance(store, dict):
            lines = _reflection_lines(store, "uncertain",
                                      USER_MODEL_MAX_UNCERTAIN)
            if lines:
                sections.append(
                    ["Things that may have changed — flagged by "
                     "the day reviews, not certain:"] + lines)
        # Things still open (Phase 3 fix round, GAP 2): the
        # day reviews' "want" reflections — a live open loop
        # the owner came back to — surface here the same way
        # "uncertain" ones do (same shape, same cap, same
        # most-recent-first order), so the brain sees what is
        # still open without waiting for retrieval to return
        # the row. "Theme" reflections still do not surface.
        if isinstance(store, dict):
            lines = _reflection_lines(store, "want",
                                      USER_MODEL_MAX_WANT)
            if lines:
                sections.append(
                    ["Things that are still open — flagged by "
                     "the day reviews:"] + lines)
        if not sections:
            return ""
        out = []
        used = 0
        for section in sections:
            for line in section:
                if used + len(line) + 1 > cap and out:
                    return "\n".join(out)
                out.append(line)
                used += len(line) + 1
        return "\n".join(out)
    except Exception:
        return ""


def search_cold(store, query, top_k=10):
    """On-demand search over cold rows (superseded / merged /
    rolled up). Never per-reply. Returns [{"row", "status"}]."""
    if not isinstance(store, dict) or not (query or "").strip():
        return []
    query_tokens = set(_words(query.lower()))
    scored = []
    for row in store.get("rows", []):
        if row.get("status") not in ("superseded", "merged",
                                     "rolled_up", "cold"):
            continue
        row_tokens = set(_words(
            ((row.get("text") or "") + " " +
             (row.get("topic") or "")).lower()))
        overlap = len(query_tokens & row_tokens)
        if overlap:
            scored.append((overlap, row))
    scored.sort(key=lambda t: (-t[0], t[1].get("id", 0)))
    return [{"row": row, "status": row.get("status")}
            for _n, row in scored[:top_k]]


def run_weekly_pass(store, profile=None, today=None):
    """The weekly pass in one call: promote + return the report.
    Safe to call daily — promotion only adds what is not already
    pinned, so a second call in the same week changes nothing.

    Stage 2 S7: the pass also re-derives the values synthesis
    (what the owner cares about, from repetition + emphasis,
    deterministic signals only) and stores it on the profile
    with the date — re-derived every pass, never kept as truth
    past its date. A values synthesis that fails never fails
    the pass: the report carries no values instead."""
    promoted, profile = promote_to_profile(store, profile, today)
    values = []
    try:
        from tools import memory_graph as _mg

        values = _mg.synthesize_values(store)
    except Exception:
        values = []
    profile["values"] = {
        "date": today or date.today().isoformat(),
        "values": values}
    return {"promoted": promoted, "pinned_count": len(
        profile.get("pinned", [])), "values": values,
        "profile": profile}


# ---------------------------------------------------------------------------
# Summary verification (Stage 1, memory perfection note §5 Stage 3 /
# automation design pass §2 "Digest verification").
#
# Ported from Neuro Sentin PC's memory_tiers.verify_summary: the
# same deterministic check a daily summary gets before its claims
# enter the store, now applied to Wren's soak/digest summary row
# too. Every CLAIM must share an entity or a >= 3-word overlap
# with a cited source, and no new names, dates, or numbers may
# appear that are not in a source. Claims are checked clause by
# clause — a summary that is half grounded and half invented
# fails, even when the whole text shares words with a source.
# The summary's own date is metadata, not a claim — its numbers
# are allowed. ``allowed_numbers`` (a set of number strings) is
# the same idea for digest counts: the soak digest's "3 turns"
# is a code-computed count of the settled entries, not a claim
# from their text, so the digest passes its counts in.
#
# One refinement over the NS PC original: a clause with fewer
# than three content words grounds when ALL of its words appear
# in a source (a one-word claim — "about: chicken" — cannot
# share three words with anything, but it is fully contained in
# its source when the word is there). A short claim that is not
# contained still fails.
# ---------------------------------------------------------------------------

_VERIFY_STOPWORDS = frozenset(
    "a an the and or but if then else when while of to in on at for "
    "with by from as is are was were be been being am i me my we our "
    "you your he she it its they them his her their this that these "
    "those there here what which who whom how why not no yes do does "
    "did don t s ll re ve d m just like get got make made take takes "
    "took say says said see saw know knew think thought want wants "
    "need needs really very much more most some any all every each "
    "own same other another about into over under after before "
    "between through during without within against among around per "
    "via upon toward towards across behind beyond plus than once "
    "twice where also still even ever only".split())

_CLAUSE_RE = re.compile(r"[;.]|\band\b")
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_NAME_RE = re.compile(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)?\b")
_COMMON_CAP_WORDS = frozenset(
    "I Monday Tuesday Wednesday Thursday Friday Saturday Sunday "
    "January February March April May June July August September "
    "October November December".split())


def _stem_word(token):
    """The same light stemmer as tools/forever_memory._stem: 'like'
    matches 'likes', 'owl' matches 'owls', on both sides."""
    if len(token) > 3 and token.endswith("s") \
            and not token.endswith("ss"):
        return token[:-1]
    return token


def _clause_words(text):
    """Stemmed content words of a clause: lowercase, stopwords
    dropped, single letters dropped."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {_stem_word(w) for w in words
            if len(w) > 1 and w not in _VERIFY_STOPWORDS}


def _summary_numbers_and_names(text):
    """The numbers/dates and capitalised names a text claims."""
    numbers = set(_NUMBER_RE.findall(text or ""))
    numbers |= set(re.findall(r"\b(?:19|20)\d\d\b", text or ""))
    names = set(_NAME_RE.findall(text or ""))
    names -= _COMMON_CAP_WORDS
    names.discard("On")
    return numbers, names


def verify_summary(summary_text, source_rows, day=None,
                   allowed_numbers=None):
    """Deterministic verification BEFORE a summary's claims enter
    the store. Returns (ok, reason). Never raises.

    ``source_rows`` are dicts with a "text" field (memory rows,
    or one combined row holding a whole batch's texts — a batch
    summary's claims are about the batch, so the batch is the
    source). A failed verification keeps the raw episodes and
    drops the synthesis: the digest is advisory, the episodes
    are the record."""
    try:
        if not (summary_text or "").strip():
            return False, "empty summary"
        numbers, names = _summary_numbers_and_names(summary_text)
        if day:
            for part in str(day).split("-"):
                numbers.discard(part)
                numbers.discard(part.lstrip("0") or "0")
        if allowed_numbers:
            numbers -= {str(n) for n in allowed_numbers}
        sources = [s for s in (source_rows or [])
                   if isinstance(s, dict)]
        source_entities = set()
        for src in sources:
            source_entities |= set(
                extract_entities_for_row(src))
        clauses = [c.strip() for c in
                   _CLAUSE_RE.split(summary_text) if c.strip()]
        for clause in clauses:
            clause_words = _clause_words(clause)
            if not clause_words:
                continue  # date prefix / punctuation only, not a claim
            grounded = False
            for src in sources:
                src_words = _clause_words(src.get("text") or "")
                shared = clause_words & src_words
                if len(shared) >= 3 or \
                        (clause_words and clause_words <= src_words):
                    grounded = True
                    break
            if not grounded:
                low_clause = clause.lower()
                if any(ent.lower() in low_clause
                       for ent in source_entities):
                    grounded = True
            if not grounded:
                return False, ("claim not grounded in any source: "
                               "%r" % clause)
        for src in sources:
            src_numbers, src_names = _summary_numbers_and_names(
                src.get("text") or "")
            numbers -= src_numbers
            names -= src_names
        if numbers:
            return False, ("new numbers/dates not in any source: %s"
                           % sorted(numbers))
        if names:
            return False, ("new names not in any source: %s"
                           % sorted(names))
        return True, ("verified against %d source(s)"
                      % len(sources))
    except Exception as e:
        return False, "verification could not run (%s)" % e
