"""Context compression tests — V40.10 compress-instead-of-drop.

The deterministic compressor (tools/context_compress.py), the
prompt fitter that uses it (tools/brain.py fit_prompt_to_budget),
and the movie running summary. No model, no server, no network:
every test here is pure functions on invented text. Genderless
language throughout.
"""

import unittest

from tools import brain
from tools import context_compress as cc
from tools import forever_memory as fm
from tools import runner


LINES = [
    "Bunny said the meeting is at 3pm. Violet will bring the cake.",
    "We decided to fix the fence on Saturday, not Sunday.",
    "The plumber costs 80 pounds and comes on Tuesday morning.",
]


class CompressLinesTestCase(unittest.TestCase):
    def test_deterministic_same_input_same_summary(self):
        first = cc.compress_lines(LINES, 3108)
        second = cc.compress_lines(LINES, 3108)
        self.assertEqual(first, second)
        self.assertEqual(first["range_id"], second["range_id"])

    def test_keeps_the_gist_oldest_first(self):
        got = cc.compress_lines(LINES, 3108)
        text = got["text"]
        # Who said what, the key facts, the decisions — in plain
        # words, oldest first: the first bullet is the oldest
        # line's gist.
        self.assertIn("Bunny said the meeting is at 3pm.", text)
        self.assertIn("fix the fence on Saturday", text)
        self.assertIn("plumber costs 80 pounds", text)
        bullets = [line for line in text.split("\n")
                   if line.startswith("- ")]
        self.assertEqual(len(bullets), 3)
        self.assertTrue(bullets[0].startswith("- Bunny said"))
        self.assertTrue(bullets[1].startswith("- We decided"))
        self.assertTrue(bullets[2].startswith("- The plumber"))
        self.assertEqual(got["line_count"], 3)
        self.assertEqual(got["lines_covered"], 3)

    def test_first_sentence_only(self):
        # A long line contributes its first sentence, not the
        # whole line: the second sentence never reaches the
        # summary.
        lines = ["The roof is metal and will last for years. "
                 "It was fitted on Tuesday by the plumber from "
                 "the village, who charged eighty pounds."]
        got = cc.compress_lines(lines, 3108)
        self.assertIn("The roof is metal and will last for years.",
                      got["text"])
        self.assertNotIn("fitted on Tuesday", got["text"])
        self.assertNotIn("eighty pounds", got["text"])

    def test_summary_is_hard_capped(self):
        # Never more than the fixed cap, and never more than
        # ~1/4 of the prompt budget — even when the budget is
        # huge, the summary stays small.
        many = ["Memory line %03d about Mara and the garden "
                "party at the old mill on Cedar Road." % i
                for i in range(40)]
        for budget_chars in (1200, 3108, 60000):
            got = cc.compress_lines(many, budget_chars)
            self.assertLessEqual(got["chars"],
                                 cc.SUMMARY_MAX_CHARS)
            self.assertLessEqual(got["chars"], budget_chars // 4)
            self.assertLessEqual(len(got["text"]),
                                 cc.SUMMARY_MAX_CHARS)

    def test_tiny_budget_means_no_summary_not_a_crash(self):
        got = cc.compress_lines(LINES, 100)
        self.assertEqual(got["text"], "")
        self.assertEqual(got["range_id"],
                         cc.compress_lines(LINES, 100)["range_id"])

    def test_empty_input_and_bad_input_never_raise(self):
        self.assertEqual(cc.compress_lines([], 3108)["text"], "")
        self.assertEqual(cc.compress_lines(None, 3108)["text"], "")
        got = cc.compress_lines(["   ", 42, None], 3108)
        self.assertIsInstance(got["text"], str)

    def test_summary_announces_the_compression(self):
        got = cc.compress_lines(LINES, 3108)
        self.assertIn("compressed into a short summary", got["text"])
        self.assertIn("not the full text", got["text"])
        self.assertIn(got["range_id"], got["text"])


class SearchRestoreTestCase(unittest.TestCase):
    def _stored(self):
        compressed = cc.compress_lines(LINES, 3108)
        store = {}
        self.assertTrue(cc.record_range(store, compressed))
        return compressed, store

    def test_search_finds_a_keyword_in_a_summary(self):
        compressed, _store = self._stored()
        found = cc.search_summaries([compressed], "fence")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["range_id"],
                         compressed["range_id"])
        self.assertIn("fence", found[0]["matched"])
        self.assertIn("fence", found[0]["summary"])

    def test_search_is_case_insensitive_and_misses_cleanly(self):
        compressed, _store = self._stored()
        self.assertEqual(len(cc.search_summaries([compressed],
                                                 "FENCE")), 1)
        self.assertEqual(cc.search_summaries([compressed], "zebra"),
                         [])
        self.assertEqual(cc.search_summaries([compressed], ""), [])
        self.assertEqual(cc.search_summaries([], "fence"), [])

    def test_search_returns_the_right_range(self):
        first = cc.compress_lines(
            ["The fence needs fixing on Saturday."], 3108)
        second = cc.compress_lines(
            ["The roof is metal and will last for years."], 3108)
        found = cc.search_summaries([first, second], "roof")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["range_id"], second["range_id"])

    def test_restore_returns_the_exact_original_wording(self):
        compressed, store = self._stored()
        restored = cc.restore_range(store, compressed["range_id"])
        self.assertEqual(restored, LINES)
        # Exact wording, never a re-phrasing: byte-equal lines.
        for original, back in zip(LINES, restored):
            self.assertEqual(original, back)
        # A copy, not the stored list itself.
        restored.append("tampered")
        self.assertEqual(
            cc.restore_range(store, compressed["range_id"]), LINES)

    def test_restore_unknown_range_is_empty(self):
        _compressed, store = self._stored()
        self.assertEqual(cc.restore_range(store, "ctx-nope"), [])
        self.assertEqual(cc.restore_range({}, "ctx-nope"), [])
        self.assertEqual(cc.restore_range(None, "ctx-nope"), [])

    def test_search_finds_a_keyword_in_the_visible_lines(self):
        # The summary shows only the first sentences; the
        # carried original lines are searchable too, so a word
        # that only appears later in a line is still findable.
        lines = ["The roof is metal. It was fitted on Tuesday."]
        compressed = cc.compress_lines(lines, 3108)
        self.assertNotIn("Tuesday", compressed["text"])
        found = cc.search_summaries([compressed], "Tuesday")
        self.assertEqual(len(found), 1)
        self.assertIn("Tuesday", found[0]["matched"])


class CompressPromptContextTestCase(unittest.TestCase):
    def test_folds_oldest_lines_keeps_newest_exact(self):
        block = ("First turn: list the shelter parts with sizes, "
                 "giving the length of each piece of wood in "
                 "metres and what it is for, starting with the "
                 "longer walls.\n"
                 "Second turn: then the shorter wall pieces the "
                 "same way, with their lengths in metres and "
                 "what each one is for.\n"
                 "Third turn: then say what the roof is made of, "
                 "in a full sentence of its own at the end.\n"
                 "Fourth turn: use whole sentences throughout "
                 "and add nothing else at all.")
        got = cc.compress_prompt_context("Context head.\n\n" + block,
                                         400)
        self.assertIsNotNone(got)
        self.assertTrue(got.startswith("Context head.\n\n"))
        new_block = got.rsplit("\n\n", 1)[-1]
        self.assertLessEqual(len(new_block), 400)
        # The oldest turns are a summary now, not full text...
        self.assertIn("[Earlier, in short:", new_block)
        # ...and the newest lines stay exact, word for word.
        self.assertIn("Fourth turn: use whole sentences throughout "
                      "and add nothing else at all.", new_block)
        self.assertIn("Third turn: then say what the roof is made "
                      "of, in a full sentence of its own at the "
                      "end.", new_block)
        # The folded lines' later words are gone from the block
        # (their gist is what the summary carries).
        self.assertNotIn("starting with the longer walls.",
                         new_block)

    def test_single_line_block_is_never_folded(self):
        block = "x" * 500
        self.assertIsNone(cc.compress_prompt_context(block, 400))
        self.assertIsNone(
            cc.compress_prompt_context("Head.\n\n" + block, 400))

    def test_block_that_already_fits_is_left_alone(self):
        self.assertIsNone(
            cc.compress_prompt_context("Head.\n\nShort request.",
                                       400))

    def test_deterministic(self):
        block = ("First turn: list the parts with sizes and "
                 "lengths in metres for each piece of wood.\n"
                 "Second turn: then the shorter pieces the same "
                 "way, with lengths in metres.\n"
                 "Third turn: then the roof, in a full sentence.")
        text = "Head.\n\n" + block
        self.assertEqual(cc.compress_prompt_context(text, 200),
                         cc.compress_prompt_context(text, 200))


class FitPromptTestCase(unittest.TestCase):
    def test_fit_compresses_instead_of_dropping(self):
        # A prompt that used to lose lines now keeps a summary
        # line and still fits the budget.
        prompt = ("Things I remember that may be relevant:\n"
                  "- " + "a" * 4000 + "\n"
                  "- " + "b" * 4000 + "\n\n"
                  "List the parts.")
        fitted = brain.fit_prompt_to_budget(prompt, 1536, 512)
        self.assertIn("List the parts.", fitted)
        self.assertLessEqual(len(fitted) // 4, 1024)
        # The dropped lines are a summary now, announced
        # plainly — not silently gone.
        self.assertIn("compressed into a short summary", fitted)
        self.assertIn("not the full text", fitted)
        self.assertIn("Range: ctx-", fitted)

    def test_fit_summary_keeps_the_gist_of_dropped_lines(self):
        lines = ["Memory row %d: Bunny said the meeting is at "
                 "3pm and Violet will bring the cake, honey "
                 "cake with lemon icing." % i for i in range(40)]
        prompt = "\n".join(lines) + "\n\nWhat does Mara like?"
        fitted = brain.fit_prompt_to_budget(prompt, 1536, 512)
        self.assertIn("What does Mara like?", fitted)
        self.assertLessEqual(len(fitted) // 4, 1024)
        self.assertIn("compressed into a short summary", fitted)
        # The gist survives: who, what, when.
        self.assertIn("Bunny said the meeting is at 3pm", fitted)
        self.assertIn("Violet will bring the cake", fitted)

    def test_fit_never_compresses_away_request_or_kernel(self):
        from tools import capabilities as capmod
        from tools import persona as personamod
        kernel = personamod.build_prompt(
            tier="low",
            capabilities=capmod.build_capabilities_summary(
                {}, compact=True))
        prompt = (kernel + "\n\nThings I remember:\n- "
                  + "y" * 3000 + "\n\nWho is Mara?")
        fitted = brain.fit_prompt_to_budget(
            prompt, 1536, 512,
            overhead_chars=runner.prompt_overhead_tokens())
        self.assertTrue(fitted.startswith(
            "The lines below describe YOU, Wren,"),
            fitted[:80])
        self.assertTrue(fitted.endswith("Who is Mara?"))
        self.assertIn("compressed into a short summary", fitted)
        wrapped = runner.build_prompt(runner.SYSTEM_PROMPT, fitted)
        self.assertIsNone(
            runner._prompt_budget_check(wrapped, 1536, 512))

    def test_fit_leaves_a_fitting_prompt_alone(self):
        prompt = "Things I remember:\n- a short note\n\nList the parts."
        self.assertEqual(
            brain.fit_prompt_to_budget(prompt, 1536, 512), prompt)

    def test_fit_summary_is_hard_capped(self):
        lines = ["Memory row %03d about Mara and the garden "
                 "party at the old mill on Cedar Road, honey "
                 "cake." % i for i in range(37)]
        prompt = "\n".join(lines) + "\n\nWhat does Mara like?"
        fitted = brain.fit_prompt_to_budget(
            prompt, 1536, 512,
            overhead_chars=runner.prompt_overhead_tokens(),
            margin=brain.tier_margin("phone"))
        # The summary is a small part of the fitted prompt, not
        # a second copy of the dropped lines.
        summary_start = fitted.find("compressed into a short summary")
        self.assertGreater(summary_start, -1)
        summary_end = fitted.find("\n\n", summary_start)
        summary_text = fitted[summary_start:summary_end]
        self.assertLessEqual(len(summary_text),
                             cc.SUMMARY_MAX_CHARS + 200)
        self.assertTrue(fitted.endswith("What does Mara like?"))


class MovieSummaryTestCase(unittest.TestCase):
    def _watching_store(self):
        store = fm.empty_store()
        cc.set_watching(store, "movie")
        return store

    def test_first_sight_starts_the_summary(self):
        store = self._watching_store()
        updated, line = cc.update_movie_summary(
            store, "a man walks into a dark cave holding a lantern")
        self.assertTrue(updated)
        self.assertEqual(
            line,
            "What happened so far: a man walks into a dark cave "
            "holding a lantern")
        self.assertEqual(
            cc.movie_summary_line(store), line)

    def test_same_scene_is_not_a_new_beat(self):
        store = self._watching_store()
        cc.update_movie_summary(
            store, "a man walks into a dark cave holding a lantern")
        updated, line = cc.update_movie_summary(
            store, "a man walks into a dark cave holding a lantern")
        self.assertFalse(updated)
        self.assertEqual(cc.movie_beats(store), [
            "a man walks into a dark cave holding a lantern"])

    def test_new_scene_character_and_plot_turn_are_new_beats(self):
        store = self._watching_store()
        cc.update_movie_summary(store, "a man walks into a cave")
        updated, _line = cc.update_movie_summary(
            store, "the hero finds a golden key under a stone")
        self.assertTrue(updated)
        updated, _line = cc.update_movie_summary(
            store, "a dragon lands on the mountain")
        self.assertTrue(updated)
        self.assertEqual(cc.movie_beats(store), [
            "a man walks into a cave",
            "the hero finds a golden key under a stone",
            "a dragon lands on the mountain"])

    def test_summary_updates_on_beats_not_every_frame(self):
        # Five near-identical frames of the same scene: one
        # beat, not five.
        store = self._watching_store()
        for i in range(5):
            cc.update_movie_summary(
                store, "a man walks into a dark cave holding a "
                       "lantern")
        self.assertEqual(len(cc.movie_beats(store)), 1)

    def test_beats_cap_and_detail_stays_in_sight_memory(self):
        store = self._watching_store()
        sights = [
            "a man walks into a cave",
            "the hero finds a golden key",
            "a dragon lands on the mountain",
            "the hero climbs the tower stairs",
            "a queen opens the iron gate",
            "the river floods the valley floor",
            "the hero lights the beacon fire",
            "a ship sails into the harbour at dawn",
        ]
        for sight in sights:
            fm.store_sight(store, sight)
        # Every sight is stored, in full, in sight memory...
        self.assertEqual(len(fm.find_sights(store)), len(sights))
        # ...while the summary keeps only the newest beats.
        beats = cc.movie_beats(store)
        self.assertEqual(len(beats), cc.MOVIE_MAX_BEATS)
        self.assertEqual(beats[-1],
                         "a ship sails into the harbour at dawn")
        self.assertLessEqual(
            len(cc.movie_summary_line(store)),
            cc.MOVIE_SUMMARY_MAX_CHARS + 30)
        # The detail of a dropped beat is still findable.
        found = fm.find_sights(store, "cave")
        self.assertTrue(any("a man walks into a cave" in
                            (row.get("text") or "")
                            for row in found))

    def test_not_watching_means_no_summary(self):
        store = fm.empty_store()
        updated, line = cc.note_sight(
            store, "a man walks into a dark cave")
        self.assertFalse(updated)
        self.assertEqual(line, "")
        self.assertEqual(cc.movie_summary_line(store), "")
        self.assertEqual(cc.movie_beats(store), [])

    def test_sight_hook_feeds_the_summary_only_while_watching(self):
        store = fm.empty_store()
        # Not watching: the sight is stored, the summary is not.
        fm.store_sight(store, "a man walks into a cave")
        self.assertEqual(cc.movie_beats(store), [])
        # Watching: the same path stores the sight AND the beat.
        cc.set_watching(store, "movie")
        fm.store_sight(store, "the hero finds a golden key")
        self.assertEqual(cc.movie_beats(store),
                         ["the hero finds a golden key"])
        # Watching stops: sights still store, beats stop.
        cc.clear_watching(store)
        self.assertFalse(cc.is_watching(store))
        fm.store_sight(store, "a dragon lands on the mountain")
        self.assertEqual(cc.movie_beats(store),
                         ["the hero finds a golden key"])

    def test_old_summary_rows_are_superseded_never_deleted(self):
        store = self._watching_store()
        cc.update_movie_summary(store, "a man walks into a cave")
        cc.update_movie_summary(store, "the hero finds a key")
        live = [r for r in fm.live_rows(store)
                if r.get("kind") == "movie_summary"]
        self.assertEqual(len(live), 1)
        old = [r for r in store["rows"]
               if r.get("kind") == "movie_summary"
               and r.get("status") == "superseded"]
        self.assertEqual(len(old), 1)
        self.assertIn("a man walks into a cave",
                      old[0].get("text") or "")

    def test_summary_line_is_empty_with_no_summary(self):
        store = fm.empty_store()
        self.assertEqual(cc.movie_summary_line(store), "")

    def test_movie_summary_never_raises(self):
        self.assertEqual(cc.update_movie_summary(None, "x"),
                         (False, ""))
        self.assertEqual(cc.movie_summary_line(None), "")
        self.assertEqual(cc.movie_beats(None), [])
        self.assertEqual(cc.note_sight(None, "x"), (False, ""))


if __name__ == "__main__":
    unittest.main()
