"""Tests for the Stage 1 MiniLM cross-encoder re-ranker
(tools/reranker.py) and its wiring into retrieval
(tools/forever_memory.py).

Stdlib unittest only. Every example is invented — never real
personal data. Genderless language throughout.

What is proven here:
  * a re-ranker REORDERS (a row the fused order puts second
    comes first when the re-ranker scores it higher) and never
    GATES (the same rows come back, a set below the threshold
    still abstains, and a re-ranker that hates everything still
    returns everything);
  * fused-order fallback: a re-ranker that raises, or returns
    the wrong number of scores, leaves the order exactly as it
    was without it — nothing is lost, nothing crashes;
  * the switch: off unless the store says on;
  * the real model (live, skipped cleanly when the file is
    absent): the server starts, ranks the relevant document
    first on a hand-checked set, and answers 20 short pairs
    well inside the 5 s budget.

All file use is in temp dirs, except the live-model tests,
which read the tree's own models/ directory. The real memory
store is never touched.
"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm  # noqa: E402
from tools import reranker as rkmod  # noqa: E402

SOURCE = Path(__file__).resolve().parent.parent
D = "2026-11-08"


def _store_with_bread_rows():
    """Two rows about blueberry bread. The fused order puts the
    high-importance one first; the re-ranker is the only thing
    that can put the other one first."""
    store = fm.empty_store()
    fm.store_row(store, "Sam likes blueberry bread", kind="semantic",
                 importance=60, confidence=90, source="seed",
                 topic="Sam", date=D, person="Sam")
    fm.store_row(store, "Blueberry bread is the best",
                 kind="semantic", importance=95, confidence=80,
                 source="seed", topic="blueberry bread", date=D,
                 person="Sam")
    fm.store_row(store, "The chicken coop needs wire mesh",
                 kind="semantic", importance=65, confidence=80,
                 source="seed", topic="project:chicken-coop",
                 date=D)
    return store


class StubReranker:
    """A re-ranker that scores by what the document says, so the
    test controls the order exactly."""

    def __init__(self, preferred, calls=None):
        self.preferred = preferred
        self.calls = calls if calls is not None else []

    def __call__(self, query, docs):
        self.calls.append((query, list(docs)))
        return [0.9 if self.preferred in d else 0.1 for d in docs]


class RerankOrderTestCase(unittest.TestCase):
    def test_reorders_fused_order(self):
        store = _store_with_bread_rows()
        fused = fm.retrieve(store, "blueberry bread", top_k=3)
        # Only the two bread rows pass the gate; the coop row
        # scores too low on this query to return at all.
        self.assertEqual(
            [h["row"]["text"] for h in fused],
            ["Blueberry bread is the best",
             "Sam likes blueberry bread"])
        reranked = fm.retrieve(store, "blueberry bread", top_k=3,
                               reranker=StubReranker(
                                   "Sam likes blueberry bread"))
        self.assertEqual(
            [h["row"]["text"] for h in reranked],
            ["Sam likes blueberry bread",
             "Blueberry bread is the best"])
        # The re-order is annotated, not silent.
        self.assertEqual(reranked[0]["rerank_rank"], 0)
        self.assertEqual(reranked[0]["rerank_score"], 0.9)
        self.assertEqual(reranked[1]["rerank_rank"], 1)

    def test_never_gates_low_scores_still_return_everything(self):
        store = _store_with_bread_rows()
        fused = fm.retrieve(store, "blueberry bread", top_k=3)
        reranked = fm.retrieve(
            store, "blueberry bread", top_k=3,
            reranker=lambda q, docs: [-100.0] * len(docs))
        self.assertEqual(
            {h["row"]["id"] for h in reranked},
            {h["row"]["id"] for h in fused})
        self.assertEqual(len(reranked), len(fused))

    def test_never_gates_below_threshold_still_abstains(self):
        store = _store_with_bread_rows()
        fused = fm.retrieve(store, "quantum flux capacitor xyz",
                            top_k=3)
        self.assertEqual(fused, [])
        reranked = fm.retrieve(store, "quantum flux capacitor xyz",
                               top_k=3,
                               reranker=StubReranker(
                                   "Sam likes blueberry bread"))
        self.assertEqual(reranked, [])

    def test_fallback_on_raise_keeps_fused_order(self):
        store = _store_with_bread_rows()
        fused = fm.retrieve(store, "blueberry bread", top_k=3)

        def boom(query, docs):
            raise RuntimeError("the server fell over")

        reranked = fm.retrieve(store, "blueberry bread", top_k=3,
                               reranker=boom)
        self.assertEqual(
            [h["row"]["id"] for h in reranked],
            [h["row"]["id"] for h in fused])
        self.assertEqual(
            [h["score"] for h in reranked],
            [h["score"] for h in fused])

    def test_fallback_on_wrong_score_count_keeps_fused_order(self):
        store = _store_with_bread_rows()
        fused = fm.retrieve(store, "blueberry bread", top_k=3)
        reranked = fm.retrieve(
            store, "blueberry bread", top_k=3,
            reranker=lambda q, docs: [0.5])
        self.assertEqual(
            [h["row"]["id"] for h in reranked],
            [h["row"]["id"] for h in fused])

    def test_single_row_never_calls_the_reranker(self):
        store = fm.empty_store()
        fm.store_row(store, "Sam likes blueberry bread",
                     kind="semantic", importance=70, confidence=80,
                     source="seed", topic="Sam", date=D)
        calls = []
        hits = fm.retrieve(store, "blueberry bread", top_k=3,
                           reranker=StubReranker(
                               "Sam likes blueberry bread",
                               calls=calls))
        self.assertEqual(len(hits), 1)
        self.assertEqual(calls, [])


class SwitchTestCase(unittest.TestCase):
    """The memory_rerank switch is gone (Bunny, Nov 11 ~23:55
    CST: memory stuff always works, no switches) — re-ranking
    runs whenever the model file is there, whatever a switches
    file says or does not say."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.switches = Path(self.tmp.name) / "switches.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_always_on_when_file_missing(self):
        self.assertTrue(rkmod.rerank_enabled(
            switches_path=self.switches))

    def test_switch_file_contents_ignored(self):
        self.switches.write_text(json.dumps(
            {"memory_rerank": True}), encoding="utf-8")
        self.assertTrue(rkmod.rerank_enabled(
            switches_path=self.switches))
        self.switches.write_text(json.dumps(
            {"memory_rerank": False}), encoding="utf-8")
        self.assertTrue(rkmod.rerank_enabled(
            switches_path=self.switches))

    def test_status_missing_model_says_so_plainly(self):
        st = rkmod.status(models_dir=self.tmp.name)
        self.assertFalse(st["present"])
        self.assertIn("No re-ranker model", st["status"])


def _model_present():
    return rkmod.find_reranker_file(SOURCE / "models") is not None


@unittest.skipUnless(_model_present(),
                     "re-ranker model file not in models/")
class LiveRerankerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()
    def test_live_model_ranks_relevant_first(self):
        with rkmod.load_reranker(models_dir=SOURCE / "models",
                                 threads=2) as rk:
            scores = rk.rank(
                "what does Sam like to eat",
                ["Sam likes blueberry bread",
                 "The chicken coop needs wire mesh",
                 "User likes plain toast"])
            self.assertEqual(len(scores), 3)
            self.assertTrue(all(isinstance(s, float) for s in scores))
            self.assertGreater(scores[0], scores[1])
            self.assertGreater(scores[0], scores[2])

    def test_live_model_20_docs_well_inside_budget(self):
        docs = ["Sam likes blueberry bread",
                "The chicken coop needs wire mesh",
                "User likes plain toast", "Violet plays guitar",
                "The shed will be painted blue", "I hate mornings",
                "User wants a dog", "The Neon Owls are a band",
                "My girlfriend is Sam",
                "Open loop: pick a fence quote",
                "The battery is 9 volts", "User dislikes coffee",
                "Sam helped me build the shelf",
                "The coop door needs a hinge", "I love rainy days",
                "The timer circuit uses a 555 chip",
                "User believes in astrology",
                "The workshop bench is 2 metres wide",
                "Sam loves the lake in summer",
                "The dog needs feeding at six"]
        with rkmod.load_reranker(models_dir=SOURCE / "models",
                                 threads=2) as rk:
            t0 = time.time()
            scores = rk.rank("what does Sam like to eat", docs)
            dt = time.time() - t0
        self.assertEqual(len(scores), 20)
        self.assertLess(dt, rkmod.RANK_TIMEOUT_S)
        # The relevant row must be in the top half — the
        # re-ranker is only worth having if it can find the
        # right row among short memory rows.
        ranked = sorted(range(20), key=lambda i: -scores[i])
        self.assertIn(0, ranked[:10])

    def test_missing_model_raises_plainly(self):
        with self.assertRaises(rkmod.RerankerError):
            rkmod.load_reranker(models_dir=self.tmp.name)


if __name__ == "__main__":
    unittest.main()
