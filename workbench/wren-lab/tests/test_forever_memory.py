"""Tests for tools/forever_memory.py (Phase 8, Helper forever memory).

Stdlib unittest only. Every example is invented (invented people
and bands) — never real personal data.
Genderless language throughout.
"""

import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm  # noqa: E402

D = "2026-11-07"


def fresh():
    return fm.empty_store(), fm.empty_corrections(), fm.empty_people()


def seed_like(store, value="The Neon Owls", date="2026-01-05"):
    return fm.store_row(store, f"User likes: {value}", kind="semantic",
                        importance=75, confidence=95, source="seed",
                        topic=value, date=date, polarity="like")


def seed_dislike(store, value="The Neon Owls", date="2026-01-05"):
    return fm.store_row(store, f"User dislikes: {value}", kind="semantic",
                        importance=75, confidence=95, source="seed",
                        topic=value, date=date, polarity="dislike")


def seed_girlfriend(store, name="Jordan Lee", date="2026-01-05"):
    return fm.store_row(store, f"User's girlfriend is {name}",
                        kind="associative", importance=90, confidence=95,
                        source="seed", topic=name, date=date,
                        relation="girlfriend")


def seed_want(store, value="a dog", date="2026-01-05"):
    return fm.store_row(store, f"User wants: {value}", kind="semantic",
                        importance=75, confidence=90, source="seed",
                        topic=value, date=date)


def seed_gender(store, value="non-binary", date="2026-01-05"):
    return fm.store_row(store, f"User's gender is {value}", kind="semantic",
                        importance=95, confidence=100, source="seed",
                        topic=value, date=date, identity_field="gender")


def seed_belief(store, value="astrology", date="2026-01-05"):
    return fm.store_row(store, f"User believes: {value}", kind="semantic",
                        importance=75, confidence=90, source="seed",
                        topic=value, date=date)


def low(text):
    return text.lower()


class TestSchemaAndConservation(unittest.TestCase):
    def test_row_schema_has_every_contract_field(self):
        store, _, _ = fresh()
        row = fm.store_row(store, "User likes: tea", kind="semantic",
                           importance=60, confidence=70, source="test",
                           topic="tea", date=D)
        for field in ("id", "kind", "text", "importance", "confidence",
                      "frequency", "status", "tier", "created",
                      "valid_from", "valid_to", "superseded_by",
                      "merged_into", "source", "topic"):
            self.assertIn(field, row, f"missing contract field {field}")
        self.assertEqual(row["kind"], "semantic")
        self.assertEqual(row["status"], "live")
        self.assertEqual(row["tier"], "warm")
        self.assertIsNone(row["valid_to"])
        self.assertIsNone(row["superseded_by"])
        self.assertIsNone(row["merged_into"])
        self.assertEqual(row["frequency"], 0)

    def test_verify_empty_store_holds(self):
        store, _, _ = fresh()
        v = fm.verify(store)
        self.assertEqual(v["live"], 0)
        self.assertEqual(v["total"], 0)
        self.assertTrue(v["holds"])
        self.assertEqual(v["lost"], 0)

    def test_verify_counts_after_mixed_operations(self):
        store, log, _ = fresh()
        seed_like(store)
        fm.correct(store, "I don't like The Neon Owls anymore", date=D, log=log)
        fm.store_row(store, "User likes: tea", importance=60, confidence=70,
                     source="seed", topic="tea", date=D, polarity="like")
        fm.correct(store, "forget that I like tea", date=D, log=log)
        v = fm.verify(store)
        self.assertEqual(v["live"], 1)
        self.assertEqual(v["superseded"], 1)
        self.assertEqual(v["hidden"], 1)
        self.assertEqual(v["total"], 3)
        self.assertTrue(v["holds"])

    def test_no_delete_code_path(self):
        src = Path(fm.__file__).read_text(encoding="utf-8")
        self.assertNotIn("def delete", src)
        self.assertNotIn('store["rows"].remove', src)
        self.assertNotIn('store["rows"].pop', src)
        self.assertNotIn("del store", src)
        self.assertNotIn("del row", src)
        # The module docstring states the law in writing.
        self.assertIn("NEVER hard-deleted", src)

    def test_diagnostics_numbers_come_from_store(self):
        store, _, _ = fresh()
        seed_like(store)
        seed_gender(store)
        diag = fm.diagnostics(store)
        self.assertEqual(diag["live"], 2)
        self.assertEqual(diag["total_rows_ever"], 2)
        self.assertTrue(diag["conservation_holds"])
        self.assertEqual(diag["live_by_kind"]["semantic"], 2)
        self.assertIn("keyword-only", diag["embedder"])
        self.assertEqual(diag["hidden_topics"], [])


class TestMigration(unittest.TestCase):
    def test_migration_imports_all_sections_as_live_semantic(self):
        store, _, _ = fresh()
        data = {
            "facts": ["Fact one about the build.", "Fact two."],
            "opinions": [
                {"confidence": 0.9, "source": "charter", "text": "Opinion one."},
                {"confidence": 0.85, "source": "charter", "text": "Opinion two."},
            ],
            "projects": ["Project one.", "Project two."],
            "open_loops": ["Loop one.", "Loop two."],
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "memory.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            before = path.read_bytes()
            count = fm.migrate_from_memory_json(store, path)
            self.assertEqual(count, 8)
            self.assertEqual(path.read_bytes(), before,
                             "memory.json must be left untouched")
        self.assertEqual(len(store["rows"]), 8)
        for row in store["rows"]:
            self.assertEqual(row["kind"], "semantic")
            self.assertEqual(row["status"], "live")
            self.assertEqual(row["source"], "memory.json import")
            self.assertTrue(50 <= row["importance"] <= 70)
        opinions = [r for r in store["rows"] if "Opinion" in r["text"]]
        self.assertEqual(sorted(r["confidence"] for r in opinions), [85, 90])
        self.assertTrue(fm.verify(store)["holds"])

    def test_migration_is_idempotent(self):
        store, _, _ = fresh()
        data = {"facts": ["Only fact."], "opinions": [], "projects": [],
                "open_loops": []}
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "memory.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(fm.migrate_from_memory_json(store, path), 1)
            self.assertEqual(fm.migrate_from_memory_json(store, path), 0)
            self.assertEqual(len(store["rows"]), 1)

    def test_migration_picks_up_legacy_rows_written_after_first_import(self):
        # The old flag-only guard stranded rows written to memory.json
        # after the one-time import ran (e.g. by the old `memory add`
        # path). Those rows must still be imported — idempotent per
        # row, not per flag.
        store, _, _ = fresh()
        data = {"facts": ["Only fact."], "opinions": [], "projects": [],
                "open_loops": []}
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "memory.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(fm.migrate_from_memory_json(store, path), 1)
            data["facts"].append("A later fact, added after the import.")
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(fm.migrate_from_memory_json(store, path), 1)
            self.assertEqual(fm.migrate_from_memory_json(store, path), 0)
            self.assertEqual(len(store["rows"]), 2)

    def test_migration_of_real_helper_memory_json(self):
        store, _, _ = fresh()
        real = Path(__file__).resolve().parent.parent / "self" / "memory.json"
        count = fm.migrate_from_memory_json(store, real)
        # 4 facts + 2 opinions + 2 projects + 2 open loops
        # (the name loop closed 2026-11-07 when Bunny chose
        # Wren; a third loop has since closed too — the count
        # follows the file, so update it when a loop closes
        # rather than treating the file as frozen).
        self.assertEqual(count, 10)
        self.assertEqual(len(store["rows"]), 10)
        self.assertTrue(all(r["status"] == "live" for r in store["rows"]))
        self.assertEqual(fm.migrate_from_memory_json(store, real), 0)


class TestImportanceJudge(unittest.TestCase):
    def test_scores_never_flat_50(self):
        texts = [
            "I really love spending time with Alex Rivera.",
            "I am worried about the build, it keeps failing.",
            "I plan to learn guitar this year.",
            "My birthday is June 3.",
            "I like tea.",
            "Something happened today, I got the part I wanted.",
        ]
        for text in texts:
            score = fm.judge_importance(text)
            self.assertIsNotNone(score, text)
            self.assertNotEqual(score, 50, text)
            self.assertTrue(50 <= score <= 95, text)

    def test_worry_scores_higher_than_plain_statement(self):
        plain = fm.judge_importance("I have a meeting tomorrow.")
        worried = fm.judge_importance(
            "I am really worried about the meeting tomorrow, "
            "I am struggling with it.")
        self.assertGreater(worried, plain)

    def test_questions_are_never_stored(self):
        self.assertIsNone(fm.judge_importance("Do I like The Neon Owls?"))
        self.assertIsNone(fm.judge_importance("What is my favourite band?"))
        store, _, _ = fresh()
        out = fm.learn_turn(store, "Do I like The Neon Owls?", date=D)
        self.assertIsNone(out["stored"])
        self.assertEqual(len(store["rows"]), 0)

    def test_guest_turns_are_never_stored(self):
        self.assertIsNone(fm.judge_importance(
            "I really love The Neon Owls.", speaker="guest"))
        store, _, _ = fresh()
        out = fm.learn_turn(store, "I really love The Neon Owls.",
                            speaker="guest", date=D)
        self.assertIsNone(out["stored"])
        self.assertEqual(len(store["rows"]), 0)

    def test_vague_targets_are_never_stored(self):
        self.assertIsNone(fm.judge_importance("I like stuff."))
        self.assertIsNone(fm.judge_importance("I like things."))

    def test_generic_statements_are_not_stored(self):
        self.assertIsNone(fm.judge_importance("The sky is blue today."))

    def test_judge_anchors_on_known_person(self):
        # Defect C, 2026-11-11: "Uncle Joe is coming over next
        # Tuesday" was dropped — no first-person word, and the
        # judge never consulted the people book, so a stated
        # future event about a known person was lost forever.
        _, _, people = fresh()
        fm.remember_person(people, "Joe", speaker_role="named other",
                           note="my uncle", date="2026-01-05")
        # No relation word, no first-person word, no weekday,
        # no place or event word: only the book anchors this —
        # without it, the turn is dropped. (The "next Tuesday"
        # version stores on the weekday anchor alone, and the
        # "kitchen radio" version on the place word "kitchen"
        # — V28 — so the bare version is the one that isolates
        # the book anchor.)
        self.assertIsNone(fm.judge_importance(
            "Joe is coming over to fix the radio."))
        self.assertIsNotNone(fm.judge_importance(
            "Joe is coming over to fix the radio.",
            people=people))
        self.assertIsNotNone(fm.judge_importance(
            "Uncle Joe is coming over next Tuesday to fix the "
            "kitchen radio.", people=people))
        self.assertIsNotNone(fm.judge_importance(
            "Mara brought honey cake to the garden party.",
            people={"people": {"Mara": {"name": "Mara",
                                        "hidden": False}}}))

    def test_judge_anchors_on_name_shared_with_a_live_row(self):
        # V40, friend check Finding 1: "My friend Alex borrowed
        # my camera..." files no people-book record (a passing
        # mention never creates one), so Alex has no anchor from
        # the book — but the live row about Alex IS the anchor.
        # Without the row, the same turn is dropped; with it, it
        # stores. A name nobody in live memory knows stays
        # unanchored.
        store, _, _ = fresh()
        self.assertIsNone(fm.judge_importance(
            "Actually Alex did apologise and paid for the repair.",
            store=store))
        fm.store_row(store,
                     "My friend Alex borrowed my camera and broke "
                     "it and never said sorry.",
                     kind="semantic", importance=89, confidence=70,
                     source="seed", topic="", date="2026-01-05")
        self.assertIsNotNone(fm.judge_importance(
            "Actually Alex did apologise and paid for the repair.",
            store=store))
        self.assertIsNone(fm.judge_importance(
            "Actually Sam did apologise and paid for the repair.",
            store=store))

    def test_judge_does_not_anchor_on_sentence_openers(self):
        # "Actually" / "The" open sentences but are never names:
        # a generic statement stays out even with live rows
        # around to share a word with.
        store, _, _ = fresh()
        fm.store_row(store,
                     "My friend Alex borrowed my camera and broke "
                     "it and never said sorry.",
                     kind="semantic", importance=89, confidence=70,
                     source="seed", topic="", date="2026-01-05")
        self.assertIsNone(fm.judge_importance(
            "Actually, the sky is blue today.", store=store))
        self.assertIsNone(fm.judge_importance(
            "The sky is blue today.", store=store))

    def test_learn_turn_stores_fact_about_person_in_live_memory(
            self):
        # V40, friend check Finding 1, learning path: the
        # correction teach stored nothing at all — the judge
        # found no anchor — so the old "never said sorry" row
        # stayed live unchallenged.
        store, _, _ = fresh()
        fm.store_row(store,
                     "My friend Alex borrowed my camera and broke "
                     "it and never said sorry.",
                     kind="semantic", importance=89, confidence=70,
                     source="seed", topic="", date="2026-01-05")
        out = fm.learn_turn(
            store, "Actually Alex did apologise and paid for the "
            "repair.", date=D)
        self.assertIsNotNone(out["stored"])
        self.assertIn("Alex did apologise",
                      " ".join(r["text"] for r in store["rows"]))

    def test_judge_anchors_on_relation_word(self):
        # Defect C, 2026-11-11: "uncle" and "neighbour" were not
        # PEOPLE_WORDS, so a fact about an uncle or a neighbour
        # had no anchor even before that person was filed.
        self.assertIsNotNone(fm.judge_importance(
            "My uncle fixes old radios."))
        self.assertIsNotNone(fm.judge_importance(
            "My neighbour keeps bees."))

    def test_learn_turn_stores_third_person_fact_about_known_person(
            self):
        # Defect C, 2026-11-11: the Tuesday event was never
        # stored at all — learn_turn judged the un-rewritten
        # text first and returned early.
        store, _, people = fresh()
        fm.remember_person(people, "Joe", speaker_role="named other",
                           note="my uncle", date="2026-01-05")
        out = fm.learn_turn(
            store,
            "Uncle Joe is coming over next Tuesday to fix the "
            "kitchen radio. He does not like loud music.",
            date=D, people=people)
        self.assertIsNotNone(out["stored"])
        self.assertIn("next Tuesday",
                      " ".join(r["text"] for r in store["rows"]))

    def test_learn_turn_shapes_mid_sentence_like(self):
        # Defects B + C, 2026-11-11: "...and she likes
        # blueberry bread" never became a shaped like row, so
        # the deterministic recall said "I don't know" about a
        # fact told twice.
        store, _, people = fresh()
        fm.remember_person(people, "Mara", speaker_role="named other",
                           note="my neighbour", date="2026-01-05")
        out = fm.learn_turn(
            store,
            "This is Mara, my neighbour. She keeps bees, and she "
            "likes blueberry bread.", date=D, people=people)
        likes = [r for r in out["stored_all"]
                 if r.get("person") == "Mara"
                 and r.get("polarity") == "like"]
        self.assertEqual(len(likes), 1)
        self.assertEqual(likes[0]["text"],
                         "Mara likes: blueberry bread")

    def test_repetition_boosts_importance(self):
        store, _, _ = fresh()
        seed_like(store, "The Neon Owls")
        first = fm.judge_importance("I like The Neon Owls.")
        repeated = fm.judge_importance("I like The Neon Owls.", store=store)
        self.assertGreaterEqual(repeated, first)

    def test_learn_turn_stores_a_like_with_shape(self):
        store, _, _ = fresh()
        out = fm.learn_turn(store, "I really love The Neon Owls.", date=D)
        self.assertIsNotNone(out["stored"])
        self.assertEqual(out["stored"]["topic"], "The Neon Owls")
        self.assertEqual(out["stored"]["polarity"], "like")
        self.assertEqual(out["stored"]["status"], "live")


class TestSingletons(unittest.TestCase):
    def test_one_live_gender_row(self):
        store, _, _ = fresh()
        seed_gender(store, "non-binary")
        fm.store_row(store, "User's gender is genderfluid", importance=95,
                     confidence=100, source="test", topic="genderfluid",
                     date=D, identity_field="gender")
        live = [r for r in fm.live_rows(store)
                if r.get("identity_field") == "gender"]
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["topic"], "genderfluid")
        cold = [r for r in store["rows"] if r["status"] == "superseded"]
        self.assertEqual(len(cold), 1)
        self.assertEqual(cold[0]["topic"], "non-binary")
        self.assertTrue(fm.verify(store)["holds"])

    def test_one_live_sexuality_row(self):
        store, _, _ = fresh()
        fm.store_row(store, "User's sexuality is gay", importance=95,
                     confidence=100, source="test", topic="gay", date=D,
                     identity_field="sexuality")
        fm.store_row(store, "User's sexuality is lesbian", importance=95,
                     confidence=100, source="test", topic="lesbian", date=D,
                     identity_field="sexuality")
        live = [r for r in fm.live_rows(store)
                if r.get("identity_field") == "sexuality"]
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["topic"], "lesbian")

    def test_one_live_name_row(self):
        store, _, _ = fresh()
        fm.store_row(store, "User's name is Sam Okafor", importance=95,
                     confidence=100, source="test", topic="Sam Okafor",
                     date=D, identity_field="name")
        fm.store_row(store, "User's name is Alex Rivera", importance=95,
                     confidence=100, source="test", topic="Alex Rivera",
                     date=D, identity_field="name")
        live = [r for r in fm.live_rows(store)
                if r.get("identity_field") == "name"]
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["topic"], "Alex Rivera")

    def test_one_live_relationship_row_per_relation(self):
        store, _, _ = fresh()
        seed_girlfriend(store, "Jordan Lee")
        fm.store_row(store, "User's girlfriend is Alex Rivera",
                     kind="associative", importance=90, confidence=95,
                     source="test", topic="Alex Rivera", date=D,
                     relation="girlfriend")
        live = [r for r in fm.live_rows(store)
                if r.get("relation") == "girlfriend"]
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["topic"], "Alex Rivera")
        # A different relation is untouched by the girlfriend rule.
        fm.store_row(store, "User's best friend is Sam Okafor",
                     kind="associative", importance=90, confidence=95,
                     source="test", topic="Sam Okafor", date=D,
                     relation="best friend")
        self.assertEqual(len([r for r in fm.live_rows(store)
                              if r.get("relation") == "best friend"]), 1)
        self.assertEqual(len(fm.live_rows(store)), 2)

    def test_dislike_supersedes_like(self):
        store, _, _ = fresh()
        seed_like(store)
        fm.store_row(store, "User dislikes: The Neon Owls", importance=75,
                     confidence=95, source="test", topic="The Neon Owls",
                     date=D, polarity="dislike")
        self.assertEqual(len(fm.live_rows(store)), 1)
        self.assertEqual(fm.live_rows(store)[0]["polarity"], "dislike")
        self.assertEqual(store["rows"][0]["status"], "superseded")

    def test_like_supersedes_dislike_mirror(self):
        store, _, _ = fresh()
        seed_dislike(store)
        fm.store_row(store, "User likes: The Neon Owls", importance=75,
                     confidence=95, source="test", topic="The Neon Owls",
                     date=D, polarity="like")
        self.assertEqual(len(fm.live_rows(store)), 1)
        self.assertEqual(fm.live_rows(store)[0]["polarity"], "like")
        self.assertEqual(store["rows"][0]["status"], "superseded")
        self.assertTrue(fm.verify(store)["holds"])


class TestCorrectionsCatalogue(unittest.TestCase):
    def test_A1_new_partner_same_relation(self):
        store, log, _ = fresh()
        old = seed_girlfriend(store)
        res = fm.correct(store, "Alex Rivera is my girlfriend now",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["superseded_by"], 2)
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["text"], "User's girlfriend is Alex Rivera")
        self.assertEqual(len(log["entries"]), 1)
        self.assertEqual(log["entries"][0]["reason"], "changed")
        self.assertEqual(log["entries"][0]["action"], "supersede")
        self.assertIn("Alex Rivera", res["reply_text"])

    def test_A1_plain_statement_form(self):
        store, log, _ = fresh()
        seed_girlfriend(store)
        res = fm.correct(store, "my girlfriend is Alex Rivera now",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(fm.live_rows(store)[0]["topic"], "Alex Rivera")

    def test_A1_new_row_is_associative_kind(self):
        store, log, _ = fresh()
        seed_girlfriend(store)
        fm.correct(store, "Alex Rivera is my girlfriend now", date=D, log=log)
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["kind"], "associative")
        self.assertEqual(fm.diagnostics(store)["live_by_kind"]["associative"], 1)

    def test_A2_relationship_ended_no_new_partner(self):
        store, log, _ = fresh()
        old = seed_girlfriend(store)
        res = fm.correct(store, "Jordan Lee isn't my girlfriend anymore",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertIsNone(old["superseded_by"])
        self.assertEqual(len(fm.live_rows(store)), 0)
        self.assertIn("Jordan Lee", res["reply_text"])

    def test_A2b_single_now(self):
        store, log, _ = fresh()
        seed_girlfriend(store)
        res = fm.correct(store, "I'm single now", date=D, log=log)
        self.assertTrue(res["changed"])
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["text"], "User is single")

    def test_A3_relation_type_change(self):
        store, log, _ = fresh()
        old = seed_girlfriend(store)
        res = fm.correct(store, "Jordan Lee is my wife now", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["text"], "User's wife is Jordan Lee")
        self.assertEqual(live[0]["relation"], "wife")

    def test_A4_name_correction_wrong_name(self):
        store, log, _ = fresh()
        old = seed_girlfriend(store, "Jordan Leigh")
        res = fm.correct(
            store, "her name is actually Jordan Lee, not Jordan Leigh",
            date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(log["entries"][0]["reason"], "wrong")
        self.assertEqual(fm.live_rows(store)[0]["topic"], "Jordan Lee")

    def test_B1_like_becomes_dislike(self):
        store, log, _ = fresh()
        old = seed_like(store)
        res = fm.correct(store, "I don't like The Neon Owls anymore",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["text"], "User likes: The Neon Owls",
                         "old row text is never rewritten")
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["polarity"], "dislike")
        self.assertEqual(log["entries"][0]["reason"], "changed")

    def test_B1_trailing_punctuation_still_corrects(self):
        # Regression (Phase 8 integration): real turns end with "."
        # or "!" — the $-anchored "anymore" patterns must still
        # match. The same words without the period already worked;
        # with it they silently matched nothing.
        for turn, seed in (
                ("I don't like The Neon Owls anymore.", seed_like),
                ("I don't like The Neon Owls anymore!", seed_like),
                ("I don't want a dog anymore.", seed_want)):
            store, log, _ = fresh()
            old = seed(store)
            res = fm.correct(store, turn, date=D, log=log)
            self.assertTrue(res["changed"], turn)
            self.assertEqual(old["status"], "superseded", turn)

    def test_B1b_hate_path(self):
        store, log, _ = fresh()
        old = seed_like(store)
        fm.correct(store, "I hate The Neon Owls now", date=D, log=log)
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(fm.live_rows(store)[0]["polarity"], "dislike")

    def test_B2_used_to_like_becomes_past_row(self):
        store, log, _ = fresh()
        old = seed_like(store)
        res = fm.correct(store, "I used to like The Neon Owls", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["text"], "User used to like: The Neon Owls")
        self.assertTrue(live[0].get("is_past"))
        # A past row is not a current like: retrieval for likes finds
        # the past row only as a "used to" answer, never as a like.
        self.assertNotEqual(live[0].get("polarity"), "like")

    def test_B1c_no_live_row_still_stores_dislike_and_says_so(self):
        store, log, _ = fresh()
        res = fm.correct(store, "I don't like The Neon Owls anymore",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertTrue(res["nothing_found"])
        self.assertEqual(len(fm.live_rows(store)), 1)
        self.assertEqual(fm.live_rows(store)[0]["polarity"], "dislike")
        self.assertIn("nothing to change", res["reply_text"])

    def test_B1d_third_person_like_change_supersedes_old(self):
        # D12 (Phase 2 live, Nov 21): "My brother Sam likes
        # swimming now instead of fishing." learned swimming but
        # left fishing live next to it — the first-person shapes
        # only cover the owner's own likes, and the contradiction
        # scan never sees two "like" rows as a conflict. The
        # "instead of" is an explicit replacement, so the old
        # like is superseded, never deleted.
        store, log, people = fresh()
        old = fm.learn_turn(store, "My brother Sam likes fishing.",
                            speaker="owner", date=D,
                            people=people)["stored"]
        res = fm.correct(
            store, "My brother Sam likes swimming now instead of fishing.",
            date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["text"], "Sam likes: fishing",
                         "old row text is never rewritten")
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["text"], "Sam likes: swimming")
        self.assertEqual(live[0]["person"], "Sam")
        self.assertEqual(live[0]["person_relation"], "brother")
        self.assertEqual(live[0]["polarity"], "like")
        self.assertEqual(old["superseded_by"], live[0]["id"])

    def test_B1e_third_person_like_change_leaves_other_sam_alone(self):
        # The person (and relation, when stated) scopes the
        # target: the work Sam's fishing must survive the
        # brother's change.
        store, log, people = fresh()
        brother = fm.learn_turn(store, "My brother Sam likes fishing.",
                                speaker="owner", date=D,
                                people=people)["stored"]
        work = fm.learn_turn(store, "Sam from work likes fishing.",
                             speaker="owner", date=D,
                             people=people)["stored"]
        fm.correct(
            store, "My brother Sam likes swimming now instead of fishing.",
            date=D, log=log)
        self.assertEqual(brother["status"], "superseded")
        self.assertEqual(work["status"], "live")
        self.assertEqual(work["text"], "Sam from work likes: fishing")

    def test_B1f_qualified_name_like_change(self):
        # "Sam from work likes swimming now instead of fishing."
        # — the qualified name is one person; the brother's same
        # like is untouched.
        store, log, people = fresh()
        brother = fm.learn_turn(store, "My brother Sam likes fishing.",
                                speaker="owner", date=D,
                                people=people)["stored"]
        work = fm.learn_turn(store, "Sam from work likes fishing.",
                             speaker="owner", date=D,
                             people=people)["stored"]
        fm.correct(
            store, "Sam from work likes swimming now instead of fishing.",
            date=D, log=log)
        self.assertEqual(work["status"], "superseded")
        self.assertEqual(brother["status"], "live")
        live = fm.live_rows(store)
        self.assertEqual(
            sorted(r["text"] for r in live),
            ["Sam from work likes: swimming", "Sam likes: fishing"])

    def test_B1g_pronoun_like_change_is_not_a_correction(self):
        # "He likes swimming now instead of fishing." names no
        # one — a pronoun must never pick a target. It falls
        # through to ordinary learning, not a correction.
        store, log, _ = fresh()
        res = fm.correct(store, "He likes swimming now instead of fishing.",
                         date=D, log=log)
        self.assertFalse(res["changed"])

    def test_C1_dont_want_anymore(self):
        store, log, _ = fresh()
        old = seed_want(store)
        res = fm.correct(store, "I don't want a dog anymore", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        live = fm.live_rows(store)
        self.assertEqual(live[0]["text"], "User no longer wants: a dog")
        self.assertTrue(live[0].get("is_past"))

    def test_C2_want_fulfilled(self):
        store, log, _ = fresh()
        old = seed_want(store)
        res = fm.correct(store, "I got a dog", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(log["entries"][0]["reason"], "fulfilled")
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["kind"], "episodic")
        self.assertIn("got a dog", live[0]["text"].lower())

    def test_C3_want_swapped(self):
        store, log, _ = fresh()
        old = seed_want(store, "a dog")
        res = fm.correct(store, "I want a cat now instead of a dog",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(fm.live_rows(store)[0]["text"], "User wants: a cat")

    def test_D1_belief_dropped(self):
        store, log, _ = fresh()
        old = seed_belief(store)
        res = fm.correct(store, "I don't believe in astrology anymore",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        live = fm.live_rows(store)
        self.assertEqual(live[0]["text"], "User no longer believes: astrology")
        self.assertTrue(live[0].get("is_past"))

    def test_E1_gender_update_via_correct(self):
        store, log, _ = fresh()
        old = seed_gender(store, "non-binary")
        res = fm.correct(store, "my gender is genderfluid", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        live = [r for r in fm.live_rows(store)
                if r.get("identity_field") == "gender"]
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["topic"], "genderfluid")

    def test_E2_no_longer_identifies(self):
        store, log, _ = fresh()
        old = seed_gender(store, "transgender")
        res = fm.correct(store, "I'm not transgender anymore", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        live = fm.live_rows(store)
        self.assertEqual(live[0]["text"],
                         "User no longer identifies as: transgender")

    def test_F1_own_name_change(self):
        store, log, _ = fresh()
        old = fm.store_row(store, "User's name is Sam Okafor", importance=95,
                           confidence=100, source="seed", topic="Sam Okafor",
                           date="2026-01-05", identity_field="name")
        res = fm.correct(store, "call me Alex from now on", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        live = [r for r in fm.live_rows(store)
                if r.get("identity_field") == "name"]
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["topic"], "Alex")

    def test_F2_someone_else_renamed(self):
        store, log, people = fresh()
        fm.store_row(store, "User's best friend is Robin Hale",
                     kind="associative", importance=90, confidence=95,
                     source="seed", topic="Robin Hale", date="2026-01-05",
                     relation="best friend")
        fm.store_row(store, "Person mentioned: Robin Hale",
                     kind="associative", importance=70, confidence=90,
                     source="seed", topic="Robin Hale", date="2026-01-05")
        fm.remember_person(people, "Robin Hale", note="best friend",
                           speaker_role="owner", date="2026-01-05")
        res = fm.correct(store, "Robin goes by Casey now", date=D, log=log,
                         people=people)
        self.assertTrue(res["changed"])
        live_topics = [r["topic"] for r in fm.live_rows(store)]
        self.assertIn("Casey", live_topics)
        self.assertNotIn("Robin Hale", live_topics)
        person = fm.lookup_person(people, "Casey")
        self.assertIsNotNone(person)
        self.assertIn("Robin Hale", person["aliases"])

    def test_G1a_thats_wrong_named_fact(self):
        store, log, _ = fresh()
        old = seed_like(store)
        res = fm.correct(store, "that's wrong, I never liked The Neon Owls",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(log["entries"][0]["reason"], "wrong")
        self.assertEqual(len(fm.live_rows(store)), 0)
        self.assertIn("marked that as wrong", res["reply_text"])

    def test_G1b_thats_wrong_from_cited_row(self):
        store, log, _ = fresh()
        old = seed_like(store)
        res = fm.correct(store, "that's wrong", date=D, log=log,
                         last_cited_ids=[old["id"]])
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(log["entries"][0]["reason"], "wrong")

    def test_G1c_no_matching_row_changes_nothing(self):
        store, log, _ = fresh()
        res = fm.correct(store, "that's wrong, I never liked The Neon Owls",
                         date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertEqual(len(store["rows"]), 0)
        self.assertIn("don't have that in my memory", res["reply_text"])

    def test_G1d_bare_thats_wrong_asks_which(self):
        store, log, _ = fresh()
        seed_like(store)
        res = fm.correct(store, "that's wrong", date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertEqual(len(fm.live_rows(store)), 1)
        self.assertIn("Which one do you mean", res["reply_text"])

    def test_G2_birthday_correction(self):
        store, log, _ = fresh()
        old = fm.store_row(store, "User's birthday is June 30",
                           importance=90, confidence=95, source="seed",
                           topic="June 30", date="2026-01-05")
        res = fm.correct(store, "my birthday is actually June 3, not June 30",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["text"], "User's birthday is June 30")
        self.assertEqual(log["entries"][0]["reason"], "wrong")
        self.assertEqual(fm.live_rows(store)[0]["text"],
                         "User's birthday is June 3")

    def test_H1_forget_a_named_thing(self):
        store, log, _ = fresh()
        row = seed_like(store)
        res = fm.correct(store, "forget that I like The Neon Owls",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(row["status"], "hidden")
        self.assertIsNotNone(row["hidden_at"])
        self.assertEqual(len(fm.live_rows(store)), 0)
        self.assertEqual(fm.retrieve(store, "do I like The Neon Owls"), [])
        self.assertIn("won't bring that up", res["reply_text"])

    def test_H2_bare_forget_it_changes_nothing(self):
        store, log, _ = fresh()
        row = seed_like(store)
        res = fm.correct(store, "forget it", date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertEqual(row["status"], "live")
        self.assertEqual(len(log["entries"]), 0)
        self.assertEqual(len(store["rows"]), 1)
        res2 = fm.correct(store, "never mind", date=D, log=log)
        self.assertFalse(res2["changed"])
        self.assertEqual(row["status"], "live")

    def test_H3_forget_everything_about_a_topic(self):
        store, log, _ = fresh()
        seed_like(store)
        fm.store_row(store, "Something that happened: saw The Neon Owls live",
                     kind="episodic", importance=70, confidence=85,
                     source="seed", topic="The Neon Owls", date="2026-01-05")
        fm.store_row(store, "Remember The Neon Owls tickets", importance=60,
                     confidence=70, source="seed", topic="The Neon Owls",
                     date="2026-01-05")
        res = fm.correct(store, "forget everything about The Neon Owls",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(len(fm.hidden_rows(store)), 3)
        markers = fm.hidden_topic_markers(store)
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["topic"], "The Neon Owls")
        self.assertEqual(fm.retrieve(store, "do I like The Neon Owls"), [])
        self.assertTrue(fm.verify(store)["holds"])

    def test_H4_forget_everything_is_refused(self):
        store, log, _ = fresh()
        seed_like(store)
        res = fm.correct(store, "forget everything", date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertEqual(len(fm.live_rows(store)), 1)
        self.assertIn("tell me exactly what", res["reply_text"])

    def test_H5_unhide_brings_it_back(self):
        store, log, _ = fresh()
        row = seed_like(store)
        fm.correct(store, "forget everything about The Neon Owls",
                   date=D, log=log)
        self.assertEqual(row["status"], "hidden")
        res = fm.correct(store, "remember The Neon Owls again", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(row["status"], "live")
        self.assertIsNone(row["hidden_at"])
        self.assertEqual(fm.hidden_topic_markers(store), [])
        self.assertEqual(len(fm.retrieve(store, "The Neon Owls")), 1)

    def test_I1_merge_two_rows(self):
        store, log, _ = fresh()
        first = seed_like(store, "The Neon Owls")
        second = fm.store_row(store, "User likes music: Neon Owls",
                              importance=70, confidence=80, source="seed",
                              topic="Neon Owls", date="2026-01-06",
                              polarity="like")
        res = fm.correct(
            store, "The Neon Owls and Neon Owls are the same thing",
            date=D, log=log)
        self.assertTrue(res["changed"])
        merged = [r for r in store["rows"] if r["status"] == "merged"]
        self.assertEqual(len(merged), 1)
        winner_id = merged[0]["merged_into"]
        winner = fm.get_row(store, winner_id)
        self.assertEqual(winner["confirmations"], 1)
        self.assertIn(merged[0]["id"], winner["merged_from"])
        self.assertTrue(fm.verify(store)["holds"])

    def test_I2_split_them_back_apart(self):
        store, log, _ = fresh()
        seed_like(store, "The Neon Owls")
        fm.store_row(store, "User likes music: Neon Owls", importance=70,
                     confidence=80, source="seed", topic="Neon Owls",
                     date="2026-01-06", polarity="like")
        fm.correct(store, "The Neon Owls and Neon Owls are the same thing",
                   date=D, log=log)
        res = fm.correct(store, "those are different", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(len(fm.live_rows(store)), 2)
        self.assertEqual(len([r for r in store["rows"]
                              if r["status"] == "merged"]), 0)

    def test_J1_dont_talk_about_a_person(self):
        store, log, _ = fresh()
        seed_girlfriend(store, "Jordan Lee")
        fm.store_row(store, "Person mentioned: Jordan Lee",
                     kind="associative", importance=70, confidence=90,
                     source="seed", topic="Jordan Lee", date="2026-01-05")
        fm.store_row(store, "Something that happened: met Jordan Lee",
                     kind="episodic", importance=70, confidence=85,
                     source="seed", topic="Jordan Lee", date="2026-01-05")
        res = fm.correct(store, "don't talk about Jordan Lee anymore",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(len(fm.hidden_rows(store)), 3)
        self.assertEqual(len(fm.hidden_topic_markers(store)), 1)

    def test_J2_not_friends_anymore_only_relationship_row(self):
        store, log, _ = fresh()
        rel = fm.store_row(store, "User's friend is Jordan Lee",
                           kind="associative", importance=90, confidence=95,
                           source="seed", topic="Jordan Lee", date="2026-01-05",
                           relation="friend")
        person = fm.store_row(store, "Person mentioned: Jordan Lee",
                              kind="associative", importance=70,
                              confidence=90, source="seed", topic="Jordan Lee",
                              date="2026-01-05")
        event = fm.store_row(store, "Something that happened: met Jordan Lee",
                             kind="episodic", importance=70, confidence=85,
                             source="seed", topic="Jordan Lee",
                             date="2026-01-05")
        res = fm.correct(store, "Jordan Lee isn't my friend anymore",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(rel["status"], "superseded")
        self.assertEqual(person["status"], "live")
        self.assertEqual(event["status"], "live")

    def test_K1_cancel_a_reminder(self):
        store, log, _ = fresh()
        row = fm.store_row(store, "Reminder: buy milk", kind="procedural",
                           importance=60, confidence=90, source="seed",
                           topic="buy milk", date="2026-01-05")
        res = fm.correct(store, "cancel my reminder to buy milk",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(row["status"], "superseded")

    def test_L1_event_correction(self):
        store, log, _ = fresh()
        old = fm.store_row(store, "Something that happened: my car broke down",
                           kind="episodic", importance=70, confidence=85,
                           source="seed", topic="my car broke down",
                           date="2026-01-05")
        res = fm.correct(store, "my car didn't break down, it was my bike",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(log["entries"][0]["reason"], "wrong")
        self.assertIn("bike", fm.live_rows(store)[0]["text"])

    def test_M1_stop_being_sarcastic(self):
        store, log, _ = fresh()
        row = fm.store_row(store, "Self-voice: sarcasm", importance=70,
                           confidence=90, source="seed", topic="sarcasm",
                           date="2026-01-05")
        res = fm.correct(store, "stop being sarcastic", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(row["status"], "superseded")
        self.assertEqual(len(fm.live_rows(store)), 0)

    def test_N1_question_never_corrects(self):
        store, log, _ = fresh()
        row = seed_like(store)
        res = fm.correct(store, "did I stop liking The Neon Owls?",
                         date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertEqual(row["status"], "live")
        self.assertEqual(len(log["entries"]), 0)

    def test_N2_third_person_quote_never_corrects(self):
        store, log, _ = fresh()
        row = seed_like(store)
        res = fm.correct(store, "Sam said she doesn't like The Neon Owls",
                         date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertEqual(row["status"], "live")

    def test_N3_hypothetical_never_corrects(self):
        store, log, _ = fresh()
        row = seed_like(store)
        res = fm.correct(store, "what if I didn't like The Neon Owls?",
                         date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertEqual(row["status"], "live")

    def test_guest_turn_never_corrects(self):
        store, log, _ = fresh()
        row = seed_like(store)
        res = fm.correct(store, "I don't like The Neon Owls anymore",
                         speaker="guest", date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertEqual(row["status"], "live")
        self.assertEqual(len(log["entries"]), 0)

    def test_partial_name_ambiguous_asks_which_jordan(self):
        store, log, _ = fresh()
        seed_girlfriend(store, "Robin Hale")
        fm.store_row(store, "User's best friend is Robin Voss",
                     kind="associative", importance=90, confidence=95,
                     source="seed", topic="Robin Voss", date="2026-01-05",
                     relation="best friend")
        res = fm.correct(store, "Robin isn't my girlfriend anymore",
                         date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertIn("Which one do you mean", res["reply_text"])
        self.assertEqual(len(fm.live_rows(store)), 2)

    def test_partial_name_unique_first_name_matches(self):
        store, log, _ = fresh()
        row = seed_girlfriend(store, "Robin Hale")
        res = fm.correct(store, "Robin isn't my girlfriend anymore",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(row["status"], "superseded")

    def test_multi_clause_turn_applies_both(self):
        store, log, _ = fresh()
        like = seed_like(store)
        gf = seed_girlfriend(store)
        res = fm.correct(
            store,
            "I don't like The Neon Owls anymore and my girlfriend is "
            "Alex Rivera now",
            date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(len(res["applied"]), 2)
        self.assertEqual(like["status"], "superseded")
        self.assertEqual(gf["status"], "superseded")
        self.assertEqual(len(fm.live_rows(store)), 2)
        self.assertTrue(fm.verify(store)["holds"])

    def test_correction_log_entry_shape(self):
        store, log, _ = fresh()
        seed_like(store)
        fm.correct(store, "I don't like The Neon Owls anymore", date=D, log=log)
        entry = log["entries"][0]
        for field in ("raw_clause", "action", "target", "reason", "date"):
            self.assertIn(field, entry)
        self.assertEqual(entry["raw_clause"],
                         "I don't like The Neon Owls anymore")
        self.assertEqual(entry["action"], "supersede")
        self.assertEqual(entry["date"], D)
        self.assertEqual(entry["target_row_id"], 1)
        self.assertEqual(entry["new_row_id"], 2)

    def test_vague_only_value_matches_nothing(self):
        store, log, _ = fresh()
        seed_like(store)
        res = fm.correct(store, "I don't like stuff anymore", date=D, log=log)
        self.assertFalse(res["changed"])
        self.assertEqual(len(fm.live_rows(store)), 1)

    def test_apology_correction_supersedes_never_sorry_row(self):
        # V40, friend check Finding 1: "Actually Alex did
        # apologise and paid for the repair." — the realistic
        # correction was silently dropped: correct() applied
        # nothing and learn_turn() stored nothing, so the old
        # "never said sorry" row stayed live. The bridge is
        # apologise/sorry: the new text asserts an apology, the
        # old row asserts none was ever given.
        store, log, _ = fresh()
        old = fm.store_row(
            store, "My friend Alex borrowed my camera and broke "
            "it and never said sorry.",
            kind="semantic", importance=89, confidence=70,
            source="seed", topic="", date="2026-01-05")
        res = fm.correct(
            store, "Actually Alex did apologise and paid for the "
            "repair.", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertTrue(res["reply_text"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["superseded_by"], 2)
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(
            live[0]["text"],
            "Actually Alex did apologise and paid for the repair")
        self.assertEqual(live[0]["topic"], "Alex")
        got = fm.retrieve(store, "What do you think of Alex now?")
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["row"]["id"], 2)
        self.assertNotEqual(got[0]["row"]["status"], "superseded")

    def test_apology_correction_leaves_unrelated_rows_live(self):
        # The target is only the row carrying the never-apologised
        # claim — a row about the same person that says nothing
        # about an apology is NOT swept ("Alex texted me" stays).
        store, log, _ = fresh()
        old = fm.store_row(
            store, "My friend Alex borrowed my camera and broke "
            "it and never said sorry.",
            kind="semantic", importance=89, confidence=70,
            source="seed", topic="", date="2026-01-05")
        other = fm.store_row(
            store, "Alex texted me.",
            kind="semantic", importance=56, confidence=70,
            source="seed", topic="", date="2026-01-05")
        fm.correct(store, "Actually Alex did apologise and paid "
                   "for the repair.", date=D, log=log)
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(other["status"], "live")

    def test_apology_correction_needs_a_never_sorry_row(self):
        # No live row says Alex never apologised, so there is
        # nothing to supersede — but the apology fact itself is
        # still stored (once), and the unrelated like row stays.
        store, log, _ = fresh()
        like = seed_like(store, "green")
        res = fm.correct(store, "Actually Alex did apologise.",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(like["status"], "live")
        self.assertIn("Alex did apologise",
                      " ".join(r["text"] for r in store["rows"]))

    def test_bare_apology_is_not_a_correction(self):
        # "actually" is the correction marker: a bare "Alex
        # apologised" is a new fact for ordinary learning, not a
        # correction — correct() applies nothing and leaves the
        # turn for learn_turn.
        store, log, _ = fresh()
        old = fm.store_row(
            store, "My friend Alex borrowed my camera and broke "
            "it and never said sorry.",
            kind="semantic", importance=89, confidence=70,
            source="seed", topic="", date="2026-01-05")
        res = fm.correct(store, "Alex apologised and paid for the "
                         "repair.", date=D, log=log)
        self.assertEqual(res["applied"], [])
        self.assertEqual(res["reply_text"], "")
        self.assertEqual(old["status"], "live")

    def test_apology_correction_american_spelling(self):
        store, log, _ = fresh()
        old = fm.store_row(
            store, "My friend Alex borrowed my camera and broke "
            "it and never said sorry.",
            kind="semantic", importance=89, confidence=70,
            source="seed", topic="", date="2026-01-05")
        res = fm.correct(store, "Actually Alex did apologize and "
                         "paid for the repair.", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")

    def test_apology_correction_needs_the_person_named(self):
        # "Actually he did apologise" names nobody: no target
        # can be resolved, so nothing is corrected.
        store, log, _ = fresh()
        old = fm.store_row(
            store, "My friend Alex borrowed my camera and broke "
            "it and never said sorry.",
            kind="semantic", importance=89, confidence=70,
            source="seed", topic="", date="2026-01-05")
        res = fm.correct(store, "Actually he did apologise.",
                         date=D, log=log)
        self.assertEqual(res["applied"], [])
        self.assertEqual(old["status"], "live")


class TestRetrieval(unittest.TestCase):
    def test_no_age_term_old_important_beats_new_trivia(self):
        store, _, _ = fresh()
        old = fm.store_row(store, "User's favourite colour is deep violet",
                           importance=95, confidence=90, source="seed",
                           topic="deep violet", date="2021-06-01")
        new = fm.store_row(store, "User's favourite snack is plain toast",
                           importance=55, confidence=70, source="seed",
                           topic="plain toast", date="2026-11-07")
        results = fm.retrieve(store, "favourite")
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["row"]["id"], old["id"],
                         "5-year-old high-importance row must outrank "
                         "5-minute-old trivia")
        self.assertGreater(results[0]["score"], results[1]["score"])

    def test_query_time_score_has_no_date_input(self):
        params = list(inspect.signature(fm.query_time_score).parameters)
        self.assertNotIn("date", params)
        self.assertNotIn("age", params)
        self.assertNotIn("created", params)
        old = fm.query_time_score(0.9, 95, 0, 90)
        new = fm.query_time_score(0.9, 55, 0, 70)
        self.assertGreater(old, new)
        # Exact weights: 0.45*rel + 0.30*imp + 0.15*freq + 0.10*conf.
        self.assertAlmostEqual(fm.query_time_score(1.0, 100, 0, 100), 0.85)
        self.assertAlmostEqual(
            fm.query_time_score(0.0, 0, 0, 0), 0.0)

    def test_abstention_on_unrelated_query(self):
        store, _, _ = fresh()
        seed_like(store)
        self.assertEqual(fm.retrieve(store, "quantum flux capacitor zebras"), [])
        # And with a very high threshold even a real match abstains.
        self.assertEqual(fm.retrieve(store, "The Neon Owls", threshold=0.99), [])

    def test_retrieval_returns_relevant_row(self):
        store, _, _ = fresh()
        seed_like(store)
        results = fm.retrieve(store, "what music do I like")
        self.assertEqual(len(results), 1)
        self.assertIn("Neon Owls", results[0]["row"]["text"])
        self.assertGreaterEqual(results[0]["score"], 0.40)

    def test_hidden_rows_never_retrieved(self):
        store, log, _ = fresh()
        seed_like(store)
        fm.correct(store, "forget that I like The Neon Owls", date=D, log=log)
        self.assertEqual(fm.retrieve(store, "The Neon Owls"), [])
        self.assertEqual(fm.retrieve(store, "music I like"), [])

    def test_superseded_rows_never_retrieved(self):
        store, log, _ = fresh()
        seed_like(store)
        fm.correct(store, "I don't like The Neon Owls anymore", date=D, log=log)
        results = fm.retrieve(store, "The Neon Owls")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["row"]["polarity"], "dislike")

    def test_mmr_stops_near_duplicates_filling_prompt(self):
        store, _, _ = fresh()
        for text in ("User likes coffee", "User likes coffee a lot",
                     "User likes coffee very much", "User likes hot coffee",
                     "User likes black coffee"):
            fm.store_row(store, text, importance=60, confidence=80,
                         source="seed", topic="coffee", date=D, polarity="like")
        fm.store_row(store, "User likes tea", importance=60, confidence=80,
                     source="seed", topic="tea", date=D, polarity="like")
        results = fm.retrieve(store, "likes coffee tea", top_k=3)
        texts = [d["row"]["text"] for d in results]
        self.assertIn("User likes tea", texts,
                      "MMR should let the distinct row through, not five "
                      "near-duplicates")

    def test_mmr_keeps_the_answer_row_that_resembles_the_question(self):
        # Phase 2 live test, Nov 21: "What is my neighbour's
        # dog's favourite food?" answered "I do not remember"
        # though the chicken fact was stored — BM25 ranked it
        # #2, but MMR dropped it. The fused scores are RRF
        # values (at most ~0.03) while the similarity is 0..1,
        # so compared raw the similarity term was ~30x the
        # relevance term and MMR picked for DISSIMILARITY: a
        # row that resembles the question — which is exactly
        # what a good answer row does — was penalised out. The
        # near-duplicate cat fact must still not crowd the
        # answer out, and the distinct rows must still surface.
        store, _, _ = fresh()
        fm.store_row(store, "User's name is Bunny",
                     importance=95, confidence=95, source="seed",
                     topic="Bunny", date=D)
        fm.store_row(store, "My neighbour's dog's favourite food "
                     "is chicken", importance=75, confidence=90,
                     source="seed", topic="chicken", date=D)
        fm.store_row(store, "My neighbour's cat's favourite food "
                     "is tuna", importance=75, confidence=90,
                     source="seed", topic="tuna", date=D)
        for text in ("Three things to remember from the shelter "
                     "work, so they stick.",
                     "New project, different from the shelter: a "
                     "small chicken coop for 6 hens.",
                     "Good catch on the beam count — 4 perimeter "
                     "beams is right."):
            fm.store_row(store, text, importance=70, confidence=80,
                         source="seed", topic="shelter", date=D)
        results = fm.retrieve(
            store, "What is my neighbour's dog's favourite food?",
            top_k=8)
        texts = [d["row"]["text"] for d in results]
        self.assertIn("My neighbour's dog's favourite food is "
                      "chicken", texts)

    def test_vector_leg_seam_none_means_keyword_only(self):
        store, _, _ = fresh()
        seed_like(store)
        self.assertIn("keyword-only", fm.embedder_status(None))
        self.assertIn("keyword-only", fm.diagnostics(store)["embedder"])
        self.assertEqual(fm.diagnostics(store)["vector_leg"],
                         "off (keyword-only)")

    def test_vector_leg_seam_with_fake_embedder(self):
        store, _, _ = fresh()
        fm.store_row(store, "User's favourite colour is deep violet",
                     importance=90, confidence=90, source="seed",
                     topic="deep violet", date=D)
        fm.store_row(store, "User likes plain toast", importance=60,
                     confidence=70, source="seed", topic="plain toast",
                     date=D, polarity="like")

        def fake_embedder(text):
            # Tiny stand-in: violet direction vs everything else.
            return [1.0, 0.0] if "violet" in text.lower() else [0.0, 1.0]

        self.assertIn("active", fm.embedder_status(fake_embedder))
        results = fm.retrieve(store, "violet colour", embedder=fake_embedder)
        self.assertTrue(results)
        self.assertIn("violet", results[0]["row"]["text"])

    def test_none_returning_embedder_falls_back_to_keywords(self):
        """A raw embedder that returns None (no raise) used to
        zero every vector score silently. Now the query check
        raises into the plain fallback and retrieval still
        answers by keywords."""
        store, _, _ = fresh()
        fm.store_row(store, "User's favourite colour is deep violet",
                     importance=90, confidence=90, source="seed",
                     topic="deep violet", date=D)
        results = fm.retrieve(store, "violet colour",
                              embedder=lambda _t: None)
        self.assertTrue(results)
        self.assertIn("violet", results[0]["row"]["text"])

    def test_pair_similarity_none_embedder_falls_back_to_jaccard(self):
        sim, measure = fm._pair_similarity(
            "deep violet", "violet colour", embedder=lambda _t: None)
        self.assertEqual(measure, "jaccard")
        self.assertGreater(sim, 0.0)

    def test_frequency_counts_distinct_days_not_raw_hits(self):
        store, _, _ = fresh()
        row = seed_like(store)
        fm.record_access(store, row["id"], date="2026-11-01")
        fm.record_access(store, row["id"], date="2026-11-01")
        fm.record_access(store, row["id"], date="2026-11-01")
        self.assertEqual(row["frequency"], 1)
        fm.record_access(store, row["id"], date="2026-11-02")
        self.assertEqual(row["frequency"], 2)
        self.assertFalse(fm.record_access(store, 9999, date="2026-11-02"))


class TestColdAndPointInTime(unittest.TestCase):
    def test_cold_search_finds_superseded_row(self):
        store, log, _ = fresh()
        seed_girlfriend(store, "Jordan Lee", date="2021-06-01")
        fm.correct(store, "Alex Rivera is my girlfriend now",
                   date="2023-02-01", log=log)
        found = fm.search_cold(store, "Jordan Lee")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["row"]["text"],
                         "User's girlfriend is Jordan Lee")
        self.assertEqual(found[0]["status"], "superseded")
        self.assertEqual(found[0]["label"], "2021–2023")

    def test_cold_search_never_returns_hidden_by_default(self):
        store, log, _ = fresh()
        seed_like(store)
        fm.correct(store, "forget that I like The Neon Owls", date=D, log=log)
        self.assertEqual(fm.search_cold(store, "The Neon Owls"), [])
        found = fm.search_cold(store, "The Neon Owls", include_hidden=True)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["status"], "hidden")

    def test_point_in_time_answer_carries_date_label(self):
        store, log, _ = fresh()
        seed_girlfriend(store, "Jordan Lee", date="2021-06-01")
        fm.correct(store, "Alex Rivera is my girlfriend now",
                   date="2023-02-01", log=log)
        answer = fm.answer_point_in_time(
            store, "who was my girlfriend in 2022?")
        self.assertEqual(answer["year"], 2022)
        self.assertIn("Jordan Lee", answer["answer"])
        self.assertIn("2021", answer["answer"])
        self.assertIn("2023", answer["answer"])
        self.assertIn("Back then", answer["answer"])

    def test_point_in_time_with_no_row_says_i_dont_know(self):
        store, _, _ = fresh()
        answer = fm.answer_point_in_time(store, "who was my girlfriend in 2019?")
        self.assertEqual(answer["answer"], "I don't know.")
        self.assertEqual(answer["rows"], [])

    def test_point_in_time_never_answers_hidden_topics(self):
        store, log, _ = fresh()
        seed_girlfriend(store, "Jordan Lee", date="2021-06-01")
        fm.correct(store, "don't talk about Jordan Lee anymore", date=D, log=log)
        answer = fm.answer_point_in_time(
            store, "who was my girlfriend in 2021?")
        self.assertTrue(answer["hidden_topic"])
        self.assertIn("don't bring that up", answer["answer"])
        self.assertNotIn("Jordan Lee", answer["answer"])

    def test_rollup_moves_rows_to_cold_and_keeps_them(self):
        store, log, _ = fresh()
        first = seed_like(store, "The Neon Owls")
        second = fm.store_row(store, "User likes tea", importance=60,
                              confidence=70, source="seed", topic="tea",
                              date=D, polarity="like")
        summary = fm.rollup_rows(store, [first["id"], second["id"]],
                                 "Daily summary: likes noted.", date=D, log=log)
        self.assertEqual(first["status"], "rolled_up")
        self.assertEqual(second["status"], "rolled_up")
        self.assertEqual(summary["status"], "live")
        self.assertEqual(len(fm.search_cold(store, "Neon Owls")), 1)
        self.assertTrue(fm.verify(store)["holds"])


class TestPeople(unittest.TestCase):
    def test_recall_by_told_name(self):
        _, _, people = fresh()
        fm.remember_person(people, "Sam Okafor", note="met at the market",
                           speaker_role="owner", date="2026-01-05")
        found = fm.lookup_person(people, "Sam Okafor")
        self.assertIsNotNone(found)
        self.assertEqual(found["name"], "Sam Okafor")
        self.assertIn("met at the market", found["notes"])
        self.assertEqual(found["mentions"], 1)

    def test_recall_is_case_insensitive_and_first_name_when_unique(self):
        _, _, people = fresh()
        fm.remember_person(people, "Casey Morgan", speaker_role="owner",
                           date="2026-01-05")
        self.assertIsNotNone(fm.lookup_person(people, "casey morgan"))
        self.assertIsNotNone(fm.lookup_person(people, "Casey"))

    def test_first_name_ambiguous_returns_none(self):
        _, _, people = fresh()
        fm.remember_person(people, "Robin Hale", speaker_role="owner",
                           date="2026-01-05")
        fm.remember_person(people, "Robin Voss", speaker_role="owner",
                           date="2026-01-05")
        self.assertIsNone(fm.lookup_person(people, "Robin"))
        self.assertIsNotNone(fm.lookup_person(people, "Robin Hale"))

    def test_speaker_role_tracking(self):
        _, _, people = fresh()
        fm.remember_person(people, "Alex Rivera", speaker_role="owner",
                           date="2026-01-05")
        fm.remember_person(people, "Alex Rivera",
                           note="Alex said hello",
                           speaker_role="named other", date="2026-01-06")
        fm.remember_person(people, "Alex Rivera", speaker_role="unknown guest",
                           date="2026-01-07")
        record = fm.lookup_person(people, "Alex Rivera")
        self.assertEqual(record["roles"]["owner"], 1)
        self.assertEqual(record["roles"]["named other"], 1)
        self.assertEqual(record["roles"]["unknown guest"], 1)
        self.assertEqual(record["mentions"], 3)

    def test_forget_this_person_hides_the_record(self):
        _, _, people = fresh()
        fm.remember_person(people, "Jordan Lee", speaker_role="owner",
                           date="2026-01-05")
        hidden = fm.forget_person(people, "Jordan Lee")
        self.assertIsNotNone(hidden)
        self.assertTrue(hidden["hidden"])
        self.assertIsNone(fm.lookup_person(people, "Jordan Lee"))
        self.assertIsNotNone(fm.lookup_person(people, "Jordan Lee",
                                              include_hidden=True))
        self.assertEqual(fm.list_people(people), [])
        self.assertEqual(len(fm.list_people(people, include_hidden=True)), 1)

    def test_unhide_person_brings_record_back(self):
        _, _, people = fresh()
        fm.remember_person(people, "Jordan Lee", speaker_role="owner",
                           date="2026-01-05")
        fm.forget_person(people, "Jordan Lee")
        fm.unhide_person(people, "Jordan Lee")
        self.assertIsNotNone(fm.lookup_person(people, "Jordan Lee"))

    def test_forget_unknown_person_returns_none(self):
        _, _, people = fresh()
        self.assertIsNone(fm.forget_person(people, "Nobody Here"))

    def test_people_are_not_owner_memories(self):
        store, _, people = fresh()
        fm.remember_person(people, "Sam Okafor", speaker_role="owner",
                           date="2026-01-05")
        self.assertEqual(len(store["rows"]), 0)
        seed_like(store)
        self.assertEqual(len(people["people"]), 1)
        self.assertNotIn("Sam Okafor", [r["text"] for r in store["rows"]])

    def test_detect_introduction_only_explicit_phrasing(self):
        # Fix 4: the talk path records a person only from an
        # explicit introduction — never a passing mention.
        # (V12: invented names here — the packager's scrub turns
        # the real names into "the owner", which the parser does
        # not detect as a name, so these inputs must scrub to a
        # name-shaped placeholder like "Friend One".)
        self.assertEqual(
            fm.detect_introduction("My name is Alex Rivera"),
            ("Alex Rivera", "owner", ""))
        self.assertEqual(
            fm.detect_introduction("Hi, I'm Violet Mallory."),
            ("Violet Mallory", "owner", ""))
        self.assertEqual(
            fm.detect_introduction("Please call me Sam Okafor."),
            ("Sam Okafor", "owner", ""))
        self.assertEqual(
            fm.detect_introduction("This is Violet, my girlfriend."),
            ("Violet", "named other", "my girlfriend"))
        self.assertEqual(
            fm.detect_introduction("This is Jordan Lee, she designed you."),
            ("Jordan Lee", "owner", ""))
        # Passing mentions and lowercase non-names never count.
        self.assertIsNone(fm.detect_introduction(
            "Alex Rivera likes tea and purple carrots."))
        self.assertIsNone(fm.detect_introduction("I'm happy today."))
        self.assertIsNone(fm.detect_introduction("This is a test."))
        self.assertIsNone(fm.detect_introduction("My name is not "
                                                 "important."))
        self.assertIsNone(fm.detect_introduction(""))

    def test_detect_introduction_neighbour_and_uncle_are_named_other(
            self):
        # Defect A, 2026-11-11: "neighbour" and "uncle" were not
        # in the relation list, so Mara and Joe were both filed
        # as the OWNER — and the brain was then told it was
        # talking to Mara on every turn.
        self.assertEqual(
            fm.detect_introduction("This is Mara, my neighbour."),
            ("Mara", "named other", "my neighbour"))
        self.assertEqual(
            fm.detect_introduction("This is Joe, my uncle."),
            ("Joe", "named other", "my uncle"))
        self.assertEqual(
            fm.detect_introduction("This is Priya, my aunt."),
            ("Priya", "named other", "my aunt"))
        # The "X is my <relation>" shape is filed by the plural
        # detector, not the singular one.
        self.assertIn(
            ("Mara", "named other", "my neighbour"),
            fm.detect_introductions("Mara is my neighbour."))
        # ...and it files a relation row even with the sentence
        # period on it (the old anchored pattern needed the
        # relation at the very end, so a trailing "." broke it
        # for every relation, old list included).
        shaped = fm.classify_turn("Mara is my neighbour.")
        self.assertIsNotNone(shaped)
        self.assertEqual(shaped["relation"], "neighbour")
        self.assertEqual(shaped["topic"], "Mara")

    def test_detect_introduction_unlisted_relation_is_named_other(
            self):
        # Defect A, 2026-11-11: a relation word the list never
        # thought of still counts — it is never the owner.
        self.assertEqual(
            fm.detect_introduction("This is Priya, my landlord."),
            ("Priya", "named other", "my landlord"))

    def test_detect_introduction_this_is_me_is_owner(self):
        # Defect A, 2026-11-11: only a told owner relation —
        # or an explicit "this is me" — marks the owner.
        self.assertEqual(
            fm.detect_introduction("This is me, Bunny."),
            ("Bunny", "owner", ""))
        self.assertIsNone(fm.detect_introduction("This is me."))

    def test_identity_context_two_owners_names_no_owner(self):
        # Defect A, 2026-11-11: a book with two owner-flagged
        # people (the corrupt state defect A created) must not
        # claim to be talking to either of them.
        _, _, people = fresh()
        fm.remember_person(people, "Mara", speaker_role="owner",
                           date="2026-01-05")
        fm.remember_person(people, "Joe", speaker_role="owner",
                           date="2026-01-05")
        self.assertNotIn("talking to",
                         fm.identity_context(people, "hello"))
        # One owner is fine — the line comes back.
        _, _, one = fresh()
        fm.remember_person(one, "Bunny", speaker_role="owner",
                           date="2026-01-05")
        self.assertEqual(fm.identity_context(one, "hello"),
                         "You are talking to Bunny.")

    def test_pronoun_rewrite_mid_sentence(self):
        # Defect B, 2026-11-11: the rewrite only fired at
        # sentence starts, so "...and she likes blueberry
        # bread" never became a shaped like row.
        _, _, people = fresh()
        fm.remember_person(people, "Mara", speaker_role="named other",
                           note="my neighbour", date="2026-01-05")
        self.assertEqual(
            fm.resolve_pronoun_subjects(
                "This is Mara, my neighbour. She keeps bees, and "
                "she likes blueberry bread.", people),
            "This is Mara, my neighbour. Mara keeps bees, and "
            "Mara likes blueberry bread.")
        self.assertEqual(
            fm.resolve_pronoun_subjects(
                "Mara is my neighbour, she likes blueberry bread.",
                people),
            "Mara is my neighbour, Mara likes blueberry bread.")
        # Two people in play: no guess, the pronoun stays.
        fm.remember_person(people, "Joe", speaker_role="named other",
                           note="my uncle", date="2026-01-05")
        self.assertEqual(
            fm.resolve_pronoun_subjects(
                "Mara and Joe came over, and she likes cake.",
                people),
            "Mara and Joe came over, and she likes cake.")

    def test_like_recall_answers_the_newest_like(self):
        # Day-2 quiz, 2026-11-11: after "Actually, Mara likes
        # lemon cake now instead of blueberry bread", the
        # deterministic recall still answered blueberry bread —
        # it returned likes[0], the OLDEST like row, even though
        # the lemon-cake row was stored. A later like replaces
        # an earlier one for "What does X like?".
        # V28: the shaped row keeps only the new value — the
        # old one is recorded by the supersede path, not in
        # the row's text, so the recall never answers with the
        # superseded value in it.
        store, _, people = fresh()
        fm.remember_person(people, "Mara", speaker_role="named other",
                           note="my neighbour", date="2026-01-05")
        fm.learn_turn(store,
                      "This is Mara, my neighbour. She keeps bees, and "
                      "she likes blueberry bread.", date=D, people=people)
        fm.learn_turn(store,
                      "Actually, Mara likes lemon cake now instead of "
                      "blueberry bread.", date=D, people=people)
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What does Mara like?"),
            "Mara likes: lemon cake.")
        # One like only: still answered, same as before.
        store2, _, people2 = fresh()
        fm.remember_person(people2, "Mara", speaker_role="named other",
                           note="my neighbour", date="2026-01-05")
        fm.learn_turn(store2,
                      "This is Mara, my neighbour. She keeps bees, and "
                      "she likes blueberry bread.", date=D, people=people2)
        self.assertEqual(
            fm.answer_people_question(store2, people2,
                                      "What does Mara like?"),
            "Mara likes: blueberry bread.")

    def test_used_to_like_answers_the_superseded_like(self):
        # D13 (Phase 2 live, Nov 21): "What did Mara used to
        # like?" The current-like branch reads live rows only
        # and retrieve() never serves superseded rows, so a past
        # like was unanswerable in chat — the comment on the
        # likes branch promises a "history search" that never
        # existed in the talk path. The most recent superseded
        # like answers it now.
        store, log, people = fresh()
        fm.remember_person(people, "Mara", speaker_role="named other",
                           note="my neighbour", date="2026-01-05")
        fm.learn_turn(store,
                      "This is Mara, my neighbour. She keeps bees, and "
                      "she likes blueberry bread.", date=D, people=people)
        fm.correct(store, "Mara likes lemon cake now instead of "
                   "blueberry bread.", date=D, log=log)
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What did Mara used to like?"),
            "Mara used to like blueberry bread.")
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What does Mara like?"),
            "Mara likes: lemon cake.")

    def test_used_to_like_says_i_dont_know_when_no_past_like(self):
        # One like, never changed: there is no past like, so a
        # plain "I don't know" — never the current like dressed
        # up as a past one, never a guess.
        store, _, people = fresh()
        fm.remember_person(people, "Mara", speaker_role="named other",
                           note="my neighbour", date="2026-01-05")
        fm.learn_turn(store,
                      "This is Mara, my neighbour. She keeps bees, and "
                      "she likes blueberry bread.", date=D, people=people)
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What did Mara used to like?"),
            "I don't know what Mara used to like yet — you "
            "haven't told me.")

    def test_used_to_like_stays_with_the_right_sam(self):
        # The brother's past like must never answer for the work
        # Sam, and the work Sam — whose fishing is still live,
        # never changed — has no past like to report.
        store, log, people = fresh()
        fm.learn_turn(store, "My brother Sam likes fishing.",
                      speaker="owner", date=D, people=people)
        fm.learn_turn(store, "Sam from work likes fishing.",
                      speaker="owner", date=D, people=people)
        fm.correct(store, "My brother Sam likes swimming now instead "
                   "of fishing.", date=D, log=log)
        self.assertEqual(
            fm.answer_people_question(
                store, people, "What did my brother Sam used to like?"),
            "Sam used to like fishing.")
        self.assertEqual(
            fm.answer_people_question(
                store, people, "What did Sam from work used to like?"),
            "I don't know what Sam from work used to like yet — "
            "you haven't told me.")

    def test_bare_relation_like_resolves_to_the_person(self):
        # D15 (Phase 2 live, Nov 21): "What does my cousin
        # like?" answered "I don't know" even though the graph
        # knows Bea is the cousin and Bea likes knitting — a
        # bare relation names no one, so resolve_mention returns
        # "unknown" and the question fell through. The relation
        # resolves to the person first, then their likes are
        # read exactly as a named question does.
        store, _, people = fresh()
        fm.remember_person(people, "Bea", speaker_role="named other",
                           note="my cousin", date="2026-01-05")
        fm.learn_turn(store, "My cousin Bea likes knitting.",
                      speaker="owner", date=D, people=people)
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What does my cousin like?"),
            "Bea likes: knitting.")
        # The named question is unchanged.
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What does Bea like?"),
            "Bea likes: knitting.")
        # And the history branch takes the same path: Bea has
        # no past like, so a plain "I don't know".
        self.assertEqual(
            fm.answer_people_question(
                store, people, "What did my cousin used to like?"),
            "I don't know what my cousin used to like yet — you "
            "haven't told me.")

    def test_my_name_answers_from_the_newest_live_name_row(self):
        # D22 (Phase 2 fix round, Nov 21): "What is my name?"
        # had no deterministic path — it fell through to the
        # brain, which read "my" as itself ("My name is Wren",
        # p4-03 live). The newest live "User's name is X" row
        # answers it now, and a superseded rename (Lucky) can
        # never beat the live one (Bunny).
        store, _, people = fresh()
        fm.store_row(store, "User's name is Lucky", importance=95,
                     confidence=100, source="test", topic="Lucky",
                     date=D, identity_field="name")
        fm.store_row(store, "User's name is Bunny", importance=95,
                     confidence=100, source="test", topic="Bunny",
                     date=D, identity_field="name")
        for q in ("What is my name?", "What's my name?",
                  "Who am I?"):
            self.assertEqual(
                fm.answer_people_question(store, people, q),
                "Your name is Bunny.")

    def test_my_name_never_answers_with_the_apps_name_row(self):
        # The app's old name row ("My name is Wren", topic
        # "my name") shares identity_field "name" with the
        # user's rows — it must never answer as the owner's
        # name. With no "User's name is" row and no owner
        # record, the turn falls through to the brain (None),
        # which answers from the memory rows in prose.
        store, _, people = fresh()
        fm.store_row(store, "My name is Wren, chosen by Bunny.",
                     importance=95, confidence=100, source="test",
                     topic="my name", date=D, identity_field="name")
        self.assertIsNone(
            fm.answer_people_question(store, people,
                                      "What is my name?"))

    def test_deterministic_answers_for_does_where_whats_in(self):
        # Fixer #7, research note #34: "what does X do?"
        # (a row about X with an activity verb), "where is my
        # <thing>?" (a stored location row), "what is in the
        # <place>?" (location rows inverted). Only exact store
        # queries answer; when the store mentions the subject
        # but has no exact row, the turn falls through to the
        # model (None); when the store is silent about the
        # subject entirely, the answer is a plain "I don't
        # know" — never a guess. The rows are taught through
        # learn_turn, as the owner would teach them.
        store, _, people = fresh()
        fm.remember_person(people, "Mara", speaker_role="named other",
                           note="my neighbour", date=D)
        fm.remember_person(people, "Joe", speaker_role="named other",
                           note="my uncle", date=D)
        for turn in (
                "This is Mara, my neighbour. She keeps bees, and "
                "she likes blueberry bread.",
                "This is Joe, my uncle. He fixes old radios and "
                "lives in the yellow house on Cedar Road.",
                "Joe fixes old radios.",
                "My red toolbox lives in the shed.",
                "We had a garden party last Saturday at the old "
                "mill on Cedar Road. Mara brought honey cake."):
            fm.learn_turn(store, turn, date=D, people=people)
        # Does: the clean row answers; the relation word in the
        # question ("Uncle Joe") does not stop it.
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What does Joe do?"),
            "Joe fixes old radios.")
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What does Uncle Joe do?"),
            "Joe fixes old radios.")
        # Mara is mentioned but has no does-row (the learner
        # stores only her like): falls through to the model.
        self.assertIsNone(
            fm.answer_people_question(store, people,
                                      "What does Mara do?"))
        # Sam is mentioned nowhere: a plain "I don't know".
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What does Sam do?"),
            "I don't know what Sam does yet — you haven't "
            "told me.")

        # Where: the location row answers verbatim.
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "Where is my red toolbox?"),
            "My red toolbox lives in the shed.")
        # The bicycle was never mentioned: a plain "I don't
        # know" (on day 2 the 3B and 8B both invented an
        # answer here).
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "Where is my blue bicycle?"),
            "I don't know where your blue bicycle is yet — "
            "you haven't told me.")
        # The old mill is mentioned (row 5) but has no
        # location row: falls through — the model answered
        # this right from retrieval on day 2, and the
        # deterministic layer must not take a right answer
        # away.
        self.assertIsNone(
            fm.answer_people_question(store, people,
                                      "Where is the old mill?"))
        # Joe's location lives in a compound row, not a simple
        # location row — the retest extension answers it from
        # the compound row itself (second pass in
        # _where_answer): the row is the owner's own words,
        # and it says plainly where Joe lives.
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "Where does Joe live?"),
            "This is Joe, my uncle. He fixes old radios and "
            "lives in the yellow house on Cedar Road.")
        # What's in: the location row inverted.
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What is in the shed?"),
            "The red toolbox is in the shed.")
        # The garage was never mentioned: a plain "I don't
        # know".
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What's in the garage?"),
            "I don't know what's in the garage yet — you "
            "haven't told me.")

    def test_like_to_do_question_answers_from_a_noted_like(self):
        # V36, Nov 18 (multi-brain live test): "What does Sam
        # like to do?" answered "you haven't told me" even
        # though "my friend Sam likes to paint" was told one
        # turn earlier. Two gaps: the _DOES_Q_RE branch read
        # the name as "Sam like to" (the "like to do" ending
        # looks like a does-question), and the note row carried
        # no person/polarity, so no person-row lookup could see
        # it. "Like to do" is a likes question, and a noted like
        # answers it. The does-question still falls through to
        # the model for a likes-only person (Mara precedent),
        # never the wrong "I don't know".
        from tools import voice_notes as vn
        store, _, people = fresh()
        row = vn.add_note(
            store, "Remember that my friend Sam likes to paint",
            date=D)
        self.assertIsNotNone(row)
        self.assertEqual(row.get("person"), "Sam")
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What does Sam like to do?"),
            "my friend sam likes to paint.")
        self.assertIsNone(
            fm.answer_people_question(store, people,
                                      "What does Sam do?"))

    def test_qualified_name_like_is_learned_as_its_own_person(self):
        # Phase 2 live test, Nov 21: "Sam from work likes coffee"
        # stored NOTHING — the person-name pattern only matched
        # capitalised words, so "Sam from work" never reached the
        # like-verb and the fact vanished silently. A qualified
        # name is its own person: the two Sams must not collapse
        # into one, and the fact must be learned. The plain
        # name, the relation prefix, and the lowercase-user
        # sentence all keep their old behaviour.
        store, _, people = fresh()
        res = fm.learn_turn(store, "Sam from work likes coffee.",
                            speaker="owner", date=D, people=people)
        row = res.get("stored")
        self.assertIsNotNone(row)
        self.assertEqual(row.get("text"), "Sam from work likes: coffee")
        self.assertEqual(row.get("person"), "Sam from work")
        self.assertIsNone(row.get("person_relation"))
        res2 = fm.learn_turn(store, "My brother Sam likes fishing.",
                             speaker="owner", date=D, people=people)
        self.assertEqual(res2.get("stored", {}).get("person"), "Sam")
        self.assertEqual(
            res2.get("stored", {}).get("text"), "Sam likes: fishing")
        # The relation rides in a field, not the text: the
        # graph reads it to tell the two Sams apart, and the
        # "who is my brother?" branch (which matches on the
        # relation FIELD) must never see it — a like-row is not
        # a name row.
        self.assertEqual(res2.get("stored", {}).get("person_relation"),
                         "brother")
        res3 = fm.learn_turn(store, "i like tea.",
                             speaker="owner", date=D, people=people)
        self.assertEqual(res3.get("stored", {}).get("text"),
                         "User likes: tea")
        self.assertIsNone(res3.get("stored", {}).get("person"))

    def test_name_question_answered_from_plain_row(self):
        # V34, talk test Nov 17: "my friend's name is Sam" was
        # stored and not used — the 1B answered "My friend's
        # name is nobody." No branch owned the "what is my
        # <relation>'s name?" shape (answer_people_question
        # returned None), so the turn fell through to the brain.
        # The row answers it now, deterministically, on both
        # paths — the 3B read the row fine live, the 1B did not.
        store, _, people = fresh()
        fm.store_row(store, "my friend's name is sam",
                     kind="voice_note", importance=80,
                     confidence=100, source="test", date=D)
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What is my friend's name?"),
            "Sam")
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What's my friend's name?"),
            "Sam")
        # A full name comes back whole, title-cased.
        store2, _, people2 = fresh()
        fm.store_row(store2, "my best friend's name is mary jane",
                     kind="voice_note", importance=80,
                     confidence=100, source="test", date=D)
        self.assertEqual(
            fm.answer_people_question(store2, people2,
                                      "What is my best friend's name?"),
            "Mary Jane")
        # No name anywhere: a plain "I don't know", never a
        # guess — with no name row the model can only invent one.
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What is my brother's name?"),
            "I don't know what your brother's name is yet — you "
            "haven't told me.")
        # An introduction files the relation in the graph, never
        # as a row — the name still answers.
        store3, _, people3 = fresh()
        fm.learn_turn(store3, "This is Sam, my brother.",
                      date=D, people=people3)
        self.assertEqual(
            fm.answer_people_question(store3, people3,
                                      "What is my brother's name?"),
            "Sam")

    def test_corrected_name_wins_over_taught_name(self):
        # V36, talk test Nov 18: "Actually my friend's name is
        # Alex, not Sam." stored as a plain semantic row and the
        # recall kept answering "Sam" — the correction row did
        # not match the "my friend's name is ..." prefix the
        # recall scans for, and the scan returned the FIRST
        # match (the old row). The correction now shapes into
        # the canonical row, and the recall takes the NEWEST
        # match, so the corrected name wins at once — no waiting
        # for the downtime contradiction scan (which only
        # covers location/day/colour, never names).
        store, _, people = fresh()
        fm.store_row(store, "my friend's name is sam",
                     kind="voice_note", importance=80,
                     confidence=100, source="test", date=D)
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What is my friend's name?"),
            "Sam")
        # The correction shapes canonically through learn_turn.
        shaped = fm.classify_turn(
            "Actually my friend's name is Alex, not Sam.")
        self.assertEqual(shaped["text"], "my friend's name is alex")
        fm.learn_turn(store, "Actually my friend's name is Alex, "
                      "not Sam.", date=D, people=people)
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What is my friend's name?"),
            "Alex")
        # The same shape without "actually", and spoken
        # lower-case — both shape, neither invents a name.
        self.assertEqual(
            fm.classify_turn("my friend's name is Alex, not Sam.")
            ["text"], "my friend's name is alex")
        self.assertEqual(
            fm.classify_turn("actually my friend's name is alex, "
                             "not sam.")["text"],
            "my friend's name is alex")
        # A plain teaching is NOT a correction — it shapes
        # nothing here (the voice-note path stores it).
        self.assertIsNone(
            fm.classify_turn("Please remember that my friend's "
                             "name is Sam."))
        # Re-teaching the name the plain way also wins: the
        # newest row answers, not the first.
        store2, _, people2 = fresh()
        fm.store_row(store2, "my friend's name is sam",
                     kind="voice_note", importance=80,
                     confidence=100, source="test", date=D)
        fm.store_row(store2, "my friend's name is alex",
                     kind="voice_note", importance=80,
                     confidence=100, source="test", date=D)
        self.assertEqual(
            fm.answer_people_question(store2, people2,
                                      "What is my friend's name?"),
            "Alex")

    def test_question_word_is_never_a_person(self):
        # V34, talk test Nov 17: asking "What is my friend's
        # name?" filed a person called "What" (the
        # reversed-relation pattern reads the sentence-initial
        # word as a name), and that bogus record then matched
        # every "What is...?" turn in identity_context. A
        # question word is never a told name.
        self.assertEqual(
            fm.detect_introductions("What is my friend's name?"), [])
        self.assertEqual(
            fm.detect_introductions("Who is my friend?"), [])
        # Real introductions still file.
        self.assertEqual(
            fm.detect_introductions("My friend is Jordan"),
            [("Jordan", "named other", "my friend")])
        self.assertEqual(
            fm.detect_introductions("This is Sam, my brother."),
            [("Sam", "named other", "my brother")])

    def test_this_and_that_are_never_a_person(self):
        # V40.2, voice binding build (Nov 28): "This is my
        # girlfriend Violet" filed a person called "This"
        # (the reversed-relation pattern reads the
        # sentence-initial word as a name). A demonstrative
        # is never a told name.
        self.assertEqual(
            fm.detect_introductions("This is my girlfriend Violet"), [])
        self.assertEqual(
            fm.detect_introductions("That is my brother Sam"), [])
        # Real introductions still file.
        self.assertEqual(
            fm.detect_introductions("This is Violet, my girlfriend."),
            [("Violet", "named other", "my girlfriend")])
        self.assertEqual(
            fm.detect_introductions("Sam is my brother"),
            [("Sam", "named other", "my brother")])

    def test_strip_pronoun_relation(self):
        # V40.2, voice binding build (Nov 28): the trailing
        # pronoun-relation clause splits off a binding turn
        # so the flow sees the bare name and the relation
        # rides as the note.
        self.assertEqual(
            fm.strip_pronoun_relation(
                "That's Violet, she's my girlfriend"),
            ("That's Violet", "my girlfriend"))
        self.assertEqual(
            fm.strip_pronoun_relation(
                "This is Violet, she's my girlfriend."),
            ("This is Violet", "my girlfriend"))
        self.assertEqual(
            fm.strip_pronoun_relation("Violet is my girlfriend"),
            ("Violet is my girlfriend", ""))
        self.assertEqual(
            fm.strip_pronoun_relation("She's my girlfriend."),
            ("", "my girlfriend"))
        # A relation mentioned mid-turn is left alone.
        self.assertEqual(
            fm.strip_pronoun_relation(
                "That's Violet, she's my girlfriend, and she "
                "likes tea"),
            ("That's Violet, she's my girlfriend, and she "
             "likes tea", ""))

    def test_deterministic_answers_adversarial_rows(self):
        # The stoplist and the location-row check: a
        # possession ("has a dog") and a place ("lives in
        # the yellow house", "stays in the yellow house")
        # must never answer "what does Joe do?", while a
        # real does-row with a location modifier ("fixes old
        # radios in the shed") still answers. A "when"
        # ("is on Saturday") is never a location, while
        # "on" as a place ("is on Cedar Road") is.
        store, _, people = fresh()
        for text in (
                "Joe has a dog.",
                "Joe lives in the yellow house.",
                "Joe stays in the yellow house.",
                "Joe fixes old radios in the shed.",
                "The garden party is on Saturday.",
                "The old mill is on Cedar Road.",
                "My green watering can sits in the greenhouse."):
            fm.store_row(store, text, kind="semantic",
                         importance=70, confidence=80,
                         source="test", topic="", date=D)
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What does Joe do?"),
            "Joe fixes old radios in the shed.")
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "Where does Joe live?"),
            "Joe lives in the yellow house.")
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "Where is the old mill?"),
            "The old mill is on Cedar Road.")
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What is in the greenhouse?"),
            "The green watering can is in the greenhouse.")
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "What is in the yellow house?"),
            "Joe is in the yellow house.")
        # "The garden party is on Saturday" is a when, and
        # the store mentions the garden party — so the turn
        # falls through to the model rather than answering
        # "I don't know" or a wrong place.
        self.assertIsNone(
            fm.answer_people_question(store, people,
                                      "Where is the garden party?"))

    def test_deterministic_answers_retest_extensions(self):
        # Retest extensions to fixer #7 (2026-11-11): "who is
        # X?" from the people book, or a plain "I don't know"
        # when X is nobody we know (the Sam trap); "what
        # happened at/with/to X?" — a plain "I don't know"
        # when the store never mentions X (the lake-house
        # trap); a location fact inside a compound row answers
        # "where does X live?" from the row itself; and a
        # compound "thing" is never listed by "what is in
        # the <place>?".
        store, _, people = fresh()
        fm.remember_person(people, "Mara", speaker_role="named other",
                           note="my neighbour", date=D)
        fm.remember_person(people, "Joe", speaker_role="named other",
                           note="my uncle", date=D)
        for turn in (
                "This is Mara, my neighbour. She keeps bees, and "
                "she likes blueberry bread.",
                "This is Joe, my uncle. He fixes old radios and "
                "lives in the yellow house on Cedar Road.",
                "My red toolbox lives in the shed.",
                "We had a garden party last Saturday at the old "
                "mill on Cedar Road. Mara brought honey cake."):
            fm.learn_turn(store, turn, date=D, people=people)
        # Who-is: the book answers, with the relation note.
        self.assertEqual(
            fm.answer_people_question(store, people, "Who is Mara?"),
            "Mara — my neighbour.")
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "Who is Uncle Joe?"),
            "Joe — my uncle.")
        # Sam is nobody we know: a plain "I don't know".
        self.assertEqual(
            fm.answer_people_question(store, people, "Who is Sam?"),
            "I don't know who Sam is yet — you haven't told me "
            "about them.")
        # The owner is not a person in the book: falls through
        # to the model/profile, never a wrong "I don't know".
        self.assertIsNone(
            fm.answer_people_question(store, people,
                                      "Who is the owner?"))
        # Wren is mentioned in rows (not in this store, but
        # the shape is the same): a mentioned name falls
        # through. Mara is mentioned AND in the book, so the
        # book answers first — the mention path is covered by
        # the garden-party question below.
        # What-happened: mentioned falls through, silent says
        # plainly it doesn't know.
        self.assertIsNone(
            fm.answer_people_question(
                store, people,
                "What happened at the garden party?"))
        self.assertEqual(
            fm.answer_people_question(
                store, people, "What happened at the lake house?"),
            "I don't know what happened at the lake house yet — "
            "you haven't told me about it.")
        self.assertEqual(
            fm.answer_people_question(
                store, people, "What happened to the blue bicycle?"),
            "I don't know what happened to the blue bicycle "
            "yet — you haven't told me about it.")
        # Compound row: Joe's location answers from the row.
        self.assertEqual(
            fm.answer_people_question(store, people,
                                      "Where does Joe live?"),
            "This is Joe, my uncle. He fixes old radios and "
            "lives in the yellow house on Cedar Road.")
        # Compound "thing" is never listed by what's-in: the
        # yellow house's row is a compound introduction, so
        # the turn falls through to the model instead of
        # answering with the whole clause as a thing.
        self.assertIsNone(
            fm.answer_people_question(
                store, people,
                "What is in the yellow house on Cedar Road?"))

    def test_identity_context_names_owner_and_people_in_text(self):
        _, _, people = fresh()
        self.assertEqual(fm.identity_context(people, "hello"), "")
        fm.remember_person(people, "Bunny", speaker_role="owner",
                           date="2026-01-05")
        self.assertEqual(fm.identity_context(people, "hello"),
                         "You are talking to Bunny.")
        fm.remember_person(people, "Violet Mallory",
                           note="my girlfriend",
                           speaker_role="named other", date="2026-01-05")
        # Violet is named in this turn: her line appears too.
        self.assertEqual(
            fm.identity_context(people, "Violet made a song."),
            "You are talking to Bunny.\n"
            "Violet Mallory — my girlfriend")
        # Not named in this turn: only the owner line.
        self.assertEqual(fm.identity_context(people, "hello again"),
                         "You are talking to Bunny.")
        # A forgotten person is never named, even when mentioned.
        fm.forget_person(people, "Violet Mallory")
        self.assertEqual(
            fm.identity_context(people, "Violet made a song."),
            "You are talking to Bunny.")


class TestContradictionScan(unittest.TestCase):
    def test_scan_supersedes_older_of_two_live_gender_rows(self):
        store, log, _ = fresh()
        old = seed_gender(store, "non-binary", date="2026-01-05")
        new = fm.store_row(store, "User's gender is genderfluid",
                           importance=95, confidence=100, source="seed",
                           topic="genderfluid", date="2026-01-06",
                           identity_field="gender")
        # Force the pre-singleton leftover: both live at once.
        old["status"] = "live"
        old["tier"] = "warm"
        old["valid_to"] = None
        result = fm.contradiction_scan(store, date=D, log=log)
        self.assertEqual(result["contradictions_found"], 1)
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(new["status"], "live")
        self.assertEqual(log["entries"][0]["reason"], "contradiction")
        self.assertTrue(fm.verify(store)["holds"])

    def test_scan_supersedes_older_like_when_dislike_is_newer(self):
        store, log, _ = fresh()
        like = seed_like(store, date="2026-01-05")
        dislike = seed_dislike(store, date="2026-01-06")
        like["status"] = "live"
        like["tier"] = "warm"
        like["valid_to"] = None
        result = fm.contradiction_scan(store, date=D, log=log)
        self.assertEqual(result["contradictions_found"], 1)
        self.assertEqual(like["status"], "superseded")
        self.assertEqual(dislike["status"], "live")


class TestForgetName(unittest.TestCase):
    """Fix 7: free-text name rows ("Robin Hale is her chosen
    name") carry no identity_field, so the correction machinery
    could not see them — "forget the name Robin Hale" was
    answered "nothing to hide" while the row stayed live, and a
    new name left the old one live beside it."""

    def test_forget_the_name_hides_free_text_row(self):
        store, log, _ = fresh()
        row = fm._new_row(store, kind="semantic",
                          text="Robin Hale is her chosen name",
                          importance=90, confidence=100, source="owner",
                          topic="Robin Hale", date="2026-01-05")
        res = fm.correct(
            store, "forget the name Robin Hale — do not use that "
                   "name at all", date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(row["status"], "hidden")
        self.assertNotIn("nothing to hide", res["reply_text"])

    def test_do_not_use_the_name_is_a_correction(self):
        store, log, _ = fresh()
        row = fm._new_row(store, kind="semantic",
                          text="Robin Hale is her chosen name",
                          importance=90, confidence=100, source="owner",
                          topic="Robin Hale", date="2026-01-05")
        res = fm.correct(store, "do not use the name Robin Hale",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(row["status"], "hidden")

    def test_do_not_call_me_is_a_correction(self):
        store, log, _ = fresh()
        row = fm._new_row(store, kind="semantic",
                          text="Robin Hale is her chosen name",
                          importance=90, confidence=100, source="owner",
                          topic="Robin Hale", date="2026-01-05")
        res = fm.correct(store, "do not call me Robin Hale",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(row["status"], "hidden")

    def test_forget_the_name_forgets_the_person_record(self):
        store, log, people = fresh()
        fm.remember_person(people, "Robin Hale", speaker_role="owner",
                           date="2026-01-05")
        row = fm._new_row(store, kind="semantic",
                          text="Robin Hale is her chosen name",
                          importance=90, confidence=100, source="owner",
                          topic="Robin Hale", date="2026-01-05")
        res = fm.correct(store, "forget the name Robin Hale",
                         date=D, log=log, people=people)
        self.assertTrue(res["changed"])
        self.assertIsNone(fm.lookup_person(people, "Robin Hale"))
        self.assertEqual(row["status"], "hidden")

    def test_new_name_supersedes_free_text_old_name(self):
        store, log, _ = fresh()
        structured = fm.store_row(
            store, "User's name is Robin Hale",
            importance=95, confidence=100, source="owner correction",
            topic="Robin Hale", date="2026-01-05",
            identity_field="name")
        free = fm._new_row(store, kind="semantic",
                           text="Robin Hale is her chosen name",
                           importance=90, confidence=100, source="owner",
                           topic="Robin Hale", date="2026-01-05")
        nick = fm._new_row(store, kind="semantic",
                           text="Robin is her lifelong nickname",
                           importance=90, confidence=100, source="owner",
                           topic="Robin", date="2026-01-05")
        res = fm.correct(store, "my name is Casey Morgan now",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(structured["status"], "superseded")
        self.assertEqual(free["status"], "superseded")
        # A nickname is a different fact and survives.
        self.assertEqual(nick["status"], "live")
        live_texts = [r["text"] for r in fm.live_rows(store)]
        self.assertIn("User's name is Casey Morgan", live_texts)
        self.assertNotIn("Robin Hale is her chosen name", live_texts)

    def test_new_name_does_not_sweep_someone_elses_name(self):
        store, log, _ = fresh()
        fm.store_row(store, "User's name is Robin Hale",
                     importance=95, confidence=100,
                     source="owner correction", topic="Robin Hale",
                     date="2026-01-05", identity_field="name")
        other = fm._new_row(store, kind="semantic",
                            text="Alex is his name",
                            importance=80, confidence=90, source="owner",
                            topic="Alex", date="2026-01-05")
        res = fm.correct(store, "my name is Casey Morgan now",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(other["status"], "live")


class TestConservationAcrossOperations(unittest.TestCase):
    def test_conservation_holds_after_every_operation(self):
        store, log, people = fresh()
        fm.learn_turn(store, "I really love The Neon Owls.", date="2026-01-05")
        self.assertTrue(fm.verify(store)["holds"])
        fm.correct(store, "I don't like The Neon Owls anymore",
                   date="2026-01-06", log=log)
        self.assertTrue(fm.verify(store)["holds"])
        fm.correct(store, "forget that I dislike The Neon Owls",
                   date="2026-01-07", log=log)
        self.assertTrue(fm.verify(store)["holds"])
        fm.correct(store, "remember The Neon Owls again",
                   date="2026-01-08", log=log)
        self.assertTrue(fm.verify(store)["holds"])
        fm.remember_person(people, "Jordan Lee", speaker_role="owner",
                           date="2026-01-05")
        fm.forget_person(people, "Jordan Lee")
        self.assertTrue(fm.verify(store)["holds"])
        first = fm.live_rows(store)[0]
        fm.rollup_rows(store, [first["id"]], "Summary.", date="2026-01-09",
                       log=log)
        self.assertTrue(fm.verify(store)["holds"])
        v = fm.verify(store)
        self.assertEqual(
            v["live"] + v["superseded"] + v["merged"] + v["rolled_up"]
            + v["hidden"], v["total"])

    def test_save_and_reload_round_trip(self):
        store, log, people = fresh()
        seed_like(store)
        fm.correct(store, "I don't like The Neon Owls anymore", date=D, log=log)
        fm.remember_person(people, "Sam Okafor", speaker_role="owner", date=D)
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            fm.save_memories(store, td / "memories.json")
            fm.save_corrections(log, td / "corrections.json")
            fm.save_people(people, td / "people.json")
            reloaded = fm.load_memories(td / "memories.json")
            self.assertEqual(len(reloaded["rows"]), 2)
            self.assertTrue(fm.verify(reloaded)["holds"])
            self.assertEqual(len(fm.load_corrections(
                td / "corrections.json")["entries"]), 1)
            self.assertIsNotNone(fm.lookup_person(
                fm.load_people(td / "people.json"), "Sam Okafor"))


class TestLearnedImportanceJudge(unittest.TestCase):
    """Learning importance judge: the base rules are the floor, and
    only the owner ever teaches it (recall, returning to a topic,
    explicit marks)."""

    def _up_profile(self):
        prof = fm.empty_profile()
        prof["words"] = {"neon": {"up": 5, "down": 0},
                         "owl": {"up": 5, "down": 0}}
        return prof

    def _down_profile(self):
        prof = fm.empty_profile()
        prof["words"] = {"neon": {"up": 0, "down": 5},
                         "owl": {"up": 0, "down": 5}}
        return prof

    # Profile file ---------------------------------------------------

    def test_profile_missing_file_is_empty_and_base_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            prof = fm.load_profile(Path(td) / "importance.json")
            self.assertEqual(prof["words"], {})
            self.assertEqual(prof["version"], 1)
            self.assertEqual(
                fm.judge_importance("I like The Neon Owls.", profile=prof),
                fm.judge_importance("I like The Neon Owls."))

    def test_profile_corrupt_file_is_empty(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "importance.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(fm.load_profile(path)["words"], {})

    def test_profile_save_and_reload_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "importance.json"
            prof = self._up_profile()
            fm.save_profile(prof, path)
            reloaded = fm.load_profile(path)
            self.assertEqual(reloaded["words"], prof["words"])
            self.assertEqual(reloaded["version"], 1)
            self.assertTrue(reloaded["updated"])

    # Judge with a profile -------------------------------------------

    def test_profile_none_behaves_exactly_as_today(self):
        store, _, _ = fresh()
        seed_like(store)
        for text in ("I like The Neon Owls.", "I really love The Neon Owls.",
                     "I am worried about the build."):
            self.assertEqual(fm.judge_importance(text, profile=None),
                             fm.judge_importance(text))
            self.assertEqual(
                fm.judge_importance(text, store=store, profile=None),
                fm.judge_importance(text, store=store))

    def test_learned_up_raises_score_but_never_above_95(self):
        base = fm.judge_importance("I like The Neon Owls.")
        raised = fm.judge_importance("I like The Neon Owls.",
                                     profile=self._up_profile())
        self.assertEqual(base, 55)
        self.assertEqual(raised, 65)
        hot = ("I really love my girlfriend, I am worried about her, "
               "I remember, and I plan to visit.")
        self.assertEqual(fm.judge_importance(hot), 95)
        self.assertEqual(fm.judge_importance(hot,
                                             profile=self._up_profile()), 95)

    def test_learned_up_never_creates_a_store(self):
        prof = self._up_profile()
        self.assertIsNone(fm.judge_importance(
            "Do I like The Neon Owls?", profile=prof))
        self.assertIsNone(fm.judge_importance("I like stuff.",
                                              profile=prof))
        self.assertIsNone(fm.judge_importance(
            "The sky is blue today.", profile=prof))

    def test_learned_down_lowers_but_never_below_55_or_to_none(self):
        base = fm.judge_importance("I really love The Neon Owls.")
        lowered = fm.judge_importance("I really love The Neon Owls.",
                                      profile=self._down_profile())
        self.assertGreater(base, 55)
        self.assertLess(lowered, base)
        self.assertGreaterEqual(lowered, 55)
        plain = fm.judge_importance("I like The Neon Owls.",
                                    profile=self._down_profile())
        self.assertEqual(plain, 55)
        self.assertIsNotNone(plain)

    def test_learned_adjustment_clamps_at_minus_10_plus_10(self):
        prof = fm.empty_profile()
        words = ["neon", "owl", "band", "favourite", "concert", "ticket"]
        for w in words:
            prof["words"][w] = {"up": 5, "down": 0}
        text = "I like The Neon Owls band, my favourite concert ticket."
        self.assertEqual(fm.judge_importance(text, profile=prof),
                         fm.judge_importance(text) + 10)
        for w in words:
            prof["words"][w] = {"up": 0, "down": 5}
        self.assertEqual(fm.judge_importance(text, profile=prof), 55)

    # Signal 1 — recall / use ----------------------------------------

    def test_note_recall_same_day_counts_once_new_day_counts_again(self):
        store, _, _ = fresh()
        row = seed_like(store)
        prof = fm.empty_profile()
        self.assertTrue(fm.note_recall(store, row["id"], prof,
                                       date="2026-11-07"))
        self.assertEqual(prof["words"]["neon"]["up"], 1)
        self.assertEqual(prof["words"]["owl"]["up"], 1)
        self.assertEqual(row["frequency"], 1)
        self.assertFalse(fm.note_recall(store, row["id"], prof,
                                        date="2026-11-07"))
        self.assertEqual(prof["words"]["neon"]["up"], 1)
        self.assertEqual(row["frequency"], 1)
        self.assertTrue(fm.note_recall(store, row["id"], prof,
                                       date="2026-11-08"))
        self.assertEqual(prof["words"]["neon"]["up"], 2)
        self.assertEqual(row["frequency"], 2)

    def test_note_recall_word_bumps_clamp_at_5(self):
        store, _, _ = fresh()
        row = seed_like(store)
        prof = fm.empty_profile()
        for day in range(1, 8):
            fm.note_recall(store, row["id"], prof,
                           date=f"2026-11-{day:02d}")
        self.assertEqual(prof["words"]["neon"]["up"], 5)
        self.assertEqual(prof["words"]["owl"]["up"], 5)
        self.assertEqual(row["frequency"], 7)

    def test_note_recall_missing_or_hidden_row_counts_nothing(self):
        store, _, _ = fresh()
        row = seed_like(store)
        prof = fm.empty_profile()
        self.assertFalse(fm.note_recall(store, 999, prof, date=D))
        fm.hide_row(store, row["id"], date=D, raw_clause="test")
        self.assertFalse(fm.note_recall(store, row["id"], prof, date=D))
        self.assertEqual(prof["words"], {})

    def test_note_recall_uses_topic_words_not_whole_text(self):
        store, _, _ = fresh()
        row = fm.store_row(store, "Tea with Casey Morgan on rainy days",
                           kind="semantic", importance=60, confidence=70,
                           source="seed", topic="", date=D)
        prof = fm.empty_profile()
        self.assertTrue(fm.note_recall(store, row["id"], prof, date=D))
        # Topic is empty, so the text's content words (capped at 5).
        self.assertEqual(set(prof["words"]),
                         {"tea", "casey", "morgan", "rainy", "day"})

    # Signal 2 — returning to a topic --------------------------------

    def test_return_to_topic_bumps_shared_words(self):
        store, _, _ = fresh()
        seed_like(store)
        prof = fm.empty_profile()
        out = fm.learn_turn(store, "I like The Neon Owls.", date=D,
                            profile=prof)
        self.assertIsNotNone(out["stored"])
        self.assertEqual(prof["words"]["neon"]["up"], 1)
        self.assertEqual(prof["words"]["owl"]["up"], 1)

    def test_return_to_topic_does_not_fire_without_repetition(self):
        store, _, _ = fresh()
        prof = fm.empty_profile()
        fm.learn_turn(store, "I really love drinking tea.", date=D,
                      profile=prof)
        self.assertEqual(prof["words"], {})

    def test_return_to_topic_never_fires_for_guest_turns(self):
        store, _, _ = fresh()
        seed_like(store)
        prof = fm.empty_profile()
        fm.learn_turn(store, "I like The Neon Owls.", speaker="guest",
                      date=D, profile=prof)
        self.assertEqual(prof["words"], {})

    # Signal 3 — explicit marks --------------------------------------

    def test_thats_important_marks_cited_rows(self):
        store, log, _ = fresh()
        row = seed_like(store)
        prof = fm.empty_profile()
        res = fm.correct(store, "that's important", date=D,
                         last_cited_ids=[row["id"]], log=log, profile=prof)
        self.assertIn("important to you", res["reply_text"])
        self.assertEqual(row["importance"], 85)
        self.assertEqual(prof["words"]["neon"]["up"], 2)
        self.assertEqual(prof["words"]["owl"]["up"], 2)
        self.assertEqual(log["entries"][-1]["action"], "mark_important")
        self.assertEqual(log["entries"][-1]["target_row_id"], row["id"])

    def test_remember_this_its_important_marks_cited_rows(self):
        store, log, _ = fresh()
        row = seed_like(store)
        prof = fm.empty_profile()
        res = fm.correct(store, "remember this, it's important", date=D,
                         last_cited_ids=[row["id"]], log=log, profile=prof)
        self.assertIn("important to you", res["reply_text"])
        self.assertEqual(row["importance"], 85)

    def test_mark_important_caps_at_95(self):
        store, log, _ = fresh()
        row = seed_like(store)
        row["importance"] = 90
        fm.correct(store, "that is really important", date=D,
                   last_cited_ids=[row["id"]], log=log)
        self.assertEqual(row["importance"], 95)

    def test_dont_care_about_named_topic_drops_importance(self):
        store, log, _ = fresh()
        row = seed_like(store)
        prof = fm.empty_profile()
        res = fm.correct(store, "I don't care about The Neon Owls",
                         date=D, log=log, profile=prof)
        self.assertIn("won't treat that as important", res["reply_text"])
        self.assertEqual(row["importance"], 65)
        self.assertEqual(prof["words"]["neon"]["down"], 2)
        self.assertEqual(prof["words"]["owl"]["down"], 2)
        self.assertEqual(log["entries"][-1]["action"], "mark_unimportant")

    def test_mark_unimportant_floors_at_40(self):
        store, log, _ = fresh()
        row = seed_like(store)
        row["importance"] = 45
        fm.correct(store, "that doesn't matter", date=D,
                   last_cited_ids=[row["id"]], log=log)
        self.assertEqual(row["importance"], 40)
        fm.correct(store, "that's not important", date=D,
                   last_cited_ids=[row["id"]], log=log)
        self.assertEqual(row["importance"], 40)
        self.assertEqual(row["status"], "live")

    def test_mark_words_clamp_at_5(self):
        store, log, _ = fresh()
        row = seed_like(store)
        prof = fm.empty_profile()
        for _ in range(4):
            fm.correct(store, "that's important", date=D,
                       last_cited_ids=[row["id"]], log=log, profile=prof)
        self.assertEqual(prof["words"]["neon"]["up"], 5)

    def test_ambiguous_named_topic_matches_nothing(self):
        store, log, _ = fresh()
        seed_girlfriend(store, "Robin Hale")
        other = seed_like(store, "Robin Voss")
        res = fm.correct(store, "Robin is not important", date=D, log=log)
        self.assertIn("Which one do you mean?", res["reply_text"])
        self.assertEqual(other["importance"], 75)
        self.assertFalse(res["changed"])

    def test_mark_with_no_target_and_no_cited_ids_changes_nothing(self):
        store, log, _ = fresh()
        row = seed_like(store)
        prof = fm.empty_profile()
        res = fm.correct(store, "that's important", date=D,
                         last_cited_ids=[], log=log, profile=prof)
        self.assertTrue(res["nothing_found"])
        self.assertFalse(res["changed"])
        self.assertEqual(row["importance"], 75)
        self.assertEqual(prof["words"], {})

    def test_guest_turn_and_question_never_mark(self):
        store, log, _ = fresh()
        row = seed_like(store)
        prof = fm.empty_profile()
        res = fm.correct(store, "that's important", speaker="guest",
                         date=D, last_cited_ids=[row["id"]], log=log,
                         profile=prof)
        self.assertEqual(res["reply_text"], "")
        self.assertEqual(row["importance"], 75)
        res = fm.correct(store, "Is that important?", date=D,
                         last_cited_ids=[row["id"]], log=log, profile=prof)
        self.assertEqual(res["reply_text"], "")
        self.assertEqual(row["importance"], 75)
        self.assertEqual(prof["words"], {})

    def test_thats_wrong_still_corrects_not_marks(self):
        store, log, _ = fresh()
        row = seed_like(store)
        res = fm.correct(store, "that's wrong", date=D,
                         last_cited_ids=[row["id"]], log=log)
        self.assertIn("marked that as wrong", res["reply_text"])
        self.assertEqual(row["status"], "superseded")

    # Diagnostics ------------------------------------------------------

    def test_diagnostics_reports_learned_word_count(self):
        store, _, _ = fresh()
        seed_like(store)
        self.assertEqual(fm.diagnostics(store, profile=fm.empty_profile())
                         ["learned_words"], 0)
        prof = self._up_profile()
        self.assertEqual(fm.diagnostics(store, profile=prof)
                         ["learned_words"], 2)


class TestDamagedRows(unittest.TestCase):
    """Malformed rows must degrade retrieval, never crash it
    (audit D2): bad rows are dropped at load with a plain note,
    and the row readers skip any malformed row that still gets
    in through another path."""

    def test_malformed_rows_are_dropped_at_load(self):
        store, _, _ = fresh()
        seed_like(store)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "memories.json"
            fm.save_memories(store, path)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["rows"].insert(0, 42)
            data["rows"].insert(1, {"text": "no id or status"})
            data["rows"].insert(2, {"id": 99, "status": "live"})
            path.write_text(json.dumps(data), encoding="utf-8")
            reloaded = fm.load_memories(path)
            self.assertEqual(len(reloaded["rows"]), 1)
            self.assertEqual(reloaded["rows"][0]["text"],
                             "User likes: The Neon Owls")
            # Retrieval still works over the surviving row.
            hits = fm.retrieve(reloaded, "Neon Owls", top_k=5)
            self.assertEqual(
                [h["row"]["text"] for h in hits],
                ["User likes: The Neon Owls"])

    def test_row_readers_tolerate_malformed_rows(self):
        store, _, _ = fresh()
        good = seed_like(store)
        store["rows"].insert(0, 42)
        store["rows"].insert(1, {"text": "no id or status"})
        store["rows"].append({"id": 999, "status": "live"})
        # The non-dict and the status-less dict are skipped; the
        # live dict without text is still live by status — it is
        # retrieval's job to cope with its missing text, not to
        # crash on it.
        self.assertEqual([r["id"] for r in fm.live_rows(store)],
                         [good["id"], 999])
        self.assertEqual(fm.cold_rows(store), [])
        self.assertEqual(fm.hidden_rows(store), [])
        self.assertEqual(fm.get_row(store, good["id"]), good)
        self.assertEqual(fm.get_row(store, 999)["id"], 999)
        self.assertIsNone(fm.get_row(store, 42))
        hits = fm.retrieve(store, "Neon Owls", top_k=5)
        self.assertEqual([h["row"]["id"] for h in hits],
                         [good["id"]])

    def test_non_dict_people_are_dropped_at_load(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "people.json"
            path.write_text(json.dumps({"people": {
                "Sam Okafor": {"name": "Sam Okafor"},
                "Ghost": 42,
                "AlsoBad": "just a string",
            }}), encoding="utf-8")
            book = fm.load_people(path)
            self.assertEqual(list(book["people"]), ["Sam Okafor"])
            self.assertIsNotNone(
                fm.lookup_person(book, "Sam Okafor"))


class TestPhase3BringItUp(unittest.TestCase):
    def test_open_loop_reflection_row_is_retrievable(self):
        # B3 (Phase 3): the only surfacing path today — the "want"
        # reflection row must come back from retrieve() for a
        # question sharing the loop's words, or the brain never
        # sees the open loop at all.
        store, _, _ = fresh()
        fm.store_row(store, "Still open: fix the fence",
                     kind="reflection", importance=40, confidence=40,
                     source="day review reflection",
                     topic="open loop: fix the fence", date=D,
                     ref_kind="want", provenance=["abc123"])
        got = fm.retrieve(store, "Do I still need to fix the fence?")
        self.assertEqual(len(got), 1)
        self.assertIn("Still open: fix the fence",
                      got[0]["row"].get("text", ""))
        self.assertEqual(got[0]["row"].get("ref_kind"), "want")


class TestTalkTurnOpenLoop(unittest.TestCase):
    def test_detect_open_loop_task_shapes(self):
        # GAP 3 (Phase 3 fix round): a talk turn stating an
        # unfinished task names the loop — the first clause
        # of the task phrase, matching the battery's explicit
        # `memory add open_loop "fix the fence"` row.
        self.assertEqual(
            fm.detect_open_loop(
                "I need to fix the fence before the rain comes."),
            "fix the fence")
        self.assertEqual(
            fm.detect_open_loop("I have to call the plumber tomorrow."),
            "call the plumber tomorrow")
        self.assertEqual(
            fm.detect_open_loop("I still need to water the plants."),
            "water the plants")
        self.assertEqual(
            fm.detect_open_loop("I must finish the report."),
            "finish the report")
        self.assertEqual(
            fm.detect_open_loop("I should ring mum."),
            "ring mum")
        self.assertEqual(
            fm.detect_open_loop("I promise to water the plants."),
            "water the plants")

    def test_detect_open_loop_worry_shape(self):
        self.assertEqual(
            fm.detect_open_loop("I'm worried about the roof leaking."),
            "the roof leaking")
        self.assertEqual(
            fm.detect_open_loop("I worry about the vet bill."),
            "the vet bill")

    def test_detect_open_loop_negatives(self):
        # Finished or closed, a question, a command to Wren,
        # a bare need with no task in it, too short to be a
        # loop — none of these file a row.
        for text in (
                "I fixed the fence.",
                "I already fixed the fence.",
                "I need to fix the fence, it's all done now.",
                "What should I do about the fence?",
                "Remind me to fix the fence.",
                "I need milk.",
                "I need to sleep.",
                "My favourite colour is green.",
                ""):
            self.assertIsNone(fm.detect_open_loop(text), text)

    def test_store_open_loop_dedupes_and_is_retrievable(self):
        # The single writer: one live row per loop, found by
        # the loop's own words — the row the day review reads
        # for the want reflection.
        store, _, _ = fresh()
        row = fm.store_open_loop(store, "fix the fence")
        self.assertIsNotNone(row)
        self.assertEqual(row["text"], "Open loop: fix the fence")
        self.assertEqual(row["kind"], "semantic")
        again = fm.store_open_loop(store, "fix the fence")
        self.assertEqual(again["id"], row["id"])
        live = [r for r in fm.live_rows(store)
                if r["text"].startswith("Open loop:")]
        self.assertEqual(len(live), 1)
        got = fm.retrieve(store, "Do I still need to fix the fence?")
        self.assertTrue(any(r["row"]["text"] == "Open loop: fix the fence"
                            for r in got))
        self.assertIsNone(fm.store_open_loop(store, "short"))
        self.assertIsNone(fm.store_open_loop(store, ""))

    def test_talk_turn_loop_flows_to_the_review(self):
        # End to end of the new path (unit level, no server):
        # the talk turn's loop row is the row the review's
        # want logic reads — the same row the explicit
        # `memory add open_loop` command used to be the only
        # way to create.
        store, _, _ = fresh()
        loop = fm.detect_open_loop(
            "I need to fix the fence before the rain comes.")
        self.assertEqual(loop, "fix the fence")
        fm.store_open_loop(store, loop, source="talk turn",
                           date="2026-11-08")
        rows = [r for r in store.get("rows", [])
                if r.get("status") == "live"
                and str(r.get("text", "")).startswith("Open loop: ")]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "talk turn")


class TestPhase3Care(unittest.TestCase):
    def test_correction_supersedes_and_retrieval_returns_the_new_row(self):
        # C1 (Phase 3): a correction about what affects the owner
        # supersedes the old row — and later retrieval returns the
        # new row, never the old. The old version must not keep
        # answering.
        store, log, _ = fresh()
        old = seed_like(store)
        res = fm.correct(store, "I don't like The Neon Owls anymore",
                         date=D, log=log)
        self.assertTrue(res["changed"])
        self.assertEqual(old["status"], "superseded")
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["polarity"], "dislike")
        got = fm.retrieve(store, "What do I think of The Neon Owls?")
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["row"]["polarity"], "dislike")
        self.assertNotEqual(got[0]["row"]["status"], "superseded")


if __name__ == "__main__":
    unittest.main()
