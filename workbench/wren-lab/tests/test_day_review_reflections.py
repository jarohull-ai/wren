"""Overnight reflection synthesis (Nov 21, deeper understanding,
direction 3) — tools/dayreview.py reflect_day + the review_day
wiring, and the uncertain-belief surfacing in the user model
block (tools/memory_tiers.py).

Reflections are plausible summaries, NOT proven understanding:
every one carries its provenance back to the raw turns (turn
hashes) or the scan note. Stubbed brains throughout — the
synthesis is deterministic, no model calls. Invented examples
only.
"""

import json
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import dayreview
from tools import forever_memory as fm
from tools import memory_tiers as tiers


def _turn(text, day="2026-11-08", speaker="owner", project=None):
    turn = {"date": day, "speaker": speaker, "text": text}
    if project:
        turn["project"] = project
    return turn


class ReflectDayTestCase(unittest.TestCase):
    def test_theme_needs_two_turns_on_one_project(self):
        turns = [_turn("Painted the fence blue.", project="fence"),
                 _turn("The fence needs another coat.", project="fence")]
        refs = dayreview.reflect_day(turns, fm.empty_store(), [])
        self.assertEqual(len(refs), 1)
        ref = refs[0]
        self.assertEqual(ref["ref_kind"], "theme")
        self.assertEqual(ref["topic"], "project:fence")
        self.assertIn("fence", ref["text"])
        self.assertEqual(ref["confidence"], "plausible")
        # Provenance: the hashes of both raw turns.
        self.assertEqual(
            sorted(ref["provenance"]),
            sorted(dayreview.turn_hash(t) for t in turns))
        self.assertEqual(ref["turns"], 2)

    def test_theme_provenance_dedupes_a_repeated_turn(self):
        # The chat log can hold the same turn twice (logged by
        # two paths, or a retry re-logged) — the same turn hashes
        # the same way, so the provenance list used to repeat the
        # hash (row 82 carried one hash three times, Nov 21) and
        # the "turns" count overstated the day. Each hash once,
        # and the count is the deduped count.
        dup = _turn("Painted the fence blue.", project="fence")
        turns = [dup, dict(dup),
                 _turn("The fence needs another coat.",
                       project="fence")]
        refs = dayreview.reflect_day(turns, fm.empty_store(), [])
        self.assertEqual(len(refs), 1)
        ref = refs[0]
        self.assertEqual(ref["ref_kind"], "theme")
        self.assertEqual(len(ref["provenance"]), 2)
        self.assertEqual(len(set(ref["provenance"])), 2)
        self.assertEqual(ref["turns"], 2)

    def test_single_turn_project_is_no_theme(self):
        turns = [_turn("Painted the fence blue.", project="fence")]
        self.assertEqual(
            dayreview.reflect_day(turns, fm.empty_store(), []), [])

    def test_uncertain_from_contradiction_note(self):
        note = ("Kept the newer row about blue fences; marked the "
                "older opposite one past.")
        turns = [_turn("I hate blue fences now."),
                 _turn("I used to like blue fences.")]
        refs = dayreview.reflect_day(turns, fm.empty_store(), [note])
        self.assertEqual(len(refs), 1)
        ref = refs[0]
        self.assertEqual(ref["ref_kind"], "uncertain")
        self.assertEqual(ref["topic"], "blue fences")
        self.assertIn("may have changed", ref["text"])
        self.assertEqual(ref["confidence"], "plausible")
        # Provenance is the note itself plus the turns that
        # mention the topic.
        self.assertIn("source_note", ref)
        self.assertIn(note, ref["source_note"])

    def test_want_from_open_loop_revisited_today(self):
        store = fm.empty_store()
        fm.store_row(store, "Open loop: fix the fence",
                     kind="semantic", importance=50, confidence=80,
                     source="owner turn", topic="fence",
                     date="2026-11-08")
        turns = [_turn("I still need to fix the fence this week.")]
        refs = dayreview.reflect_day(turns, store, [])
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["ref_kind"], "want")
        self.assertIn("fix the fence", refs[0]["text"])
        self.assertEqual(len(refs[0]["provenance"]), 1)

    def test_open_loop_not_mentioned_today_is_no_reflection(self):
        store = fm.empty_store()
        fm.store_row(store, "Open loop: fix the fence",
                     kind="semantic", importance=50, confidence=80,
                     source="owner turn", topic="fence",
                     date="2026-11-08")
        turns = [_turn("The weather was nice today.")]
        self.assertEqual(
            dayreview.reflect_day(turns, store, []), [])

    def test_stale_tag_makes_no_theme(self):
        # The Nov 22 battery defect: the canonical store's
        # current project was chicken-coop, so three teach turns
        # about a fence, a weekend and a colour were all stamped
        # with it and reflected as "mostly about the
        # chicken-coop project". A tag is not evidence — only
        # the turn's own words name its project. The store is
        # full of chicken-coop rows here on purpose: retrieval
        # full of Y must not pull turns about X under Y.
        store = fm.empty_store()
        fm.write_project_digest(store, "chicken-coop",
                                ["The chicken coop needs paint."],
                                date="2026-11-21")
        turns = [_turn("I need to fix the fence before the rain "
                       "comes.", project="chicken-coop"),
                 _turn("Don't assume I'm free on weekends — ask me "
                       "first.", project="chicken-coop"),
                 _turn("My favourite colour is green.",
                       project="chicken-coop")]
        self.assertEqual(
            dayreview.reflect_day(turns, store, []), [])

    def test_stale_tag_leaves_the_want_row_alone(self):
        # Same day, with a live open loop the fence turn
        # revisits: the want reflection still comes out. The
        # fix touches only the project grouping, never the loop
        # matching.
        store = fm.empty_store()
        fm.write_project_digest(store, "chicken-coop",
                                ["The chicken coop needs paint."],
                                date="2026-11-21")
        fm.store_row(store, "Open loop: fix the fence",
                     kind="semantic", importance=50, confidence=80,
                     source="owner turn", topic="fence",
                     date="2026-11-22")
        turns = [_turn("I need to fix the fence before the rain "
                       "comes.", project="chicken-coop"),
                 _turn("Don't assume I'm free on weekends — ask me "
                       "first.", project="chicken-coop"),
                 _turn("My favourite colour is green.",
                       project="chicken-coop")]
        refs = dayreview.reflect_day(turns, store, [])
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["ref_kind"], "want")
        self.assertIn("fix the fence", refs[0]["text"])

    def test_turns_about_a_project_group_under_it_despite_stale_tag(self):
        # Turns about X get a topic about X even when the store
        # is full of Y: the tag says chicken-coop and the store
        # holds chicken-coop rows, but the turns name the fence.
        store = fm.empty_store()
        fm.write_project_digest(store, "chicken-coop",
                                ["The chicken coop needs paint."],
                                date="2026-11-21")
        fm.write_project_digest(store, "fence",
                                ["Painted the fence blue."],
                                date="2026-11-21")
        turns = [_turn("I need to fix the fence before the rain "
                       "comes.", project="chicken-coop"),
                 _turn("The fence posts are rotten through.",
                       project="chicken-coop")]
        refs = dayreview.reflect_day(turns, store, [])
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["ref_kind"], "theme")
        self.assertEqual(refs[0]["topic"], "project:fence")
        self.assertEqual(refs[0]["turns"], 2)

    def test_turn_naming_a_known_project_counts_without_the_tag(self):
        # The tag says nothing and the turn names a real project
        # anyway — the topic comes from the turn's words, so it
        # still groups there.
        store = fm.empty_store()
        fm.write_project_digest(store, "shelter-4x5",
                                ["The shelter is for a family of "
                                 "four."],
                                date="2026-11-21")
        turns = [_turn("The shelter roof is leaking again."),
                 _turn("We need a door on the shelter.")]
        refs = dayreview.reflect_day(turns, store, [])
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["topic"], "project:shelter-4x5")

    def test_full_name_beats_a_shared_word(self):
        # Two projects share a word ("shed 0" / "shed 1"): a
        # turn naming one by its full name evidences only that
        # one, not both.
        store = fm.empty_store()
        turns = [_turn("Worked on shed 0.", project="shed-0"),
                 _turn("More on shed 0.", project="shed-0"),
                 _turn("Worked on shed 1.", project="shed-1"),
                 _turn("More on shed 1.", project="shed-1")]
        refs = dayreview.reflect_day(turns, store, [])
        topics = sorted(r["topic"] for r in refs)
        self.assertEqual(topics, ["project:shed-0", "project:shed-1"])
        for ref in refs:
            self.assertEqual(ref["turns"], 2)

    def test_empty_day_reflects_to_nothing(self):
        self.assertEqual(
            dayreview.reflect_day([], fm.empty_store(), []), [])
        self.assertEqual(
            dayreview.reflect_day(
                [_turn("Hello.", speaker="helper")],
                fm.empty_store(), []), [])

    def test_order_uncertain_then_theme_then_want(self):
        store = fm.empty_store()
        fm.store_row(store, "Open loop: fix the fence",
                     kind="semantic", importance=50, confidence=80,
                     source="owner turn", topic="fence",
                     date="2026-11-08")
        note = ("Kept the newer row about blue fences; marked the "
                "older opposite one past.")
        turns = [_turn("I hate blue fences now.", project="fence"),
                 _turn("I still need to fix the fence.",
                       project="fence")]
        refs = dayreview.reflect_day(turns, store, [note])
        kinds = [r["ref_kind"] for r in refs]
        self.assertEqual(kinds, ["uncertain", "theme", "want"])

    def test_cap_eight_reflections(self):
        # Ten projects, two turns each, every turn naming its
        # own project — capped at eight themes. (The slugs and
        # the words have to agree: a turn counts toward a
        # project only when its own words name it, so the
        # fixture turns say the project name out loud.)
        turns = []
        for i in range(10):
            turns.append(_turn("Worked on shed %d." % i,
                               project="shed-%d" % i))
            turns.append(_turn("More on shed %d." % i,
                               project="shed-%d" % i))
        refs = dayreview.reflect_day(turns, fm.empty_store(), [])
        self.assertEqual(len(refs), dayreview.REFLECTION_MAX)


class ReviewDayReflectionsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "runs").mkdir()
        self.chat = self.root / "runs" / "chat.jsonl"
        self.processed = self.root / "runs" / "processed-turns.json"
        tmp_self = self.root / "self"
        tmp_self.mkdir()
        self.store_path = tmp_self / "memories.json"
        fm.save_memories(fm.empty_store(), self.store_path)
        self.corr_path = tmp_self / "corrections.json"
        fm.save_corrections(fm.empty_corrections(), self.corr_path)
        self.people_path = tmp_self / "people.json"
        fm.save_people({"people": {}}, self.people_path)
        self.mem_path = tmp_self / "memory.json"
        self.mem_path.write_text(json.dumps({"open_loops": []}),
                                 encoding="utf-8")
        self.cur_path = tmp_self / "curiosities.json"
        self.cur_path.write_text(json.dumps({"curiosities": []}),
                                 encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _write_chat(self, turns):
        self.chat.write_text(
            "".join(json.dumps(t) + "\n" for t in turns),
            encoding="utf-8")

    def _review(self):
        return dayreview.review_day(
            day="2026-11-08", chat_path=self.chat,
            reviews_dir=self.root / "runs",
            processed_path=self.processed,
            store_path=self.store_path,
            corrections_path=self.corr_path,
            people_path=self.people_path,
            curiosities_path=self.cur_path,
            memory_path=self.mem_path)

    def test_theme_reflection_stored_as_low_confidence_row(self):
        self._write_chat([
            _turn("Painted the fence blue.", project="fence"),
            _turn("The fence needs another coat.", project="fence")])
        rep = self._review()
        self.assertEqual(len(rep["reflections"]), 1)
        self.assertEqual(rep["reflections_stored"], 1)
        store = fm.load_memories(self.store_path)
        refl_rows = [r for r in store.get("rows", [])
                    if r.get("kind") == "reflection"]
        self.assertEqual(len(refl_rows), 1)
        row = refl_rows[0]
        self.assertEqual(row["ref_kind"], "theme")
        self.assertEqual(row["confidence"], 40)
        self.assertEqual(row["source"], "day review reflection")
        self.assertEqual(len(row["provenance"]), 2)
        # Conservation still holds with the new row.
        self.assertTrue(rep["conservation_holds"])

    def test_rerun_stores_nothing_new(self):
        self._write_chat([
            _turn("Painted the fence blue.", project="fence"),
            _turn("The fence needs another coat.", project="fence")])
        first = self._review()
        self.assertEqual(first["reflections_stored"], 1)
        second = self._review()
        self.assertEqual(second["reflections_stored"], 0)
        self.assertEqual(len(second["reflections"]), 1)
        store = fm.load_memories(self.store_path)
        refl_rows = [r for r in store.get("rows", [])
                    if r.get("kind") == "reflection"]
        self.assertEqual(len(refl_rows), 1)

    def test_empty_day_has_no_reflections(self):
        self._write_chat([_turn("Hello.")])
        rep = self._review()
        self.assertEqual(rep["reflections"], [])
        self.assertEqual(rep["reflections_stored"], 0)

    def _add_open_loop(self, loop="fix the fence"):
        store = fm.load_memories(self.store_path)
        fm.store_row(store, "Open loop: %s" % loop,
                     kind="semantic", importance=50, confidence=80,
                     source="owner turn", topic="fence",
                     date="2026-11-08")
        fm.save_memories(store, self.store_path)

    def test_want_reflection_stored_as_low_confidence_row(self):
        # B1 (Phase 3): the "want" reflection is stored by the
        # overnight review as a kind="reflection" row with the
        # provenance hashes of the turns that mentioned the loop.
        self._add_open_loop()
        turn = _turn("I still need to fix the fence this week.")
        self._write_chat([turn])
        rep = self._review()
        self.assertEqual(len(rep["reflections"]), 1)
        self.assertEqual(rep["reflections"][0]["ref_kind"], "want")
        self.assertEqual(rep["reflections_stored"], 1)
        store = fm.load_memories(self.store_path)
        refl_rows = [r for r in store.get("rows", [])
                    if r.get("kind") == "reflection"]
        self.assertEqual(len(refl_rows), 1)
        row = refl_rows[0]
        self.assertEqual(row["ref_kind"], "want")
        self.assertEqual(row["confidence"], 40)
        self.assertEqual(row["source"], "day review reflection")
        self.assertEqual(row["provenance"],
                         [dayreview.turn_hash(turn)])
        # Conservation still holds with the new row.
        self.assertTrue(rep["conservation_holds"])

    def test_want_rerun_stores_nothing_new(self):
        self._add_open_loop()
        self._write_chat([
            _turn("I still need to fix the fence this week.")])
        first = self._review()
        self.assertEqual(first["reflections_stored"], 1)
        second = self._review()
        self.assertEqual(second["reflections_stored"], 0)
        self.assertEqual(len(second["reflections"]), 1)
        store = fm.load_memories(self.store_path)
        refl_rows = [r for r in store.get("rows", [])
                    if r.get("kind") == "reflection"]
        self.assertEqual(len(refl_rows), 1)

    def test_want_provenance_dedupes_a_repeated_turn(self):
        # B1b: the same turn logged twice still proves once.
        self._add_open_loop()
        dup = _turn("I still need to fix the fence this week.")
        self._write_chat([dup, dict(dup)])
        rep = self._review()
        self.assertEqual(len(rep["reflections"]), 1)
        self.assertEqual(rep["reflections"][0]["ref_kind"], "want")
        self.assertEqual(len(rep["reflections"][0]["provenance"]), 1)
        self.assertEqual(rep["reflections"][0]["turns"], 1)


    def test_stale_tag_writes_no_digest_but_keeps_the_want(self):
        # The Nov 22 battery case end to end: three teach turns
        # stamped chicken-coop, none about it. No digest row is
        # written for the coop and no theme reflection is stored
        # — but the want reflection for the fence loop is.
        store = fm.load_memories(self.store_path)
        fm.write_project_digest(store, "chicken-coop",
                                ["The chicken coop needs paint."],
                                date="2026-11-21")
        fm.store_row(store, "Open loop: fix the fence",
                     kind="semantic", importance=50, confidence=80,
                     source="owner turn", topic="fence",
                     date="2026-11-22")
        fm.save_memories(store, self.store_path)
        self._write_chat([
            _turn("I need to fix the fence before the rain comes.",
                  project="chicken-coop"),
            _turn("Don't assume I'm free on weekends — ask me first.",
                  project="chicken-coop"),
            _turn("My favourite colour is green.",
                  project="chicken-coop")])
        rep = self._review()
        self.assertEqual(rep["project_digests"], [])
        self.assertEqual(len(rep["reflections"]), 1)
        self.assertEqual(rep["reflections"][0]["ref_kind"], "want")
        self.assertEqual(rep["reflections_stored"], 1)
        self.assertTrue(rep["conservation_holds"])

    def test_digest_follows_the_turns_words_not_the_tag(self):
        # Two turns stamped chicken-coop that are both about the
        # fence: the digest is written for the fence, listing
        # the fence turns — never a coop digest listing them.
        store = fm.load_memories(self.store_path)
        fm.write_project_digest(store, "chicken-coop",
                                ["The chicken coop needs paint."],
                                date="2026-11-21")
        fm.write_project_digest(store, "fence",
                                ["Painted the fence blue."],
                                date="2026-11-21")
        fm.save_memories(store, self.store_path)
        self._write_chat([
            _turn("I need to fix the fence before the rain comes.",
                  project="chicken-coop"),
            _turn("The fence posts are rotten through.",
                  project="chicken-coop")])
        rep = self._review()
        self.assertEqual(rep["project_digests"], ["fence"])
        store = fm.load_memories(self.store_path)
        digests = [r for r in store.get("rows", [])
                   if r.get("source") == "project digest"
                   and r.get("created") == "2026-11-08"]
        self.assertEqual(len(digests), 1)
        self.assertEqual(digests[0]["topic"], "project:fence")
        self.assertIn("fix the fence", digests[0]["text"])
        self.assertNotIn("chicken", digests[0]["text"])


class UserModelUncertainTestCase(unittest.TestCase):
    def test_uncertain_reflections_surface_flagged(self):
        store = fm.empty_store()
        fm.store_row(store, "You used to feel differently about "
                     "blue fences — this may have changed.",
                     kind="reflection", importance=40, confidence=40,
                     source="day review reflection",
                     topic="blue fences", date="2026-11-08",
                     ref_kind="uncertain", provenance=[])
        block = tiers.build_user_model_block(
            {"people": {}}, {"entries": []}, store=store)
        self.assertIn("Things that may have changed", block)
        self.assertIn("blue fences", block)
        self.assertIn("not certain", block)

    def test_no_store_means_no_uncertain_section(self):
        block = tiers.build_user_model_block(
            {"people": {}}, {"entries": []})
        self.assertNotIn("may have changed", block)

    def test_theme_reflections_do_not_surface(self):
        store = fm.empty_store()
        fm.store_row(store, "Today was mostly about the fence "
                     "project.", kind="reflection", importance=40,
                     confidence=40, source="day review reflection",
                     topic="project:fence", date="2026-11-08",
                     ref_kind="theme", provenance=[])
        block = tiers.build_user_model_block(
            {"people": {}}, {"entries": []}, store=store)
        self.assertEqual(block, "")


class UserModelWantTestCase(unittest.TestCase):
    def test_want_reflections_surface_flagged(self):
        # B2 (Phase 3 fix round, GAP 2): "want" reflections
        # now surface in the user-model block the same way
        # "uncertain" ones do — a live open loop reaches the
        # brain without waiting for retrieval to return its
        # row. This test used to lock in the gap (block == "");
        # it now asserts the surfacing path.
        store = fm.empty_store()
        fm.store_row(store, "Still open: fix the fence",
                     kind="reflection", importance=40, confidence=40,
                     source="day review reflection",
                     topic="open loop: fix the fence",
                     date="2026-11-08", ref_kind="want", provenance=[])
        block = tiers.build_user_model_block(
            {"people": {}}, {"entries": []}, store=store)
        self.assertIn("Things that are still open", block)
        self.assertIn("Still open: fix the fence", block)

    def test_want_reflections_capped_most_recent_first_deduped(self):
        # Same shape as the uncertain surfacing: most recent
        # first, deduped on the text, at most three lines.
        store = fm.empty_store()
        for i, loop in enumerate(("fix the fence", "call mum",
                                  "water the plants",
                                  "fix the fence", "mend the gate")):
            fm.store_row(store, "Still open: %s" % loop,
                         kind="reflection", importance=40,
                         confidence=40, source="day review reflection",
                         topic="open loop: %s" % loop,
                         date="2026-11-0%d" % (i + 1), ref_kind="want",
                         provenance=[])
        block = tiers.build_user_model_block(
            {"people": {}}, {"entries": []}, store=store)
        self.assertEqual(block.count("Still open: fix the fence"), 1)
        self.assertIn("Still open: mend the gate", block)
        self.assertIn("Still open: water the plants", block)
        self.assertNotIn("Still open: call mum", block)
        self.assertLess(block.index("mend the gate"),
                        block.index("water the plants"))


if __name__ == "__main__":
    unittest.main()
