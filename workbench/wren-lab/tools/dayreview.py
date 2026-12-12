"""End-of-day change review for the Helper (Phase 8).

The downtime pass. It re-reads the day's chat (runs/chat.jsonl,
written by the talk command) and adjusts memories for everything
that changed — the same corrections + importance learning the live
talk path runs, applied to any turn the live path did not already
handle, plus the deterministic contradiction scan as a safety net
for phrasings the live parser missed, plus curiosity noticing
from the open loops.

Rules, from the Neuro Sentin memory treatment:
- Nothing is ever hard-deleted. Corrections supersede or hide.
- A turn is processed ONCE ever: the live talk path marks each
  owner turn it handles, and this review skips marked turns.
  Re-running a review on the same day processes 0 new turns.
- The review never asks a question in chat. Its findings are
  written to runs/review-YYYY-MM-DD.json and printed as a
  summary; contradiction notes are system notes, not chat.
- Master OFF means no review runs at all (the
  caller enforces that — this module never writes when told not
  to, it just does the work it is asked for).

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
CHAT_LOG = RUNS_DIR / "chat.jsonl"
PROCESSED_FILE = RUNS_DIR / "processed-turns.json"


def today(day=None):
    """Today as YYYY-MM-DD (overrideable for tests)."""
    if day is None:
        return date.today().isoformat()
    return str(day)


def answer_what_did_you_do_yesterday(day=None, activity_path=None):
    """\"What did you do yesterday?\" — the full activity record
    for the day before `day` (default today), with evidence and
    declared blind spots, from tools/longrun.py. The short form
    is never the only form: the answer always carries the things
    not seen. Never raises — a missing record reads as an empty
    day, said plainly."""
    try:
        from tools import longrun as _lr
        return _lr.what_did_you_do_yesterday(day=day, path=activity_path)
    except Exception as e:
        return ("I could not read what I did yesterday (%s) — the "
                "activity record was not available." % e)


def turn_hash(turn):
    """Stable hash of one chat turn (date + speaker + text)."""
    raw = "|".join([
        str(turn.get("date", "")),
        str(turn.get("speaker", "")),
        str(turn.get("text", "")),
    ])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _dedup_hashes(turns):
    """The provenance hashes for a list of turns, each hash
    once, first-seen order kept. The chat log can hold the same
    turn twice (a turn logged by two paths, or a retry re-logged)
    — the same turn hashes the same way, so without this the
    provenance list repeats hashes (row 82 carried one hash
    three times, Nov 21) and the "turns" count overstates the
    day. Dedupe here, at the build site, so every reflection
    kind gets it."""
    seen = set()
    out = []
    for turn in turns or []:
        h = turn_hash(turn)
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def load_chat_log(path=None, day=None):
    """All turns in the chat log, optionally only one day."""
    path = Path(path) if path else CHAT_LOG
    turns = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return turns
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            turn = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(turn, dict) or "text" not in turn:
            continue
        if day is not None and str(turn.get("date", "")) != str(day):
            continue
        turns.append(turn)
    return turns


def load_processed(path=None):
    """The set of turn hashes already handled (live or by review)."""
    path = Path(path) if path else PROCESSED_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return set()
    if isinstance(data, dict):
        items = data.get("processed", [])
    elif isinstance(data, list):
        items = data
    else:
        return set()
    return {str(x) for x in items if isinstance(x, str)}


def save_processed(processed, path=None):
    """Persist the processed-turn hash set (sorted, plain JSON).

    Atomic: a failed write leaves the previous file intact, says
    so plainly, and re-raises."""
    path = Path(path) if path else PROCESSED_FILE
    try:
        from tools import safe_io

        safe_io.atomic_write_json(
            path, {"processed": sorted(processed)})
    except OSError as e:
        print("I could not save the list of already-reviewed turns "
              "to %s (%s) — the previous list is unchanged, so some "
              "turns may be reviewed again next time." % (path, e))
        raise


def mark_processed(turn, path=None):
    """Mark one turn handled. Returns its hash."""
    h = turn_hash(turn)
    processed = load_processed(path)
    processed.add(h)
    save_processed(processed, path)
    return h


def notice_changes(turns, store, known_projects, scan_notes, today=None):
    """\"Then vs now\" changes in a day's turns, as candidates —
    never as claims.

    Two conservative rules, both with a high bar (a missed
    noticing is safer than a wrong one):
    - a new project: a turn stamped with a project slug that
      has no stored project digest yet — the owner started
      something new today;
    - a feeling flip: the contradiction scan found the owner
      now feels the opposite about a topic (liked, now
      disliked, or the reverse) — something changed.
    Identity and relationship contradictions are deliberately
    NOT turned into questions: asking what changed about an
    identity would be intrusive, and a wrong guess there is
    worse than silence.
    Returns a list of notice_interest() contexts (kind
    "noticing"). The caller stores them as interest rows; the
    think tick offers them last, never pushed.
    """
    import re

    candidates = []
    seen_slugs = set()
    for turn in turns or []:
        if not isinstance(turn, dict):
            continue
        slug = (turn.get("project") or "").strip()
        if not slug or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        if slug in (known_projects or set()):
            continue
        candidates.append({
            "unknown": "the %s project" % slug,
            "question": "What is the %s project about?" % slug,
            "source": "new project mentioned today",
            "kind": "noticing",
        })
    for note in scan_notes or []:
        m = re.search(
            r"Kept the newer row about (.+?); "
            r"marked the older opposite one past\.",
            str(note or ""))
        if not m:
            continue
        topic = m.group(1).strip()
        if not topic:
            continue
        candidates.append({
            "gap": "what changed about %s" % topic,
            "fact": topic,
            "question": "You used to feel differently about %s — "
                        "what changed?" % topic,
            "source": "day review: %s" % note,
            "kind": "noticing",
        })
    return candidates


# --- Overnight reflection synthesis (Nov 21, deeper understanding,
# direction 3) ---------------------------------------------------------
# Generative-Agents-style reflection over the day's memory stream,
# as a deterministic pass: no model calls (this module is stdlib
# only, no network, no model), so the reflections are built from
# signals the day already produced — project tags, the
# contradiction scan's notes, and the open loops. A reflection is
# a plausible summary, NOT proven understanding: every one
# carries its provenance — the hashes of the raw turns it came
# from, or the scan note — so it can be audited back to the
# words it summarises, and the stored row says so in its
# confidence (40). NEVER fine-tuned on, NEVER LoRA'd on: the
# day's data is read and summarised, never trained into a
# model. A brain-written synthesis may come later through the
# self-review path (which takes a real brain); this pass is the
# honest deterministic floor under it.

REFLECTION_MAX = 8

_CONTRADICTION_TOPIC_RE = re.compile(
    r"Kept the newer row about (.+?); "
    r"marked the older opposite one past\.")


def _turn_mentions_topic(turn_text, topic):
    """Does this turn's text mention the topic? The topic itself,
    or any one word of it four letters or longer."""
    text = str(turn_text or "").lower()
    topic = str(topic or "").strip().lower()
    if not topic:
        return False
    if topic in text:
        return True
    return any(len(word) >= 4 and word in text
               for word in topic.split())


def _norm_words(text):
    """Lowercased words of a text with hyphens/underscores read
    as spaces, so "chicken-coop" and "chicken coop" are the same
    words. Used for project evidence below."""
    return " ".join(
        str(text or "").lower().replace("-", " ")
        .replace("_", " ").split())


def _slug_phrase_in_text(text, slug):
    """Does the turn's text carry the project's full name?
    The whole normalised slug as a phrase — "chicken coop" in
    "the chicken coop needs paint", "fence" in "the fences need
    paint" (substring, so a plural still counts)."""
    phrase = _norm_words(slug)
    if not phrase:
        return False
    return phrase in _norm_words(text)


def _slug_word_in_text(text, slug):
    """Does the turn's text carry any one word of the project's
    name, four letters or longer — the same bar as
    _turn_mentions_topic, so "the coop is too small" still
    counts for chicken-coop even though it never says
    "chicken"."""
    words = _norm_words(text)
    return any(len(word) >= 4 and word in words
               for word in _norm_words(slug).split())


def _known_project_slugs(store):
    """Slugs with a live project digest row — the projects the
    store already knows about."""
    return {
        str(r.get("topic", ""))[len("project:"):]
        for r in (store or {}).get("rows", []) or []
        if isinstance(r, dict)
        and r.get("status") == "live"
        and str(r.get("topic", "")).startswith("project:")
    }


def _projects_for_turn(turn, known_slugs):
    """The projects this turn is actually about, from its own
    words. The tag the talk path stamped is a candidate only —
    it counts when the turn names the project. A known project
    the turn names counts too, even when the tag says something
    else: a stale current project must not steal the turn, and
    a turn about a real project must not be lost to a wrong tag.
    A full-name match beats a single-word match, so "worked on
    shed 0" evidences shed-0 and not shed-1 (both share the word
    "shed"). A turn that names no project evidences none — it
    still counts as an owner turn for the want/uncertain
    reflections and for learning, just not for a project theme
    or digest. Returns a sorted list of slugs, possibly empty."""
    text = str((turn or {}).get("text", ""))
    tag = str((turn or {}).get("project") or "").strip()
    candidates = {*(known_slugs or set()), tag} - {""}
    phrase_hits = [s for s in candidates
                   if _slug_phrase_in_text(text, s)]
    if phrase_hits:
        return sorted(phrase_hits)
    return sorted(s for s in candidates
                  if _slug_word_in_text(text, s))


def reflect_day(turns, store, scan_notes, day=None):
    """Short reflections over one day's owner turns.

    Returns a list of reflection dicts, most important first
    (what changed, then what the day was about, then what is
    still open), each with: ref_kind ("uncertain" | "theme" |
    "want"), topic, text, provenance (turn hashes), turns
    (how many turns it came from), and confidence "plausible".
    Empty when nothing stood out — an empty day reflects to
    nothing, said plainly by the caller. Never raises; a bad
    turn or note is skipped, never fatal.
    """
    day = today(day)
    reflections = []
    try:
        owner_turns = [t for t in (turns or [])
                       if isinstance(t, dict)
                       and t.get("speaker") == "owner"]
        # What changed: the contradiction scan found the owner
        # now feels the opposite about a topic. One reflection
        # per note — flagged as possibly changed, never as a
        # fact. Provenance is the scan note plus any of today's
        # turns that mention the topic.
        for note in scan_notes or []:
            m = _CONTRADICTION_TOPIC_RE.search(str(note or ""))
            if not m:
                continue
            topic = m.group(1).strip()
            if not topic:
                continue
            hashes = _dedup_hashes(
                [t for t in owner_turns
                 if _turn_mentions_topic(t.get("text"), topic)])
            reflections.append({
                "ref_kind": "uncertain",
                "topic": topic,
                "text": ("You used to feel differently about %s — "
                         "this may have changed." % topic),
                "provenance": hashes,
                "source_note": str(note or ""),
                "turns": len(hashes),
                "confidence": "plausible",
            })
        # What the day was about: a project with two or more
        # owner turns today. One reflection per project. A turn
        # counts toward a project only when its own words name
        # it (see _projects_for_turn): the tag alone is not
        # evidence — a stale current project used to claim every
        # turn of the day, so three turns about a fence, a
        # weekend and a colour reflected as "mostly about the
        # chicken-coop project" (Nov 22).
        known = _known_project_slugs(store)
        by_project = {}
        for turn in owner_turns:
            for slug in _projects_for_turn(turn, known):
                by_project.setdefault(slug, []).append(turn)
        for slug in sorted(by_project):
            turns_for = by_project[slug]
            if len(turns_for) < 2:
                continue
            hashes = _dedup_hashes(turns_for)
            reflections.append({
                "ref_kind": "theme",
                "topic": "project:%s" % slug,
                "text": ("Today was mostly about the %s project."
                         % slug),
                "provenance": hashes,
                "source_note": "",
                "turns": len(hashes),
                "confidence": "plausible",
            })
        # What is still open: a live open loop the owner came
        # back to today. One reflection per loop.
        loops = []
        for row in (store or {}).get("rows", []) or []:
            if not isinstance(row, dict):
                continue
            if row.get("status") != "live":
                continue
            text = str(row.get("text", ""))
            if text.startswith("Open loop: ") \
                    and text[len("Open loop: "):].strip():
                loops.append(text[len("Open loop: "):].strip())
        for loop in loops:
            if len(loop) < 8:
                continue
            matches = [t for t in owner_turns
                       if loop.lower() in
                       str(t.get("text", "")).lower()]
            if not matches:
                continue
            hashes = _dedup_hashes(matches)
            reflections.append({
                "ref_kind": "want",
                "topic": "open loop: %s" % loop[:60],
                "text": "Still open: %s" % loop,
                "provenance": hashes,
                "source_note": "",
                "turns": len(hashes),
                "confidence": "plausible",
            })
    except Exception:
        return reflections
    # Uncertain first (it matters most), then themes, then
    # wants; within a kind, the most-turned-about first.
    order = {"uncertain": 0, "theme": 1, "want": 2}
    reflections.sort(key=lambda r: (order.get(r["ref_kind"], 3),
                                    -r["turns"], r["topic"]))
    return reflections[:REFLECTION_MAX]


def review_day(day=None, chat_path=None, reviews_dir=None,
               processed_path=None, store_path=None,
               corrections_path=None, people_path=None,
               curiosities_path=None, memory_path=None,
               interests_path=None, activity_path=None):
    """Run the end-of-day review for one day.

    Returns a report dict. Writes runs/review-YYYY-MM-DD.json.
    Never raises on a missing chat log — an empty day reviews
    to zeros (scan + curiosity noticing still run). The *_path
    arguments exist so tests can point the review at temp stores;
    they default to the real self/ + runs/ files.
    """
    from tools import curiosity
    from tools import forever_memory as fm

    day = today(day)
    reviews_dir = Path(reviews_dir) if reviews_dir else RUNS_DIR
    reviews_dir.mkdir(parents=True, exist_ok=True)

    store = fm.load_memories(store_path)
    log = fm.load_corrections(corrections_path)
    people = fm.load_people(people_path)
    processed = load_processed(processed_path)

    # Projects the owner already has a digest for, as they stood
    # BEFORE this review writes today's digests — so a project
    # first mentioned today reads as new, not as already known.
    known_projects = _known_project_slugs(store)

    turns = load_chat_log(chat_path, day=day)
    owner_turns = [t for t in turns if t.get("speaker") == "owner"]

    report = {
        "date": day,
        "turns_seen": len(turns),
        "owner_turns_seen": len(owner_turns),
        "turns_processed": 0,
        "turns_skipped_already_processed": 0,
        "stored": 0,
        "corrections_applied": 0,
        "correction_replies": [],
        "contradictions_found": 0,
        "contradiction_notes": [],
        "project_digests": [],
        "curiosities_noticed": 0,
        "noticings": 0,
        "followups_created": 0,
        "reflections": [],
        "reflections_stored": 0,
        "notes": [],
    }

    for turn in owner_turns:
        h = turn_hash(turn)
        if h in processed:
            report["turns_skipped_already_processed"] += 1
            continue
        text = str(turn.get("text", ""))
        try:
            corr = fm.correct(store, text, speaker="owner", date=day,
                              log=log, people=people)
            if corr.get("reply_text"):
                report["corrections_applied"] += len(corr.get("applied", []))
                report["correction_replies"].append(corr["reply_text"])
            else:
                # Middle-way forget fix (2026-11-12): the review
                # holds a hidden fact back without recording a
                # pending ask — it never asks anyone in chat.
                # People book (Nov 14): the re-read gets the
                # people book the same way live turns do, so a
                # person-fact in an old turn ("she likes tea",
                # with Violet named in the same turn) survives
                # the review instead of dropping.
                learned = fm.learn_turn(store, text, speaker="owner",
                                        date=day, log=log, people=people,
                                        record_ask=False)
                if learned.get("stored") is not None:
                    report["stored"] += 1
        except Exception as e:
            # One weird turn never stops the review: say so plainly
            # and move on. The turn stays in the chat log, so it
            # can be looked at again — nothing was lost.
            print("I could not review one turn from today (%s) — "
                  "skipping it and carrying on with the rest." % e)
            report["notes"].append("one turn could not be reviewed: %s" % e)
        processed.add(h)
        report["turns_processed"] += 1

    scan = fm.contradiction_scan(store, date=day, log=log)
    report["contradictions_found"] = scan.get("contradictions_found", 0)
    report["contradiction_notes"] = scan.get("notes", [])

    # Overnight reflection synthesis (Nov 21, deeper
    # understanding, direction 3): short plausible summaries
    # of the day, each with its provenance back to the raw
    # turns, stored as low-confidence "reflection" rows — the
    # same derived-row pattern as the project digests, and the
    # same idempotence (a re-run stores nothing new). The rows
    # flow into the memory graph on the next rebuild (it reads
    # the store's rows), and the uncertain ones surface in the
    # user model block. A failure is a note, never a broken
    # review.
    try:
        _reflections = reflect_day(owner_turns, store,
                                   scan.get("notes", []), day=day)
        report["reflections"] = _reflections
        _stored = 0
        for _refl in _reflections:
            _exists = any(
                r.get("status") == "live"
                and r.get("kind") == "reflection"
                and r.get("ref_kind") == _refl["ref_kind"]
                and r.get("topic") == _refl["topic"]
                and r.get("created") == day
                for r in store.get("rows", []))
            if _exists:
                continue
            fm.store_row(store, _refl["text"], kind="reflection",
                         importance=40, confidence=40,
                         source="day review reflection",
                         topic=_refl["topic"], date=day,
                         ref_kind=_refl["ref_kind"],
                         provenance=list(_refl["provenance"]))
            _stored += 1
        report["reflections_stored"] = _stored
    except Exception as e:
        report["reflections"] = []
        report["reflections_stored"] = 0
        report["notes"].append("reflection synthesis failed: %s" % e)

    # Per-project digests: group today's owner turns by the project
    # tag the talk path stamped on them, and write one dense row per
    # project. Turns with no project tag are skipped — they were
    # talked about before project tagging existed, or with no current
    # project set. A digest for the same project and day is written
    # once (write_project_digest is idempotent), so re-running the
    # review writes nothing new.
    by_project = {}
    for turn in owner_turns:
        # Middle-way forget fix (2026-11-12): a digest must
        # never resurrect a hidden fact — turns about a
        # forgotten topic are left out of the digest lines
        # entirely, not quoted, not paraphrased.
        if fm.is_topic_hidden(store, str(turn.get("text", ""))):
            continue
        # A turn joins a project's digest only when its own
        # words name the project (see _projects_for_turn) —
        # the tag alone used to file every turn of the day
        # under whatever project happened to be current, so a
        # digest titled for the chicken coop listed turns about
        # a fence, a weekend and a colour (Nov 22).
        for slug in _projects_for_turn(turn, known_projects):
            by_project.setdefault(slug, []).append(
                str(turn.get("text", "")))
    for slug in sorted(by_project):
        row = fm.write_project_digest(store, slug, by_project[slug],
                                      date=day)
        if row is not None:
            report["project_digests"].append(slug)

    # Curiosity noticing from the open loops (real sparks only —
    # notice() itself decides what counts as genuine). Count only
    # rows created by THIS review — add_curiosity() returns the
    # existing row when the topic is already open, and that is not
    # a new curiosity.
    existing_ids = {r.get("id") for r in curiosity.load_curiosities(
        curiosities_path)}
    # Open loops from BOTH stores: the legacy flat file (old loops)
    # and the forever store's live "Open loop: ..." rows (loops added
    # by `memory add` since the fix, and by talk). Either source alone
    # would miss loops the other one holds.
    loops = []
    mem_path = (Path(memory_path) if memory_path
                else SELF_DIR / "memory.json")
    try:
        memory = json.loads(mem_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        memory = {}
    for loop in memory.get("open_loops", []) or []:
        if isinstance(loop, str) and loop.strip():
            loops.append(loop)
    for row in store.get("rows", []):
        if row.get("status") != "live":
            continue
        text = str(row.get("text", ""))
        if text.startswith("Open loop: ") and text[len("Open loop: "):].strip():
            loops.append(text[len("Open loop: "):].strip())
    for loop in loops:
        if not isinstance(loop, str) or not loop.strip():
            continue
        try:
            for cand in curiosity.notice({"open_loop": loop}, today=day):
                added = curiosity.add_curiosity(
                    cand["topic"], cand["spark"], cand["source"],
                    today=day, path=curiosities_path)
                if added is not None and added.get("id") not in existing_ids:
                    existing_ids.add(added.get("id"))
                    report["curiosities_noticed"] += 1
        except Exception as e:
            print("I could not check one open loop for curiosities "
                  "(%s) — carrying on with the rest." % e)
            report["notes"].append(
                "curiosity noticing failed for one loop: %s" % e)

    # Caring noticing (companions that care, stage 1): "then vs
    # now" changes as low-score candidates. The candidates are
    # stored as interest rows (kind "noticing") — never as
    # claims, never asked in chat. The think tick offers them
    # last, only when nothing higher is waiting. And follow-ups
    # for open loops: one with a user-set time exists to be
    # offered once that time has passed, and not before; one
    # with no user-set time is Wren's judgment, offered as a
    # low-priority candidate whenever Wren judges. Both steps
    # are guarded — a failure is a note, never a broken review.
    try:
        from tools import followups as _fumod
        from tools import interests as _intmod

        # Middle-way forget fix (2026-11-12): the noticing pass
        # never sees a hidden-topic turn either — the review
        # skips hidden topics entirely.
        _visible_turns = [t for t in owner_turns
                          if not fm.is_topic_hidden(
                              store, str(t.get("text", "")))]
        _cands = notice_changes(_visible_turns, store, known_projects,
                                scan.get("notes", []), today=day)
        _noticed = 0
        for _cand in _cands:
            for _c in _intmod.notice_interest(_cand, today=day):
                _added = _intmod.add_candidate(
                    _c, today=day, path=interests_path)
                if _added is not None:
                    _noticed += 1
        report["noticings"] = _noticed
        _made = _fumod.generate_for_open_loops(
            store, today=day, interests_path=interests_path)
        report["followups_created"] = len(_made)
    except Exception as e:
        report["notes"].append("caring noticing failed: %s" % e)

    # V15: overnight briefing learning + weekly tier promotion.
    # Gated on the morning_briefing switch (and the network for
    # the lookups): while idle overnight, Wren learns about the
    # followed topics and files what it finds as memory rows, so
    # "brief me" in the morning has something real to say. The
    # weekly promotion pass moves stable facts into the pinned
    # profile. Both are guarded — a failure is a note, never a
    # broken review.
    try:
        _sw = {}
        try:
            _sw = json.loads((SELF_DIR / "switches.json").read_text())
        except Exception:
            _sw = {}
        if _sw.get("morning_briefing"):
            from tools import briefing as _briefmod
            from tools import research as _research
            def _brief_search(topic):
                try:
                    res = _research.search(topic)
                except Exception:
                    return ""
                if isinstance(res, dict) and res.get("results"):
                    top = res["results"][0]
                    return "%s — %s" % (top.get("title") or topic,
                                        top.get("url") or "")
                return ""
            _notes = _briefmod.learn_briefing_topics(
                store, search_fn=_brief_search)
            _learned = 0
            for _topic, _note in _notes.items():
                if not _note or _note.startswith(
                        ("no lookup", "nothing new", "the lookup")):
                    continue
                try:
                    fm.store_row(store, "About %s: %s" % (_topic, _note),
                                 kind="semantic", importance=60,
                                 confidence=70, source="briefing overnight",
                                 topic=_topic, date=day)
                    _learned += 1
                except Exception:
                    pass
            report["briefing_learned"] = _learned
        from tools import memory_tiers as _tiersmod
        _profile = fm.load_profile()
        _promo = _tiersmod.run_weekly_pass(store, _profile, today=day)
        report["tier_promoted"] = _promo["promoted"]
        try:
            fm.save_profile(_profile)
        except OSError:
            pass
    except Exception as e:
        report["notes"].append(
            "briefing / tier pass failed: %s" % e)

    # "What did you do yesterday?" (Stage 3 S3-2): the full
    # activity record for the day before this review's day,
    # evidence and blind spots included. Guarded — a missing
    # record is a note, never a broken review.
    try:
        report["yesterday_activity"] = \
            answer_what_did_you_do_yesterday(day=day,
                                             activity_path=activity_path)
    except Exception as e:
        report["notes"].append("yesterday activity unavailable: %s" % e)

    # Self-review daily fallback (V28, item 9): if no downtime
    # self-review ran today, the day review does one small
    # deterministic pass — brush-offs + the watermark move.
    # The brain-judgment part waits for a real downtime tick
    # (the think tick passes the real brain). Once a day,
    # never mid-conversation: the pass itself sets the
    # watermark date to today, so a second review the same day
    # does nothing. The base is the store's tree (the store is
    # .../self/memories.json); without a store path the guide
    # defaults to this tree. A failure is a note, never a
    # broken review.
    try:
        from tools import self_guide as _guidemod
        _base = None
        if store_path:
            _base = Path(store_path).parent.parent
        _summary = _guidemod.load_summary(_base)
        _wm = dict(_summary.get("review_watermark") or {})
        if _wm.get("date") != day:
            _sr = _guidemod.review_next_section(
                store, base=_base, generate_fn=None)
            report["self_review"] = {
                "reviewed": _sr.get("reviewed", 0),
                "applied": list(_sr.get("applied") or []),
                "watermark": dict(_sr.get("watermark") or {}),
            }
        else:
            report["self_review"] = {
                "reviewed": 0, "applied": [],
                "watermark": _wm,
                "note": "a downtime self-review already ran today",
            }
    except Exception as e:
        report["notes"].append("self-review fallback failed: %s" % e)

    # Saving is guarded per file: a failed write leaves that
    # file's previous good version intact (atomic saves), is said
    # plainly, and is noted — one bad file never throws away the
    # rest of the review.
    for _save, _label, _args in (
            (fm.save_memories, "memories", (store, store_path)),
            (fm.save_corrections, "corrections", (log, corrections_path)),
            (fm.save_people, "people", (people, people_path)),
            (save_processed, "reviewed turns", (processed, processed_path))):
        try:
            _save(*_args)
        except OSError as e:
            print("I could not save the %s file after this review "
                  "(%s) — the previous file is unchanged." % (_label, e))
            report["notes"].append("%s save failed: %s" % (_label, e))

    verify = fm.verify(store)
    report["verify"] = verify
    report["conservation_holds"] = bool(verify.get("holds"))
    if not verify.get("holds"):
        report["notes"].append(
            "Conservation does NOT hold after review — "
            f"lost={verify.get('lost')}. That is a bug, shown not hidden.")

    out_path = reviews_dir / f"review-{day}.json"
    try:
        from tools import safe_io

        safe_io.atomic_write_json(out_path, report)
    except OSError as e:
        print("I could not write the review report file %s (%s) — "
              "the review itself is done and saved, only the report "
              "file is missing." % (out_path, e))
        report["notes"].append("review report file not written: %s" % e)
    report["review_file"] = str(out_path)
    return report
