"""Tests for the forget-leak middle-way fix (2026-11-12, Bunny's call).

Forgetting hides the fact AND records a hidden-topic marker; a
re-learn of the same fact is held back and asks her, in plain
words, whether it changed; her word re-opens it; the day review
never resurrects a hidden fact. Every example is invented —
never real personal data. Genderless language throughout.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import dayreview as dr  # noqa: E402
from tools import forever_memory as fm  # noqa: E402

D = "2026-11-07"


def fresh():
    return fm.empty_store(), fm.empty_corrections(), fm.empty_people()


def seed_people(people):
    fm.remember_person(people, "Nadia", "neighbour")
    fm.remember_person(people, "Tomas", "uncle")
    fm.remember_person(people, "Iris", "cousin")


def learn_goats(store, log, people):
    """The goat fact, learned the real way (introduction anchors
    it — the people book is seeded, so the judge keeps it)."""
    res = fm.learn_turn(store, "Nadia keeps goats.", date=D,
                        log=log, people=people)
    assert res.get("stored") is not None, res
    return res


class TestForgetMarker(unittest.TestCase):
    def test_plain_forget_hides_and_records_a_marker(self):
        store, log, people = fresh()
        seed_people(people)
        learn_goats(store, log, people)
        res = fm.correct(store, "forget goats", date=D, log=log,
                         people=people)
        self.assertTrue(res["changed"])
        self.assertEqual(len(fm.live_rows(store)), 0)
        markers = fm.hidden_topic_markers(store)
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["topic"], "goats")
        self.assertEqual(markers[0]["status"], "live")
        self.assertEqual(fm.retrieve(store, "what does Nadia keep"), [])

    def test_topic_wipe_still_records_one_marker(self):
        store, log, people = fresh()
        seed_people(people)
        learn_goats(store, log, people)
        res = fm.correct(store, "forget everything about goats", date=D,
                         log=log, people=people)
        self.assertTrue(res["changed"])
        markers = fm.hidden_topic_markers(store)
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["topic"], "goats")

    def test_forget_twice_stacks_no_second_marker(self):
        store, log, people = fresh()
        seed_people(people)
        learn_goats(store, log, people)
        fm.correct(store, "forget goats", date=D, log=log, people=people)
        # A new live row about the same topic (filed the raw way),
        # then forgotten again: still one live marker, not two.
        fm.store_row(store, "Nadia keeps goats.", kind="semantic",
                     importance=70, confidence=90, source="seed",
                     topic="goats", date=D)
        fm.correct(store, "forget goats", date=D, log=log, people=people)
        self.assertEqual(len(fm.hidden_topic_markers(store)), 1)

    def test_forget_never_mentioned_is_plain_no_marker(self):
        store, log, people = fresh()
        seed_people(people)
        res = fm.correct(store, "forget penguins", date=D, log=log,
                         people=people)
        self.assertFalse(res["changed"])
        self.assertIn("I don't have that", res["reply_text"])
        self.assertEqual(len(fm.hidden_topic_markers(store)), 0)
        self.assertEqual(len(store["rows"]), 0)


class TestRelearnAskBack(unittest.TestCase):
    def _forgotten(self):
        store, log, people = fresh()
        seed_people(people)
        learn_goats(store, log, people)
        fm.correct(store, "forget goats", date=D, log=log, people=people)
        return store, log, people

    def test_relearn_is_held_back_and_asks(self):
        store, log, people = self._forgotten()
        res = fm.learn_turn(store, "Nadia keeps goats.", date=D,
                            log=log, people=people)
        self.assertIsNone(res.get("stored"))
        self.assertEqual(res.get("hidden_topic"), "goats")
        ask = res.get("ask_back") or ""
        self.assertIn("forget about goats", ask)
        # The ask names the topic — never the forgotten fact.
        self.assertNotIn("keeps goats", ask)
        self.assertNotIn("Nadia keeps", ask)
        self.assertEqual(len(fm.live_rows(store)), 0)

    def test_blocked_relearn_does_not_resurrect_in_retrieval(self):
        store, log, people = self._forgotten()
        fm.learn_turn(store, "Nadia keeps goats.", date=D,
                      log=log, people=people)
        self.assertEqual(fm.retrieve(store, "what does Nadia keep"), [])
        self.assertEqual(
            fm.retrieve(store, "does Nadia keep any animals"), [])

    def test_mixed_turn_stores_the_other_fact(self):
        store, log, people = fresh()
        fm.learn_turn(store, "I like tea.", date=D, log=log, people=people)
        fm.correct(store, "forget that I like tea", date=D, log=log,
                   people=people)
        res = fm.learn_turn(store, "I like tea and I like coffee.",
                            date=D, log=log, people=people)
        stored = [r["text"] for r in (res.get("stored_all") or [])]
        self.assertIn("User likes: coffee", stored)
        self.assertNotIn("User likes: tea", stored)
        self.assertIn("forget about tea", res.get("ask_back") or "")


class TestReopen(unittest.TestCase):
    def _forgotten_and_asked(self):
        store, log, people = fresh()
        seed_people(people)
        learn_goats(store, log, people)
        fm.correct(store, "forget goats", date=D, log=log, people=people)
        asked = fm.learn_turn(store, "Nadia keeps goats.", date=D,
                              log=log, people=people)
        assert asked.get("ask_back"), asked
        return store, log, people

    def test_it_changed_reopens_and_relearns(self):
        store, log, people = self._forgotten_and_asked()
        res = fm.correct(store, "yes, it changed", date=D, log=log,
                         people=people)
        self.assertTrue(res["changed"])
        self.assertIn("remember that again", res["reply_text"])
        self.assertEqual(len(fm.hidden_topic_markers(store)), 0)
        old = [r for r in store["rows"]
               if r.get("is_hidden_topic_marker")]
        self.assertEqual(len(old), 1)
        self.assertEqual(old[0]["status"], "superseded")
        relearned = fm.learn_turn(store, "Nadia keeps goats.", date=D,
                                  log=log, people=people)
        self.assertIsNotNone(relearned.get("stored"))

    def test_bare_yes_reopens_when_asked_today(self):
        store, log, people = self._forgotten_and_asked()
        res = fm.correct(store, "yes", date=D, log=log, people=people)
        self.assertTrue(res["changed"])
        self.assertEqual(len(fm.hidden_topic_markers(store)), 0)

    def test_no_leaves_it_forgotten(self):
        store, log, people = self._forgotten_and_asked()
        res = fm.correct(store, "no, leave it alone", date=D, log=log,
                         people=people)
        self.assertIn("still forgotten", res["reply_text"])
        markers = fm.hidden_topic_markers(store)
        self.assertEqual(len(markers), 1)
        self.assertIsNone(markers[0].get("asked_back_at"))
        # Mentioning it again asks again — it does not store.
        again = fm.learn_turn(store, "Nadia keeps goats.", date=D,
                              log=log, people=people)
        self.assertIsNone(again.get("stored"))
        self.assertIn("forget about goats", again.get("ask_back") or "")

    def test_it_hasnt_changed_does_not_reopen(self):
        store, log, people = self._forgotten_and_asked()
        res = fm.correct(store, "it hasn't changed", date=D, log=log,
                         people=people)
        self.assertIn("still forgotten", res["reply_text"])
        self.assertEqual(len(fm.hidden_topic_markers(store)), 1)

    def test_stale_bare_yes_does_not_reopen(self):
        store, log, people = self._forgotten_and_asked()
        for marker in fm.hidden_topic_markers(store):
            marker["asked_back_at"] = "2026-11-01"
        res = fm.correct(store, "yes", date="2026-11-08", log=log,
                         people=people)
        self.assertEqual(res["reply_text"], "")
        self.assertEqual(len(fm.hidden_topic_markers(store)), 1)
        # But an explicit "it changed" still re-opens, any time.
        res2 = fm.correct(store, "it changed", date="2026-11-08",
                          log=log, people=people)
        self.assertTrue(res2["changed"])
        self.assertEqual(len(fm.hidden_topic_markers(store)), 0)

    def test_restating_the_fact_reopens_when_asked_today(self):
        store, log, people = self._forgotten_and_asked()
        res = fm.correct(store, "Nadia keeps goats.", date=D, log=log,
                         people=people)
        self.assertIn("remember that again", res["reply_text"])
        relearned = fm.learn_turn(store, "Nadia keeps goats.", date=D,
                                  log=log, people=people)
        self.assertIsNotNone(relearned.get("stored"))

    def test_review_mode_holds_back_without_a_pending_ask(self):
        store, log, people = fresh()
        seed_people(people)
        learn_goats(store, log, people)
        fm.correct(store, "forget goats", date=D, log=log, people=people)
        res = fm.learn_turn(store, "Nadia keeps goats.", date=D,
                            log=log, people=people, record_ask=False)
        self.assertIsNone(res.get("stored"))
        markers = fm.hidden_topic_markers(store)
        self.assertEqual(len(markers), 1)
        self.assertIsNone(markers[0].get("asked_back_at"))


class TestDayReviewSkipsHidden(unittest.TestCase):
    def test_day_review_never_resurrects_a_hidden_fact(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            store, log, people = fresh()
            seed_people(people)
            learn_goats(store, log, people)
            fm.correct(store, "forget goats", date=D, log=log,
                       people=people)
            store_path = base / "memories.json"
            corr_path = base / "corrections.json"
            people_path = base / "people.json"
            fm.save_memories(store, store_path)
            fm.save_corrections(log, corr_path)
            fm.save_people(people, people_path)
            chat_path = base / "chat.jsonl"
            chat_path.write_text("\n".join([
                json.dumps({"date": D, "speaker": "owner",
                            "text": "Nadia keeps goats."}),
                json.dumps({"date": D, "speaker": "owner",
                            "text": "Nadia keeps goats for the garden "
                                    "project.",
                            "project": "garden"}),
                json.dumps({"date": D, "speaker": "owner",
                            "text": "My uncle Tomas fixes bicycles."}),
            ]) + "\n", encoding="utf-8")
            report = dr.review_day(
                day=D, chat_path=chat_path,
                reviews_dir=base / "runs",
                processed_path=base / "processed.json",
                store_path=store_path, corrections_path=corr_path,
                people_path=people_path,
                curiosities_path=base / "curiosities.json",
                memory_path=base / "memory.json",
                interests_path=base / "interests.json")
            # The control fact still learns; the hidden one does not.
            self.assertEqual(report["stored"], 1)
            after = fm.load_memories(store_path)
            live = [r for r in fm.live_rows(after)
                    if not r.get("is_hidden_topic_marker")]
            self.assertTrue(any("Tomas fixes bicycles" in r["text"]
                                for r in live))
            self.assertFalse(any("goats" in r["text"] for r in live))
            # No project digest was written from the hidden turn.
            self.assertFalse(any(
                r.get("topic") == "project:garden" for r in live))
            self.assertNotIn("garden", report["project_digests"])
            # The review recorded no pending ask: nobody was asked.
            markers = fm.hidden_topic_markers(after)
            self.assertEqual(len(markers), 1)
            self.assertIsNone(markers[0].get("asked_back_at"))


class TestVerbQuestion(unittest.TestCase):
    def test_verb_question_answers_from_a_live_row(self):
        store, log, people = fresh()
        seed_people(people)
        fm.learn_turn(store, "Iris plays the cello.", date=D,
                      log=log, people=people)
        answer = fm.answer_people_question(
            store, people, "What does Iris play?")
        self.assertEqual(answer, "Iris plays the cello.")

    def test_verb_question_abstains_after_forget(self):
        store, log, people = fresh()
        seed_people(people)
        fm.learn_turn(store, "Iris plays the cello.", date=D,
                      log=log, people=people)
        fm.correct(store, "forget everything about cello", date=D,
                   log=log, people=people)
        answer = fm.answer_people_question(
            store, people, "What does Iris play?")
        # An abstain either way: None (mentioned person, falls
        # through) or a plain "I don't know" — never the cello.
        self.assertTrue(answer is None
                        or "don't know" in answer.lower())
        if answer is not None:
            self.assertNotIn("cello", answer.lower())

    def test_verb_branch_ignores_document_questions(self):
        # "What does the fence quote say?" is a document
        # question, not a person question: the verb branch must
        # not answer it — and must not invent an "I don't know"
        # that blocks the library from handling it.
        store, log, people = fresh()
        seed_people(people)
        self.assertIsNone(fm.answer_people_question(
            store, people, "what does the fence quote say?"))
        self.assertIsNone(fm.answer_people_question(
            store, people, "What does Tomas bring when he visits?"))


if __name__ == "__main__":
    unittest.main()
