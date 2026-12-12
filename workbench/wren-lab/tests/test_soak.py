"""Phase 9 tests — the soak-and-digest loop.

Unit tests run the soak module against temp files; CLI tests run
the real main.py on copied trees (the same clean-copy method as
Phase 8: models/, bin/, runs/ and __pycache__ excluded), so the
real self/ files are never touched. Invented examples only (Alex
Rivera, Jordan Lee, Sam Okafor, The Neon Owls). Genderless
language throughout.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))
from tools import dayreview
from tools import forever_memory as fm
from tools import soak as soakmod

# Assorted-topic turns for the new carry-forward / drop tests.
# Each one is refused by the importance judge on its own, and
# no two share >= 2 content words — so none of them is stored
# live, none counts as a repeated topic, and none links into a
# thought chain with another. (Checked against the real judge
# and _content_words while writing these tests.)
#
# V28 (understanding): the judge changed — a concrete world
# fact (a named place or event, a weekday, a located thing,
# a thing's contents) now anchors a turn at 55, so place,
# event, and weekday words stay OUT of this list. Every entry
# below was re-checked against the real judge (all None) and
# _shared_words (no pair shares >= 2) after that change.
_ASSORTED_TOPICS = [
    "The ferry timetable changed.",
    "Tomato seedlings need watering.",
    "The lathe rattles loudly.",
    "The roof leaks badly.",
    "Copper pipes froze overnight.",
    "The bicycle chain snapped downhill.",
    "A fox crossed the meadow at dawn.",
    "Rain hammered the tin roof all night.",
    "The stall sells woollen scarves.",
    "A violin string snapped.",
    "The kettle whistled before sunrise.",
    "Snow settled on the stone wall.",
    "The printer jammed halfway through.",
    "A heron stood motionless beside the water.",
    "The door creaks in wind.",
    "The orchard apples ripened early.",
    "The fan hums after midnight.",
]

# One long thought about the same thing: every neighbouring
# pair shares >= 2 content words (lighthouse, lamp, ...), so
# the whole run is one thought chain. Each turn alone is
# refused by the judge.
_LIGHTHOUSE_CHAIN = [
    "The lighthouse lamp flickered twice.",
    "The lighthouse lamp flickered again tonight.",
    "The lighthouse lamp glowed over the harbour.",
    "The lighthouse lamp glowed softly all night.",
    "The lighthouse lamp buzzed faintly overhead.",
    "The lighthouse lamp dimmed toward morning.",
    "The lighthouse lamp shone through fog.",
    "The lighthouse lamp shone across the bay.",
    "The lighthouse lamp hummed in the wind.",
    "The lighthouse lamp hummed past midnight.",
    "The lighthouse lamp flickered before dawn.",
    "The lighthouse lamp flickered during the storm.",
]

IGNORE = shutil.ignore_patterns(
    "models", "bin", "runs", "__pycache__", ".git",
    "phase7-scratch", "phase7-clean-test")


def _temp_store(tmp):
    """A fresh tiered store + friends in a temp dir; returns the
    dict of paths the soak digest takes."""
    base = Path(tmp)
    return {
        "state": str(base / "soak-state.json"),
        "store": str(base / "memories.json"),
        "corrections": str(base / "corrections.json"),
        "people": str(base / "people.json"),
        "curiosities": str(base / "curiosities.json"),
        "memory": str(base / "memory.json"),
        "reviews": str(base / "runs"),
        "processed": str(base / "processed.json"),
        "switches": str(base / "switches.json"),
    }


def _seed_store(paths, rows=()):
    """Write a fresh empty store file, then append the given
    (text, kind, importance) rows through the real store_row."""
    store = fm.empty_store()
    fm.save_memories(store, paths["store"])
    store = fm.load_memories(paths["store"])
    for text, kind, importance in rows:
        fm.store_row(store, text, kind=kind, importance=importance,
                     confidence=70, source="test", topic="", date="2026-11-08")
    fm.save_memories(store, paths["store"])
    return store


def _turn(text, day="2026-11-08"):
    return {"date": day, "speaker": "owner", "text": text}


class SoakStateTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = _temp_store(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_state_and_status_defaults(self):
        state = soakmod.load_state(self.paths["state"])
        self.assertEqual(state, {"entries": [], "watched": []})
        st = soakmod.status(self.paths["state"], self.paths["switches"])
        self.assertFalse(st["enabled"])
        self.assertEqual(st["entries"], 0)
        self.assertEqual(st["chars"], 0)
        self.assertFalse(st["full"])
        self.assertEqual(st["watched"], [])

    def test_switch_roundtrip_keeps_other_keys(self):
        Path(self.paths["switches"]).write_text(
            json.dumps({"master": True, "network": False,
                        "security": True,
                        "tools": True}))
        self.assertFalse(soakmod.soak_enabled(self.paths["switches"]))
        soakmod.set_soak(True, self.paths["switches"])
        self.assertTrue(soakmod.soak_enabled(self.paths["switches"]))
        data = json.loads(Path(self.paths["switches"]).read_text())
        self.assertTrue(data["master"])
        self.assertTrue(data["tools"])
        soakmod.set_soak(False, self.paths["switches"])
        self.assertFalse(soakmod.soak_enabled(self.paths["switches"]))

    def test_append_turn_and_dedupe(self):
        state = soakmod.load_state(self.paths["state"])
        entry = soakmod.append_turn(state, _turn("I love the new bridge."),
                                    stored_live=True)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["type"], "turn")
        self.assertTrue(entry["stored_live"])
        # Same turn twice soaks once.
        self.assertIsNone(soakmod.append_turn(
            state, _turn("I love the new bridge."), stored_live=True))
        self.assertEqual(len(state["entries"]), 1)
        # Guest turns and empty turns never soak.
        self.assertIsNone(soakmod.append_turn(
            state, {"date": "2026-11-08", "speaker": "guest",
                    "text": "I love the new bridge."}, False))
        self.assertIsNone(soakmod.append_turn(
            state, _turn("   "), False))
        self.assertEqual(len(state["entries"]), 1)

    def test_full_by_items(self):
        state = soakmod.load_state(self.paths["state"])
        for i in range(soakmod.MAX_ITEMS - 1):
            soakmod.append_turn(state, _turn("Short note %d." % i), False)
        full, _ = soakmod.is_full(state)
        self.assertFalse(full)
        soakmod.append_turn(state, _turn("Short note last."), False)
        full, reason = soakmod.is_full(state)
        self.assertTrue(full)
        self.assertIn("20 items", reason)

    def test_full_by_chars(self):
        state = soakmod.load_state(self.paths["state"])
        # Two different long turns (identical text would dedupe).
        soakmod.append_turn(state, _turn("x" * 4000 + " market one"), False)
        soakmod.append_turn(state, _turn("x" * 4000 + " market two"), False)
        full, reason = soakmod.is_full(state)
        self.assertTrue(full)
        self.assertIn("characters", reason)

    def test_watch_unwatch(self):
        watched = Path(self.tmp.name) / "notes.txt"
        watched.write_text("first line\n")
        state = soakmod.load_state(self.paths["state"])
        ok, msg = soakmod.watch_file(state, str(watched))
        self.assertTrue(ok, msg)
        self.assertEqual(len(state["watched"]), 1)
        ok, msg = soakmod.watch_file(state, str(watched))
        self.assertTrue(ok)
        self.assertIn("Already watching", msg)
        self.assertEqual(len(state["watched"]), 1)
        ok, msg = soakmod.watch_file(
            state, str(Path(self.tmp.name) / "nope.txt"))
        self.assertFalse(ok)
        self.assertIn("No such file", msg)
        ok, msg = soakmod.watch_file(state, self.tmp.name)
        self.assertFalse(ok)
        self.assertIn("not a file", msg)
        self.assertTrue(soakmod.unwatch_file(state, str(watched)))
        self.assertEqual(state["watched"], [])
        self.assertFalse(soakmod.unwatch_file(state, str(watched)))

    def test_check_watched_detects_change_once(self):
        watched = Path(self.tmp.name) / "notes.txt"
        watched.write_text("v1\n")
        state = soakmod.load_state(self.paths["state"])
        soakmod.watch_file(state, str(watched))
        out = soakmod.check_watched(state, date="2026-11-08")
        self.assertEqual(out["events"], [])
        watched.write_text("v1\nv2 added\n")
        out = soakmod.check_watched(state, date="2026-11-08")
        self.assertEqual(len(out["events"]), 1)
        self.assertEqual(out["events"][0]["type"], "file")
        self.assertEqual(len(state["entries"]), 1)
        # Same change is never reported twice.
        out = soakmod.check_watched(state, date="2026-11-08")
        self.assertEqual(out["events"], [])
        self.assertEqual(len(state["entries"]), 1)

    def test_check_watched_gone_file(self):
        watched = Path(self.tmp.name) / "notes.txt"
        watched.write_text("v1\n")
        state = soakmod.load_state(self.paths["state"])
        soakmod.watch_file(state, str(watched))
        watched.unlink()
        out = soakmod.check_watched(state, date="2026-11-08")
        self.assertEqual(len(out["events"]), 1)
        self.assertTrue(out["events"][0]["gone"])
        self.assertEqual(out["gone"], [str(watched)])
        # Still watching it — a comeback is a change too.
        self.assertEqual(len(state["watched"]), 1)


class DigestTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = _temp_store(self.tmp.name)
        Path(self.paths["memory"]).write_text(json.dumps(
            {"facts": [], "open_loops": []}))

    def tearDown(self):
        self.tmp.cleanup()

    def _digest(self, state, force=True, **kw):
        soakmod.save_state(state, self.paths["state"])
        kw.setdefault("state_path", self.paths["state"])
        kw.setdefault("store_path", self.paths["store"])
        kw.setdefault("corrections_path", self.paths["corrections"])
        kw.setdefault("people_path", self.paths["people"])
        kw.setdefault("curiosities_path", self.paths["curiosities"])
        kw.setdefault("memory_path", self.paths["memory"])
        kw.setdefault("reviews_dir", self.paths["reviews"])
        kw.setdefault("processed_path", self.paths["processed"])
        kw.setdefault("switches_path", self.paths["switches"])
        kw.setdefault("date", "2026-11-08")
        kw.setdefault("force", force)
        return soakmod.digest(**kw)

    def test_digest_empty_is_a_noop_with_zeros(self):
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        rep = self._digest(state)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["entries_seen"], 0)
        self.assertIsNone(rep["summary_row_id"])
        self.assertTrue(rep["verify"]["holds"])
        self.assertTrue(Path(rep["digest_file"]).exists())

    def test_digest_refuses_when_switch_off(self):
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(state, _turn("I love the new bridge."), True)
        rep = self._digest(state, force=False)
        self.assertFalse(rep["ok"])
        self.assertIn("OFF", rep["message"])
        self.assertFalse(Path(self.paths["reviews"]).exists()
                         and any(Path(self.paths["reviews"]).glob("digest-*")))
        # With --force the same digest runs.
        rep = self._digest(state, force=True)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["entries_seen"], 1)

    def test_digest_file_event_stores_episodic_row(self):
        _seed_store(self.paths)
        watched = Path(self.tmp.name) / "notes.txt"
        watched.write_text("Alex Rivera tuned the guitar.\n")
        state = soakmod.load_state(self.paths["state"])
        soakmod.watch_file(state, str(watched))
        watched.write_text("Alex Rivera tuned the guitar.\nNew string fitted.\n")
        soakmod.check_watched(state, date="2026-11-08")
        rep = self._digest(state)
        self.assertEqual(rep["files_seen"], 1)
        self.assertEqual(rep["files_stored"], 1)
        store = fm.load_memories(self.paths["store"])
        texts = [r["text"] for r in fm.live_rows(store)]
        self.assertTrue(any("Watched file" in t and "changed" in t
                            for t in texts))
        self.assertTrue(rep["verify"]["holds"])
        # Buffer cleared, watched list kept.
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual(after["entries"], [])
        self.assertEqual(len(after["watched"]), 1)

    def test_digest_gone_file_stores_gone_row(self):
        _seed_store(self.paths)
        watched = Path(self.tmp.name) / "notes.txt"
        watched.write_text("v1\n")
        state = soakmod.load_state(self.paths["state"])
        soakmod.watch_file(state, str(watched))
        watched.unlink()
        soakmod.check_watched(state, date="2026-11-08")
        rep = self._digest(state)
        self.assertEqual(rep["files_seen"], 1)
        self.assertEqual(rep["files_stored"], 1)
        store = fm.load_memories(self.paths["store"])
        self.assertTrue(any("is gone" in r["text"]
                            for r in fm.live_rows(store)))

    def test_digest_unreadable_file_noted_not_a_crash(self):
        _seed_store(self.paths)
        watched = Path(self.tmp.name) / "notes.bin"
        watched.write_bytes(b"\xff\xfe\x00\x01 binary")
        state = soakmod.load_state(self.paths["state"])
        soakmod.watch_file(state, str(watched))
        watched.write_bytes(b"\xff\xfe\x00\x01 binary changed")
        soakmod.check_watched(state, date="2026-11-08")
        rep = self._digest(state)
        self.assertEqual(rep["files_seen"], 1)
        self.assertEqual(rep["files_stored"], 0)
        self.assertEqual(len(rep["files_unreadable"]), 1)
        self.assertTrue(rep["verify"]["holds"])

    def test_digest_repetition_second_chance(self):
        # Both turns score nothing live (no anchor at all under
        # the V28 judge — no place, event, weekday, person, or
        # first-person word) — the live path stored neither. In
        # the digest the topic repeats across the buffer, so the
        # second chance stores them. The trailing turn on a
        # different topic is what settles the pair: on their own
        # the two queue turns are a trailing thought chain and
        # would carry forward instead of digesting.
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        for text in ("The queue moved slowly.",
                     "The queue moved slowly again.",
                     "The kettle whistled before sunrise."):
            soakmod.append_turn(state, _turn(text), stored_live=False)
        rep = self._digest(state)
        self.assertFalse(rep["deferred"])
        self.assertEqual(rep["carried"], 0)
        self.assertEqual(rep["turns_seen"], 3)
        self.assertEqual(rep["turns_relearned"], 0)
        self.assertEqual(rep["turns_repeated"], 2)
        store = fm.load_memories(self.paths["store"])
        rows = [r for r in fm.live_rows(store)
                if r.get("source") == "soak digest (repeated topic)"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(rep["verify"]["holds"])

    def test_digest_does_not_restore_live_stored_turn(self):
        store = _seed_store(self.paths)
        live = fm.learn_turn(store, "I love the new bridge.",
                             speaker="owner", date="2026-11-08")
        self.assertIsNotNone(live["stored"])
        fm.save_memories(store, self.paths["store"])
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(state, _turn("I love the new bridge."),
                            stored_live=True)
        rep = self._digest(state)
        self.assertEqual(rep["turns_skipped_already_stored"], 1)
        self.assertEqual(rep["turns_relearned"], 0)
        self.assertEqual(rep["turns_repeated"], 0)
        after = fm.load_memories(self.paths["store"])
        matches = [r for r in fm.live_rows(after)
                   if "new bridge" in r["text"]]
        self.assertEqual(len(matches), 1)

    def test_digest_stores_summary_row(self):
        # The first turn is genuinely relearned here (the live
        # path had not stored it), so the batch holds something
        # important and a summary row is written. A batch of
        # only already-stored-live turns writes no summary row
        # — see test_digest_drops_summary_when_nothing_important.
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(state, _turn("I love the new bridge."),
                            stored_live=False)
        for text in ("Jordan Lee grows tomatoes.",
                     "The old bridge was crowded."):
            soakmod.append_turn(state, _turn(text), stored_live=True)
        rep = self._digest(state)
        self.assertFalse(rep["nothing_important"])
        self.assertEqual(rep["turns_relearned"], 1)
        self.assertIsNotNone(rep["summary_row_id"])
        store = fm.load_memories(self.paths["store"])
        row = fm.get_row(store, rep["summary_row_id"])
        self.assertTrue(row["text"].startswith("Soaked 3 turn(s)"))
        self.assertIn("bridge", row["text"])
        self.assertEqual(row["source"], "soak digest")

    def test_digest_runs_contradiction_scan(self):
        # Two live name rows cannot both be current. store_row
        # would supersede on insert, so seed them directly.
        store = _seed_store(self.paths)
        for name in ("Alex Rivera", "Sam Okafor"):
            fm._new_row(store, kind="semantic",
                        text="User's name is %s" % name,
                        importance=95, confidence=100,
                        source="test", topic=name, date="2026-11-08",
                        identity_field="name")
        fm.save_memories(store, self.paths["store"])
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(state, _turn("I love the new bridge."), True)
        rep = self._digest(state)
        self.assertEqual(rep["contradictions_found"], 1)
        self.assertTrue(rep["contradiction_notes"])
        after = fm.load_memories(self.paths["store"])
        names = [r for r in fm.live_rows(after)
                 if r.get("identity_field") == "name"]
        self.assertEqual(len(names), 1)
        self.assertTrue(rep["verify"]["holds"])

    def test_digest_notices_curiosities_once(self):
        _seed_store(self.paths)
        Path(self.paths["memory"]).write_text(json.dumps(
            {"facts": [], "open_loops": ["Bunny picks a brain."]}))
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(state, _turn("I love the new bridge."), True)
        rep = self._digest(state)
        self.assertEqual(rep["curiosities_noticed"], 1)
        # Second digest: nothing new — the loop is already open.
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(state, _turn("Jordan Lee grows tomatoes."), True)
        rep = self._digest(state)
        self.assertEqual(rep["curiosities_noticed"], 0)

    def test_digest_second_run_is_a_noop(self):
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(state, _turn("I love the new bridge."), True)
        first = self._digest(state)
        self.assertEqual(first["entries_seen"], 1)
        state = soakmod.load_state(self.paths["state"])
        second = self._digest(state)
        self.assertEqual(second["entries_seen"], 0)
        self.assertIsNone(second["summary_row_id"])
        self.assertTrue(second["verify"]["holds"])


class ThoughtChainTestCase(unittest.TestCase):
    """_thought_chain itself: the trailing-run rule, pinned
    directly on fabricated entries."""

    def _entry(self, text, kind="turn"):
        return {"type": kind, "hash": "h-%s" % text[:8],
                "date": "2026-11-08", "text": text}

    def test_lone_statement_is_not_a_chain(self):
        entries = [self._entry("The harbour ferry timetable changed."),
                   self._entry("Copper pipes froze overnight.")]
        self.assertEqual(soakmod._thought_chain(entries), [])

    def test_lone_question_carries_on_its_own(self):
        entries = [self._entry("The harbour ferry timetable changed."),
                   self._entry("What time is the ferry?")]
        chain = soakmod._thought_chain(entries)
        self.assertEqual(len(chain), 1)
        self.assertEqual(chain[0]["text"], "What time is the ferry?")

    def test_file_at_the_end_means_no_chain(self):
        entries = [self._entry(_LIGHTHOUSE_CHAIN[0]),
                   self._entry(_LIGHTHOUSE_CHAIN[1]),
                   {"type": "file", "hash": "h-file",
                    "date": "2026-11-08", "path": "/tmp/notes.txt"}]
        self.assertEqual(soakmod._thought_chain(entries), [])

    def test_file_breaks_the_chain(self):
        entries = [self._entry(_LIGHTHOUSE_CHAIN[0]),
                   self._entry(_LIGHTHOUSE_CHAIN[1]),
                   {"type": "file", "hash": "h-file",
                    "date": "2026-11-08", "path": "/tmp/notes.txt"},
                   self._entry(_LIGHTHOUSE_CHAIN[2]),
                   self._entry(_LIGHTHOUSE_CHAIN[3])]
        chain = soakmod._thought_chain(entries)
        self.assertEqual([e["text"] for e in chain],
                         _LIGHTHOUSE_CHAIN[2:4])

    def test_chain_capped_at_half_the_buffer(self):
        entries = [self._entry(t) for t in _LIGHTHOUSE_CHAIN]
        chain = soakmod._thought_chain(entries)
        self.assertEqual(len(chain), soakmod.CARRY_CAP)
        self.assertEqual(len(chain), 10)
        self.assertEqual([e["text"] for e in chain],
                         _LIGHTHOUSE_CHAIN[-10:])


class CarryForwardTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = _temp_store(self.tmp.name)
        Path(self.paths["memory"]).write_text(json.dumps(
            {"facts": [], "open_loops": []}))

    def tearDown(self):
        self.tmp.cleanup()

    def _digest(self, state, force=False, **kw):
        soakmod.save_state(state, self.paths["state"])
        kw.setdefault("state_path", self.paths["state"])
        kw.setdefault("store_path", self.paths["store"])
        kw.setdefault("corrections_path", self.paths["corrections"])
        kw.setdefault("people_path", self.paths["people"])
        kw.setdefault("curiosities_path", self.paths["curiosities"])
        kw.setdefault("memory_path", self.paths["memory"])
        kw.setdefault("reviews_dir", self.paths["reviews"])
        kw.setdefault("processed_path", self.paths["processed"])
        kw.setdefault("switches_path", self.paths["switches"])
        kw.setdefault("date", "2026-11-08")
        kw.setdefault("force", force)
        return soakmod.digest(**kw)

    def _digest_on(self, state, **kw):
        """Digest with the switch ON and no force — the path the
        carry-forward rules actually apply on."""
        soakmod.set_soak(True, self.paths["switches"])
        return self._digest(state, force=False, **kw)

    def _mid_thought_state(self):
        """18 settled turns + a trailing 2-turn lighthouse
        chain = a full 20-item buffer that fills mid-thought."""
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        for text in _ASSORTED_TOPICS:
            soakmod.append_turn(state, _turn(text), stored_live=False)
        soakmod.append_turn(state, _turn("I love the new bridge."),
                            stored_live=False)
        chain_entries = []
        for text in _LIGHTHOUSE_CHAIN[:2]:
            chain_entries.append(soakmod.append_turn(
                state, _turn(text), stored_live=False))
        self.assertEqual(len(state["entries"]), 20)
        return state, chain_entries

    def test_carry_forward_mid_thought(self):
        state, chain_entries = self._mid_thought_state()
        rep = self._digest_on(state)
        self.assertTrue(rep["ok"])
        self.assertFalse(rep["deferred"])
        self.assertEqual(rep["entries_seen"], 20)
        self.assertEqual(rep["carried"], 2)
        self.assertEqual(rep["carried_ids"],
                         [e["hash"] for e in chain_entries])
        self.assertEqual(rep["buffer_remaining"], 2)
        # The settled turns were digested: the bridge turn was
        # relearned, nothing else scored, and the summary covers
        # the 18 settled turns only — no lighthouse in it.
        self.assertEqual(rep["turns_seen"], 18)
        self.assertEqual(rep["turns_relearned"], 1)
        self.assertEqual(rep["turns_repeated"], 0)
        self.assertFalse(rep["nothing_important"])
        self.assertIsNotNone(rep["summary_row_id"])
        store = fm.load_memories(self.paths["store"])
        summary = fm.get_row(store, rep["summary_row_id"])
        self.assertTrue(summary["text"].startswith("Soaked 18 turn(s)"))
        self.assertNotIn("lighthouse", summary["text"])
        self.assertFalse(any("lighthouse" in r["text"]
                             for r in fm.live_rows(store)))
        # The chain is still in the buffer, raw text intact,
        # in order — and NOT marked processed.
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual([e["text"] for e in after["entries"]],
                         _LIGHTHOUSE_CHAIN[:2])
        processed = dayreview.load_processed(self.paths["processed"])
        for e in chain_entries:
            self.assertNotIn(e["hash"], processed)
        self.assertTrue(rep["verify"]["holds"])

    def test_trailing_question_carries_alone(self):
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        for text in _ASSORTED_TOPICS:
            soakmod.append_turn(state, _turn(text), stored_live=False)
        soakmod.append_turn(state, _turn("I love the new bridge."),
                            stored_live=False)
        question = soakmod.append_turn(
            state, _turn("What time is the ferry?"), stored_live=False)
        self.assertEqual(len(state["entries"]), 19)
        rep = self._digest_on(state)
        self.assertFalse(rep["deferred"])
        self.assertEqual(rep["carried"], 1)
        self.assertEqual(rep["carried_ids"], [question["hash"]])
        self.assertEqual(rep["buffer_remaining"], 1)
        self.assertEqual(rep["turns_seen"], 18)
        self.assertIsNotNone(rep["summary_row_id"])
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual(len(after["entries"]), 1)
        self.assertEqual(after["entries"][0]["text"],
                         "What time is the ferry?")
        store = fm.load_memories(self.paths["store"])
        summary = fm.get_row(store, rep["summary_row_id"])
        self.assertTrue(summary["text"].startswith("Soaked 18 turn(s)"))

    def test_whole_buffer_single_chain_defers(self):
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        for text in _LIGHTHOUSE_CHAIN[:5]:
            soakmod.append_turn(state, _turn(text), stored_live=False)
        before = list(state["entries"])
        rep = self._digest_on(state)
        self.assertTrue(rep["ok"])
        self.assertTrue(rep["deferred"])
        self.assertIn("still going", rep["message"])
        self.assertEqual(rep["entries_seen"], 5)
        self.assertEqual(rep["carried"], 5)
        self.assertEqual(rep["buffer_remaining"], 5)
        self.assertIsNone(rep["summary_row_id"])
        self.assertIsNone(rep["digest_file"])
        # Nothing digested: no rows, no report file, buffer
        # exactly as it was.
        store = fm.load_memories(self.paths["store"])
        self.assertEqual(fm.live_rows(store), [])
        reviews = Path(self.paths["reviews"])
        self.assertFalse(reviews.exists()
                         and any(reviews.glob("digest-*.json")))
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual(after["entries"], before)
        self.assertTrue(rep["verify"]["holds"])

    def test_force_digests_the_carried_tail(self):
        state, chain_entries = self._mid_thought_state()
        rep = self._digest(state, force=True)
        self.assertTrue(rep["ok"])
        self.assertFalse(rep["deferred"])
        self.assertEqual(rep["carried"], 0)
        self.assertEqual(rep["carried_ids"], [])
        self.assertEqual(rep["buffer_remaining"], 0)
        self.assertEqual(rep["turns_seen"], 20)
        # The lighthouse pair is settled now, so the repeated-
        # topic second chance stores both of them.
        self.assertEqual(rep["turns_repeated"], 2)
        self.assertIsNotNone(rep["summary_row_id"])
        store = fm.load_memories(self.paths["store"])
        summary = fm.get_row(store, rep["summary_row_id"])
        self.assertTrue(summary["text"].startswith("Soaked 20 turn(s)"))
        self.assertIn("lighthouse", summary["text"])
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual(after["entries"], [])
        self.assertTrue(rep["verify"]["holds"])

    def test_carried_entries_digest_once_thought_finishes(self):
        state, _ = self._mid_thought_state()
        first = self._digest_on(state)
        self.assertEqual(first["carried"], 2)
        # A later turn on a different topic breaks the chain.
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(
            state, _turn("Moss grows between the paving stones."),
            stored_live=False)
        rep = self._digest_on(state)
        self.assertFalse(rep["deferred"])
        self.assertEqual(rep["carried"], 0)
        self.assertEqual(rep["buffer_remaining"], 0)
        self.assertEqual(rep["turns_seen"], 3)
        self.assertEqual(rep["turns_repeated"], 2)
        store = fm.load_memories(self.paths["store"])
        rows = [r for r in fm.live_rows(store)
                if r.get("source") == "soak digest (repeated topic)"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all("lighthouse" in r["text"] for r in rows))
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual(after["entries"], [])
        self.assertTrue(rep["verify"]["holds"])

    def test_long_chain_carries_only_newest_ten(self):
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        for text in _ASSORTED_TOPICS[:8]:
            soakmod.append_turn(state, _turn(text), stored_live=False)
        for text in _LIGHTHOUSE_CHAIN:
            soakmod.append_turn(state, _turn(text), stored_live=False)
        self.assertEqual(len(state["entries"]), 20)
        rep = self._digest_on(state)
        self.assertFalse(rep["deferred"])
        self.assertEqual(rep["carried"], 10)
        self.assertEqual(rep["buffer_remaining"], 10)
        # Settled: the 8 assorted turns + the 2 OLDEST chain
        # turns, which the repeated-topic chance stores.
        self.assertEqual(rep["turns_seen"], 10)
        self.assertEqual(rep["turns_repeated"], 2)
        store = fm.load_memories(self.paths["store"])
        summary = fm.get_row(store, rep["summary_row_id"])
        self.assertTrue(summary["text"].startswith("Soaked 10 turn(s)"))
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual([e["text"] for e in after["entries"]],
                         _LIGHTHOUSE_CHAIN[-10:])
        self.assertTrue(rep["verify"]["holds"])

    def test_file_event_breaks_chain_and_always_settles(self):
        _seed_store(self.paths)
        watched = Path(self.tmp.name) / "notes.txt"
        watched.write_text("first line\n")
        state = soakmod.load_state(self.paths["state"])
        soakmod.watch_file(state, str(watched))
        for text in _LIGHTHOUSE_CHAIN[:2]:
            soakmod.append_turn(state, _turn(text), stored_live=False)
        watched.write_text("first line\nsecond line added\n")
        soakmod.check_watched(state, date="2026-11-08")
        for text in _LIGHTHOUSE_CHAIN[2:4]:
            soakmod.append_turn(state, _turn(text), stored_live=False)
        self.assertEqual(len(state["entries"]), 5)
        rep = self._digest_on(state)
        self.assertFalse(rep["deferred"])
        # Only the two turns after the file event carry; the
        # file event and the two turns before it all settle.
        self.assertEqual(rep["carried"], 2)
        self.assertEqual(rep["files_seen"], 1)
        self.assertEqual(rep["files_stored"], 1)
        self.assertEqual(rep["turns_repeated"], 2)
        self.assertEqual(rep["buffer_remaining"], 2)
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual([e["text"] for e in after["entries"]],
                         _LIGHTHOUSE_CHAIN[2:4])
        self.assertTrue(rep["verify"]["holds"])

    def test_leftover_beyond_max_items_stays_put(self):
        # 20 settled assorted turns fill the slice, one more
        # turn waits past it, and the trailing chain is the
        # last two of the slice — carried + leftover both
        # survive, in order.
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        for text in _ASSORTED_TOPICS:
            soakmod.append_turn(state, _turn(text), stored_live=False)
        soakmod.append_turn(state, _turn("I love the new bridge."),
                            stored_live=False)
        chain_entries = []
        for text in _LIGHTHOUSE_CHAIN[:2]:
            chain_entries.append(soakmod.append_turn(
                state, _turn(text), stored_live=False))
        extra = soakmod.append_turn(
            state, _turn("The garden gate squeaks after rain."),
            stored_live=False)
        self.assertEqual(len(state["entries"]), 21)
        rep = self._digest_on(state, max_items=20)
        self.assertEqual(rep["carried"], 2)
        self.assertEqual(rep["buffer_remaining"], 3)
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual([e["text"] for e in after["entries"]],
                         _LIGHTHOUSE_CHAIN[:2]
                         + ["The garden gate squeaks after rain."])
        self.assertTrue(rep["verify"]["holds"])


class DropIfNothingImportantTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = _temp_store(self.tmp.name)
        Path(self.paths["memory"]).write_text(json.dumps(
            {"facts": [], "open_loops": []}))

    def tearDown(self):
        self.tmp.cleanup()

    def _digest(self, state, force=True, **kw):
        soakmod.save_state(state, self.paths["state"])
        kw.setdefault("state_path", self.paths["state"])
        kw.setdefault("store_path", self.paths["store"])
        kw.setdefault("corrections_path", self.paths["corrections"])
        kw.setdefault("people_path", self.paths["people"])
        kw.setdefault("curiosities_path", self.paths["curiosities"])
        kw.setdefault("memory_path", self.paths["memory"])
        kw.setdefault("reviews_dir", self.paths["reviews"])
        kw.setdefault("processed_path", self.paths["processed"])
        kw.setdefault("switches_path", self.paths["switches"])
        kw.setdefault("date", "2026-11-08")
        kw.setdefault("force", force)
        return soakmod.digest(**kw)

    def test_digest_drops_summary_when_nothing_important(self):
        # A full buffer of turns the judge refuses, on twenty
        # different topics, no watched files, no contradictions,
        # no open loops: nothing is stored at all.
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        topics = (_ASSORTED_TOPICS
                  + ["The lighthouse lamp flickered twice.",
                     "The gate squeaks in the wind.",
                     "Moss grows between the paving stones."])
        self.assertEqual(len(topics), 20)
        for text in topics:
            soakmod.append_turn(state, _turn(text), stored_live=False)
        rep = self._digest(state)
        self.assertTrue(rep["ok"])
        self.assertFalse(rep["deferred"])
        self.assertEqual(rep["entries_seen"], 20)
        self.assertEqual(rep["turns_relearned"], 0)
        self.assertEqual(rep["turns_repeated"], 0)
        self.assertEqual(rep["files_stored"], 0)
        self.assertEqual(rep["contradictions_found"], 0)
        self.assertEqual(rep["curiosities_noticed"], 0)
        self.assertTrue(rep["nothing_important"])
        self.assertIsNone(rep["summary_row_id"])
        # The batch still clears — the turns were digested,
        # there was just nothing worth keeping.
        after = soakmod.load_state(self.paths["state"])
        self.assertEqual(after["entries"], [])
        # No "soak summary" row exists anywhere in the store.
        store = fm.load_memories(self.paths["store"])
        self.assertFalse(any(r.get("topic") == "soak summary"
                             for r in fm.live_rows(store)))
        self.assertEqual(fm.live_rows(store), [])
        self.assertTrue(Path(rep["digest_file"]).exists())
        self.assertTrue(rep["verify"]["holds"])

    def test_digest_drops_summary_for_all_already_stored(self):
        # Turns the live path already stored count as nothing
        # new: a batch of only those, with nothing else, drops
        # its summary too.
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        for text in ("I love the new bridge.",
                     "I love the new bridge."):
            soakmod.append_turn(state, _turn(text), stored_live=True)
        rep = self._digest(state)
        self.assertEqual(rep["turns_skipped_already_stored"], 1)
        self.assertEqual(rep["turns_relearned"], 0)
        self.assertTrue(rep["nothing_important"])
        self.assertIsNone(rep["summary_row_id"])
        store = fm.load_memories(self.paths["store"])
        self.assertFalse(any(r.get("topic") == "soak summary"
                             for r in fm.live_rows(store)))

    def test_digest_writes_summary_when_one_turn_matters(self):
        # Control: one genuinely important turn in the batch
        # and the summary row exists exactly as before.
        _seed_store(self.paths)
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(state, _turn("I love the new bridge."),
                            stored_live=False)
        for text in ("The kettle whistled before sunrise.",
                     "Copper pipes froze overnight."):
            soakmod.append_turn(state, _turn(text), stored_live=False)
        rep = self._digest(state)
        self.assertEqual(rep["turns_relearned"], 1)
        self.assertFalse(rep["nothing_important"])
        self.assertIsNotNone(rep["summary_row_id"])
        store = fm.load_memories(self.paths["store"])
        row = fm.get_row(store, rep["summary_row_id"])
        self.assertTrue(row["text"].startswith("Soaked 3 turn(s)"))
        self.assertEqual(row["topic"], "soak summary")
        self.assertTrue(rep["verify"]["holds"])


def run_cli(cwd, *args):
    """Run main.py in the copied tree; return (rc, stdout+stderr)."""
    r = subprocess.run(
        [sys.executable, "main.py", *args],
        cwd=str(cwd), capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


class SoakCLITestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "helper"
        shutil.copytree(SOURCE, self.root, ignore=IGNORE)

    def tearDown(self):
        self.tmp.cleanup()

    def _verify(self):
        rc, out = run_cli(self.root, "memory", "verify")
        self.assertEqual(rc, 0, out)
        return json.loads(out)["verify"]

    def test_cli_status_says_wren_and_soak_off(self):
        rc, out = run_cli(self.root, "status")
        self.assertEqual(rc, 0, out)
        self.assertIn("Wren", out)
        self.assertIn("soak_digest=False", out)
        rc, out = run_cli(self.root, "soak", "status")
        self.assertEqual(rc, 0, out)
        self.assertIn("OFF", out)
        self.assertIn("no screen", out)

    def test_cli_soak_digest_refused_when_off(self):
        rc, out = run_cli(self.root, "soak", "digest")
        self.assertEqual(rc, 1)
        self.assertIn("OFF", out)

    def test_cli_soak_on_watch_talk_digest(self):
        rc, out = run_cli(self.root, "soak", "on")
        self.assertEqual(rc, 0, out)
        self.assertIn("ON", out)
        watched = self.root / "projects" / "notes.txt"
        watched.parent.mkdir(parents=True, exist_ok=True)
        watched.write_text("Alex Rivera tuned the guitar.\n")
        rc, out = run_cli(self.root, "soak", "watch",
                          "--path", str(watched))
        self.assertEqual(rc, 0, out)
        self.assertIn("Watching", out)
        rc, out = run_cli(self.root, "talk",
                          "I love the new bridge.")
        self.assertEqual(rc, 0, out)
        watched.write_text("Alex Rivera tuned the guitar.\nNew string.\n")
        rc, out = run_cli(self.root, "talk",
                          "Jordan Lee grows tomatoes.")
        self.assertEqual(rc, 0, out)
        rc, out = run_cli(self.root, "soak", "digest", "--force")
        self.assertEqual(rc, 0, out)
        self.assertIn("Digest for", out)
        self.assertIn("conservation holds", out)
        v = self._verify()
        self.assertTrue(v["holds"])
        rc, out = run_cli(self.root, "soak", "status")
        self.assertIn("0/20 items", out)

    def test_cli_talk_auto_digests_when_full(self):
        run_cli(self.root, "soak", "on")
        seen_digest = False
        # Twenty turns on assorted topics: the first two repeat
        # one topic (so the digest stores something and writes
        # a summary), the rest are each on their own topic.
        # Twenty near-identical turns would be one long trailing
        # thought chain and the digest would defer instead.
        # V28 (understanding): every turn here scores nothing
        # live — the judge now anchors concrete world facts
        # (place, event, weekday), so place, event, and weekday
        # words stay out of this list, or the live path would
        # store them and the digest would find nothing new.
        topics = [
            "The queue moved slowly.",
            "The queue moved slowly again.",
            "Copper pipes froze overnight.",
            "The bicycle chain snapped downhill.",
            "A fox crossed the meadow at dawn.",
            "The lighthouse lamp flickered twice.",
            "Rain hammered the tin roof all night.",
            "The kettle whistled before sunrise.",
            "Snow settled on the stone wall.",
            "The printer jammed halfway through.",
            "The orchard apples ripened early.",
            "The sky is blue today.",
            "Dogs are loyal.",
            "It has been a long day.",
            "Coffee tastes bitter in the morning.",
            "The wind feels cold.",
            "Music sounds nice.",
            "The old clock ticks loudly.",
            "Leaves drift downwards.",
            "Thunder rumbles far away.",
        ]
        self.assertEqual(len(topics), soakmod.MAX_ITEMS)
        for text in topics:
            rc, out = run_cli(self.root, "talk", text)
            self.assertEqual(rc, 0, out)
            if "buffer was full" in out:
                seen_digest = True
        self.assertTrue(seen_digest,
                        "no auto-digest fired after 20 talk turns")
        digests = list((self.root / "runs").glob("digest-*.json"))
        self.assertEqual(len(digests), 1)
        rep = json.loads(digests[0].read_text())
        self.assertEqual(rep["entries_seen"], soakmod.MAX_ITEMS)
        self.assertTrue(rep["verify"]["holds"])
        self.assertIsNotNone(rep["summary_row_id"])
        # Soaking resumes: one more turn lands in a fresh buffer.
        rc, out = run_cli(self.root, "talk", "One more note.")
        self.assertEqual(rc, 0, out)
        rc, out = run_cli(self.root, "soak", "status")
        self.assertIn("1/20 items", out)

    def test_cli_master_off_blocks_soak(self):
        switches = json.loads(
            (self.root / "self" / "switches.json").read_text())
        switches["master"] = False
        (self.root / "self" / "switches.json").write_text(
            json.dumps(switches, indent=2))
        rc, out = run_cli(self.root, "soak", "on")
        self.assertEqual(rc, 1)
        self.assertIn("Master", out)
        rc, out = run_cli(self.root, "soak", "digest", "--force")
        self.assertEqual(rc, 1)
        self.assertIn("Master", out)


if __name__ == "__main__":
    unittest.main()
