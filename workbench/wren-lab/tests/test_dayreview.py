"""Phase 8 unit tests — end-of-day review (tools/dayreview.py).

Covers the turn-hash + processed-set mechanism that makes review
idempotent, and the review itself on temp stores. Invented
examples only. Genderless language throughout.
"""

import json
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import dayreview


class DayReviewTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "runs").mkdir()
        self.chat = self.root / "runs" / "chat.jsonl"
        self.processed = self.root / "runs" / "processed-turns.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _write_chat(self, turns):
        self.chat.write_text(
            "".join(json.dumps(t) + "\n" for t in turns),
            encoding="utf-8")

    def test_turn_hash_is_stable_and_distinct(self):
        a = {"date": "2026-11-08", "speaker": "owner", "text": "Hello."}
        b = dict(a)
        c = dict(a, text="Hello!")
        self.assertEqual(dayreview.turn_hash(a), dayreview.turn_hash(b))
        self.assertNotEqual(dayreview.turn_hash(a),
                            dayreview.turn_hash(c))

    def test_mark_processed_round_trip(self):
        turn = {"date": "2026-11-08", "speaker": "owner",
                "text": "I like The Neon Owls."}
        h = dayreview.mark_processed(turn, path=self.processed)
        self.assertIn(h, dayreview.load_processed(path=self.processed))
        # Marking twice does not duplicate the entry.
        dayreview.mark_processed(turn, path=self.processed)
        data = json.loads(self.processed.read_text())
        self.assertEqual(len(data["processed"]), 1)

    def test_load_chat_log_filters_by_day(self):
        self._write_chat([
            {"date": "2026-11-07", "speaker": "owner", "text": "Old."},
            {"date": "2026-11-08", "speaker": "owner", "text": "New."},
            {"date": "2026-11-08", "speaker": "helper",
             "text": "Reply."},
        ])
        turns = dayreview.load_chat_log(path=self.chat, day="2026-11-08")
        self.assertEqual(len(turns), 2)
        self.assertEqual(turns[0]["text"], "New.")

    def test_load_chat_log_missing_file_is_empty(self):
        self.assertEqual(dayreview.load_chat_log(
            path=self.root / "runs" / "nope.jsonl"), [])

    def test_review_keeps_person_fact_with_people_book(self):
        # Day-review people-book gap (Nov 14): the re-read gets
        # the people book the same way live turns do. A
        # person-fact in an old turn — "Violet came over. She
        # is coming again" — drops without the book (the judge
        # cannot anchor it) and survives with it. (The turn must
        # name no weekday: "coming again on Tuesday" stores on
        # the weekday anchor alone — V28 — so the bare version
        # is the one that isolates the book.)
        from tools import forever_memory as fm
        tmp_self = self.root / "self"
        tmp_self.mkdir()
        store_path = tmp_self / "memories.json"
        fm.save_memories(fm.empty_store(), store_path)
        corr_path = tmp_self / "corrections.json"
        fm.save_corrections(fm.empty_corrections(), corr_path)
        people_path = tmp_self / "people.json"
        fm.save_people({"people": {
            "Violet Mallory": {"name": "Violet Mallory",
                               "notes": ["girlfriend"]}}},
            people_path)
        mem_path = tmp_self / "memory.json"
        mem_path.write_text(json.dumps(
            {"open_loops": []}), encoding="utf-8")
        cur_path = tmp_self / "curiosities.json"
        cur_path.write_text(json.dumps({"curiosities": []}),
                            encoding="utf-8")
        turn = {"date": "2026-11-08", "speaker": "owner",
                "text": "Violet came over. She is coming again."}
        self._write_chat([turn])
        # Control: the same turn, learned without the book,
        # drops — that is the gap this fix closes.
        control = fm.learn_turn(
            fm.empty_store(), turn["text"], speaker="owner",
            date="2026-11-08")
        self.assertIsNone(control.get("stored"))
        rep = dayreview.review_day(
            day="2026-11-08", chat_path=self.chat,
            reviews_dir=self.root / "runs",
            processed_path=self.processed,
            store_path=store_path, corrections_path=corr_path,
            people_path=people_path, curiosities_path=cur_path,
            memory_path=mem_path)
        self.assertEqual(rep["stored"], 1)
        store = fm.load_memories(store_path)
        texts = [r.get("text", "") for r in store.get("rows", [])]
        self.assertTrue(any("Violet" in t and "coming again" in t
                            for t in texts))

    def test_review_skips_already_processed_turns(self):
        # A turn already marked (e.g. handled live by talk) is
        # counted as skipped, never re-applied. Runs entirely on
        # temp stores — the real self/ files are never touched.
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from tools import forever_memory as fm
        tmp_self = self.root / "self"
        tmp_self.mkdir()
        store_path = tmp_self / "memories.json"
        fm.save_memories(fm.empty_store(), store_path)
        corr_path = tmp_self / "corrections.json"
        fm.save_corrections(fm.empty_corrections(), corr_path)
        people_path = tmp_self / "people.json"
        fm.save_people(fm.empty_people(), people_path)
        mem_path = tmp_self / "memory.json"
        mem_path.write_text(json.dumps(
            {"open_loops": []}), encoding="utf-8")
        cur_path = tmp_self / "curiosities.json"
        cur_path.write_text(json.dumps({"curiosities": []}),
                            encoding="utf-8")
        turn = {"date": "2026-11-08", "speaker": "owner",
                "text": "I am really worried the roof will leak."}
        self._write_chat([turn])
        dayreview.mark_processed(turn, path=self.processed)
        rep = dayreview.review_day(
            day="2026-11-08", chat_path=self.chat,
            reviews_dir=self.root / "runs",
            processed_path=self.processed,
            store_path=store_path, corrections_path=corr_path,
            people_path=people_path, curiosities_path=cur_path,
            memory_path=mem_path)
        self.assertEqual(rep["turns_seen"], 1)
        self.assertEqual(rep["turns_skipped_already_processed"], 1)
        self.assertEqual(rep["turns_processed"], 0)
        self.assertTrue(rep["conservation_holds"])


if __name__ == "__main__":
    unittest.main()
