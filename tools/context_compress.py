"""Deterministic context compression for Wren (V40.10).

Compress instead of drop: when the prompt budget fills, the old
context lines are folded into a short summary — oldest first —
instead of being dropped silently. The summary keeps the gist
(who said what, the key facts, the decisions) in plain words,
and points back at the exact original lines, which live on in
the store (forever memory / the chat log) — the summary never
replaces them, it only points at them.

Rules, all deliberate:
- Deterministic: the same lines always fold to the same summary.
  Oldest first, always — no model calls, no model-driven
  decisions about what to compress. A small brain is not reliable
  for bookkeeping, and the brain should not spend its thinking
  on it.
- Hard-capped: the summary is never more than a fixed small
  number of chars, and never more than ~1/4 of the prompt budget
  it is being fitted into.
- The owner's request is never compressed away and never
  shortened here; the kernel is the last thing to go, never the
  first (the callers pop lines from the end of the context, so
  the kernel survives until there is nothing else left).
- Degradation is announced, never silent: every summary carries
  a plain line saying the older context was compressed, so the
  brain knows it is reading a summary, not the full past.
- Never raises: anything unexpected is a dropped summary, never
  a crashed turn. Stdlib only.

The same compress idea, applied to the sight stream, is the
movie running summary at the bottom of this module: a few lines
of what has happened so far while watching a movie (or a game),
updated only when something important happens — a new beat —
never every frame. The detail stays in sight memory; the summary
is the short version Wren can carry in the prompt.
"""

import hashlib
import re

# Hard cap on a summary, in chars. Small on purpose: a summary
# is a gist, not a second copy of the past. The cap is also
# bounded by ~1/4 of the prompt budget it is fitted into (see
# compress_lines), so on a small tier it shrinks further.
SUMMARY_MAX_CHARS = 480
# One folded line contributes at most this many chars of gist:
# the first sentence, cut short. Long lines shrink a lot; short
# lines pass through nearly whole.
GIST_MAX_CHARS = 100
# A folded line keeps at most this many leading words of its
# first sentence — a second brake on a single line eating the
# whole summary.
GIST_MAX_WORDS = 20

# The plain line that announces the compression, carried in
# every summary the prompt sees. Bracketed like the
# request-split note, so it cannot be missed — the brain must
# know it is reading a summary, not the full past.
COMPRESSION_NOTE = (
    "[Older context was compressed into a short summary to fit "
    "— this is a summary of the earlier conversation, not the "
    "full text.]")

# Sentence ends: the first sentence of a line is its gist.
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")

# Movie summary: how many beats the running summary keeps, and
# its char cap. Older beats drop out of the SUMMARY only — the
# detail stays in sight memory, and the superseded summary rows
# stay in the store, so nothing is ever deleted.
MOVIE_MAX_BEATS = 6
MOVIE_SUMMARY_MAX_CHARS = 600
# Two beats are the same beat when their word sets overlap this
# much — the same 0.7 rule sight memory uses for near-duplicate
# sights, so the two layers agree about what counts as "the
# same scene seen again".
_BEAT_SAME_OVERLAP = 0.7


def _first_sentence(text, max_chars=GIST_MAX_CHARS):
    """The first sentence of a line, in plain words, capped.
    A line with no sentence end contributes its leading words.
    Never raises; "" when there is nothing to keep."""
    try:
        text = (text or "").strip()
        if not text:
            return ""
        # A leading "- " bullet or "Name: " speaker tag is part
        # of the gist (who said what) — keep it.
        if text.startswith("- "):
            text = text[2:].strip()
        parts = _SENTENCE_END_RE.split(text, maxsplit=1)
        first = parts[0].strip() if parts else ""
        if not first:
            first = text
        words = first.split()
        if len(words) > GIST_MAX_WORDS:
            first = " ".join(words[:GIST_MAX_WORDS])
        if len(first) > max_chars:
            first = first[:max_chars].rstrip()
        return first
    except Exception:
        return ""


def _word_set(text):
    """Lowercased content words of a text, for overlap checks.
    Never raises."""
    try:
        words = re.findall(r"[a-z0-9']+", (text or "").lower())
        return set(words)
    except Exception:
        return set()


def _overlap(a, b):
    """Jaccard overlap of two word sets, 0.0 to 1.0. Two empty
    sets are the same (1.0); an empty set against a non-empty
    one is nothing alike (0.0). Never raises."""
    try:
        if not a and not b:
            return 1.0
        if not a or not b:
            return 0.0
        return len(a & b) / len(a | b)
    except Exception:
        return 0.0


def _range_id(lines):
    """Deterministic id for a folded range: the same lines
    always fold under the same id, so a summary can point back
    at its exact originals. Never raises."""
    try:
        joined = "\n".join(str(line) for line in (lines or []))
        digest = hashlib.sha256(joined.encode("utf-8", "replace"))
        return "ctx-" + digest.hexdigest()[:10]
    except Exception:
        return "ctx-unknown"


def compress_lines(lines, budget_chars):
    """Fold a list of dropped context lines into a short summary.

    Oldest first, always: the first bullet is the oldest line's
    gist, so the summary reads in the order the conversation
    happened. Each line contributes its first sentence only.
    The summary is hard-capped at min(SUMMARY_MAX_CHARS,
    budget_chars // 4) — never more than ~1/4 of the prompt
    budget. Lines past the cap are still folded (their exact
    words live on in the store under the same range id); the
    summary only ever shows the oldest ones that fit.

    Returns a dict: {"text", "range_id", "line_count",
    "lines_covered", "chars", "lines"}. "text" is "" when there
    is nothing to fold (no lines, or no budget for even the
    note). "lines" is a copy of the exact original lines, so
    the caller can file them under the range id for restore.
    Never raises, never calls a model."""
    try:
        originals = [str(line) for line in (lines or [])]
    except Exception:
        originals = []
    range_id = _range_id(originals)
    result = {"text": "", "range_id": range_id,
              "line_count": len(originals), "lines_covered": 0,
              "chars": 0, "lines": list(originals)}
    try:
        if not originals:
            return result
        try:
            budget_chars = int(budget_chars)
        except Exception:
            budget_chars = 0
        cap = min(SUMMARY_MAX_CHARS, max(0, budget_chars) // 4)
        note = COMPRESSION_NOTE + " Range: " + range_id + "."
        if cap < len(note) + 4:
            # Not even room for the note and one short bullet:
            # no summary at all, rather than a summary that
            # lies about being complete.
            return result
        bullets = []
        used = len(note)
        for line in originals:
            gist = _first_sentence(line)
            if not gist:
                continue
            bullet = "- " + gist
            if bullets and used + 1 + len(bullet) > cap:
                break
            if not bullets and used + 1 + len(bullet) > cap:
                # The first bullet alone does not fit the cap:
                # shrink the gist to what fits, rather than
                # dropping the oldest line entirely.
                room = cap - used - 1 - 2
                if room < 8:
                    break
                bullet = "- " + gist[:room].rstrip()
            bullets.append(bullet)
            used += 1 + len(bullet)
        if not bullets:
            return result
        text = note + "\n" + "\n".join(bullets)
        result["text"] = text
        result["lines_covered"] = len(bullets)
        result["chars"] = len(text)
        return result
    except Exception:
        return result


def record_range(store, compressed):
    """File a folded range's exact original lines under its
    range id, so restore_range can bring them back word for
    word. `store` is a plain dict (the caller's ranges index);
    `compressed` is a compress_lines dict. The detail lives
    here — the summary only points at it. Never raises."""
    try:
        if not isinstance(store, dict):
            return False
        if not isinstance(compressed, dict):
            return False
        range_id = compressed.get("range_id")
        lines = compressed.get("lines")
        if not range_id or not isinstance(lines, list):
            return False
        ranges = store.get("ranges")
        if not isinstance(ranges, dict):
            ranges = {}
            store["ranges"] = ranges
        ranges[range_id] = list(lines)
        return True
    except Exception:
        return False


def restore_range(store, range_id):
    """The exact original lines for a compressed range, word
    for word — never a re-phrasing. `store` is either a ranges
    index (a dict with a "ranges" mapping, as record_range
    writes) or a bare mapping of range id -> lines. Returns a
    list of the exact lines, or [] when the range is unknown.
    Never raises."""
    try:
        if not isinstance(store, dict) or not range_id:
            return []
        ranges = store.get("ranges")
        if isinstance(ranges, dict) and range_id in ranges:
            lines = ranges[range_id]
        elif isinstance(store.get(range_id), list):
            lines = store[range_id]
        else:
            return []
        return [str(line) for line in lines]
    except Exception:
        return []


def search_summaries(summaries, keyword):
    """Keyword search over compressed summaries (and the visible
    lines a summary entry carries). `summaries` is a list of
    compress_lines dicts or plain summary strings; `keyword` is
    matched case-insensitively as a substring. Returns a list of
    {"range_id", "matched", "summary"} — one entry per matching
    line, so Wren can find something in the compressed past
    without restoring everything. A match in a summary's carried
    lines reports that line; a match in the summary text itself
    reports the matching bullet. Plain strings report
    range_id None. Never raises."""
    found = []
    try:
        word = (keyword or "").strip().lower()
        if not word:
            return found
        for entry in (summaries or []):
            try:
                if isinstance(entry, dict):
                    range_id = entry.get("range_id")
                    text = entry.get("text") or ""
                    carried = entry.get("lines") or []
                else:
                    range_id = None
                    text = str(entry)
                    carried = []
                seen = set()
                for line in text.split("\n"):
                    if word in line.lower() and line not in seen:
                        # A bullet and its carried original line
                        # are the same fact ("- We decided..." vs
                        # "We decided..."): report it once, from
                        # the summary text, not twice.
                        key = line.strip()
                        if key.startswith("- "):
                            key = key[2:].strip()
                        if key in seen:
                            continue
                        seen.add(key)
                        found.append({"range_id": range_id,
                                      "matched": line,
                                      "summary": text})
                for line in carried:
                    line = str(line)
                    key = line.strip()
                    if key.startswith("- "):
                        key = key[2:].strip()
                    if word in line.lower() and key not in seen:
                        seen.add(key)
                        found.append({"range_id": range_id,
                                      "matched": line,
                                      "summary": text})
            except Exception:
                continue
        return found
    except Exception:
        return found


def _compact_summary(gists, max_chars=300):
    """One-line summary of folded gists, for a prompt that has
    almost no room: "[Earlier, in short: gist; gist]". Gists
    past the cap are left out (their lines stay folded in the
    caller's record). Never raises."""
    try:
        kept = []
        used = len("[Earlier, in short: ]")
        for gist in (gists or []):
            gist = (gist or "").strip()
            if not gist:
                continue
            add = len(gist) + (2 if kept else 0)
            if kept and used + add > max_chars:
                break
            if not kept and used + add > max_chars:
                room = max_chars - used
                if room < 8:
                    break
                gist = gist[:room].rstrip()
                add = len(gist)
            kept.append(gist)
            used += add
        if not kept:
            return ""
        return "[Earlier, in short: " + "; ".join(kept) + "]"
    except Exception:
        return ""


def compress_prompt_context(user_text, max_request_chars):
    """Fold the oldest turns of a prompt into a compact summary
    so a continuation prompt built from it fits.

    The continuation prompt carries only the request (the last
    block of the prompt) plus the tail of the partial answer —
    the memories stay out by design — so the turns that can
    free room there are the request block's own oldest lines:
    they fold into "[Earlier, in short: ...]" at the top of the
    block, and the newest lines (the actual current ask) stay
    exact, last, never folded. The context lines before the
    request block are already compressed upstream by
    fit_prompt_to_budget, so they are left alone here.

    Returns the compressed user_text, or None when nothing can
    be folded to free room (the block already fits, or it is a
    single line — the newest ask — which is never folded).
    Never raises."""
    try:
        text = user_text or ""
        if not isinstance(text, str):
            text = str(text)
        try:
            max_request_chars = int(max_request_chars)
        except Exception:
            return None
        if max_request_chars <= 0:
            return None
        if "\n\n" in text:
            head, block = text.rsplit("\n\n", 1)
            prefix = head + "\n\n"
        else:
            block, prefix = text, ""
        if len(block) <= max_request_chars:
            return None
        lines = block.split("\n")
        if len(lines) < 2:
            return None
        gists = []
        remaining = list(lines)
        while len(remaining) > 1:
            summary = _compact_summary(gists + [_first_sentence(
                remaining[0])])
            candidate = summary + "\n" + "\n".join(remaining[1:])
            if len(candidate) <= max_request_chars:
                gists.append(_first_sentence(remaining[0]))
                remaining = remaining[1:]
                break
            # Folding this line does not fit yet (its gist plus
            # the rest is still too long): fold it anyway and
            # keep going — each fold shrinks the block, and the
            # loop stops when only the newest line is left.
            folded = _first_sentence(remaining[0])
            if not folded:
                remaining = remaining[1:]
                continue
            gists.append(folded)
            remaining = remaining[1:]
            candidate = _compact_summary(gists) + "\n" + "\n".join(
                remaining)
            if len(candidate) <= max_request_chars:
                break
        summary = _compact_summary(gists)
        if not summary or not remaining:
            return None
        new_block = summary + "\n" + "\n".join(remaining)
        if len(new_block) >= len(block):
            # Folding freed no room at all: say so, instead of
            # returning a longer prompt dressed as a shorter one.
            return None
        if len(new_block) > max_request_chars:
            return None
        return prefix + new_block
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Movie running summary — the compress idea applied to watching
# ---------------------------------------------------------------------------
# Wren never holds the whole movie. Sights stream in and are
# STORED in sight memory (forever_memory.py, V40.7) — deduped,
# same scene stored once. The running summary is a few lines of
# what has happened so far, updated only when something
# important happens (a new beat — a new scene, a new character,
# a plot turn), NOT every frame. "What happened in the movie so
# far?" after an hour reads the summary; a question about a
# specific moment reads the sight rows, where the detail lives.
# The summary is one live row of kind "movie_summary" in the
# same store as the sights. Updating it supersedes the old row
# — never rewrites it, never deletes it — so the earlier
# summaries stay in the store as history, like every other
# memory. Beats past the cap drop out of the summary only; the
# sights they came from stay stored.


def set_watching(store, what=True):
    """Mark the store as watching something (a movie, a game):
    the sight hook then feeds new beats into the running
    summary. `what` names what is being watched when known
    ("movie", "game", a title), True when it is not. The flag
    is session state, not a memory — it is not a row, and it
    does not need to survive a restart. Never raises."""
    try:
        if isinstance(store, dict):
            store["watching_now"] = what if what is not None \
                else True
            return True
    except Exception:
        pass
    return False


def clear_watching(store):
    """Stop watching: the summary stays as it is (it is still
    true of what was watched), but new sights stop feeding it.
    Never raises."""
    try:
        if isinstance(store, dict):
            store.pop("watching_now", None)
            return True
    except Exception:
        pass
    return False


def is_watching(store):
    """True when the store is marked as watching something.
    Never raises."""
    try:
        return bool(isinstance(store, dict)
                    and store.get("watching_now"))
    except Exception:
        return False


def _movie_row(store):
    """The newest live movie_summary row, or None. Never
    raises."""
    try:
        from tools import forever_memory as _fm
        rows = [r for r in _fm.live_rows(store)
                if isinstance(r, dict)
                and r.get("kind") == "movie_summary"]
        if not rows:
            return None
        rows.sort(key=lambda r: r.get("id") or 0)
        return rows[-1]
    except Exception:
        return None


def movie_beats(store):
    """The beats of the current running summary, oldest first.
    Never raises."""
    try:
        row = _movie_row(store)
        if row is None:
            return []
        beats = []
        for line in (row.get("text") or "").split("\n"):
            line = line.strip()
            if line.startswith("- "):
                beats.append(line[2:].strip())
        return [b for b in beats if b]
    except Exception:
        return []


def movie_summary_line(store):
    """The running summary as one prompt line: "What happened
    so far: ..." — "" when there is no summary yet. The prompt
    carries this line, never the sight rows. Never raises."""
    try:
        beats = movie_beats(store)
        if not beats:
            return ""
        return "What happened so far: " + "; ".join(beats)
    except Exception:
        return ""


def update_movie_summary(store, sight_text, source="screen"):
    """Fold one sight into the running movie summary. Returns
    (updated, summary_text): updated is True only when the sight
    was a new beat — a new scene, a new character, a plot turn —
    and the summary changed. A sight that is the same beat as
    one already in the summary (word overlap over 0.7, the same
    rule sight memory uses for repeats) is NOT a new beat, and
    the summary is left alone: the summary updates on beats,
    never on frames. Beats past the cap (6) drop out of the
    summary — the sights stay in sight memory, so the detail is
    still there when Bunny asks about a specific moment.
    Never raises."""
    try:
        if not isinstance(store, dict):
            return False, ""
        gist = _first_sentence(sight_text, max_chars=120)
        if not gist:
            return False, movie_summary_line(store)
        beats = movie_beats(store)
        gist_words = _word_set(gist)
        for beat in beats:
            if _overlap(gist_words, _word_set(beat)) \
                    > _BEAT_SAME_OVERLAP:
                return False, movie_summary_line(store)
        beats = beats + [gist]
        while len(beats) > MOVIE_MAX_BEATS:
            beats = beats[1:]
        text = "What happened so far:\n" + "\n".join(
            "- " + beat for beat in beats)
        while len(text) > MOVIE_SUMMARY_MAX_CHARS and len(beats) > 1:
            beats = beats[1:]
            text = "What happened so far:\n" + "\n".join(
                "- " + beat for beat in beats)
        from tools import forever_memory as _fm
        old_rows = [r for r in _fm.live_rows(store)
                    if isinstance(r, dict)
                    and r.get("kind") == "movie_summary"]
        row = _fm.store_row(
            store, text, kind="movie_summary", importance=40,
            confidence=90, source="movie-summary",
            topic="movie summary", date=None)
        # Supersede the old summary rows (never rewrite, never
        # delete): they stay in the store as history, pointing
        # at the new row.
        for old in old_rows:
            try:
                old["status"] = "superseded"
                old["tier"] = "cold"
                old["valid_to"] = row.get("created")
                old["superseded_by"] = row.get("id")
            except Exception:
                continue
        return True, movie_summary_line(store)
    except Exception:
        try:
            return False, movie_summary_line(store)
        except Exception:
            return False, ""


def note_sight(store, sight_text, source="screen"):
    """The sight-path hook: a new sight is a possible new beat —
    but only while Wren is watching something. When the store
    is not marked watching, this is a no-op: ordinary sights
    (desktop work, a chat window) never feed the movie summary.
    Returns the update_movie_summary result. Never raises."""
    try:
        if not is_watching(store):
            return False, movie_summary_line(store)
        return update_movie_summary(store, sight_text,
                                    source=source)
    except Exception:
        return False, ""
