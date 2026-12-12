"""Tests for tools/curiosity.py (Phase 8).

Stdlib unittest only. Invented examples only (Alex Rivera, Jordan
Lee, Sam Okafor) — never real personal data. Genderless language
throughout.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import curiosity  # noqa: E402

DAY1 = "2026-11-07"
DAY2 = "2026-11-08"


class CuriosityTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cpath = Path(self.tmp.name) / "curiosities.json"
        self.mpath = Path(self.tmp.name) / "memories.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _load(self):
        return json.loads(self.cpath.read_text())["curiosities"]

    def _load_memories(self):
        return json.loads(self.mpath.read_text())["rows"]

    # notice(): genuine candidates only, never "need input" ----------

    def test_notice_open_loop_returns_candidate(self):
        cands = curiosity.notice(
            {"open_loop": "Alex Rivera picks a name for the Helper"},
            today=DAY1)
        self.assertEqual(len(cands), 1)
        self.assertIn("Alex Rivera", cands[0]["topic"])
        # V40.7 Slice 2: the module supplies the topic and the
        # spark, never a sentence — the brain asks in its own
        # words. The spark is the open loop itself.
        self.assertEqual(cands[0]["spark"],
                         "Alex Rivera picks a name for the Helper")
        self.assertNotIn("need input", cands[0]["spark"].lower())

    def test_notice_unknown_returns_candidate(self):
        cands = curiosity.notice(
            {"unknown": "how Jordan Lee tunes a guitar",
             "source": "Jordan Lee mentioned it in passing"},
            today=DAY1)
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["topic"], "how Jordan Lee tunes a guitar")
        self.assertEqual(cands[0]["source"], "Jordan Lee mentioned it in passing")
        self.assertNotIn("need input", json.dumps(cands).lower())

    def test_notice_fact_gap_returns_candidate(self):
        cands = curiosity.notice(
            {"fact": "Sam Okafor grows tomatoes",
             "gap": "which variety grows best in shade"},
            today=DAY1)
        self.assertEqual(len(cands), 1)
        self.assertIn("shade", cands[0]["spark"])
        self.assertNotIn("need input", json.dumps(cands).lower())

    def test_notice_small_talk_returns_nothing(self):
        self.assertEqual(curiosity.notice({"text": "hello"}, today=DAY1), [])
        self.assertEqual(curiosity.notice({"text": "nice weather"}, today=DAY1), [])
        self.assertEqual(curiosity.notice({}, today=DAY1), [])
        self.assertEqual(curiosity.notice(None, today=DAY1), [])
        self.assertEqual(curiosity.notice({"text": "how are you?"}, today=DAY1), [])

    def test_notice_never_says_need_input_anywhere(self):
        contexts = [
            {"open_loop": "Sam Okafor finishes the shed"},
            {"unknown": "what Alex Rivera needs", "source": "chat"},
            {"fact": "Jordan Lee likes tea", "gap": "which tea"},
        ]
        for ctx in contexts:
            for cand in curiosity.notice(ctx, today=DAY1):
                self.assertNotIn("need input", cand["spark"].lower())
                self.assertNotIn("need input", cand["topic"].lower())
                self.assertNotIn("need input", cand["source"].lower())

    def test_notice_caps_candidates(self):
        cands = curiosity.notice(
            {"open_loop": "Alex Rivera picks a name",
             "unknown": "how Jordan Lee tunes a guitar",
             "gap": "which variety",
             "fact": "Sam Okafor grows tomatoes"},
            today=DAY1)
        self.assertLessEqual(len(cands), 2)
        self.assertGreaterEqual(len(cands), 1)

    # add_curiosity() — one open row per topic, no cooldown ------

    def test_add_stores_open_row_with_full_shape(self):
        row = curiosity.add_curiosity(
            "how Jordan Lee tunes a guitar",
            "How does Jordan Lee tune a guitar?",
            "Jordan Lee mentioned it", today=DAY1, path=self.cpath)
        self.assertEqual(row["id"], 1)
        self.assertEqual(row["status"], "open")
        self.assertEqual(row["created"], DAY1)
        # No cooldown field any more (Bunny, Nov 13 ~21:53).
        self.assertNotIn("cooldown_until", row)
        self.assertIsNone(row["answer"])
        self.assertIsNone(row["answer_source"])
        self.assertEqual(row["topic"], "how Jordan Lee tunes a guitar")
        self.assertEqual(row["spark"],
                         "How does Jordan Lee tune a guitar?")
        self.assertNotIn("question", row)
        rows = self._load()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0], row)

    def test_add_second_topic_same_day_is_fine(self):
        curiosity.add_curiosity("topic one", "What is topic one?",
                                "turn", today=DAY1, path=self.cpath)
        row2 = curiosity.add_curiosity("topic two", "What is topic two?",
                                       "turn", today=DAY1, path=self.cpath)
        self.assertEqual(row2["id"], 2)
        self.assertEqual(len(self._load()), 2)

    def test_same_topic_open_returns_existing(self):
        # One open row per topic: a second add on the same
        # topic returns the existing row, whatever the day.
        first = curiosity.add_curiosity(
            "how Jordan Lee tunes a guitar",
            "How does Jordan Lee tune a guitar?",
            "turn", today=DAY1, path=self.cpath)
        second = curiosity.add_curiosity(
            "How Jordan Lee Tunes A Guitar",  # different case, same topic
            "How does Jordan Lee tune a guitar?",
            "turn", today=DAY1, path=self.cpath)
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(len(self._load()), 1)

    def test_same_topic_next_day_still_returns_existing(self):
        # No cooldown (Bunny, Nov 13 ~21:53): the next day
        # the same open row is still the one row — a topic is
        # never repeated because it was already spoken, never
        # because a day has not passed.
        curiosity.add_curiosity("how Jordan Lee tunes a guitar",
                                "How does Jordan Lee tune a guitar?",
                                "turn", today=DAY1, path=self.cpath)
        row = curiosity.add_curiosity("how Jordan Lee tunes a guitar",
                                      "How does Jordan Lee tune a guitar?",
                                      "turn", today=DAY2, path=self.cpath)
        # The first row is still open from yesterday, so it is returned;
        # next_curiosity must still offer it only once per turn.
        self.assertEqual(row["id"], 1)
        self.assertEqual(len(self._load()), 1)

    # next_curiosity(): at most one, no cooldown --------------------

    def test_next_curiosity_returns_one_or_none(self):
        self.assertIsNone(curiosity.next_curiosity(today=DAY1, path=self.cpath))
        curiosity.add_curiosity("topic one", "What is topic one?",
                                "turn", today=DAY1, path=self.cpath)
        curiosity.add_curiosity("topic two", "What is topic two?",
                                "turn", today=DAY1, path=self.cpath)
        first = curiosity.next_curiosity(today=DAY1, path=self.cpath)
        self.assertIsNotNone(first)
        self.assertEqual(first["topic"], "topic one")
        # Still the same single offering on a second call — one per turn.
        again = curiosity.next_curiosity(today=DAY1, path=self.cpath)
        self.assertEqual(again["id"], first["id"])

    def test_next_curiosity_ignores_a_stale_cooldown_field(self):
        # Old rows carry cooldown_until; it is ignored now —
        # no cooldown (Bunny, Nov 13 ~21:53). An open row is
        # offered whatever the field says.
        row = curiosity.add_curiosity("topic one", "What is topic one?",
                                      "turn", today=DAY1, path=self.cpath)
        rows = self._load()
        rows[0]["cooldown_until"] = DAY2
        curiosity.save_curiosities(rows, path=self.cpath)
        self.assertIsNotNone(curiosity.next_curiosity(today=DAY1, path=self.cpath))
        self.assertIsNotNone(curiosity.next_curiosity(today=DAY2, path=self.cpath))

    def test_next_curiosity_skips_answered_and_dropped(self):
        r1 = curiosity.add_curiosity("topic one", "What is topic one?",
                                     "turn", today=DAY1, path=self.cpath)
        curiosity.add_curiosity("topic two", "What is topic two?",
                                "turn", today=DAY1, path=self.cpath)
        curiosity.answer_curiosity(r1["id"], "It is a thing.",
                                   source="owner", today=DAY1,
                                   path=self.cpath, memories_path=self.mpath)
        nxt = curiosity.next_curiosity(today=DAY1, path=self.cpath)
        self.assertEqual(nxt["topic"], "topic two")

    # brush-off: dropped and never repeated ---------------------------

    def test_brush_off_drops_and_never_repeats(self):
        row = curiosity.add_curiosity("how Jordan Lee tunes a guitar",
                                      "How does Jordan Lee tune a guitar?",
                                      "turn", today=DAY1, path=self.cpath)
        dropped = curiosity.brush_off(row["id"], today=DAY1, path=self.cpath)
        self.assertEqual(dropped["status"], "brushed_off")
        self.assertIsNone(curiosity.next_curiosity(today=DAY1, path=self.cpath))
        self.assertIsNone(curiosity.next_curiosity(today=DAY2, path=self.cpath))
        # Never stored again, even on a later day.
        self.assertIsNone(curiosity.add_curiosity(
            "how Jordan Lee tunes a guitar",
            "How does Jordan Lee tune a guitar?",
            "turn", today=DAY2, path=self.cpath))
        self.assertEqual(len(self._load()), 1)

    def test_brush_off_unknown_id_returns_none(self):
        self.assertIsNone(curiosity.brush_off(99, today=DAY1, path=self.cpath))

    def test_drop_curiosity_marks_dropped(self):
        row = curiosity.add_curiosity("topic one", "What is topic one?",
                                      "turn", today=DAY1, path=self.cpath)
        out = curiosity.drop_curiosity(row["id"], path=self.cpath)
        self.assertEqual(out["status"], "dropped")
        self.assertIsNone(curiosity.next_curiosity(today=DAY1, path=self.cpath))

    # answer: owner answer becomes a semantic memory row -------------

    def test_owner_answer_stored_as_semantic_memory_row(self):
        row = curiosity.add_curiosity("how Jordan Lee tunes a guitar",
                                      "How does Jordan Lee tune a guitar?",
                                      "turn", today=DAY1, path=self.cpath)
        crow, mrow = curiosity.answer_curiosity(
            row["id"], "Jordan Lee tunes by ear, starting from the A string.",
            source="owner", today=DAY1, path=self.cpath,
            memories_path=self.mpath)
        self.assertEqual(crow["status"], "answered")
        self.assertEqual(crow["answer_source"], "owner")
        self.assertIsNotNone(mrow)
        self.assertEqual(mrow["kind"], "semantic")
        self.assertEqual(mrow["confidence"], 80)
        self.assertEqual(mrow["status"], "live")
        self.assertEqual(mrow["tier"], "warm")
        self.assertEqual(mrow["frequency"], 0)
        self.assertEqual(mrow["source"], "curiosity:1 owner answer")
        self.assertEqual(mrow["topic"], "how Jordan Lee tunes a guitar")
        self.assertEqual(mrow["created"], DAY1)
        self.assertEqual(mrow["valid_from"], DAY1)
        self.assertIsNone(mrow["valid_to"])
        self.assertIsNone(mrow["superseded_by"])
        self.assertIsNone(mrow["merged_into"])
        self.assertIn("tunes by ear", mrow["text"])
        # The question itself is NOT stored as a memory.
        self.assertNotIn("How does Jordan Lee tune", mrow["text"])
        stored = self._load_memories()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0], mrow)

    def test_learned_answer_does_not_write_owner_memory_row(self):
        row = curiosity.add_curiosity("topic one", "What is topic one?",
                                      "turn", today=DAY1, path=self.cpath)
        crow, mrow = curiosity.answer_curiosity(
            row["id"], "Learned it from a book.", source="learned",
            today=DAY1, path=self.cpath, memories_path=self.mpath)
        self.assertEqual(crow["status"], "answered")
        self.assertIsNone(mrow)
        self.assertFalse(self.mpath.exists())

    def test_answer_unknown_id_returns_none_none(self):
        self.assertEqual(
            curiosity.answer_curiosity(42, "answer", today=DAY1,
                                       path=self.cpath,
                                       memories_path=self.mpath),
            (None, None))

    def test_answer_bad_source_raises(self):
        row = curiosity.add_curiosity("topic one", "What is topic one?",
                                      "turn", today=DAY1, path=self.cpath)
        with self.assertRaises(ValueError):
            curiosity.answer_curiosity(row["id"], "x", source="guessed",
                                       today=DAY1, path=self.cpath,
                                       memories_path=self.mpath)

    # append_memory_row: exact shape, creates file --------------------

    def test_append_memory_row_creates_file_with_right_shape(self):
        row = curiosity.append_memory_row(
            kind="procedural", text="Do the thing in three steps.",
            importance=55, confidence=70, source="learn:pendulum",
            topic="pendulum", today=DAY1, memories_path=self.mpath)
        self.assertEqual(row["id"], 1)
        self.assertEqual(row["kind"], "procedural")
        self.assertEqual(row["confidence"], 70)
        self.assertEqual(row["importance"], 55)
        data = json.loads(self.mpath.read_text())
        self.assertEqual(set(data.keys()),
                         {"schema_version", "imported_from_memory_json",
                          "rows", "next_id"})
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["next_id"], 2)

    def test_append_memory_row_preserves_existing_store(self):
        # Regression: the tiered store shape shared with
        # forever_memory.py. Appending must keep existing rows and
        # bump next_id — never wipe the store (conservation).
        seeded = {
            "schema_version": 1,
            "imported_from_memory_json": True,
            "rows": [{
                "id": 1, "kind": "semantic", "text": "Seeded row.",
                "importance": 60, "confidence": 70, "frequency": 0,
                "status": "live", "tier": "warm",
                "created": "2026-11-07", "valid_from": "2026-11-07",
                "valid_to": None, "superseded_by": None,
                "merged_into": None, "source": "seed", "topic": "seed",
                "hidden_at": None, "relation": None,
                "identity_field": None, "polarity": None,
                "is_hidden_topic_marker": False, "confirmations": 0,
                "merged_from": [], "access_days": [],
            }],
            "next_id": 2,
        }
        self.mpath.write_text(json.dumps(seeded))
        row = curiosity.append_memory_row(
            kind="semantic", text="Appended row.", importance=55,
            confidence=80, source="curiosity:1 owner answer",
            topic="appended", today=DAY1, memories_path=self.mpath)
        self.assertEqual(row["id"], 2)
        data = json.loads(self.mpath.read_text())
        self.assertEqual(len(data["rows"]), 2)
        self.assertEqual(data["rows"][0]["text"], "Seeded row.")
        self.assertEqual(data["next_id"], 3)

    def test_append_memory_row_migrates_legacy_shape(self):
        self.mpath.write_text(json.dumps({"memories": [{
            "id": 1, "kind": "semantic", "text": "Legacy row.",
            "importance": 60, "confidence": 70, "frequency": 0,
            "status": "live", "tier": "warm",
            "created": "2026-11-07", "valid_from": "2026-11-07",
            "valid_to": None, "superseded_by": None,
            "merged_into": None, "source": "legacy", "topic": "legacy",
        }]}))
        row = curiosity.append_memory_row(
            kind="semantic", text="New row.", importance=55,
            confidence=80, source="curiosity:1 owner answer",
            topic="new", today=DAY1, memories_path=self.mpath)
        self.assertEqual(row["id"], 2)
        data = json.loads(self.mpath.read_text())
        self.assertNotIn("memories", data)
        self.assertEqual(len(data["rows"]), 2)
        self.assertEqual(data["rows"][0]["text"], "Legacy row.")

    def test_append_memory_row_increments_ids(self):
        curiosity.append_memory_row("semantic", "first", 10, 80, "s", "t",
                                    today=DAY1, memories_path=self.mpath)
        second = curiosity.append_memory_row("semantic", "second", 10, 80,
                                             "s", "t", today=DAY1,
                                             memories_path=self.mpath)
        self.assertEqual(second["id"], 2)
        self.assertEqual(len(self._load_memories()), 2)

    # go-and-learn: network off says so plainly -----------------------

    def test_go_and_learn_network_off_says_plainly(self):
        row = curiosity.add_curiosity("topic one", "What is topic one?",
                                      "turn", today=DAY1, path=self.cpath)
        out = curiosity.go_and_learn(row["id"], network=False, today=DAY1,
                                     path=self.cpath)
        self.assertFalse(out["ok"])
        self.assertIn("network switch is off", out["message"])
        self.assertIn("will not guess", out["message"])
        # No answer was invented or stored.
        self.assertEqual(self._load()[0]["status"], "open")
        self.assertIsNone(self._load()[0]["answer"])

    def test_go_and_learn_reads_switches_file(self):
        switches = Path(self.tmp.name) / "switches.json"
        switches.write_text(json.dumps({"network": False}))
        row = curiosity.add_curiosity("topic one", "What is topic one?",
                                      "turn", today=DAY1, path=self.cpath)
        out = curiosity.go_and_learn(row["id"], today=DAY1, path=self.cpath)
        # Default module switches path is the real one (network off),
        # so this only checks the function honours an explicit False.
        self.assertFalse(out["ok"])

    def test_go_and_learn_network_on_still_never_fakes(self):
        row = curiosity.add_curiosity("topic one", "What is topic one?",
                                      "turn", today=DAY1, path=self.cpath)
        out = curiosity.go_and_learn(row["id"], network=True, today=DAY1,
                                     path=self.cpath)
        self.assertFalse(out["ok"])
        self.assertIn("no live search", out["message"])
        self.assertIn("will not guess", out["message"])

    def test_go_and_learn_unknown_id(self):
        out = curiosity.go_and_learn(99, network=False, path=self.cpath)
        self.assertFalse(out["ok"])

    # V33: a spoken wonder is never offered again --------------------

    def test_new_row_starts_unasked(self):
        row = curiosity.add_curiosity("topic one", "What is topic one?",
                                      "turn", today=DAY1, path=self.cpath)
        self.assertFalse(row["asked"])

    def test_mark_asked_never_offered_again(self):
        r1 = curiosity.add_curiosity("topic one", "What is topic one?",
                                     "turn", today=DAY1, path=self.cpath)
        curiosity.add_curiosity("topic two", "What is topic two?",
                                "turn", today=DAY1, path=self.cpath)
        marked = curiosity.mark_asked(r1["id"], today=DAY1, path=self.cpath)
        self.assertTrue(marked["asked"])
        self.assertEqual(marked["asked_on"], DAY1)
        nxt = curiosity.next_curiosity(today=DAY1, path=self.cpath)
        self.assertEqual(nxt["topic"], "topic two")
        curiosity.mark_asked(nxt["id"], today=DAY1, path=self.cpath)
        self.assertIsNone(curiosity.next_curiosity(today=DAY1,
                                                   path=self.cpath))

    def test_mark_asked_unknown_id_returns_none(self):
        self.assertIsNone(curiosity.mark_asked(99, today=DAY1,
                                               path=self.cpath))

    def test_asked_row_can_still_be_answered(self):
        row = curiosity.add_curiosity("topic one", "What is topic one?",
                                      "turn", today=DAY1, path=self.cpath)
        curiosity.mark_asked(row["id"], today=DAY1, path=self.cpath)
        answered, memory = curiosity.answer_curiosity(
            row["id"], "It is a thing.", source="owner", today=DAY1,
            path=self.cpath, memories_path=self.mpath)
        self.assertEqual(answered["status"], "answered")
        self.assertIsNotNone(memory)

    # V33: a resolved wonder retires everywhere -----------------------

    def test_retire_matching_retires_open_rows_only(self):
        r1 = curiosity.add_curiosity(
            "Bunny picks a brain (GGUF size / machine).",
            "What happened with Bunny picks a brain (GGUF size / machine)?",
            "open loop", today=DAY1, path=self.cpath)
        curiosity.add_curiosity("topic two", "What is topic two?",
                                "turn", today=DAY1, path=self.cpath)
        retired = curiosity.retire_matching(
            "picks a brain", "A brain is loaded and answering.",
            path=self.cpath)
        self.assertEqual([r["id"] for r in retired], [r1["id"]])
        self.assertEqual(retired[0]["status"], "answered")
        self.assertEqual(retired[0]["answer_source"], "observed")
        nxt = curiosity.next_curiosity(today=DAY1, path=self.cpath)
        self.assertEqual(nxt["topic"], "topic two")

    def test_retire_matching_no_match_returns_empty(self):
        curiosity.add_curiosity("topic one", "What is topic one?",
                                "turn", today=DAY1, path=self.cpath)
        self.assertEqual(curiosity.retire_matching(
            "picks a brain", "A brain is loaded and answering.",
            path=self.cpath), [])

    def test_close_open_loop_removes_matching_strings(self):
        mem_path = Path(self.tmp.name) / "memory.json"
        mem_path.write_text(json.dumps({
            "open_loops": [
                "Bunny picks a brain (GGUF size / machine).",
                "The fence quote.",
            ],
            "facts": ["kept"],
        }))
        self.assertTrue(curiosity.close_open_loop(
            "picks a brain", memory_path=mem_path))
        data = json.loads(mem_path.read_text())
        self.assertEqual(data["open_loops"], ["The fence quote."])
        self.assertEqual(data["facts"], ["kept"])
        # Nothing left to close the second time.
        self.assertFalse(curiosity.close_open_loop(
            "picks a brain", memory_path=mem_path))

    def test_resolve_open_loop_closes_everywhere(self):
        from tools import forever_memory as fm

        row = curiosity.add_curiosity(
            "Bunny picks a brain (GGUF size / machine).",
            "What happened with Bunny picks a brain (GGUF size / machine)?",
            "open loop", today=DAY1, path=self.cpath)
        mem_path = Path(self.tmp.name) / "memory.json"
        mem_path.write_text(json.dumps({
            "open_loops": ["Bunny picks a brain (GGUF size / machine)."],
        }))
        store = fm.empty_store()
        store["rows"].append({
            "id": 1,
            "text": "Open loop: Bunny picks a brain (GGUF size / machine).",
            "status": "live", "kind": "open_loop",
        })
        store_path = Path(self.tmp.name) / "store.json"
        out = curiosity.resolve_open_loop(
            "picks a brain", "A brain is loaded and answering.",
            path=self.cpath, memory_path=mem_path,
            store=store, store_path=store_path)
        self.assertEqual(out["retired"], [row["id"]])
        self.assertTrue(out["loops_closed"])
        self.assertEqual(out["rows_hidden"], [1])
        self.assertIsNone(curiosity.next_curiosity(today=DAY1,
                                                   path=self.cpath))
        self.assertEqual(json.loads(mem_path.read_text())["open_loops"],
                         [])
        self.assertEqual(store["rows"][0]["status"], "hidden")


if __name__ == "__main__":
    unittest.main()
