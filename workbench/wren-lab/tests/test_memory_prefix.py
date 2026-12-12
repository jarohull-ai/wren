"""Tests for the Stage 1 deterministic (Layer 1) contextual
prefixes (tools/memory_prefix.py), the verify_summary port
(tools/memory_tiers.py), and the digest verification in
tools/soak.py.

Stdlib unittest only. Every example is invented — never real
personal data. Genderless language throughout.

What is proven here:
  * prefixes: the same row renders the same prefix every time
    (and a rebuild changes nothing the second time); person +
    relationship, date, kind, source and project all render
    from fields the row already carries; an empty row renders
    something safe, never a crash; a very long field is capped;
  * verify_summary: a claim grounded in the sources passes, a
    claim with a new name or a new number fails, a claim about
    a date fails when the date is not in the sources, a short
    clause grounds only when every word is there;
  * digest: a grounded summary row is written; an ungrounded
    one is refused — and the episodes that produced it are
    still kept.

All file use is in temp dirs. The real memory store is never
touched.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm  # noqa: E402
from tools import memory_prefix as mp  # noqa: E402
from tools import memory_tiers as mt  # noqa: E402
from tools import soak as soakmod  # noqa: E402

D = "2026-11-08"


def _row(text="Sam likes blueberry bread", **kw):
    row = {"id": 1, "kind": "semantic", "text": text,
           "importance": 70, "confidence": 80, "frequency": 0,
           "status": "live", "tier": "warm", "created": D,
           "valid_from": D, "valid_to": None, "superseded_by": None,
           "merged_into": None, "source": "seed", "topic": "Sam"}
    row.update(kw)
    return row


class PrefixTestCase(unittest.TestCase):
    def test_deterministic_same_row_same_prefix(self):
        row = _row(person="Sam", relation="girlfriend")
        first = mp.render_prefix(row)
        for _ in range(5):
            self.assertEqual(mp.render_prefix(row), first)
        self.assertIn("Sam", first)
        self.assertIn("girlfriend", first)
        self.assertIn(D, first)
        self.assertIn("semantic", first)
        self.assertIn("seed", first)

    def test_rebuild_prefixes_is_idempotent(self):
        store = fm.empty_store()
        fm.store_row(store, "Sam likes blueberry bread",
                     kind="semantic", importance=70, confidence=80,
                     source="seed", topic="Sam", date=D, person="Sam")
        fm.store_row(store, "The chicken coop needs wire mesh",
                     kind="semantic", importance=65, confidence=80,
                     source="seed", topic="project:chicken-coop",
                     date=D)
        changed, total = mp.rebuild_prefixes(store)
        self.assertEqual(changed, 2)
        self.assertEqual(total, 2)
        self.assertTrue(all(r.get("prefix") for r in store["rows"]))
        # A second rebuild changes nothing — the prefix was
        # already the deterministic one.
        changed2, total2 = mp.rebuild_prefixes(store)
        self.assertEqual(changed2, 0)
        self.assertEqual(total2, 2)

    def test_person_only_and_project(self):
        row = _row(person="Sam")
        self.assertIn("This is about Sam", mp.render_prefix(row))
        self.assertNotIn("girlfriend", mp.render_prefix(row))
        row = _row(topic="project:chicken-coop")
        self.assertIn("Project: chicken-coop",
                      mp.render_prefix(row))

    def test_no_person_renders_date_kind_source(self):
        row = _row(topic="")
        prefix = mp.render_prefix(row)
        self.assertTrue(prefix.startswith("From %s." % D))
        self.assertIn("Kind: semantic.", prefix)
        self.assertIn("Source: seed.", prefix)

    def test_empty_row_is_safe(self):
        self.assertIsInstance(mp.render_prefix({}), str)
        self.assertIsInstance(mp.render_prefix(None), str)
        self.assertEqual(mp.prefixed_text({}), "")

    def test_long_fields_are_capped(self):
        row = _row(topic="project:" + "x" * 500, person="Sam" * 50)
        prefix = mp.render_prefix(row)
        self.assertLessEqual(len(prefix), mp.MAX_PREFIX_CHARS + 3)

    def test_prefixed_text_is_prefix_then_text(self):
        row = _row(person="Sam")
        text = mp.prefixed_text(row)
        self.assertTrue(text.startswith(mp.render_prefix(row)))
        self.assertTrue(text.endswith("Sam likes blueberry bread"))


class VerifySummaryTestCase(unittest.TestCase):
    def _sources(self):
        return [{"text": "The lighthouse lamp flickered twice over "
                        "the harbour."},
                {"text": "The lighthouse lamp glowed softly all "
                         "night."}]

    def test_grounded_claim_passes(self):
        # Claim-style text, as the digest passes it (the fragment
        # after the label — not a full sentence starting with a
        # capitalised word, which the name check would read as a
        # name).
        ok, reason = mt.verify_summary(
            "about: lighthouse, lamp, flickered.",
            self._sources(), day=D,
            allowed_numbers=["2", "0"])
        self.assertTrue(ok, reason)
        self.assertIn("verified", reason)

    def test_day_and_allowed_numbers_are_exempted(self):
        ok, reason = mt.verify_summary(
            "lighthouse, lamp, flickered 2 times on 2026-11-08.",
            self._sources(), day=D, allowed_numbers=["2"])
        self.assertTrue(ok, reason)
        # Without the exemptions the same claim fails on its
        # numbers.
        ok, reason = mt.verify_summary(
            "lighthouse, lamp, flickered 2 times on 2026-11-08.",
            self._sources())
        self.assertFalse(ok)
        self.assertIn("numbers", reason)

    def test_ungrounded_claim_fails_plainly(self):
        ok, reason = mt.verify_summary(
            "about: paris, eiffel tower.",
            self._sources(), day=D,
            allowed_numbers=["2", "0"])
        self.assertFalse(ok)
        self.assertIn("paris", reason)

    def test_new_number_fails(self):
        # The clause grounds (>= 3 shared words) but the number
        # 9 is new — the failure must come from the numbers
        # check, not the grounding check.
        ok, reason = mt.verify_summary(
            "The lighthouse lamp flickered twice, 9 times in all.",
            self._sources(), day=D)
        self.assertFalse(ok)
        self.assertIn("9", reason)
        self.assertIn("numbers", reason)

    def test_new_name_fails(self):
        # The clause grounds (>= 3 shared words) but the name
        # Zoe is new — the failure must come from the names
        # check, not the grounding check.
        ok, reason = mt.verify_summary(
            "The lighthouse lamp flickered twice. Zoe watched the "
            "lighthouse lamp glow.",
            self._sources(), day=D)
        self.assertFalse(ok)
        self.assertIn("Zoe", reason)
        self.assertIn("names", reason)

    def test_wrong_date_fails(self):
        # The clause grounds but the date is not the summary's
        # own day and not in any source.
        ok, reason = mt.verify_summary(
            "The lighthouse lamp flickered twice on 2026-12-25.",
            self._sources(), day=D)
        self.assertFalse(ok)
        self.assertIn("numbers", reason)

    def test_short_clause_grounds_only_when_all_words_there(self):
        ok, _ = mt.verify_summary("about: lamp, harbour.",
                                  self._sources())
        self.assertTrue(ok)
        ok, _ = mt.verify_summary("about: lamp, paris.",
                                  self._sources())
        self.assertFalse(ok)

    def test_empty_summary_is_a_noop(self):
        ok, reason = mt.verify_summary("", self._sources())
        self.assertFalse(ok)
        self.assertIn("empty", reason)


def _temp_paths(tmp):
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


def _turn(text, day=D):
    return {"date": day, "speaker": "owner", "text": text}


class DigestVerificationTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = _temp_paths(self.tmp.name)
        Path(self.paths["memory"]).write_text(json.dumps(
            {"facts": [], "open_loops": []}))
        store = fm.empty_store()
        fm.save_memories(store, self.paths["store"])

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_soak(self):
        """Two turns about the lighthouse lamp (a repeated topic,
        so the digest stores a row) plus one lone turn on a
        different topic (so the buffer settles instead of
        deferring)."""
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_turn(
            state, _turn("The lighthouse lamp flickered twice."),
            stored_live=False)
        soakmod.append_turn(
            state, _turn("The lighthouse lamp glowed over the "
                         "harbour."),
            stored_live=False)
        soakmod.append_turn(
            state, _turn("The market stall sells woollen scarves."),
            stored_live=False)
        soakmod.save_state(state, self.paths["state"])

    def _digest(self, **kw):
        kw.setdefault("state_path", self.paths["state"])
        kw.setdefault("store_path", self.paths["store"])
        kw.setdefault("corrections_path", self.paths["corrections"])
        kw.setdefault("people_path", self.paths["people"])
        kw.setdefault("curiosities_path", self.paths["curiosities"])
        kw.setdefault("memory_path", self.paths["memory"])
        kw.setdefault("reviews_dir", self.paths["reviews"])
        kw.setdefault("processed_path", self.paths["processed"])
        kw.setdefault("switches_path", self.paths["switches"])
        kw.setdefault("date", D)
        kw.setdefault("force", True)
        return soakmod.digest(**kw)

    def test_grounded_summary_is_written(self):
        self._seed_soak()
        rep = self._digest()
        self.assertTrue(rep.get("summary_verified"), rep)
        self.assertIsNotNone(rep.get("summary_row_id"))
        store = fm.load_memories(self.paths["store"])
        summary = [r for r in store["rows"]
                   if r.get("topic") == "soak summary"]
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["source"], "soak digest")
        self.assertEqual(summary[0]["id"], rep["summary_row_id"])
        self.assertIn("lighthouse", summary[0]["text"])

    def test_ungrounded_summary_is_refused_episodes_kept(self):
        self._seed_soak()
        bad = ("Soaked 3 turn(s) and 0 watched-file change(s) on "
               "%s, about: paris, eiffel tower." % D)
        with mock.patch.object(soakmod, "_summary_text",
                               return_value=bad):
            rep = self._digest()
        self.assertFalse(rep.get("summary_verified"))
        self.assertIsNotNone(rep.get("summary_verify_reason"))
        self.assertIn("paris", rep["summary_verify_reason"])
        self.assertIsNone(rep.get("summary_row_id"))
        store = fm.load_memories(self.paths["store"])
        # No summary row — but the episodes it was built from are
        # still in the store.
        self.assertEqual(
            [r for r in store["rows"]
             if r.get("topic") == "soak summary"], [])
        self.assertTrue(any(
            r.get("source") == "soak digest (repeated topic)"
            for r in store["rows"]))


if __name__ == "__main__":
    unittest.main()
