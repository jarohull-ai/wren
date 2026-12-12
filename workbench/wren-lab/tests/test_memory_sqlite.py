"""Tests for the Stage 1 JSON -> SQLite memory move
(tools/memory_sqlite.py + the backend routing in
tools/forever_memory.py).

Stdlib unittest only. Every example is invented — never real
personal data. Genderless language throughout.

What is proven here:
  * migration: every row arrives (count + per-row content hash +
    whole-store hash), the JSON rollback is byte-identical
    afterwards, running it twice changes nothing the second
    time, a changed JSON refuses instead of overwriting the live
    database, and a corrupt or missing JSON migrates nothing;
  * round-trip: a SQLite-backed store loads, mutates, and saves
    through the same dict API every other path uses, with
    conservation holding and prefixes stamped;
  * the vector column: a stored vector is used, and a changed
    row's vector is invalidated instead of served stale;
  * FTS5: the index finds a row by a word that lives only in
    its contextual prefix, and retrieval uses it.

All file use is in temp dirs. The real memory store is never
touched.
"""

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm  # noqa: E402
from tools import memory_prefix as mp  # noqa: E402
from tools import memory_sqlite as msql  # noqa: E402

D = "2026-11-08"


def _seed_rows():
    """Rows covering every status, a person row, a project row,
    and one row carrying a field the schema has never seen (it
    must round-trip through the extras column)."""
    store = fm.empty_store()
    fm.store_row(store, "Sam likes blueberry bread", kind="semantic",
                 importance=75, confidence=90, source="seed",
                 topic="Sam", date=D, person="Sam")
    fm.store_row(store, "User's girlfriend is Sam", kind="associative",
                 importance=90, confidence=95, source="seed",
                 topic="Sam", date=D, relation="girlfriend")
    fm.store_row(store, "User likes plain toast", kind="semantic",
                 importance=60, confidence=70, source="seed",
                 topic="plain toast", date=D, polarity="like")
    fm.store_row(store, "The chicken coop needs wire mesh",
                 kind="semantic", importance=65, confidence=80,
                 source="seed", topic="project:chicken-coop",
                 date=D)
    # A superseded pair: the old row stays, cold, forever.
    fm.store_row(store, "User dislikes coffee", kind="semantic",
                 importance=70, confidence=80, source="seed",
                 topic="coffee", date="2026-01-05", polarity="dislike")
    fm.store_row(store, "User likes coffee", kind="semantic",
                 importance=70, confidence=80, source="seed",
                 topic="coffee", date=D, polarity="like")
    # A merged-away row and a rolled-up row, by hand (merge_rows
    # / rollup_rows need live rows first).
    loser = fm.store_row(store, "User likes tea", kind="semantic",
                         importance=60, confidence=70, source="seed",
                         topic="tea", date=D, polarity="like")
    winner = fm.store_row(store, "User loves tea", kind="semantic",
                          importance=70, confidence=70, source="seed",
                          topic="tea", date=D, polarity="like")
    fm.merge_rows(store, winner["id"], loser["id"], reason="duplicate",
                  date=D)
    fm.rollup_rows(store, [winner["id"]], "Tea, all in all.",
                   date=D)
    # A hidden row.
    hidden = fm.store_row(store, "User hates Mondays",
                          kind="semantic", importance=60,
                          confidence=70, source="seed",
                          topic="Mondays", date=D)
    fm.hide_row(store, hidden["id"], reason="forgotten", date=D)
    # A row with a field the schema has never seen.
    odd = fm.store_row(store, "Blueberry bread is the best",
                       kind="semantic", importance=60, confidence=70,
                       source="seed", topic="blueberry bread",
                       date=D, person="Sam")
    odd["custom_note"] = "filed from the test"
    return store


def _write_json(store, path):
    Path(path).write_text(json.dumps(store), encoding="utf-8")


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class MigrateTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.json_path = self.base / "memories.json"
        self.db_path = self.base / "memories.db"
        self.store = _seed_rows()
        _write_json(self.store, self.json_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_migrate_counts_and_hashes_match(self):
        report = msql.migrate_json_to_sqlite(self.json_path,
                                             self.db_path)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["rows"], len(self.store["rows"]))
        self.assertEqual(report["content_hash"],
                         msql.store_content_hash(self.store["rows"]))
        self.assertTrue(report["fts5"])
        loaded = msql.load_store(self.db_path)
        self.assertEqual(len(loaded["rows"]),
                         len(self.store["rows"]))
        want = {msql.row_content_hash(r) for r in self.store["rows"]}
        got = {msql.row_content_hash(r) for r in loaded["rows"]}
        self.assertEqual(want, got)
        self.assertEqual(msql.store_content_hash(loaded["rows"]),
                         msql.store_content_hash(self.store["rows"]))
        # Statuses survive: live + superseded + merged +
        # rolled_up + hidden, conservation holding.
        self.assertTrue(fm.verify(loaded)["holds"])
        by_status = {}
        for row in loaded["rows"]:
            by_status[row["status"]] = by_status.get(
                row["status"], 0) + 1
        self.assertEqual(by_status.get("live"), 7)
        self.assertEqual(by_status.get("superseded"), 1)
        self.assertEqual(by_status.get("merged"), 1)
        self.assertEqual(by_status.get("rolled_up"), 1)
        self.assertEqual(by_status.get("hidden"), 1)

    def test_migrate_leaves_json_rollback_byte_identical(self):
        before = _sha256(self.json_path)
        report = msql.migrate_json_to_sqlite(self.json_path,
                                             self.db_path)
        self.assertTrue(report["ok"], report)
        self.assertEqual(_sha256(self.json_path), before)
        # And the JSON still loads as the same store.
        again = fm.load_memories(self.json_path)
        self.assertEqual(len(again["rows"]),
                         len(self.store["rows"]))

    def test_migrate_is_idempotent(self):
        first = msql.migrate_json_to_sqlite(self.json_path,
                                            self.db_path)
        self.assertTrue(first["ok"], first)
        db_before = _sha256(self.db_path)
        info_before = msql.store_info(self.db_path)
        second = msql.migrate_json_to_sqlite(self.json_path,
                                             self.db_path)
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["already_migrated"])
        self.assertEqual(_sha256(self.db_path), db_before)
        self.assertEqual(msql.store_info(self.db_path),
                         info_before)

    def test_migrate_refuses_when_json_changed_since(self):
        report = msql.migrate_json_to_sqlite(self.json_path,
                                             self.db_path)
        self.assertTrue(report["ok"], report)
        before = msql.store_info(self.db_path)
        # The JSON changes after the migration (a stale rollback
        # gaining a row must never overwrite the live database).
        data = json.loads(self.json_path.read_text())
        data["rows"].append(
            {"id": 999, "kind": "semantic", "text": "A late row",
             "importance": 60, "confidence": 70, "frequency": 0,
             "status": "live", "tier": "warm", "created": D,
             "valid_from": D, "valid_to": None, "superseded_by": None,
             "merged_into": None, "source": "late", "topic": "late"})
        _write_json(data, self.json_path)
        second = msql.migrate_json_to_sqlite(self.json_path,
                                             self.db_path)
        self.assertFalse(second["ok"])
        self.assertIn("changed since", second["message"])
        self.assertEqual(msql.store_info(self.db_path), before)

    def test_migrate_missing_json_migrates_nothing(self):
        missing = self.base / "no-such.json"
        report = msql.migrate_json_to_sqlite(missing, self.db_path)
        self.assertFalse(report["ok"])
        self.assertFalse(self.db_path.exists())

    def test_migrate_corrupt_json_migrates_nothing(self):
        self.json_path.write_text("{not json", encoding="utf-8")
        report = msql.migrate_json_to_sqlite(self.json_path,
                                             self.db_path)
        self.assertFalse(report["ok"])
        self.assertFalse(self.db_path.exists())

    def test_migrate_failure_leaves_json_untouched(self):
        # An unwritable database directory: the JSON must be
        # exactly as it was, and no database appears.
        before = _sha256(self.json_path)
        bad_db = self.base / "no-dir" / "memories.db"
        (self.base / "no-dir").mkdir()
        (self.base / "no-dir").chmod(0o500)
        try:
            report = msql.migrate_json_to_sqlite(self.json_path,
                                                 bad_db)
        finally:
            (self.base / "no-dir").chmod(0o700)
        # Either it failed plainly or the directory allowed the
        # write (running as root ignores the mode) — in both
        # cases the JSON is untouched and the report says what
        # happened.
        self.assertEqual(_sha256(self.json_path), before)
        self.assertIn("rows", report)


class StoreRoundTripTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.json_path = self.base / "memories.json"
        self.db_path = self.base / "memories.db"
        _write_json(_seed_rows(), self.json_path)
        report = msql.migrate_json_to_sqlite(self.json_path,
                                             self.db_path)
        self.assertTrue(report["ok"], report)

    def tearDown(self):
        self.tmp.cleanup()

    def test_load_save_roundtrip_through_the_dict_api(self):
        store = fm.load_memories(self.db_path)
        self.assertIsInstance(store, fm.StoreDict)
        self.assertEqual(store.db_path, str(self.db_path))
        self.assertEqual(len(store["rows"]), 11)
        # Prefixes are stamped on load.
        self.assertTrue(all(r.get("prefix") for r in store["rows"]))
        # Mutate through the same API every other path uses.
        fm.store_row(store, "User likes jam", kind="semantic",
                     importance=60, confidence=70, source="test",
                     topic="jam", date=D)
        fm.save_memories(store)
        again = fm.load_memories(self.db_path)
        self.assertEqual(len(again["rows"]), 12)
        self.assertTrue(fm.verify(again)["holds"])
        self.assertEqual(again["next_id"], store["next_id"])
        texts = [r["text"] for r in again["rows"]]
        self.assertIn("User likes jam", texts)
        # The unknown field round-tripped through extras.
        odd = [r for r in again["rows"]
               if r["text"] == "Blueberry bread is the best"][0]
        self.assertEqual(odd.get("custom_note"),
                         "filed from the test")

    def test_json_path_still_loads_and_saves_json(self):
        store = fm.load_memories(self.json_path)
        self.assertIsNone(store.db_path)
        fm.store_row(store, "User likes jam", kind="semantic",
                     importance=60, confidence=70, source="test",
                     topic="jam", date=D)
        fm.save_memories(store, self.json_path)
        again = fm.load_memories(self.json_path)
        self.assertEqual(len(again["rows"]), 12)
        # The database was not touched by the JSON save.
        self.assertEqual(len(msql.load_store(self.db_path)["rows"]),
                         11)

    def test_prefix_rerenders_on_save(self):
        store = fm.load_memories(self.db_path)
        row = [r for r in store["rows"]
               if r["text"] == "Sam likes blueberry bread"][0]
        first = row["prefix"]
        row["relation"] = "girlfriend"
        fm.save_memories(store)
        again = fm.load_memories(self.db_path)
        row2 = [r for r in again["rows"] if r["id"] == row["id"]][0]
        self.assertNotEqual(row2["prefix"], first)
        self.assertIn("girlfriend", row2["prefix"])


class VectorColumnTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.json_path = self.base / "memories.json"
        self.db_path = self.base / "memories.db"
        _write_json(_seed_rows(), self.json_path)
        self.assertTrue(msql.migrate_json_to_sqlite(
            self.json_path, self.db_path)["ok"])

    def tearDown(self):
        self.tmp.cleanup()

    def test_stored_vector_is_used_and_stale_is_dropped(self):
        store = fm.load_memories(self.db_path)
        row = [r for r in store["rows"]
               if r["text"] == "Sam likes blueberry bread"][0]
        vec = [0.1] * 384
        self.assertTrue(msql.store_embedding(
            self.db_path, row["id"], vec, row["prefix"], row["text"]))
        got = msql.load_stored_vectors(self.db_path, [row["id"]])
        self.assertIn(row["id"], got)
        # Stored vectors come back as (vector, hash) pairs.
        vec_back, ehash = got[row["id"]]
        # Vectors are stored as float32, so the round-trip is
        # approximate, not bit-exact.
        self.assertEqual(len(vec_back), len(vec))
        for a, b in zip(vec_back, vec):
            self.assertAlmostEqual(a, b, places=6)
        # Change the row text and save: the vector is invalidated,
        # not served stale.
        row["text"] = "Sam likes blueberry bread a lot"
        fm.save_memories(store)
        got = msql.load_stored_vectors(self.db_path, [row["id"]])
        self.assertNotIn(row["id"], got)

    def test_retrieve_prefers_stored_vector(self):
        store = fm.load_memories(self.db_path)
        row = [r for r in store["rows"]
               if r["text"] == "Sam likes blueberry bread"][0]
        vec = [0.0] * 384
        vec[0] = 1.0
        self.assertTrue(msql.store_embedding(
            self.db_path, row["id"], vec, row["prefix"], row["text"]))
        calls = []

        def fake_embedder(text):
            calls.append(text)
            if text == "blueberry bread":
                return [1.0] + [0.0] * 383
            return [0.0] * 384

        hits = fm.retrieve(store, "blueberry bread", top_k=5,
                           embedder=fake_embedder)
        self.assertTrue(hits)
        # The stored row was never embedded live — its vector came
        # from the row itself.
        self.assertNotIn(mp.prefixed_text(row), calls)
        self.assertIn(row["id"], [h["row"]["id"] for h in hits])


class FtsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.json_path = self.base / "memories.json"
        self.db_path = self.base / "memories.db"
        _write_json(_seed_rows(), self.json_path)
        self.assertTrue(msql.migrate_json_to_sqlite(
            self.json_path, self.db_path)["ok"])

    def tearDown(self):
        self.tmp.cleanup()

    def test_fts_finds_a_row_by_a_prefix_only_word(self):
        # "Blueberry bread is the best" never says Sam — but its
        # prefix does ("This is about Sam ..."), and FTS indexes
        # the prefix. The old bare-text search could not find it
        # by "sam" alone.
        store = fm.load_memories(self.db_path)
        target = [r for r in store["rows"]
                  if r["text"] == "Blueberry bread is the best"][0]
        ids = msql.fts_search(self.db_path, "sam", top_k=20)
        self.assertIn(target["id"], ids)
        # And retrieval (keyword-only, no embedder) finds it by
        # that word too.
        hits = fm.retrieve(store, "sam", top_k=5)
        self.assertIn(target["id"], [h["row"]["id"] for h in hits])

    def test_fts_empty_and_missing(self):
        self.assertEqual(msql.fts_search(self.db_path, "zzzqqq"), [])
        self.assertEqual(msql.fts_search(self.db_path, ""), [])
        self.assertEqual(
            msql.fts_search(self.base / "no-such.db", "sam"), [])

    def test_fts_skipped_when_memory_is_newer_than_db(self):
        # A row added in memory after load is invisible to the
        # index — retrieval must still find it (BM25-lite), not
        # silently miss it.
        store = fm.load_memories(self.db_path)
        fm.store_row(store, "Quokka facts are delightful",
                     kind="semantic", importance=80, confidence=90,
                     source="test", topic="quokka", date=D)
        hits = fm.retrieve(store, "quokka", top_k=5)
        self.assertEqual([h["row"]["text"] for h in hits],
                         ["Quokka facts are delightful"])


class CorruptDbTestCase(unittest.TestCase):
    """A corrupt or busy SQLite store must never be overwritten
    with an empty store (audit D1). The corrupt file is moved
    aside, the load says so plainly, and no save in that session
    writes back over the database."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.db_path = self.base / "memories.db"
        self.json_path = self.base / "memories.json"
        self._old_db_path = fm.MEMORIES_DB_PATH
        self._old_json_path = fm.MEMORIES_PATH
        fm.MEMORIES_DB_PATH = self.db_path
        fm.MEMORIES_PATH = self.json_path

    def tearDown(self):
        fm.MEMORIES_DB_PATH = self._old_db_path
        fm.MEMORIES_PATH = self._old_json_path
        self.tmp.cleanup()

    def _quarantined(self):
        return list(self.base.glob("memories.db.corrupt-*"))

    def test_garbage_file_is_quarantined_and_never_overwritten(self):
        self.db_path.write_bytes(b"not a database at all, just text")
        store = fm.load_memories(self.db_path)
        self.assertEqual(store["rows"], [])
        self.assertIsNone(store.db_path)
        self.assertTrue(store.db_load_failed)
        self.assertFalse(self.db_path.exists())
        kept = self._quarantined()
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_bytes(),
                         b"not a database at all, just text")
        # A routine save must not recreate the database over the
        # quarantined file — it goes to the JSON file instead.
        fm.save_memories(store)
        self.assertFalse(self.db_path.exists())
        self.assertTrue(self.json_path.exists())
        self.assertEqual(
            json.loads(self.json_path.read_text())["rows"], [])

    def test_valid_header_corrupt_body_is_quarantined(self):
        self.db_path.write_bytes(b"SQLite format 3\x00" + b"\x00" * 200)
        store = fm.load_memories(self.db_path)
        self.assertTrue(store.db_load_failed)
        self.assertIsNone(store.db_path)
        self.assertFalse(self.db_path.exists())
        self.assertEqual(len(self._quarantined()), 1)

    def test_zero_byte_file_is_a_fresh_database(self):
        self.db_path.write_bytes(b"")
        store = fm.load_memories(self.db_path)
        self.assertFalse(store.db_load_failed)
        self.assertEqual(store.db_path, str(self.db_path))
        self.assertEqual(len(self._quarantined()), 0)
        fm.store_row(store, "User likes jam", kind="semantic",
                     importance=60, confidence=70, source="test",
                     topic="jam", date=D)
        fm.save_memories(store)
        self.assertEqual(len(fm.load_memories(self.db_path)["rows"]), 1)

    def test_valid_database_still_loads_untouched(self):
        store = _seed_rows()
        msql.save_store(self.db_path, store)
        loaded = fm.load_memories(self.db_path)
        self.assertFalse(loaded.db_load_failed)
        self.assertEqual(loaded.db_path, str(self.db_path))
        self.assertEqual(len(loaded["rows"]), len(store["rows"]))
        self.assertEqual(len(self._quarantined()), 0)

    def test_locked_database_is_left_in_place_and_retried(self):
        store = _seed_rows()
        msql.save_store(self.db_path, store)
        # A second connection holding an exclusive lock: reads
        # fail fast with "database is locked" (short timeout so
        # the test does not wait out the 5 s default).
        orig_connect = msql.connect

        def fast_connect(db_path):
            conn = sqlite3.connect(str(db_path), isolation_level=None,
                                    timeout=0.2)
            conn.execute("PRAGMA journal_mode=DELETE")
            return conn

        holder = sqlite3.connect(str(self.db_path))
        holder.execute("BEGIN EXCLUSIVE")
        try:
            msql.connect = fast_connect
            try:
                loaded = fm.load_memories(self.db_path)
            finally:
                msql.connect = orig_connect
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        self.assertTrue(loaded.db_load_failed)
        self.assertIsNone(loaded.db_path)
        # The locked file was NOT quarantined: it is still a
        # valid database, and the next start reads it fine.
        self.assertTrue(self.db_path.exists())
        self.assertEqual(len(self._quarantined()), 0)
        again = fm.load_memories(self.db_path)
        self.assertFalse(again.db_load_failed)
        self.assertEqual(len(again["rows"]), len(store["rows"]))

    def test_default_path_never_overwrites_corrupt_db(self):
        self.db_path.write_bytes(b"not a database at all, just text")
        store = fm.load_memories()
        self.assertTrue(store.db_load_failed)
        self.assertIsNone(store.db_path)
        fm.save_memories(store)
        self.assertFalse(self.db_path.exists())
        self.assertTrue(self.json_path.exists())
        # The next start loads the JSON file, not a resurrected
        # empty database.
        again = fm.load_memories()
        self.assertFalse(again.db_load_failed)
        self.assertIsNone(again.db_path)
        self.assertEqual(again["rows"], [])


if __name__ == "__main__":
    unittest.main()
