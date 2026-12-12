"""Tests for the interest record (companions that care,
stage 0). What Wren is interested in about the owner over
time, built from real memories and observations — never
from a timer or a template. The one-line test is enforced:
every candidate must trace to a real gap, fact, or unknown.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from tools import interests as intmod


def _tmp():
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.unlink(path)
    return path


class InterestRecordTest(unittest.TestCase):
    def setUp(self):
        self.path = _tmp()
        # A temp memory file, so an owner answer never writes
        # into the real store during tests.
        self.mem_path = _tmp()

    def tearDown(self):
        for p in (self.path, self.mem_path):
            if os.path.exists(p):
                os.unlink(p)

    def test_gap_and_fact_need_each_other(self):
        # A gap with no fact is a made-up question — refused.
        self.assertEqual(intmod.notice_interest(
            {"gap": "something about the owner"}, today="2026-11-11"),
            [])
        self.assertEqual(intmod.notice_interest(
            {"fact": "Bunny likes blueberry bread"},
            today="2026-11-11"), [])
        # A gap with a fact is real — accepted, with a trace.
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["kind"], "interest")
        self.assertIn("Bunny likes blueberry bread", cands[0]["source"])

    def test_unknown_with_question(self):
        cands = intmod.notice_interest(
            {"unknown": "the coop project",
             "question": "What is the coop project about?",
             "kind": "noticing"},
            today="2026-11-11")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["topic"], "the coop project")
        self.assertEqual(cands[0]["kind"], "noticing")

    def test_unknown_without_question_gets_a_derived_one(self):
        # An unknown with no question is still genuine — the
        # question is derived, the way curiosity derives one.
        # What it may never do is ask about nothing at all.
        cands = intmod.notice_interest(
            {"unknown": "the coop project"}, today="2026-11-11")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["question"],
                         "What is the coop project?")
        self.assertEqual(cands[0]["topic"], "the coop project")

    def test_questions_must_be_real_questions(self):
        self.assertEqual(intmod.notice_interest(
            {"unknown": "the coop project",
             "question": "The coop project is big."},
            today="2026-11-11"), [])
        self.assertEqual(intmod.notice_interest(
            {"gap": "whether the fence is done",
             "fact": "Bunny is building a fence",
             "question": "Tell me about fences."},
            today="2026-11-11"), [])

    def test_no_need_input(self):
        # A question must never contain "need input" — the
        # one thing the curiosity rule forbids saying.
        self.assertEqual(intmod.notice_interest(
            {"unknown": "the coop project",
             "question": "Need input: what is the coop project?"},
            today="2026-11-11"), [])

    def test_add_duplicate_returns_existing(self):
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        first = intmod.add_candidate(cands[0], today="2026-11-11",
                                     path=self.path)
        second = intmod.add_candidate(cands[0], today="2026-11-11",
                                      path=self.path)
        self.assertEqual(first["id"], second["id"])
        rows = intmod.load_interests(self.path)
        self.assertEqual(len(rows), 1)

    def test_brushed_off_never_repeated(self):
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        self.assertEqual(intmod.brush_off(row["id"], path=self.path)
                         ["status"], "brushed_off")
        # A new candidate with the same topic is refused.
        self.assertIsNone(intmod.add_candidate(
            cands[0], today="2026-11-11", path=self.path))
        # And it is never offered again.
        self.assertEqual(intmod.open_interests(path=self.path), [])
        # The answer path stays open: the owner can still
        # tell Wren, on the owner's terms — brushing off is
        # "don't ask me", not "I will never tell you".
        row2 = intmod.answer_interest(
            row["id"], "Because Grandma made it.", path=self.path,
            memories_path=self.mem_path)[0]
        self.assertIsNotNone(row2)
        self.assertEqual(row2["status"], "answered")

    def test_closed_topic_never_reopened(self):
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        closed = intmod.close_topic("Bunny likes blueberry bread",
                                    path=self.path)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["status"], "brushed_off")
        self.assertIn("Bunny likes blueberry bread",
                      intmod.load_closed_topics(path=self.path))
        # A new candidate matching the closed topic is refused.
        self.assertIsNone(intmod.add_candidate(
            cands[0], today="2026-11-11", path=self.path))

    def test_mark_asked_is_a_record_not_a_cooldown(self):
        # No cooldown (Bunny, Nov 13 ~21:53): mark_asked stamps
        # last_asked as a record, and the row is still offered
        # the same day — a topic is never held back by the clock.
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        stamped = intmod.mark_asked(row["id"], today="2026-11-11",
                                    path=self.path)
        self.assertEqual(stamped["last_asked"], "2026-11-11")
        self.assertEqual(len(intmod.open_interests(
            today="2026-11-11", path=self.path)), 1)
        self.assertEqual(len(intmod.open_interests(
            today="2026-11-12", path=self.path)), 1)

    def test_hidden_never_offered(self):
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        intmod.hide_interest(row["id"], path=self.path)
        self.assertEqual(intmod.open_interests(path=self.path), [])
        # list_interests still shows it, so the owner can see
        # and unhide it.
        self.assertEqual(len(intmod.list_interests(path=self.path)), 1)
        intmod.show_interest(row["id"], path=self.path)
        self.assertEqual(len(intmod.open_interests(path=self.path)), 1)

    def test_follow_up_never_offered_through_open_interests(self):
        # A follow-up is offered ONLY through due_interests(),
        # after its due time — never early, never through the
        # open-interests list the think tick also reads. (This
        # was a real leak: the tick passed open_interests() as
        # its interest candidates, so a follow-up created early
        # could be offered before its due date.)
        cands = intmod.notice_interest(
            {"open_loop": "the fence quote",
             "question": "How did the fence quote go?",
             "source": "open loop: The fence quote is due 2026-11-14",
             "kind": "follow_up", "due": "2026-11-14"},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        self.assertIsNotNone(row)
        self.assertEqual(intmod.open_interests(path=self.path), [])
        self.assertIsNone(intmod.next_interest(path=self.path))
        # But once its due date has passed, due_interests
        # offers it.
        self.assertEqual(len(intmod.due_interests(
            today="2026-11-15", path=self.path)), 1)
        # And before the due date, even due_interests is silent.
        self.assertEqual(intmod.due_interests(
            today="2026-11-13", path=self.path), [])

    def test_follow_up_timing_source_is_stored(self):
        # Whose timing is in the data: a follow-up with a due
        # date is the owner's time; one without is Wren's
        # judgment. The row says which, so the gate can be
        # applied to the right rows and only those.
        cands = intmod.notice_interest(
            {"open_loop": "the fence quote",
             "question": "How did the fence quote go?",
             "source": "open loop: The fence quote is due 2026-11-14",
             "kind": "follow_up", "due": "2026-11-14"},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        self.assertEqual(row["timing_source"], "user")
        cands = intmod.notice_interest(
            {"open_loop": "the shed",
             "question": "How did the shed go?",
             "source": "open loop: waiting to hear back about "
                       "the shed",
             "kind": "follow_up"},
            today="2026-11-11")
        row2 = intmod.add_candidate(cands[0], today="2026-11-11",
                                    path=self.path)
        self.assertEqual(row2["timing_source"], "wren")
        self.assertIsNone(row2["due"])
        # The Wren-judged one is offered now; the owner's one
        # waits for its date.
        self.assertEqual([r["topic"] for r in intmod.due_interests(
            today="2026-11-11", path=self.path)], ["the shed"])
        self.assertEqual([r["topic"] for r in intmod.due_interests(
            today="2026-11-15", path=self.path)],
            ["the fence quote", "the shed"])
        # A bad timing value is refused, never stored.
        with self.assertRaises(ValueError):
            intmod.add_interest("x", "What is x?", "recent turn",
                                kind="follow_up", timing_source="maybe",
                                path=self.path)

    def test_correction_is_remembered_and_shown(self):
        # The owner's word wins: a correction fixes the
        # record — it does not close the interest. Wren can
        # still ask, but with the corrected wording.
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        row = intmod.correct_interest(
            row["id"], question="Why do you like blueberry bread?",
            note="It is not about the bread, it is Grandma.",
            path=self.path)
        self.assertEqual(row["status"], "open")
        self.assertEqual(row["question"],
                         "Why do you like blueberry bread?")
        self.assertIn("It is not about the bread",
                      row["corrections"][0])
        self.assertIn("Grandma", row["corrections"][0])
        # Still open, still offered — with the corrected words.
        self.assertEqual(len(intmod.open_interests(path=self.path)), 1)

    def test_answer_closes_the_open_loop(self):
        from tools import forever_memory as fm

        store = fm.empty_store()
        mem = fm.store_row(
            store, "Open loop: The fence quote is due 2026-11-14",
            "open_loop", topic="the fence quote", date="2026-11-10")
        self.assertIsNotNone(mem)
        cands = intmod.notice_interest(
            {"gap": "how the fence quote went",
             "fact": "The fence quote is due 2026-11-14",
             "source_row_id": mem["id"]},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        row, mem_row = intmod.answer_interest(
            row["id"], "It went fine, they quoted $1,400.",
            store=store, path=self.path,
            memories_path=self.mem_path)
        self.assertEqual(row["status"], "answered")
        self.assertIn("It went fine", row["answer"])
        # The open loop is closed (hidden), not deleted.
        loop = fm.get_row(store, mem["id"])
        self.assertEqual(loop["status"], "hidden")
        # And the answer itself was stored as a memory.
        self.assertIsNotNone(mem_row)

    def test_explain_shows_the_trace(self):
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        text = intmod.explain(row["id"], path=self.path)
        self.assertIn("Bunny likes blueberry bread", text)
        self.assertIn("2026-11-11", text)

    def test_explain_unknown_id(self):
        self.assertIsNone(intmod.explain(99, path=self.path))

    def test_next_id_survives_reload(self):
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        first = intmod.add_candidate(cands[0], today="2026-11-11",
                                     path=self.path)
        second_cands = intmod.notice_interest(
            {"unknown": "the coop project",
             "question": "What is the coop project about?"},
            today="2026-11-11")
        second = intmod.add_candidate(second_cands[0],
                                      today="2026-11-11",
                                      path=self.path)
        self.assertEqual(second["id"], first["id"] + 1)

    def test_invalid_rows_never_break_loading(self):
        # A corrupt row (a string id) is tolerated: loading
        # never raises, and adding a new interest still works
        # — the bad row just does not count for the next id.
        with open(self.path, "w") as f:
            json.dump({"interests": [{"id": "not-an-int",
                                      "question": 1,
                                      "topic": "x",
                                      "status": "open"}],
                       "closed_topics": []}, f)
        rows = intmod.load_interests(self.path)
        self.assertEqual(len(rows), 1)
        cands = intmod.notice_interest(
            {"gap": "why Bunny likes blueberry bread",
             "fact": "Bunny likes blueberry bread"},
            today="2026-11-11")
        row = intmod.add_candidate(cands[0], today="2026-11-11",
                                   path=self.path)
        self.assertIsNotNone(row)
        self.assertEqual(row["id"], 1)


if __name__ == "__main__":
    unittest.main()
