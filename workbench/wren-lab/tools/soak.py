"""Soak-and-digest loop for Wren (Phase 9).

Bunny's order, 2026-11-07 ~19:54 CST: add the soak-and-digest
loop "to the build for all 3" (Android, PC, and Wren). This module
is Wren's version, adapted to what Wren is: a downtime CLI with
NO screen access.

The loop, in plain words:
1. SOAK. Chat turns (owner turns only) and files the owner
   explicitly asked Wren to watch soak into a short-term buffer
   (runs/soak-state.json). Nothing is watched that Wren was not
   asked to watch — watching a file needs an explicit
   `soak watch <path>` from the owner first.
2. FULL. When the buffer reaches 20 items or 8000 characters of
   soaked text, it is full. Wren pauses soaking and digests.
3. DIGEST. The importance judge runs over the buffer (the same
   judge the live talk path uses), what scores goes into forever
   memory, the rest is covered by one short summary row, and the
   contradiction scan runs as a safety net. The summary row's
   claims are verified against the settled entries first
   (tools/memory_tiers.verify_summary — the same treatment a
   daily summary gets): a summary that does not verify is not
   written, and the raw episodes stay — the digest is advisory,
   the episodes are the record. Watched-file changes become
   episodic rows. Then the buffer clears — except for a trailing
   thought that is still going (see carry-forward below), which
   stays soaked raw until it finishes. And when a digest finds
   nothing worth keeping at all, it writes no summary row — the
   batch just goes (see drop-if-nothing-important below).
4. AGAIN. Soaking resumes while the loop switch is on.

What Wren can and cannot do, stated plainly:
- Wren has NO screen and cannot visually watch anything. Watching
  here means chat turns and named files only. It never claims to
  see a screen.
- Wren is a CLI, not a daemon: the loop advances when Wren is
  invoked (talk / soak commands). There is no background process.
  The buffer waits patiently between invocations.
- The digest is deterministic and bounded (at most 50 items per
  digest, file reads capped at 4000 characters). No model calls,
  no network. A digest never raises on a weird file — a file that
  cannot be read is noted in the report, not a crash.
- The live talk path already learns from every owner turn as it
  happens. The digest is the consolidation pass: it gives turns
  the live path stored nothing from a second chance *in context*
  (a topic repeated across the buffer counts), processes watched
  files the live path never sees, runs the contradiction scan,
  and writes one summary row for the batch — unless the batch
  held nothing worth keeping, in which case it writes no
  summary row at all. It never re-stores a turn the live path
  already stored — no duplicate rows.
- Heard notes: speech heard in the PC's own sound (system audio)
  soaks here too, as entries of type "heard" — never as owner
  turns. The digest stores each one as an episodic row whose text
  starts "Heard in the PC's sound: " with source "system audio
  (heard)", so heard speech is never learned as if the owner
  said it. A heard note is a complete event, like a watched-file
  change: it always settles, and it breaks a thought chain.
- Carry-forward: when the buffer fills in the middle of a
  thought, the digest settles only the finished thoughts. A
  trailing run of turns that keep talking about the same thing
  (two or more content words shared between one turn and the
  next, or a trailing question, which is unfinished by
  definition) carries over raw into the next buffer, up to 10
  entries; older entries of a longer run are settled. A watched-
  file event is never part of a chain — it is a complete event
  and always settles, and it breaks a chain. Carried turns are
  NOT marked processed — they have not been digested yet. If
  the whole digested slice is one unfinished chain, the digest
  defers entirely: nothing is stored, nothing is written, the
  buffer is left exactly as it was. The next owner turn on a
  different topic breaks the chain, so the old thought settles
  then. `soak digest --force` bypasses carry-forward and
  digests the whole buffer as settled, as before.
- Honest limit: "a thought in progress" here is only
  approximated by topic continuity — shared words between
  neighbouring turns, plus a trailing question. Wren does not
  understand when a thought is really finished; two turns
  about the same thing that are actually done will carry once
  and settle on the next digest, and a thought that changes
  topic mid-sentence will settle early. That is the trade-off
  for a deterministic rule with no model calls.
- Nothing is ever hard-deleted. Corrections supersede or hide,
  through the existing forever_memory machinery. Conservation
  (live + superseded + merged + rolled_up + hidden = total) must
  hold after every digest; a digest that breaks it says so in
  its report instead of hiding it.

Shape of the pattern: this mirrors the Neuro Sentin consolidation
pass (scan the day, dedup, store, one reflection) — but with
Bunny's no-fade rule instead of fading: nothing fades, the
summary rolls the batch up and the rows stay.

Pure Python, stdlib only. No network, no model calls.
Genderless language throughout.
"""

import hashlib
import json
import re
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
RUNS_DIR = BASE / "runs"
STATE_FILE = RUNS_DIR / "soak-state.json"
SWITCHES_FILE = SELF_DIR / "switches.json"

# Working-memory budget: the buffer is "full" at whichever comes
# first. 20 items is a conversation's worth of turns; 8000
# characters is a short page of soaked text. Both are small on
# purpose — the digest is meant to run often, in small bites.
MAX_ITEMS = 20
MAX_CHARS = 8000
# A digest never chews more than this many entries at once, even
# if the buffer somehow grew past the threshold.
MAX_DIGEST_ITEMS = 50
# A watched file is read only this far, and only the first 500
# characters ever go into a digest report.
FILE_READ_CAP = 4000
FILE_EXCERPT_CHARS = 500
# How many top topic words go into a digest summary row.
SUMMARY_TOP_WORDS = 5
# Carry-forward cap: at most this many trailing-chain entries
# carry into the next buffer (half the buffer, so a long chain
# can never hold the whole buffer hostage on its own).
CARRY_CAP = MAX_ITEMS // 2

# Source and topic of a heard system-audio note in forever memory.
# The row text itself starts "Heard in the PC's sound: " — see digest().
HEARD_SOURCE = "system audio (heard)"
HEARD_TOPIC = "heard system audio"

SOAK_EXPLANATION = (
    "Soak-and-digest: Wren soaks up chat turns and files you ask "
    "it to watch into short-term memory. When the buffer fills "
    "(20 items or 8000 characters), it pauses, picks out what "
    "matters, saves it to forever memory, writes a short summary, "
    "clears the buffer, and starts soaking again. If the buffer "
    "fills in the middle of a thought, the unfinished tail stays "
    "soaked until the thought finishes — Wren only guesses a "
    "thought is still going from the topic words repeating, it "
    "does not really understand that. If a digest finds nothing "
    "worth keeping, it writes no summary and the batch just goes. "
    "Wren has no screen and cannot visually watch anything — "
    "watching means chat turns and files you name. Off by default."
)

# Small local stopword set for the digest's topic words. Kept here
# (not imported from forever_memory) so this module stays
# self-contained.
_STOPWORDS = frozenset("""
a an the and or but if then else when while of to in on at for with
by from as is are was were be been being am i me my we our you your
he she it its they them his her their this that these those there
here what which who whom how why not no yes do does did don t s ll
re ve d m just like get got make made take takes took say says said
see saw know knew think thought want wants need needs really very
much more most some any all every each own same other another
about into over under after before between through during without
within against among around per via upon toward towards across
behind beyond plus than once twice where also still even ever only
""".split())


def today(day=None):
    """Today as YYYY-MM-DD (overrideable for tests)."""
    if day is None:
        return date.today().isoformat()
    return str(day)


def _content_words(text):
    """Lowercase content words of a text: letters/digits, length
    3+, stopwords dropped. Used for the digest's topic words and
    the repeated-topic second chance."""
    words = re.findall(r"[a-z0-9]+", str(text).lower())
    return [w for w in words if len(w) >= 3 and w not in _STOPWORDS]


def _shared_words(text, others):
    """Content words of `text` that also appear in any of
    `others`, sorted. Used for the repeated-topic second chance
    and for spotting a trailing thought chain."""
    mine = set(_content_words(text))
    shared = set()
    for other in others:
        shared |= mine & set(_content_words(other))
    return sorted(shared)


def _thought_chain(entries):
    """The trailing unfinished thought chain in a digested slice:
    the entries (in original order) that carry forward raw.

    A chain is a trailing run of TURN entries. Walk backwards
    from the last turn entry: include it, then keep including
    the previous turn while it shares >= 2 content words with
    the next included entry. A file entry breaks the chain —
    file events are complete events, never part of one. A
    trailing question is unfinished by definition, so it
    carries even on its own, with no shared words needed.
    A lone trailing statement with no link to the turn before
    it is a complete thought on its own, not a chain — it
    settles. The chain is capped at CARRY_CAP entries: when it
    is longer, only its NEWEST entries carry and the older
    chain entries settle.

    Plainly: this is topic continuity, not understanding. Two
    turns about the same thing look like one thought in
    progress; a thought that changes topic mid-sentence looks
    finished.
    """
    from tools import forever_memory as fm

    if not entries or entries[-1].get("type") != "turn":
        return []
    chain = [entries[-1]]
    nxt = entries[-1]
    j = len(entries) - 2
    while j >= 0:
        prev = entries[j]
        if prev.get("type") != "turn":
            break
        if len(_shared_words(str(prev.get("text", "")),
                             [str(nxt.get("text", ""))])) < 2:
            break
        chain.append(prev)
        nxt = prev
        j -= 1
    chain.reverse()
    if len(chain) == 1 and not fm._is_question(
            str(chain[0].get("text", ""))):
        return []
    return chain[-CARRY_CAP:]


def _file_hash(path, mtime, size):
    raw = "file|%s|%s|%s" % (str(path), str(mtime), str(size))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def empty_state():
    """A fresh soak state: an empty buffer, no watched files."""
    return {"entries": [], "watched": []}


def load_state(path=None):
    """Load the soak state (empty state when missing/corrupt).

    A corrupt or unreadable file is kept aside as
    <name>.corrupt-<date>, one plain line says so, and soaking
    starts from an empty buffer — never a crash, never silent loss."""
    path = Path(path) if path else STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        if path.exists():
            try:
                from tools import safe_io

                kept = safe_io.quarantine_corrupt(path)
                print(safe_io.corrupt_note(path, kept))
            except Exception:
                print("I could not read the soak state file, so I am "
                      "starting with an empty buffer.")
        return empty_state()
    if not isinstance(data, dict):
        try:
            from tools import safe_io

            kept = safe_io.quarantine_corrupt(path)
            print(safe_io.corrupt_note(path, kept))
        except Exception:
            pass
        return empty_state()
    entries = data.get("entries")
    watched = data.get("watched")
    return {
        # Only well-formed dict entries soak: a stray string or
        # number in the buffer is dropped, never a crash later.
        "entries": [e for e in entries
                    if isinstance(e, dict)] if isinstance(entries, list) else [],
        "watched": [w for w in watched
                    if isinstance(w, dict)] if isinstance(watched, list) else [],
    }


def save_state(state, path=None):
    """Persist the soak state (plain JSON, atomically).

    A failed write leaves the previous state file intact, says so
    plainly, and re-raises so the caller can decide — the soak hook
    in main.py catches it and never breaks a talk reply over it."""
    path = Path(path) if path else STATE_FILE
    try:
        from tools import safe_io

        safe_io.atomic_write_json(path, state)
    except OSError as e:
        print("I could not save the soak state to %s (%s) — the "
              "previous state is unchanged, nothing was lost."
              % (path, e))
        raise


def buffer_chars(state):
    """Characters soaked in the buffer (turn text and heard-note
    text; file events count their path, since their content is not
    in the buffer)."""
    total = 0
    for entry in state.get("entries", []):
        if entry.get("type") in ("turn", "heard"):
            total += len(str(entry.get("text", "")))
        else:
            total += len(str(entry.get("path", "")))
    return total


def is_full(state):
    """(is_full, reason). Full at MAX_ITEMS or MAX_CHARS."""
    entries = state.get("entries", [])
    if len(entries) >= MAX_ITEMS:
        return True, "%d items" % len(entries)
    chars = buffer_chars(state)
    if chars >= MAX_CHARS:
        return True, "%d characters" % chars
    return False, ""


def append_turn(state, turn, stored_live, date=None):
    """Soak one owner turn. Returns the entry, or None when the
    turn is already in the buffer (same hash) or not an owner
    turn. The caller saves the state."""
    from tools import dayreview

    if not isinstance(turn, dict) or turn.get("speaker") != "owner":
        return None
    text = str(turn.get("text", ""))
    if not text.strip():
        return None
    entry = {
        "type": "turn",
        "hash": dayreview.turn_hash(turn),
        "date": str(turn.get("date") or today(date)),
        "speaker": "owner",
        "text": text,
        "stored_live": bool(stored_live),
    }
    for old in state.get("entries", []):
        if old.get("hash") == entry["hash"]:
            return None
    state.setdefault("entries", []).append(entry)
    return entry


def append_heard(state, text, date=None):
    """Soak one phrase heard in the PC's own sound, as a heard note.

    Returns the entry, or None when the text is empty or the same
    heard note is already in the buffer (same hash). The entry is
    type "heard" with speaker "system_audio" — it is NEVER an owner
    turn, and the digest stores it labelled as heard (see digest).
    The caller saves the state."""
    text = str(text or "")
    if not text.strip():
        return None
    day = today(date)
    raw = "heard|%s|%s" % (day, text)
    entry = {
        "type": "heard",
        "hash": hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16],
        "date": day,
        "speaker": "system_audio",
        "text": text,
    }
    for old in state.get("entries", []):
        if old.get("hash") == entry["hash"]:
            return None
    state.setdefault("entries", []).append(entry)
    return entry


def watch_file(state, path):
    """Ask Wren to watch a file. Returns (ok, message). The file
    must exist and be a file — Wren never watches something it
    was not asked to watch, and never watches a path that is not
    there. Watching records path + mtime + size only; the file's
    contents are read at digest time, capped."""
    p = Path(path)
    if not p.exists():
        return False, "No such file: %s — nothing is being watched." % path
    if not p.is_file():
        return False, "%s is not a file — nothing is being watched." % path
    try:
        st = p.stat()
    except OSError as e:
        return False, "Cannot watch %s (%s)." % (path, e)
    for w in state.get("watched", []):
        if w.get("path") == str(p):
            return True, "Already watching %s." % p
    state.setdefault("watched", []).append(
        {"path": str(p), "mtime": st.st_mtime, "size": st.st_size})
    return True, "Watching %s." % p


def unwatch_file(state, path):
    """Stop watching a file. Returns True when one was removed."""
    before = len(state.get("watched", []))
    state["watched"] = [w for w in state.get("watched", [])
                        if w.get("path") != str(Path(path))]
    return len(state["watched"]) < before


def check_watched(state, date=None):
    """Poll the watched files for changes. Changed or gone files
    append a file event to the buffer (and the watched record is
    updated so the same change is never reported twice). Returns
    {"events": [...], "gone": [...], "errors": [...]}."""
    day = today(date)
    out = {"events": [], "gone": [], "errors": []}
    for w in state.get("watched", []):
        path = w.get("path", "")
        p = Path(path)
        try:
            st = p.stat()
        except FileNotFoundError:
            event = {
                "type": "file",
                "hash": _file_hash(path, "gone", 0),
                "date": day,
                "path": path,
                "mtime": None,
                "size": None,
                "gone": True,
            }
            if not any(e.get("hash") == event["hash"]
                       for e in state.get("entries", [])):
                state.setdefault("entries", []).append(event)
                out["events"].append(event)
            out["gone"].append(path)
            continue
        except OSError as e:
            out["errors"].append("%s (%s)" % (path, e))
            continue
        if st.st_mtime == w.get("mtime") and st.st_size == w.get("size"):
            continue
        event = {
            "type": "file",
            "hash": _file_hash(path, st.st_mtime, st.st_size),
            "date": day,
            "path": path,
            "mtime": st.st_mtime,
            "size": st.st_size,
            "gone": False,
        }
        if not any(e.get("hash") == event["hash"]
                   for e in state.get("entries", [])):
            state.setdefault("entries", []).append(event)
            out["events"].append(event)
        w["mtime"] = st.st_mtime
        w["size"] = st.st_size
    return out


def soak_enabled(switches_path=None):
    """True only when the soak-and-digest switch is on."""
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return False
    return bool(data.get("soak_digest", False))


def set_soak(enabled, switches_path=None):
    """Flip the soak-and-digest switch, keeping every other
    switch as it is. Returns the new value. The switches file is
    written atomically; a failed write leaves the old switches
    intact, says so plainly, and re-raises."""
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["soak_digest"] = bool(enabled)
    # Never overwrite the switches file from empty (Bunny,
    # Nov 21 ~22:40 CST — audit decision 1): a damaged file
    # still reads fail-open, but no flip may destroy it.
    from tools import switches as _switches_mod

    reason = _switches_mod.write_guard_reason(path, data)
    if reason:
        print(reason)
        raise OSError(reason)
    try:
        from tools import safe_io

        safe_io.atomic_write_json(path, data)
    except OSError as e:
        print("I could not save the switches file %s (%s) — the "
              "soak switch is unchanged." % (path, e))
        raise
    return bool(enabled)


def status(state_path=None, switches_path=None):
    """Plain facts about the loop right now (read-only)."""
    state = load_state(state_path)
    full, reason = is_full(state)
    return {
        "enabled": soak_enabled(switches_path),
        "entries": len(state.get("entries", [])),
        "chars": buffer_chars(state),
        "max_items": MAX_ITEMS,
        "max_chars": MAX_CHARS,
        "full": full,
        "full_reason": reason,
        "watched": [w.get("path", "") for w in state.get("watched", [])],
    }


def _summary_text(entries, day):
    """One short deterministic summary line for a digested batch:
    the most frequent content words of the soaked turns, or the
    watched paths when the batch was files only."""
    words = {}
    order = []
    for entry in entries:
        if entry.get("type") != "turn":
            continue
        for w in _content_words(entry.get("text", "")):
            if w not in words:
                words[w] = 0
                order.append(w)
            words[w] += 1
    top = sorted(order, key=lambda w: (-words[w], order.index(w)))
    top = top[:SUMMARY_TOP_WORDS]
    n_turns = sum(1 for e in entries if e.get("type") == "turn")
    n_files = sum(1 for e in entries if e.get("type") == "file")
    n_heard = sum(1 for e in entries if e.get("type") == "heard")
    if top:
        about = "about: " + ", ".join(top)
    elif n_files:
        about = "watched files: " + ", ".join(
            sorted({e.get("path", "") for e in entries
                    if e.get("type") == "file"}))
    elif n_heard:
        about = "heard in the PC's sound: " + "; ".join(
            str(e.get("text", ""))[:80] for e in entries
            if e.get("type") == "heard")
    else:
        about = "nothing soaked"
    if n_heard:
        return ("Soaked %d turn(s), %d heard note(s) and %d "
                "watched-file change(s) on %s, %s."
                % (n_turns, n_heard, n_files, day, about))
    return ("Soaked %d turn(s) and %d watched-file change(s) on %s, "
            "%s." % (n_turns, n_files, day, about))


def _summary_claim(summary):
    """The claim-bearing fragment of a digest summary line: the
    topic words / file paths / heard excerpts after the label
    (", about: ", "watched files: ", "heard in the PC's sound:
    "). The counts and the date before it are digest metadata,
    not claims about the world — they are recomputed from the
    settled entries, never verified against them. Returns "" when
    the line has no claim fragment (a summary that cannot be
    parsed fails verification, it never slips through)."""
    text = str(summary or "")
    for marker in (", about: ", "watched files: ",
                   "heard in the PC's sound: "):
        if marker in text:
            claim = text.split(marker, 1)[1].strip()
            if claim.endswith("."):
                claim = claim[:-1].strip()
            return claim
    return ""


def _digest_notice_curiosities(report, day, curiosities_path,
                               memory_path):
    """Curiosity noticing for one digest (extracted so digest()
    can guard it as a whole). Same shape as the end-of-day
    review: real sparks only, count only rows this digest created."""
    from tools import curiosity

    existing_ids = {r.get("id") for r in curiosity.load_curiosities(
        curiosities_path)}
    mem_path = (Path(memory_path) if memory_path
                else SELF_DIR / "memory.json")
    try:
        memory = json.loads(mem_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        memory = {}
    if not isinstance(memory, dict):
        memory = {}
    for loop in memory.get("open_loops", []) or []:
        if not isinstance(loop, str) or not loop.strip():
            continue
        for cand in curiosity.notice({"open_loop": loop}, today=day):
            added = curiosity.add_curiosity(
                cand["topic"], cand["spark"], cand["source"],
                today=day, path=curiosities_path)
            if added is not None and added.get("id") not in existing_ids:
                existing_ids.add(added.get("id"))
                report["curiosities_noticed"] += 1


def digest(state_path=None, store_path=None, corrections_path=None,
           people_path=None, curiosities_path=None, memory_path=None,
           reviews_dir=None, processed_path=None, switches_path=None,
           date=None, force=False,
           max_items=MAX_DIGEST_ITEMS):
    """Digest the soak buffer: judge what was soaked, store what
    matters, roll the rest into one summary row, run the
    contradiction scan, notice curiosities from the open loops,
    clear the digested entries, and start soaking again.

    Carry-forward: only completed thoughts settle — a trailing
    unfinished thought chain carries over raw into the next
    buffer (see _thought_chain), and when the whole slice is
    one unfinished chain the digest defers entirely (ok True,
    "deferred" True, buffer unchanged, no report file).
    force=True bypasses carry-forward. Drop-if-nothing-
    important: when nothing at all was stored, no summary row
    is written and report["nothing_important"] is True.

    Returns a report dict and writes runs/digest-<date>-<seq>.json
    (except when deferred, which writes no file). Refuses
    (ok False, nothing written) when the switch is off and force
    is not given. A digest never raises on a weird file —
    unreadable files are noted, not a crash. A digest never
    re-stores a turn the live path already stored.
    """
    from tools import curiosity
    from tools import dayreview
    from tools import forever_memory as fm

    day = today(date)
    if not force and not soak_enabled(switches_path):
        return {
            "ok": False,
            "date": day,
            "message": ("Soak-and-digest is OFF — nothing was digested. "
                        "Turn it on with: soak on"),
        }

    state = load_state(state_path)
    entries = list(state.get("entries", []))[:max_items]
    leftover = list(state.get("entries", []))[max_items:]

    store = fm.load_memories(store_path)
    log = fm.load_corrections(corrections_path)
    people = fm.load_people(people_path)

    # Carry-forward: only completed thoughts settle. A trailing
    # unfinished thought chain carries over raw into the next
    # buffer (capped at CARRY_CAP); the rest of the slice is
    # settled. force=True bypasses this and digests the whole
    # buffer as settled, as before. The chain is always a
    # suffix of the slice, so settled is the slice minus its
    # last len(carried) entries.
    if force:
        carried = []
    else:
        try:
            carried = _thought_chain(entries)
        except Exception as e:
            # A weird buffer must never stop a digest: settle
            # everything as if there were no trailing thought.
            print("I could not work out whether the last thought was "
                  "still going (%s) — digesting the whole buffer "
                  "instead." % e)
            carried = []
    settled = (list(entries[:len(entries) - len(carried)])
               if carried else list(entries))

    if entries and not settled:
        # The whole digested slice is one unfinished chain:
        # digest NOTHING this time. No rows, no scan, no
        # curiosity noticing, no report file — the buffer is
        # left exactly as it was. The next owner turn on a
        # different topic breaks the chain, so the old thought
        # settles then.
        verify = fm.verify(store)
        return {
            "ok": True,
            "date": day,
            "deferred": True,
            "message": ("The thought is still going — nothing "
                        "digested yet, the buffer is being held "
                        "until it finishes."),
            "entries_seen": len(entries),
            "turns_seen": 0,
            "turns_skipped_already_stored": 0,
            "turns_relearned": 0,
            "turns_repeated": 0,
            "files_seen": 0,
            "files_stored": 0,
            "files_unreadable": [],
            "heard_seen": 0,
            "heard_stored": 0,
            "contradictions_found": 0,
            "contradiction_notes": [],
            "curiosities_noticed": 0,
            "summary_row_id": None,
            "nothing_important": False,
            "carried": len(carried),
            "carried_ids": [e.get("hash") for e in carried],
            "buffer_remaining": len(carried) + len(leftover),
            "verify": verify,
            "conservation_holds": bool(verify.get("holds")),
            "digest_file": None,
        }

    report = {
        "ok": True,
        "date": day,
        "deferred": False,
        "entries_seen": len(entries),
        "turns_seen": 0,
        "turns_skipped_already_stored": 0,
        "turns_relearned": 0,
        "turns_repeated": 0,
        "files_seen": 0,
        "files_stored": 0,
        "files_unreadable": [],
        "heard_seen": 0,
        "heard_stored": 0,
        "contradictions_found": 0,
        "contradiction_notes": [],
        "curiosities_noticed": 0,
        "summary_row_id": None,
        "summary_verified": None,
        "summary_verify_reason": "",
        "nothing_important": False,
        "carried": len(carried),
        "carried_ids": [e.get("hash") for e in carried],
        "buffer_remaining": len(carried) + len(leftover),
    }

    # The settled buffered turns, for the repeated-topic second
    # chance: a topic is "repeated" when its content words show
    # up in more than one settled turn. Carried turns are not
    # counted here — they have not been digested yet, so they
    # must not make a settled turn look repeated either.
    turn_texts = [str(e.get("text", "")) for e in settled
                  if e.get("type") == "turn"]

    for entry in settled:
        if entry.get("type") == "heard":
            # Speech heard in the PC's own sound: stored labelled
            # as heard, never learned as an owner turn. A heard
            # note is a complete event — it always settles.
            report["heard_seen"] += 1
            text = str(entry.get("text", "")).strip()
            if not text:
                continue
            row = fm.store_row(
                store, "Heard in the PC's sound: %s" % text,
                kind="episodic", importance=55, confidence=70,
                source=HEARD_SOURCE, topic=HEARD_TOPIC,
                date=day, log=log)
            report["heard_stored"] += 1
            report.setdefault("heard_rows", []).append(row["id"])
            continue
        if entry.get("type") == "file":
            report["files_seen"] += 1
            path = str(entry.get("path", ""))
            if entry.get("gone"):
                row = fm.store_row(
                    store, "Watched file %s is gone (deleted or moved) "
                    "on %s." % (path, day),
                    kind="episodic", importance=60, confidence=85,
                    source="soak digest", topic=path, date=day, log=log)
                report["files_stored"] += 1
                report.setdefault("file_rows", []).append(row["id"])
                continue
            excerpt = ""
            try:
                content = Path(path).read_text(
                    encoding="utf-8", errors="strict")[:FILE_READ_CAP]
                excerpt = content[:FILE_EXCERPT_CHARS]
            except (FileNotFoundError, OSError, UnicodeDecodeError) as e:
                report["files_unreadable"].append("%s (%s)" % (path, e))
                continue
            row = fm.store_row(
                store, "Watched file %s changed on %s." % (path, day),
                kind="episodic", importance=60, confidence=85,
                source="soak digest", topic=path, date=day, log=log)
            report["files_stored"] += 1
            report.setdefault("file_rows", []).append(row["id"])
            if excerpt.strip():
                report.setdefault("file_excerpts", {})[path] = excerpt
            continue

        # A turn.
        report["turns_seen"] += 1
        text = str(entry.get("text", ""))
        if entry.get("stored_live"):
            report["turns_skipped_already_stored"] += 1
        else:
            # People book (Nov 14): same fix as the day review
            # — a re-learned turn gets the people book, so a
            # person-fact survives the digest instead of dropping.
            learned = fm.learn_turn(store, text, speaker="owner",
                                    date=day, source="soak digest", log=log,
                                    people=people)
            if learned.get("stored") is not None:
                report["turns_relearned"] += 1
            else:
                others = [t for t in turn_texts if t != text]
                shared = _shared_words(text, others)
                if len(shared) >= 2:
                    row = fm.store_row(
                        store, text.strip(), kind="semantic",
                        importance=60, confidence=70,
                        source="soak digest (repeated topic)",
                        topic=", ".join(shared[:3]), date=day, log=log)
                    report["turns_repeated"] += 1
                    report.setdefault("repeated_rows", []).append(row["id"])
        try:
            dayreview.mark_processed(
                {"date": entry.get("date", day), "speaker": "owner",
                 "text": text}, path=processed_path)
        except Exception as e:
            print("I could not mark one soaked turn as handled "
                  "(%s) — the turn itself is safe in memory, it may "
                  "just be looked at again next time." % e)

    scan = fm.contradiction_scan(store, date=day, log=log)
    report["contradictions_found"] = scan.get("contradictions_found", 0)
    report["contradiction_notes"] = scan.get("notes", [])

    # Curiosity noticing from the open loops, same shape as the
    # end-of-day review: real sparks only, count only rows this
    # digest created. Noticing is a bonus, never a reason for a
    # digest to fail: any failure here is reported and the digest
    # carries on with what it already stored.
    try:
        _digest_notice_curiosities(report, day, curiosities_path,
                                   memory_path)
    except Exception as e:
        print("I could not check for new curiosities during this "
              "digest (%s) — nothing already stored was lost." % e)
        report.setdefault("notes", []).append(
            "curiosity noticing failed: %s" % e)

    # Drop-if-nothing-important: "something was stored" means
    # a turn relearned or repeated, a watched file stored, a
    # contradiction found, or a curiosity noticed. Turns the
    # live path already stored count as nothing new. If none
    # of those happened, write NO summary row — the batch just
    # goes, with nothing_important True to say so. Otherwise
    # one summary row for the settled batch — the rest,
    # remembered short. The summary covers settled entries
    # only, never carried ones.
    something_stored = (
        report["turns_relearned"] > 0
        or report["turns_repeated"] > 0
        or report["files_stored"] > 0
        or report["heard_stored"] > 0
        or report["contradictions_found"] > 0
        or report["curiosities_noticed"] > 0)
    report["nothing_important"] = not something_stored
    if settled and something_stored:
        summary = _summary_text(settled, day)
        # Digest verification (Stage 1): the summary row's claims
        # get the same verify_summary treatment as a daily
        # summary before they enter the store. The summary's
        # counts and date are digest metadata — recomputed from
        # these same settled entries by _summary_text, and passed
        # as allowed numbers — while its claim is the topic words
        # / file paths / heard excerpts after the label, checked
        # against the settled entries as one combined source (a
        # batch summary's claims are about the batch). A failed
        # verification keeps the raw episodes and drops the
        # synthesis: the digest is advisory, the episodes are the
        # record. The failure is said plainly in the report,
        # never hidden.
        claim = _summary_claim(summary)
        combined = " ".join(
            [str(e.get("text", "")) for e in settled
             if e.get("type") in ("turn", "heard")] +
            [str(e.get("path", "")) for e in settled
             if e.get("type") == "file"])
        verified, verify_reason = (False, "no claim to verify")
        if claim:
            try:
                from tools import memory_tiers as _tiersmod

                verified, verify_reason = _tiersmod.verify_summary(
                    claim, [{"text": combined}], day=day,
                    allowed_numbers={
                        str(report["turns_seen"]),
                        str(report["files_seen"]),
                        str(report["heard_seen"]), "0"})
            except Exception as e:
                verified, verify_reason = (
                    False, "verification could not run (%s)" % e)
        report["summary_verified"] = bool(verified)
        report["summary_verify_reason"] = verify_reason
        if not verified:
            print("The digest summary did not verify (%s) — the "
                  "summary row was not written, but everything "
                  "the digest stored from the turns themselves "
                  "stays." % verify_reason)
            report.setdefault("notes", []).append(
                "digest summary not verified, row not written: %s"
                % verify_reason)
        else:
            row = fm.store_row(store, summary, kind="semantic",
                               importance=55, confidence=70,
                               source="soak digest",
                               topic="soak summary",
                               date=day, log=log)
            report["summary_row_id"] = row["id"]

    # Saving is guarded per file: a failed write leaves that
    # file's previous good version intact (atomic saves), is
    # said plainly, and is noted in the report — one bad file
    # never throws away the rest of the digest.
    for _save, _label, _args in (
            (fm.save_memories, "memories", (store, store_path)),
            (fm.save_corrections, "corrections", (log, corrections_path)),
            (fm.save_people, "people", (people, people_path))):
        try:
            _save(*_args)
        except OSError as e:
            print("I could not save the %s file after this digest "
                  "(%s) — the previous file is unchanged." % (_label, e))
            report.setdefault("notes", []).append(
                "%s save failed: %s" % (_label, e))

    state["entries"] = carried + leftover
    try:
        save_state(state, state_path)
    except OSError as e:
        print("I could not save the soak state after this digest "
              "(%s) — the buffer on disk is unchanged, so these "
              "items may be digested again next time." % e)
        report.setdefault("notes", []).append("soak state save failed: %s" % e)

    verify = fm.verify(store)
    report["verify"] = verify
    report["conservation_holds"] = bool(verify.get("holds"))
    if not verify.get("holds"):
        report.setdefault("notes", []).append(
            "Conservation does NOT hold after digest — "
            "lost=%s. That is a bug, shown not hidden."
            % verify.get("lost"))

    out_dir = Path(reviews_dir) if reviews_dir else RUNS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    seq = 1
    while (out_dir / ("digest-%s-%d.json" % (day, seq))).exists():
        seq += 1
    out_path = out_dir / ("digest-%s-%d.json" % (day, seq))
    try:
        from tools import safe_io

        safe_io.atomic_write_json(out_path, report)
        report["digest_file"] = str(out_path)
    except OSError as e:
        print("I could not write the digest report file %s (%s) — "
              "the digest itself is done and saved, only the report "
              "file is missing." % (out_path, e))
        report["digest_file"] = None
        report.setdefault("notes", []).append(
            "digest report file not written: %s" % e)
    return report
