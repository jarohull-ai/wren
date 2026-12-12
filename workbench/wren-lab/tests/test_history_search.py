"""Tests for the full-history keyword search (tools/history_search.py).

The talk path never searched the saved conversation before this —
only distilled memory facts. These tests pin the trigger (when to
search, when not to), the ranking (shared content words, newest
first), and the labelling (exact words, never memory rows), using
the REAL turns from runs/chat.jsonl where they exist — the Tomas
teach turn and the Marisol/Petra test-story turns are the ones the
old path missed or only found through retrieval.
"""

import sys
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))

from tools import history_search as hs  # noqa: E402

LOG = SOURCE / "runs" / "chat.jsonl"

TURNS = [
    {"date": "2026-11-09", "speaker": "owner",
     "text": "in our test story, the sailor is called Petra and she collects green glass"},
    {"date": "2026-11-09", "speaker": "helper",
     "text": "Petra was the person collecting the odd-colored things by the sea in that test story."},
    {"date": "2026-11-09", "speaker": "owner",
     "text": "For a test, please remember this: in our test story, the gardener is called Marisol and she grows purple carrots. This is just a made-up test story, not a real fact about anyone."},
    {"date": "2026-11-09", "speaker": "owner",
     "text": "For a test, please remember this: in our test story, the baker is called Tomas and he bakes blueberry bread. This is just a made-up test story, not a real fact about anyone."},
    {"date": "2026-11-08", "speaker": "owner", "text": "hello"},
    {"date": "2026-11-08", "speaker": "helper",
     "text": "The coop should sit just a few feet off the ground for dryness."},
]


class TestContentWords(unittest.TestCase):
    def test_android_example_only_the_topic_word_counts(self):
        # Android's own example (ChatHistoryRecall): "did we talk
        # about madonna" must match on "madonna" alone — "did" /
        # "talk" / "about" are scaffolding, not topic evidence.
        self.assertEqual(hs.content_words("did we talk about madonna"), {"madonna"})

    def test_pronouns_and_verbs_are_not_topic_evidence(self):
        # "remember" (verb) and "my" (pronoun) are stripped; "name"
        # survives — asking about a name SHOULD match name turns.
        self.assertEqual(hs.content_words("do you remember my name"), {"name"})
        # "who" / "was" ride along as content words — the ported
        # sets match Android's exactly, and the count-ranking (not
        # the word list) is what keeps the topic turn first.
        self.assertEqual(hs.content_words("who was the gardener"),
                         {"who", "was", "gardener"})


class TestTrigger(unittest.TestCase):
    def test_past_questions_fire(self):
        self.assertTrue(hs.is_past_question("Do you remember the gardener?"))
        self.assertTrue(hs.is_past_question("What did we say about the coop?"))
        self.assertTrue(hs.is_past_question("Who was the person collecting things by the sea?"))

    def test_present_questions_do_not_fire(self):
        self.assertFalse(hs.is_past_question("What is the weather?"))
        self.assertFalse(hs.is_past_question("How do I build a coop?"))

    def test_statements_do_not_fire_on_their_own(self):
        self.assertFalse(hs.should_search_history("hello"))
        self.assertFalse(hs.should_search_history("The coop is tall."))
        self.assertFalse(hs.should_search_history("last summer was hot"))

    def test_a_named_person_fires_even_in_a_statement(self):
        # The earlier turns about that person are relevant context
        # for the reply, not just for questions.
        self.assertTrue(hs.should_search_history(
            "Marisol grows purple carrots", people_names=["Marisol"]))
        self.assertTrue(hs.should_search_history(
            "what about the chicken coop", project_names=["chicken coop"]))

    def test_a_name_inside_another_word_does_not_fire(self):
        self.assertFalse(hs.should_search_history(
            "the marisolate paint is nice", people_names=["Marisol"]))

    def test_a_time_word_fires_only_inside_a_question(self):
        self.assertTrue(hs.should_search_history("what did we do last summer"))
        self.assertFalse(hs.should_search_history("last summer was hot"))


class TestSearch(unittest.TestCase):
    def test_the_marisol_turn_is_found(self):
        found = hs.search_turns(TURNS, "Who was the gardener in the test story?")
        texts = [t["text"] for t in found]
        self.assertTrue(any("Marisol" in t and "purple carrots" in t for t in texts))
        self.assertFalse(any(t == "hello" for t in texts))

    def test_the_tomas_turn_is_found(self):
        # The exact turn behind the Tomas retrieval miss (2026-11-09):
        # the raw log holds "blueberry bread" even when retrieval
        # ranked the fact 7th and never showed it.
        found = hs.search_turns(TURNS, "What does Tomas bake?")
        self.assertTrue(any("blueberry bread" in t["text"] for t in found))

    def test_does_only_turns_do_not_crowd_out_the_topic_turn(self):
        # 2026-11-11: the day-1 conversation-memory test wrote 90
        # turns sharing only the auxiliary "does" with "What does
        # Tomas bake?", and the newest-first tie-break filled the
        # 3-turn block with them — the Tomas turn never appeared.
        # "does" is question scaffolding, like "did" (already
        # stripped) and "do" (already a stop word): it is not
        # topic evidence. NOTE: this diverges the PC word sets
        # from Android's ChatHistoryRecall by one word — the
        # Android port needs the same word added.
        self.assertEqual(hs.content_words("What does Tomas bake?"),
                         {"bake", "tomas"})
        noisy = TURNS + [
            {"date": "2026-11-11", "speaker": "owner",
             "text": "What does Mara like?"},
            {"date": "2026-11-11", "speaker": "owner",
             "text": "Where does Uncle Joe live?"},
            {"date": "2026-11-11", "speaker": "helper",
             "text": "You said: 'Where does Uncle Joe live?'"},
        ]
        found = hs.search_turns(noisy, "What does Tomas bake?")
        self.assertTrue(any("blueberry bread" in t["text"]
                            for t in found))

    def test_the_question_itself_is_excluded(self):
        found = hs.search_turns(TURNS, "hello")
        self.assertEqual(found, [])

    def test_more_shared_words_ranks_higher(self):
        turns = [
            {"date": "2026-11-08", "speaker": "owner",
             "text": "the coop walls are plywood"},
            {"date": "2026-11-09", "speaker": "owner",
             "text": "the chicken coop walls need exterior plywood for rain"},
        ]
        found = hs.search_turns(turns, "what plywood for the coop walls?")
        self.assertEqual(found[0]["date"], "2026-11-09")

    def test_at_most_three_turns_and_long_ones_are_capped(self):
        long_turn = {"date": "2026-11-09", "speaker": "owner",
                     "text": "coop " * 100}
        found = hs.search_turns(TURNS + [long_turn], "tell me about the coop")
        self.assertLessEqual(len(found), 3)
        for t in found:
            self.assertLessEqual(len(t["text"]), 301)

    def test_no_content_words_means_no_match(self):
        self.assertEqual(hs.search_turns(TURNS, "do you remember"), [])


class TestBlock(unittest.TestCase):
    def test_label_and_speaker_marks(self):
        block = hs.format_history_block([
            {"date": "2026-11-09", "speaker": "owner", "text": "Tomas bakes blueberry bread."},
            {"date": "2026-11-09", "speaker": "helper", "text": "Noted."},
        ])
        self.assertIn("From our earlier conversation (exact words, not memories):", block)
        self.assertIn("[2026-11-09, you] Tomas bakes blueberry bread.", block)
        self.assertIn("[2026-11-09, me] Noted.", block)
        self.assertIn("say so plainly instead of guessing", block)

    def test_empty_turns_means_empty_block(self):
        self.assertEqual(hs.format_history_block([]), "")


class TestRealLog(unittest.TestCase):
    def _real_log_or_skip(self):
        """The full real dev log (100+ turns), or skip: a packaged
        tree ships a clean log (a couple of turns), not the real
        one, so these end-to-end checks cannot run there. The
        dev-tree suite still exercises them."""
        turns = hs.load_turns(LOG)
        if len(turns) < 100:
            self.skipTest("real dev log not present "
                          "(packaged tree ships a clean log)")
        return turns

    def test_the_real_log_loads(self):
        turns = self._real_log_or_skip()
        self.assertGreater(len(turns), 100)
        self.assertEqual(turns[0]["text"], "hello")

    def test_a_missing_log_reads_as_empty(self):
        self.assertEqual(hs.load_turns(LOG.parent / "no-such-log.jsonl"), [])

    def test_non_object_lines_are_skipped_not_fatal(self):
        # A bare number, a string, or a list is valid JSON but
        # not a turn — it used to kill the whole look-back with
        # AttributeError. Now it is skipped and the real turns
        # on either side still load.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.jsonl"
            path.write_text(
                '{"date": "2026-11-09", "speaker": "owner", '
                '"text": "hello"}\n'
                "42\n"
                '"just a string"\n'
                "[1, 2]\n"
                '{"date": "2026-11-09", "speaker": "helper", '
                '"text": "hi there"}\n',
                encoding="utf-8")
            turns = hs.load_turns(path)
        self.assertEqual([t["text"] for t in turns],
                         ["hello", "hi there"])

    def test_end_to_end_on_the_real_log_finds_tomas(self):
        self._real_log_or_skip()
        block = hs.history_block_for_turn(
            "What does Tomas bake?",
            people_names=["Tomas"], chat_log_path=LOG)
        self.assertIn("blueberry bread", block)
        self.assertIn("exact words, not memories", block)

    def test_end_to_end_on_the_real_log_finds_marisol(self):
        self._real_log_or_skip()
        block = hs.history_block_for_turn(
            "Who was the gardener in the test story?",
            people_names=["Marisol"], chat_log_path=LOG)
        self.assertIn("Marisol", block)
        self.assertIn("purple carrots", block)

    def test_end_to_end_ordinary_chat_searches_nothing(self):
        self.assertEqual(
            hs.history_block_for_turn("hello", chat_log_path=LOG), "")


if __name__ == "__main__":
    unittest.main()
