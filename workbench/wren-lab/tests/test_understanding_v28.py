"""V28 item 7 (understanding): the golden-score fixes.

Fix A — the importance judge anchors on a concrete world fact
(a named place, a named event, a located thing, a thing's
contents, a named weekday), so "The red toolbox is in the
shed." is stored instead of dropped. Generic statements stay
out. Fix B — a superseding like row keeps only the new value.
Fix C — the contradiction scan covers plain conflicting facts
(colour / location / day). Fix D — where-answers accept "at",
"by", "are", "was", and a day word between the verb and the
preposition; what-is-in answers accept "has" rows. Fix E — the
retrieve answer only uses a hit that bears on the question's
distinctive word, and the contradiction leg reads the scan
that already ran instead of re-running it on a resolved store.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from tools import forever_memory as fm
from tools import golden_suite as gs

D = "2026-11-02"


def fresh():
    return fm.empty_store(), {}, {"people": {}}


def learn(store, text, people=None):
    return fm.learn_turn(store, text, speaker="owner", date=D,
                         people=people or {"people": {}})


class TestWorldFactAnchor(unittest.TestCase):
    # Fix A: every dropped golden turn now stores; generics stay out.
    DROPPED = [
        "The red toolbox is in the shed.",
        "The goats live in the barn.",
        "The shed has a red toolbox and old paint tins.",
        "The garden party was last Saturday at the old boathouse.",
        "The shed is red.",
        "Book club is Thursday.",
        "The library closes early on Sunday.",
        "The corner shop opens at eight on Saturday.",
        "The kitchen radio is in the kitchen.",
        "The talk is about old maps.",
        "The cello is at the library.",
        "The red toolbox has a hammer and nails.",
        "The keys are in the drawer.",
        "Nadia lives on Maple Street.",
    ]
    GENERIC = [
        "The sky is blue today.",
        "Dogs are loyal.",
        "It has been a long day.",
    ]

    def test_dropped_world_facts_now_store(self):
        for turn in self.DROPPED:
            self.assertEqual(fm.judge_importance(turn), 55, turn)

    def test_generic_statements_still_stay_out(self):
        for turn in self.GENERIC:
            self.assertIsNone(fm.judge_importance(turn), turn)

    def test_weekday_anchors_a_fact(self):
        self.assertEqual(
            fm.judge_importance("The radio stopped working on Monday."),
            55)
        # "today" does not anchor — the generic guard holds.
        self.assertIsNone(fm.judge_importance("The sky is blue today."))


class TestLikeShaping(unittest.TestCase):
    # Fix B: the superseding like row keeps only the new value.
    def test_instead_of_is_not_in_the_shaped_row(self):
        row = fm.classify_turn(
            "Actually, Mara likes lemon cake now instead of "
            "blueberry bread.")
        self.assertEqual(row["text"], "Mara likes: lemon cake")

    def test_like_recall_never_answers_the_old_value(self):
        store, _, people = fresh()
        fm.remember_person(people, "Mara", speaker_role="named other",
                           note="my neighbour", date="2026-01-05")
        learn(store, "This is Mara, my neighbour. She keeps bees, and "
              "she likes blueberry bread.", people)
        learn(store, "Actually, Mara likes lemon cake now instead of "
              "blueberry bread.", people)
        answer = fm.answer_people_question(store, people,
                                           "What does Mara like?")
        self.assertEqual(answer, "Mara likes: lemon cake.")
        self.assertNotIn("blueberry", answer)


class TestPlainFactContradictions(unittest.TestCase):
    # Fix C: the scan surfaces plain conflicting facts.
    def test_colour_conflict_is_found(self):
        store, _, _ = fresh()
        learn(store, "The shed is red.")
        learn(store, "The shed is blue.")
        scan = fm.contradiction_scan(store, date="2026-11-04")
        self.assertEqual(scan["contradictions_found"], 1)
        live = [r["text"] for r in fm.live_rows(store)]
        self.assertEqual(live, ["The shed is blue."])

    def test_location_conflict_is_found(self):
        store, _, _ = fresh()
        learn(store, "Nadia lives on Maple Street.")
        learn(store, "Nadia lives on Cedar Road.")
        scan = fm.contradiction_scan(store, date="2026-11-04")
        self.assertEqual(scan["contradictions_found"], 1)

    def test_day_conflict_is_found(self):
        store, _, _ = fresh()
        learn(store, "Book club is Thursday.")
        learn(store, "Book club is Friday.")
        scan = fm.contradiction_scan(store, date="2026-11-04")
        self.assertEqual(scan["contradictions_found"], 1)

    def test_compatible_values_stay_live(self):
        # A house on a street: both can be true, no conflict.
        store, _, _ = fresh()
        learn(store, "Nadia lives on Maple Street.")
        learn(store, "Nadia lives in the blue house on Maple Street.")
        scan = fm.contradiction_scan(store, date="2026-11-04")
        self.assertEqual(scan["contradictions_found"], 0)
        self.assertEqual(len(fm.live_rows(store)), 2)


class TestWhereAnswers(unittest.TestCase):
    # Fix D: "at", "by", "are", "was", and a day word between
    # the verb and the preposition all parse as locations.
    def test_at_by_are_was(self):
        store, _, people = fresh()
        learn(store, "The cello is at Iris's house.", people)
        self.assertIn(
            "Iris's house",
            fm.answer_people_question(store, people,
                                      "Where is the cello?") or "")
        store, _, people = fresh()
        learn(store, "The old boathouse is by the river.", people)
        self.assertIn(
            "river",
            fm.answer_people_question(store, people,
                                      "Where is the old boathouse?") or "")
        store, _, people = fresh()
        learn(store, "The old maps are in the library.", people)
        self.assertIn(
            "library",
            fm.answer_people_question(store, people,
                                      "Where is the old maps?") or "")

    def test_day_word_between_verb_and_preposition(self):
        store, _, people = fresh()
        learn(store, "Book club is Thursday at Iris's.", people)
        self.assertIn(
            "Iris",
            fm.answer_people_question(store, people,
                                      "Where is book club?") or "")

    def test_a_when_is_still_not_a_where(self):
        store, _, people = fresh()
        learn(store, "The garden party is on Saturday.", people)
        self.assertIsNone(fm.answer_people_question(
            store, people, "Where is the garden party?"))

    def test_past_tense_where_question(self):
        store, _, people = fresh()
        learn(store,
              "The garden party was last Saturday at the old boathouse.",
              people)
        answer = fm.answer_people_question(
            store, people, "Where was the garden party?")
        self.assertIn("boathouse", answer or "")

    def test_whats_in_from_a_has_row(self):
        store, _, people = fresh()
        learn(store, "The shed has a red toolbox and old paint tins.",
              people)
        answer = fm.answer_people_question(store, people,
                                           "What is in the shed?")
        self.assertIn("red toolbox", answer or "")

    def test_has_event_is_not_contents(self):
        store, _, people = fresh()
        learn(store, "Sana has a concert on Saturday.", people)
        self.assertIsNone(fm.answer_people_question(
            store, people, "What is in Sana?"))


class TestGoldenChecks(unittest.TestCase):
    # Fix E + the contradiction leg: the exact golden checks
    # these fixes exist for, run through the real harness.
    def _check(self, check_id):
        rows = {json.loads(line)["id"]: json.loads(line)
                for line in open("golden/golden_set_v1.jsonl")}
        return gs.run_check(rows[check_id])

    def test_g6_024_abstains_on_a_festival_it_never_heard_of(self):
        self.assertTrue(self._check("g6-024")["passed"])

    def test_g1_038_answers_the_fixing_row_not_the_like_row(self):
        self.assertTrue(self._check("g1-038")["passed"])

    def test_g5_plain_conflicts_are_surfaced(self):
        for check_id in ("g5-001", "g5-003", "g5-005", "g5-007",
                         "g5-009"):
            self.assertTrue(self._check(check_id)["passed"], check_id)

    def test_g3_009_answers_the_opening_row(self):
        self.assertTrue(self._check("g3-009")["passed"])


class TestUnderstandingByType(unittest.TestCase):
    # V36 group 15: the hard understanding shapes, run through
    # the real harness from the saved set — every case type
    # passes on its own, and the runner reports the pass rate
    # per case type, not just overall.
    def _set(self):
        rows = {json.loads(line)["id"]: json.loads(line)
                for line in open("golden/golden_set_v1.jsonl")}
        return [rows["g15-%03d" % n] for n in range(1, 19)]

    def test_all_group15_checks_pass_through_the_harness(self):
        for check in self._set():
            r = gs.run_check(check)
            self.assertTrue(r["passed"], (check["id"], r))

    def test_per_case_type_is_100_for_every_type(self):
        _results, summary = gs.run_set(self._set())
        per_type = summary["per_case_type"]
        self.assertEqual(sorted(per_type), sorted(
            t for t in gs.CASE_TYPES if t != "same_intent"))
        for case_type, t in per_type.items():
            self.assertEqual((t["passed"], t["total"]), (3, 3),
                             case_type)
            self.assertEqual(t["pct"], 100.0)

    def test_same_intent_all_five_reach_the_day_door(self):
        # Group 16 (Bunny, Nov 17): the same intent in 5
        # wordings — the day door landed (V36), so all 5 reach
        # it. This was the 2/5 baseline (the make-a-way offer
        # for 2, nothing for 3) until the routing fix landed;
        # the test was written to become 5/5 when it did.
        rows = {json.loads(line)["id"]: json.loads(line)
                for line in open("golden/golden_set_v1.jsonl")}
        checks = [rows["g16-%03d" % n] for n in range(1, 6)]
        _results, summary = gs.run_set(checks)
        same = summary["per_case_type"]["same_intent"]
        self.assertEqual((same["passed"], same["total"]), (5, 5))
        self.assertEqual(same["pct"], 100.0)
        self.assertEqual(same["failed_ids"], [])


if __name__ == "__main__":
    unittest.main()
