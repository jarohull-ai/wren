"""Tests for tools/vector_search.py (Wren V6 feature 3: smart memory
search) and its additive wiring into tools/forever_memory.py.

Stdlib unittest only. Every example is invented — never real
personal data. Genderless language throughout.

Two layers:
  * Fake-embedder tests (always run): a tiny stand-in embedder
    proves the wiring — the fusion, the cache, the tier cap, the
    fallbacks — without any model file.
  * Real-model tests (skipped cleanly when the MiniLM GGUF is not
    in models/): the same proof against the real embedder, which
    is what actually shows a fact worded one way being found by
    a query worded another way, with no shared keywords.

All file use is in temp dirs. The real memory store is never
touched, and a broken embedder never corrupts it.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm  # noqa: E402
from tools import vector_search as vs  # noqa: E402

D = "2026-11-07"
TREE = Path(__file__).resolve().parent.parent
REAL_MODEL = TREE / "models" / vs.EMBEDDER_FILENAME
HAS_REAL_MODEL = REAL_MODEL.is_file()

# The headline paraphrase pair. Stored one way, asked another
# way, with NO shared content word on either side (checked by
# test_paraphrase_pair_shares_no_keyword):
#   stored: "I hate mornings"
#   query:  "getting up at dawn is miserable"
# Keyword search cannot find it. Meaning search must.
STORED_TEXT = "I hate mornings"
QUERY_TEXT = "getting up at dawn is miserable"


def fresh_store():
    store = fm.empty_store()
    fm.store_row(store, STORED_TEXT, importance=75, confidence=90,
                 source="seed", topic="mornings", date=D)
    fm.store_row(store, "User likes plain toast", importance=60,
                 confidence=80, source="seed", topic="plain toast",
                 date=D, polarity="like")
    fm.store_row(store, "The kettle whistles when the water boils",
                 importance=60, confidence=80, source="seed",
                 topic="kettle", date=D)
    fm.store_row(store, "I love quiet evenings with a book",
                 importance=60, confidence=80, source="seed",
                 topic="evenings", date=D)
    return store


def morning_row_id(store):
    for row in store["rows"]:
        if row["text"] == STORED_TEXT:
            return row["id"]
    raise AssertionError("seed row missing")


class FakeEmbedder:
    """Tiny stand-in with real meaning buckets: morning-words
    point one way, everything else points another. It is a test
    double for the wiring, never a claim about MiniLM."""

    MORNING_WORDS = ("morning", "mornings", "dawn", "sunrise", "early")

    def __init__(self):
        self.calls = 0

    def __call__(self, text):
        self.calls += 1
        lowered = (text or "").lower()
        if any(w in lowered for w in self.MORNING_WORDS):
            return [1.0] + [0.0] * (vs.EMBEDDER_DIMS - 1)
        return [0.0] * (vs.EMBEDDER_DIMS - 1) + [1.0]

    def embed_many(self, texts):
        return [self(t) for t in texts]


class TestPairHasNoSharedKeyword(unittest.TestCase):
    def test_paraphrase_pair_shares_no_keyword(self):
        """The proof pair must be a real paraphrase test: if the
        two wordings shared a keyword, keyword search finding it
        would prove nothing."""
        stored = set(fm._tokens(STORED_TEXT))
        asked = set(fm._tokens(QUERY_TEXT))
        self.assertEqual(stored & asked, set())
        # And the keyword leg really does miss it, on the record.
        store = fresh_store()
        self.assertEqual(fm.retrieve(store, QUERY_TEXT), [])


class TestNoEmbedderKeywordOnly(unittest.TestCase):
    def test_smart_retrieve_without_embedder_matches_plain_retrieve(self):
        store = fresh_store()
        plain = fm.retrieve(store, "plain toast")
        smart = vs.smart_retrieve(store, "plain toast", embedder=None)
        self.assertEqual(smart["method"], "keyword-only")
        self.assertIn("Keyword-only", smart["status"])
        self.assertEqual([h["row"]["id"] for h in smart["hits"]],
                         [h["row"]["id"] for h in plain])
        self.assertEqual([h["score"] for h in smart["hits"]],
                         [h["score"] for h in plain])

    def test_find_and_status_say_missing_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(vs.find_embedder_file(tmp))
            with self.assertRaises(vs.EmbedderError) as ctx:
                vs.load_embedder(models_dir=tmp)
            self.assertIn("No embedder model file", str(ctx.exception))
            info = vs.status(models_dir=tmp)
            self.assertFalse(info["present"])
            self.assertIn("keywords only", info["status"])

    def test_machine_tier_from_measured_ram(self):
        self.assertEqual(vs.machine_tier(1 * 1024 ** 3), "small")
        self.assertEqual(vs.machine_tier(8 * 1024 ** 3), "standard")
        self.assertEqual(vs.machine_tier(32 * 1024 ** 3), "large")
        self.assertIn(vs.machine_tier(), ("small", "standard", "large"))
        small = vs.tier_caps("small")
        large = vs.tier_caps("large")
        self.assertLess(small[0], large[0])
        self.assertLess(small[1], large[1])
        # An unknown tier name fails safe to small, never to large.
        self.assertEqual(vs.tier_caps("no-such-tier"), small)


class TestFakeEmbedderWiring(unittest.TestCase):
    def test_paraphrase_found_by_smart_search_missed_by_keyword(self):
        store = fresh_store()
        self.assertEqual(fm.retrieve(store, QUERY_TEXT), [])
        result = vs.smart_retrieve(store, QUERY_TEXT,
                                   embedder=FakeEmbedder())
        self.assertEqual(result["method"], "smart")
        self.assertTrue(result["hits"])
        self.assertEqual(result["hits"][0]["row"]["id"],
                         morning_row_id(store))

    def test_cache_second_search_embeds_nothing_new(self):
        store = fresh_store()
        fake = FakeEmbedder()
        with tempfile.TemporaryDirectory() as tmp:
            cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
            first = vs.smart_retrieve(store, QUERY_TEXT,
                                      embedder=fake, cache=cache)
            calls_after_first = fake.calls
            self.assertGreater(first["embedded_new"], 0)
            self.assertTrue(Path(tmp, "cache.json").is_file())
            second = vs.smart_retrieve(store, QUERY_TEXT,
                                       embedder=fake, cache=cache)
            self.assertEqual(fake.calls, calls_after_first,
                             "second search must reuse the cache, "
                             "not re-embed")
            self.assertEqual(second["embedded_new"], 0)
            self.assertGreater(second["cache_hits"], 0)
            self.assertEqual(
                [h["row"]["id"] for h in second["hits"]],
                [h["row"]["id"] for h in first["hits"]])

    def test_cache_file_is_plain_json_keyed_by_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            cache = vs.EmbeddingCache(path)
            cache.put("some text", [0.5] * vs.EMBEDDER_DIMS)
            self.assertTrue(cache.save())
            import json
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["version"], 1)
            self.assertEqual(raw["dim"], vs.EMBEDDER_DIMS)
            reloaded = vs.EmbeddingCache(path)
            self.assertEqual(reloaded.get("some text"),
                             [0.5] * vs.EMBEDDER_DIMS)
            # Same words, different case/space: same key.
            self.assertEqual(reloaded.get("  SOME text "),
                             [0.5] * vs.EMBEDDER_DIMS)
            # Another model's cache is ignored, never trusted.
            raw["model"] = "some-other-model.gguf"
            path.write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(len(vs.EmbeddingCache(path)), 0)
            # A corrupt cache file starts empty, never crashes.
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(len(vs.EmbeddingCache(path)), 0)

    def test_tier_cap_leaves_rows_keyword_retrievable(self):
        store = fm.empty_store()
        for i in range(6):
            fm.store_row(store, "Row number %d about plain toast" % i,
                         importance=60, confidence=80, source="seed",
                         topic="toast", date=D)
        fake = FakeEmbedder()
        # max_new=2 covers the query itself (1) plus one row; the
        # other five rows hit the cap and stay keyword-only.
        wrapper = vs.CachingEmbedder(fake, max_new=2)
        wrapper.begin_search()
        hits = fm.retrieve(store, "plain toast", embedder=wrapper)
        self.assertEqual(wrapper.new_this_search, 2)
        self.assertEqual(wrapper.capped_rows, 5)
        self.assertTrue(hits, "capped rows must still be found "
                              "by keywords")
        self.assertEqual(fake.calls, 2)  # query + 1 row

    def test_small_tier_caps_new_embeddings_per_search(self):
        store = fm.empty_store()
        for i in range(40):
            fm.store_row(store, "Note %d about plain toast" % i,
                         importance=60, confidence=80, source="seed",
                         topic="toast", date=D)
        result = vs.smart_retrieve(store, "plain toast",
                                   embedder=FakeEmbedder(),
                                   tier="small")
        cap, _ = vs.tier_caps("small")
        self.assertLessEqual(result["embedded_new"], cap)
        self.assertGreater(result["capped_rows"], 0)
        self.assertTrue(result["hits"])

    def test_broken_embedder_falls_back_and_store_is_untouched(self):
        store = fresh_store()
        before = [dict(r) for r in store["rows"]]

        def broken(_text):
            raise RuntimeError("boom")

        result = vs.smart_retrieve(store, "plain toast",
                                   embedder=broken)
        self.assertEqual(result["method"], "keyword-only")
        self.assertIn("keywords only", result["status"])
        self.assertEqual([h["row"]["id"] for h in result["hits"]],
                         [h["row"]["id"]
                          for h in fm.retrieve(store, "plain toast")])
        self.assertEqual(store["rows"], before)

    def test_none_returning_embedder_is_not_reported_as_smart(self):
        """An embedder that returns None instead of raising used
        to be reported as a successful 'smart' search: the
        vector leg scored every row 0.0 (``_cosine`` returns 0.0
        for None) and nothing said so. Now it falls back and
        says keywords-only, the same as a raising embedder."""
        store = fresh_store()

        def none_embedder(_text):
            return None

        result = vs.smart_retrieve(store, "plain toast",
                                   embedder=none_embedder)
        self.assertEqual(result["method"], "keyword-only")
        self.assertIn("keywords only", result["status"])
        self.assertEqual([h["row"]["id"] for h in result["hits"]],
                         [h["row"]["id"]
                          for h in fm.retrieve(store, "plain toast")])

    def test_junk_returning_embedder_is_not_reported_as_smart(self):
        store = fresh_store()
        result = vs.smart_retrieve(store, "plain toast",
                                   embedder=lambda _t: [])
        self.assertEqual(result["method"], "keyword-only")
        self.assertIn("keywords only", result["status"])

    def test_one_bad_row_does_not_kill_the_vector_leg(self):
        """Additive forever_memory change: a row whose embedding
        raises is skipped from the vector leg only."""
        store = fresh_store()

        def flaky(text):
            if "kettle" in text:
                raise RuntimeError("bad row")
            return FakeEmbedder()(text)

        hits = fm.retrieve(store, QUERY_TEXT, embedder=flaky)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["row"]["id"], morning_row_id(store))

    def test_batch_embed_with_fake_embedder(self):
        store = fresh_store()
        with tempfile.TemporaryDirectory() as tmp:
            cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
            done = vs.embed_unembedded(store, FakeEmbedder(),
                                       cache=cache, tier="large")
            self.assertTrue(done["ok"])
            self.assertEqual(done["embedded"], 4)
            self.assertEqual(done["remaining_unembedded"], 0)
            again = vs.embed_unembedded(store, FakeEmbedder(),
                                        cache=cache, tier="large")
            self.assertEqual(again["embedded"], 0)
            self.assertEqual(again["already_cached"], 4)


class _CtxEmbedder:
    """A fake embedder as a context manager, like VectorEmbedder:
    entered and exited once per talk_recall call."""

    def __init__(self, inner):
        self.inner = inner

    def __enter__(self):
        return self.inner

    def __exit__(self, *exc):
        return False


class TestTalkRecall(unittest.TestCase):
    """talk_recall(): the talk path's retrieval — the vector leg
    when the embedder runs, byte-for-byte keyword + graph when
    it does not. The fake embedder proves the wiring; the real
    model proves it in TestRealEmbedder."""

    def _patched(self, fake):
        original = vs.load_embedder
        vs.load_embedder = lambda *a, **k: _CtxEmbedder(fake)
        self.addCleanup(setattr, vs, "load_embedder", original)

    def test_paraphrase_found_by_talk_recall_missed_by_keyword(self):
        store = fresh_store()
        self.assertEqual(fm.retrieve(store, QUERY_TEXT), [])
        self._patched(FakeEmbedder())
        with tempfile.TemporaryDirectory() as tmp:
            cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
            hits = vs.talk_recall(store, QUERY_TEXT, people=None,
                                  cache=cache)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["row"]["id"], morning_row_id(store))

    def test_embedder_down_falls_back_to_keyword_only(self):
        store = fresh_store()
        plain = fm.retrieve(store, "plain toast")
        original = vs.load_embedder

        def down(*args, **kwargs):
            raise vs.EmbedderError("No embedder model file found")

        vs.load_embedder = down
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
                hits = vs.talk_recall(store, "plain toast",
                                      people=None, cache=cache)
        finally:
            vs.load_embedder = original
        self.assertEqual([h["row"]["id"] for h in hits],
                         [h["row"]["id"] for h in plain])
        self.assertEqual([h["score"] for h in hits],
                         [h["score"] for h in plain])

    def test_shared_cache_second_call_embeds_nothing_new(self):
        store = fresh_store()
        fake = FakeEmbedder()
        self._patched(fake)
        with tempfile.TemporaryDirectory() as tmp:
            cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
            first = vs.talk_recall(store, QUERY_TEXT, cache=cache)
            calls_after_first = fake.calls
            self.assertGreater(calls_after_first, 0)
            self.assertTrue(first)
            second = vs.talk_recall(store, QUERY_TEXT, cache=cache)
            self.assertEqual(fake.calls, calls_after_first,
                             "second talk turn must reuse the cache, "
                             "not re-embed")
            self.assertEqual(
                [h["row"]["id"] for h in second],
                [h["row"]["id"] for h in first])

    def test_broken_embedder_mid_search_falls_back(self):
        store = fresh_store()
        plain = fm.retrieve(store, "plain toast")

        def broken(_text):
            raise RuntimeError("boom")

        self._patched(broken)
        with tempfile.TemporaryDirectory() as tmp:
            cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
            hits = vs.talk_recall(store, "plain toast", cache=cache)
        self.assertEqual([h["row"]["id"] for h in hits],
                         [h["row"]["id"] for h in plain])

    def test_cache_lives_next_to_the_store_file(self):
        # A store loaded from a temp dir keeps its vectors
        # there: the talk path must never write the live tree's
        # cache file from a test (or from a preserved check
        # copy).
        store = fresh_store()
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "self" / "memories.json"
            store_path.parent.mkdir(parents=True)
            fm.save_memories(store, store_path)
            loaded = fm.load_memories(store_path)
            self.assertEqual(loaded.json_path, str(store_path))
            self._patched(FakeEmbedder())
            hits = vs.talk_recall(loaded, QUERY_TEXT)
            self.assertTrue(hits)
            cache_path = store_path.with_name("vector_cache.json")
            self.assertTrue(
                cache_path.is_file(),
                "vectors must be cached next to the store")
            self.assertGreater(len(vs.EmbeddingCache(cache_path)), 0)

    def test_vector_leg_adds_without_removing_keyword_hits(self):
        # Four rows, top_k 5: no cut pressure, so every row the
        # keyword leg found must still be there with the vector
        # leg up — the leg adds a ranking to the fusion, it
        # never drops a candidate from it.
        store = fresh_store()
        plain = fm.retrieve(store, "plain toast")
        self.assertTrue(plain)
        self._patched(FakeEmbedder())
        with tempfile.TemporaryDirectory() as tmp:
            cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
            hits = vs.talk_recall(store, "plain toast", cache=cache)
        plain_ids = {h["row"]["id"] for h in plain}
        hit_ids = {h["row"]["id"] for h in hits}
        self.assertTrue(plain_ids <= hit_ids,
                        "keyword hits lost with the vector leg up: "
                        "%s" % (plain_ids - hit_ids,))


class TestCorruptFile(unittest.TestCase):
    def test_garbage_file_is_refused_before_any_server_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / vs.EMBEDDER_FILENAME
            bad.write_bytes(b"this is not a model file at all" * 100)
            emb = vs.VectorEmbedder(model_path=bad)
            with self.assertRaises(vs.EmbedderError) as ctx:
                emb.__enter__()
            self.assertIn("GGUF", str(ctx.exception))
            self.assertFalse(emb.running)

    def test_truncated_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / vs.EMBEDDER_FILENAME
            bad.write_bytes(b"GGUF" + b"\x00" * 100)
            with self.assertRaises(vs.EmbedderError):
                vs.VectorEmbedder(model_path=bad).__enter__()

    def test_status_reports_corrupt_file_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / vs.EMBEDDER_FILENAME
            bad.write_bytes(b"garbage" * 1000)
            info = vs.status(models_dir=tmp)
            self.assertFalse(info["present"])
            self.assertIn("corrupt", info["status"])


class TestLlamaCppBranch(unittest.TestCase):
    """The in-process llama_cpp path (no server): a bad return
    is an EmbedderError, never a raw TypeError, and one bad
    text does not kill the whole batch."""

    def _emb(self, fake):
        emb = object.__new__(vs.VectorEmbedder)
        emb._llama_cpp = fake
        emb._proc = None
        emb._port = None
        return emb

    def test_none_return_is_embedder_error(self):
        class Fake:
            def embed(self, text):
                return None

        emb = self._emb(Fake())
        with self.assertRaises(vs.EmbedderError):
            emb._embed_one_llama_cpp("hello")

    def test_wrong_length_is_embedder_error(self):
        class Fake:
            def embed(self, text):
                return [1.0, 2.0]

        emb = self._emb(Fake())
        with self.assertRaises(vs.EmbedderError):
            emb._embed_one_llama_cpp("hello")

    def test_nan_is_embedder_error(self):
        class Fake:
            def embed(self, text):
                return [float("nan")] * vs.EMBEDDER_DIMS

        emb = self._emb(Fake())
        with self.assertRaises(vs.EmbedderError):
            emb._embed_one_llama_cpp("hello")

    def test_raising_embed_is_embedder_error(self):
        class Fake:
            def embed(self, text):
                raise RuntimeError("boom")

        emb = self._emb(Fake())
        with self.assertRaises(vs.EmbedderError):
            emb._embed_one_llama_cpp("hello")

    def test_one_bad_text_does_not_kill_the_batch(self):
        class Fake:
            def embed(self, text):
                if text == "bad":
                    return None
                return [1.0] + [0.0] * (vs.EMBEDDER_DIMS - 1)

        emb = self._emb(Fake())
        vecs = emb.embed_many(["good", "bad", "also good"])
        self.assertEqual(len(vecs), 3)
        self.assertEqual(vecs[0][0], 1.0)
        self.assertEqual(vecs[1], [0.0] * vs.EMBEDDER_DIMS)
        self.assertEqual(vecs[2][0], 1.0)

    def test_all_bad_texts_raise(self):
        class Fake:
            def embed(self, text):
                return None

        emb = self._emb(Fake())
        with self.assertRaises(vs.EmbedderError):
            emb.embed_many(["bad", "also bad"])


@unittest.skipUnless(HAS_REAL_MODEL,
                     "MiniLM GGUF not in models/ — download once "
                     "per MODEL_GUIDE.md (EMBEDDER) to run the "
                     "real-model proof")
class TestRealEmbedder(unittest.TestCase):
    def test_real_talk_recall_paraphrase(self):
        """The talk path's own function, against the real model:
        the paraphrase fact is found by talk_recall (the vector
        leg) where plain retrieve() finds nothing."""
        store = fresh_store()
        self.assertEqual(fm.retrieve(store, QUERY_TEXT), [])
        emb = vs.VectorEmbedder(model_path=REAL_MODEL)
        original = vs.load_embedder
        vs.load_embedder = lambda *a, **k: emb
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
                hits = vs.talk_recall(store, QUERY_TEXT, cache=cache)
        finally:
            vs.load_embedder = original
        self.assertTrue(hits)
        self.assertEqual(hits[0]["row"]["id"], morning_row_id(store))
        # The server is stopped when talk_recall exits: nothing
        # is left running after the talk turn.
        self.assertFalse(emb.running)

    def test_real_embedder_dims_384_and_deterministic(self):
        with vs.VectorEmbedder(model_path=REAL_MODEL) as emb:
            self.assertTrue(emb.running)
            first = emb.embed("I hate mornings")
            second = emb.embed("I hate mornings")
            self.assertEqual(len(first), 384)
            self.assertEqual(first, second)
            self.assertTrue(all(isinstance(x, float) for x in first))

    def test_real_paraphrase_proof(self):
        """The key proof, against the real model: a fact stored
        as 'I hate mornings' is found by 'getting up at dawn is
        miserable' — no shared keyword — which keyword search
        misses entirely."""
        store = fresh_store()
        self.assertEqual(fm.retrieve(store, QUERY_TEXT), [])
        with tempfile.TemporaryDirectory() as tmp:
            cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
            with vs.VectorEmbedder(model_path=REAL_MODEL) as emb:
                result = vs.smart_retrieve(store, QUERY_TEXT,
                                           embedder=emb, cache=cache)
            self.assertEqual(result["method"], "smart")
            self.assertTrue(result["hits"])
            self.assertEqual(result["hits"][0]["row"]["id"],
                             morning_row_id(store))
            self.assertGreater(result["embedded_new"], 0)
        # The server is stopped when the context exits: nothing
        # is left running after the search.
        self.assertFalse(emb.running)

    def test_real_cache_second_search_embeds_nothing_new(self):
        store = fresh_store()
        with tempfile.TemporaryDirectory() as tmp:
            cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
            with vs.VectorEmbedder(model_path=REAL_MODEL) as emb:
                first = vs.smart_retrieve(store, QUERY_TEXT,
                                          embedder=emb, cache=cache)
                second = vs.smart_retrieve(store, QUERY_TEXT,
                                           embedder=emb, cache=cache)
            self.assertGreater(first["embedded_new"], 0)
            self.assertEqual(second["embedded_new"], 0)
            self.assertGreater(second["cache_hits"], 0)
            self.assertEqual(
                [h["row"]["id"] for h in second["hits"]],
                [h["row"]["id"] for h in first["hits"]])

    def test_real_status_reports_present_and_checksum(self):
        info = vs.status(models_dir=TREE / "models")
        self.assertTrue(info["present"])
        self.assertEqual(info["dims"], 384)
        self.assertTrue(info["server_found"])
        self.assertIn("ready", info["status"])

    def test_real_batch_embed_then_search_is_cached(self):
        store = fresh_store()
        with tempfile.TemporaryDirectory() as tmp:
            cache = vs.EmbeddingCache(Path(tmp) / "cache.json")
            with vs.VectorEmbedder(model_path=REAL_MODEL) as emb:
                done = vs.embed_unembedded(store, emb, cache=cache,
                                           tier="large")
                self.assertTrue(done["ok"])
                self.assertEqual(done["embedded"], 4)
                result = vs.smart_retrieve(store, QUERY_TEXT,
                                           embedder=emb, cache=cache)
            # The 4 rows came from the batch; only the query text
            # itself is a new embedding for this search.
            self.assertEqual(result["embedded_new"], 1)
            self.assertEqual(result["cache_hits"], 4)


if __name__ == "__main__":
    unittest.main()
