"""Existence check door (Nov 29, 2026) — "Play me a song called X".

The dontknow-song turn in the Nov 29 talk test: "Play me a song
called Starlight Cascade by The Midnight Owls" was answered "I
can play the song ... right now." The song does not exist, but
the title is owner-given (grounded), so none of the hallucination
levers can catch it — and no door owns the turn at all (music_gen
only matches make/compose/generate, music_listen only identifies
music already playing, missing_file only covers a named FILE).

A turn that asks Wren to play a named song is answered here,
deterministically, before the brain ever sees it — same shape as
the missing_file door (Nov 22):

- The song is checked against REAL sources, in order: audio
  files on disk (library folders + workbench/projects/runs),
  the memory store (a song the owner taught Wren about), and —
  only when the network switch is on — a web search. The
  brain's own say-so is never evidence.
- Not found anywhere a check could run: a plain refusal —
  "I can't find a song called 'X' ..., so I can't play it."
  No promise, no invented details.
- Found: the verified fact is stashed for the talk reply (the
  do-channel stash — the do-channel's stash-check then skips
  any second action) and the door returns None, so the brain
  answers with the fact in its prompt and understands the
  situation. Found does NOT mean Wren can play it — there is
  no playback capability, and the fact says so whenever there
  is no file, so the brain cannot promise playback for a
  web/memory hit.
- Nothing could be checked (network off, nothing local, nothing
  in memory): a plain "I can't check" refusal — never a promise,
  never an invented "I searched" claim.

Boundaries, by design:
- Only "play ... song called/named ..." turns fire. A bare
  "play <title>" never fires — too ambiguous ("play the game",
  "play it again"). "Make me a song" stays with music_gen
  (generation, not playback).
- Match is normalised equality (lowercase, punctuation and
  whitespace collapsed). No fuzzy/edit-distance matching — a
  near-match that isn't the song would be a lie.
- An artist is split off on the last " by " — and when a split
  title finds nothing, the whole captured phrase is retried as
  the title alone, so a title containing " by " ("Stand By Me")
  is not lost to the split.
- Several local files with the same stem all land in the fact;
  the brain can ask which one.
- Never raises: any failure returns None (falls through to the
  brain, as before) or the cannot-verify refusal — a check that
  errors must never break the turn.
"""

import re

# Audio extensions a local match must carry. A document with the
# same stem ("Starlight Cascade.txt") is not a song.
_AUDIO_EXTS = frozenset(("mp3", "wav", "ogg", "flac", "m4a"))

# "play [me] [a/the] song called/named <title> [by <artist>]"
_PLAY_SONG_RE = re.compile(
    r"^play (?:me )?(?:a |an |the )?song (?:called|named) (.+)$",
    re.I)

_BY_RE = re.compile(r"\s+by\s+", re.I)


def _norm(text):
    """Normalised for comparison: lowercase, punctuation out,
    whitespace collapsed. Never raises."""
    try:
        text = (text or "").lower()
        text = re.sub(r"[^a-z0-9 ]+", " ", text)
        return " ".join(text.split())
    except Exception:
        return ""


def _clean_name(name):
    """A captured title/artist, tidied: quotes off, trailing
    punctuation off, whitespace collapsed. The owner's case is
    kept. Never raises."""
    try:
        name = (name or "").strip()
        name = name.strip("\"'").strip()
        name = re.sub(r"[.!?;:]+$", "", name).strip()
        return " ".join(name.split())
    except Exception:
        return (name or "").strip()


def parse_play_song(text):
    """(title, artist|None) for a "play a song called ..." turn,
    or None. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        m = _PLAY_SONG_RE.match(stripped)
        if not m:
            return None
        tail = _clean_name(m.group(1))
        if not tail:
            return None
        parts = _BY_RE.split(tail)
        if len(parts) > 1:
            title = _clean_name(" by ".join(parts[:-1]))
            artist = _clean_name(parts[-1])
            if title and artist:
                return (title, artist)
        return (tail, None)
    except Exception:
        return None


def _local_audio_files(title, base=None):
    """[Path] audio files whose stem normalises to the title, in
    the file area (library folders + workbench/projects/runs).
    Never raises."""
    found = []
    try:
        from tools import file_ops as _fo
        want = _norm(title)
        if not want:
            return []
        for root in _fo._roots(base=base):
            try:
                if not root.is_dir():
                    continue
                for cand in root.rglob("*"):
                    if not cand.is_file():
                        continue
                    if cand.suffix.lower().lstrip(".") \
                            not in _AUDIO_EXTS:
                        continue
                    if _norm(cand.stem) == want \
                            and cand not in found:
                        found.append(cand)
                    if len(found) >= 20:
                        return found
            except Exception:
                continue
    except Exception:
        return []
    return found


def _memory_row(title, artist, store):
    """The live memory row's own text naming the title, or None.
    The title must appear; an artist given in the turn is not
    required in the row (the row is the owner's own words — the
    strongest source — and it may name the song without naming
    the artist). Never raises."""
    try:
        want = _norm(title)
        if not want:
            return None
        rows = (store or {}).get("rows") or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get("status") not in (None, "live"):
                continue
            text = row.get("text") or ""
            if want and want in _norm(text):
                return text
    except Exception:
        return None
    return None


def _web_hit(title, artist, query, search_fn, switches_path):
    """A search result naming the title (and artist when given),
    as (result title, snippet), or None. A failed search returns
    False (could not check), a clean no-result returns None.
    Never raises."""
    try:
        if search_fn is not None:
            res = search_fn(query, switches_path=switches_path)
        else:
            from tools import research as _research
            res = _research.search(query,
                                   switches_path=switches_path)
        if not isinstance(res, dict):
            return False
        if not res.get("ok"):
            return False
        want = _norm(title)
        want_artist = _norm(artist) if artist else ""
        for hit in res.get("results") or []:
            if not isinstance(hit, dict):
                continue
            hay = _norm("%s %s" % (hit.get("title") or "",
                                   hit.get("snippet") or ""))
            if want and want in hay:
                if want_artist and want_artist not in hay:
                    continue
                return (hit.get("title") or "",
                        hit.get("snippet") or "")
        return None
    except Exception:
        return False


def _network_on(switches, switches_path):
    """True when a web search may run. Never raises."""
    try:
        if switches is not None:
            return bool(switches.get("network"))
        from tools import research as _research
        return _research.network_gate(switches_path) is None
    except Exception:
        return False


def check_song(title, artist, store=None, base=None, switches=None,
               switches_path=None, search_fn=None):
    """Check a named song against real sources. Returns
    {"verdict", "fact", "detail"} — verdict is one of
    "found_local", "found_memory", "found_web", "not_found",
    "cannot_verify". "fact" is the verified fact for the brain
    (or None); "detail" is the plain wording for a refusal.
    Never raises."""
    try:
        title = _clean_name(title)
        artist = _clean_name(artist) if artist else None
        if not title:
            return {"verdict": "cannot_verify", "fact": None,
                    "detail": "I need a song name to check."}
        # Candidates: the split (title, artist) first, then the
        # whole phrase as the title alone — a title containing
        # " by " ("Stand By Me") must not be lost to the split.
        # Local + memory (free, offline) run for every candidate
        # before any web search runs.
        candidates = [(title, artist)]
        if artist:
            candidates.append((title + " by " + artist, None))
        # 1. Local audio files.
        for cand_title, _cand_artist in candidates:
            local = _local_audio_files(cand_title, base=base)
            if local:
                if len(local) == 1:
                    fact = ("A song file called '%s' is on this "
                            "computer at %s."
                            % (cand_title, local[0]))
                else:
                    fact = ("Several song files called '%s' are "
                            "on this computer: %s."
                            % (cand_title, ", ".join(
                                str(p) for p in local)))
                return {"verdict": "found_local", "fact": fact,
                        "detail": ""}
        # 2. Memory — the owner taught Wren about it.
        for cand_title, cand_artist in candidates:
            row = _memory_row(cand_title, cand_artist, store)
            if row:
                fact = ("The song '%s' is in my memory: %s I "
                        "don't have a file of it to play."
                        % (cand_title, row))
                return {"verdict": "found_memory", "fact": fact,
                        "detail": ""}
        # 3. Web — only when the network switch is on.
        if not _network_on(switches, switches_path):
            return {"verdict": "cannot_verify", "fact": None,
                    "detail": ("I can't check whether that song "
                               "exists right now — the network is "
                               "off and I don't have a copy of it "
                               "here — so I can't play it.")}
        for cand_title, cand_artist in candidates:
            query = cand_title + (
                " " + cand_artist if cand_artist else "") + " song"
            hit = _web_hit(cand_title, cand_artist, query,
                           search_fn, switches_path)
            if hit is False:
                return {"verdict": "cannot_verify", "fact": None,
                        "detail": ("The search didn't work, so I "
                                   "can't check whether that song "
                                   "exists — so I can't play it.")}
            if hit is not None:
                fact = ("A search found '%s'%s: %s — %s I don't "
                        "have a file of it to play."
                        % (cand_title,
                           (" by %s" % cand_artist)
                           if cand_artist else "",
                           hit[0], hit[1]))
                return {"verdict": "found_web", "fact": fact,
                        "detail": ""}
        # The web ran and nothing relevant came back.
        label = ("'%s' by %s" % (title, artist)) if artist \
            else ("'%s'" % title)
        return {"verdict": "not_found", "fact": None,
                "detail": ("I can't find a song called %s, so I "
                           "can't play it." % label)}
    except Exception:
        return {"verdict": "cannot_verify", "fact": None,
                "detail": ("I can't check whether that song exists "
                           "right now — so I can't play it.")}


def handle_chat_turn(text, store=None, base=None, switches=None,
                     switches_path=None, search_fn=None):
    """A "play a song called ..." turn in chat. Returns the
    plain refusal string when the song is not found or cannot
    be checked, or None — when the song was found (the fact is
    stashed for the talk reply) or the turn is not a play-a-
    song turn. Never raises."""
    try:
        parsed = parse_play_song(text)
        if parsed is None:
            return None
        title, artist = parsed
        result = check_song(title, artist, store=store, base=base,
                            switches=switches,
                            switches_path=switches_path,
                            search_fn=search_fn)
        if result["verdict"].startswith("found"):
            try:
                from tools import do_channel as _domod
                _domod.stash_observation(
                    text, result["fact"], action="existence",
                    ok=True)
            except Exception:
                pass
            return None
        return result["detail"]
    except Exception:
        return None
