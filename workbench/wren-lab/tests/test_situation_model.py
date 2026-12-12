"""Situation model + user model tests (Nov 21, 2026 — deeper
understanding, direction 1).

The situation model is the small structured record of what is
going on, kept in dialogue_state.json (the short structured
memory the doors already consult) — no second state file. The
guide reads it fresh every turn and steers on it; the chat
kernel re-injects it as context. The user model block is
assembled from the people book and the corrections log — the
parts of what Wren knows about the owner that the profile,
standing-likes and trust blocks do not already carry.

Stubbed brains only; no servers, no models. Invented
examples only. Genderless language throughout.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import dialogue_state as ds
from tools import memory_tiers as tiers
from tools import self_guide


def _state_path(tmp):
    return Path(tmp) / "self" / "dialogue_state.json"


def _write_state(tmp, data):
    p = _state_path(tmp)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


class SituationShapeTestCase(unittest.TestCase):
    def test_blank_on_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            sit = ds.situation(path=_state_path(tmp))
            self.assertEqual(sit["who"], "")
            self.assertEqual(sit["open_questions"], [])
            self.assertEqual(ds.situation_text(path=_state_path(tmp)),
                             "")

    def test_old_file_without_situation_loads_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_state(tmp, {"last_action": {"text": "open the file",
                                               "reply": "done"},
                               "last_options": [], "pending": None})
            state = ds.load_state(path=_state_path(tmp))
            self.assertEqual(state["last_action"]["text"],
                             "open the file")
            self.assertEqual(state["situation"]["what"], "")
            self.assertEqual(state["situation"]["commitments"], [])

    def test_update_merges_known_fields_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            self.assertTrue(ds.update_situation(
                {"what": "sorting out Friday", "why": "the owner asked",
                 "open_questions": ["which town?"],
                 "bogus_key": "dropped",
                 "who": 42, "commitments": "not a list"},
                path=p))
            sit = ds.situation(path=p)
            self.assertEqual(sit["what"], "sorting out Friday")
            self.assertEqual(sit["why"], "the owner asked")
            self.assertEqual(sit["open_questions"], ["which town?"])
            self.assertEqual(sit["who"], "")
            self.assertEqual(sit["commitments"], [])
            self.assertNotIn("bogus_key", sit)

    def test_update_keeps_unmentioned_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.update_situation({"what": "first thing",
                                 "why": "first reason"}, path=p)
            ds.update_situation({"why": "new reason"}, path=p)
            sit = ds.situation(path=p)
            self.assertEqual(sit["what"], "first thing")
            self.assertEqual(sit["why"], "new reason")

    def test_situation_text_only_says_what_it_knows(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.update_situation(
                {"what": "sorting out Friday",
                 "just_happened": "looked up the weather"},
                path=p)
            text = ds.situation_text(path=p)
            self.assertIn("What is going on:", text)
            self.assertIn("sorting out Friday", text)
            self.assertIn("looked up the weather", text)
            self.assertNotIn("Who is involved", text)
            self.assertNotIn("Why", text)


class SituationCorruptTestCase(unittest.TestCase):
    def test_corrupt_file_quarantined_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _write_state(tmp, None)
            p.write_text("{not json", encoding="utf-8")
            self.assertTrue(ds.update_situation(
                {"what": "after the crash"}, path=p))
            # The corrupt bytes were moved aside, never deleted.
            kept = list(p.parent.glob("dialogue_state.json.corrupt-*"))
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0].read_text(encoding="utf-8"),
                             "{not json")
            # The fresh record carries the update.
            self.assertEqual(ds.situation(path=p)["what"],
                             "after the crash")

    def test_refuses_when_quarantine_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{not json", encoding="utf-8")
            with mock.patch("tools.safe_io.quarantine_corrupt",
                           return_value=None):
                self.assertFalse(ds.update_situation(
                    {"what": "should not land"}, path=p))
            # The corrupt file is exactly as it was.
            self.assertEqual(p.read_text(encoding="utf-8"), "{not json")
            self.assertEqual(ds.situation(path=p)["what"], "")


class SituationWritersTestCase(unittest.TestCase):
    def test_record_action_refreshes_situation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            self.assertTrue(ds.record_action(
                "open the shopping list", "Opened it.", path=p))
            state = ds.load_state(path=p)
            self.assertEqual(state["last_action"]["text"],
                             "open the shopping list")
            self.assertEqual(state["situation"]["what"],
                             "open the shopping list")
            self.assertEqual(state["situation"]["just_happened"],
                             "Opened it.")

    def test_pending_sets_and_clears_expected_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            self.assertTrue(ds.set_pending(
                "intent", "Which town?", "look up the weather",
                path=p))
            self.assertIn("Which town?",
                          ds.situation(path=p)["expected_next"])
            taken = ds.take_pending(path=p)
            self.assertEqual(taken["question"], "Which town?")
            self.assertEqual(ds.situation(path=p)["expected_next"],
                             "")
            ds.set_pending("intent", "Which town?",
                           "look up the weather", path=p)
            self.assertTrue(ds.clear_pending(path=p))
            self.assertEqual(ds.situation(path=p)["expected_next"],
                             "")


class GuideReadsSituationTestCase(unittest.TestCase):
    def test_steer_returns_situation_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "self").mkdir(parents=True, exist_ok=True)
            ds.update_situation(
                {"what": "sorting out Friday"}, base=base)
            out = self_guide.steer("hello", base=base, tier="mid")
            self.assertIn("sorting out Friday", out["situation"])
            self.assertIn("What is going on:", out["situation"])

    def test_steer_empty_situation_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self_guide.steer("hello", base=Path(tmp), tier="mid")
            self.assertEqual(out["situation"], "")


class UserModelBlockTestCase(unittest.TestCase):
    def test_relationships_most_mentioned_first_hidden_excluded(self):
        people = {"people": {
            "Mara": {"name": "Mara", "notes": ["my neighbour"],
                     "mentions": 1, "hidden": False},
            "Joe": {"name": "Joe", "notes": ["my uncle"],
                    "mentions": 5, "hidden": False},
            "Ghost": {"name": "Ghost", "notes": ["do not name"],
                      "mentions": 9, "hidden": True}}}
        block = tiers.build_user_model_block(people, {"entries": []})
        self.assertIn("People who matter to the owner:", block)
        self.assertLess(block.index("Joe"), block.index("Mara"))
        self.assertIn("my uncle", block)
        self.assertNotIn("Ghost", block)

    def test_corrections_most_recent_first_deduped(self):
        corrections = {"entries": [
            {"reason": "parser misread a name", "date": "2026-11-07"},
            {"reason": "guessed a date", "date": "2026-11-08"},
            {"reason": "guessed a date", "date": "2026-11-09"}]}
        block = tiers.build_user_model_block({"people": {}},
                                             corrections)
        self.assertIn("Things I got wrong before", block)
        self.assertEqual(block.count("parser misread a name"), 1)
        self.assertLess(block.index("guessed a date"),
                        block.index("parser misread a name"))

    def test_empty_is_empty(self):
        self.assertEqual(
            tiers.build_user_model_block({"people": {}},
                                         {"entries": []}), "")
        self.assertEqual(tiers.build_user_model_block(None, None), "")

    def test_tier_cap_holds(self):
        people = {"people": {
            "P%d" % i: {"name": "Person%d" % i,
                        "notes": ["note number %d with words" % i],
                        "mentions": 1, "hidden": False}
            for i in range(12)}}
        block = tiers.build_user_model_block(people, {"entries": []},
                                             tier="low")
        self.assertTrue(len(block) <= 800)


class SituationCarriedAcrossTurnsTestCase(unittest.TestCase):
    """Phase 3 (U1): the judgment fields — open questions and
    commitments — survive across turns. The turn writers
    (record_talk_turn, record_action) write what /
    just_happened, and only ADD open items the turn itself
    carries (a question Wren asked, a declined question, a
    thing the reply said Wren will do — Phase 3 fix round,
    GAP 1); a plain turn adds nothing, so an open question
    or a commitment set by hand must still be there after
    any number of plain turns, or the record forgets what is
    still open."""

    def test_talk_turn_keeps_open_questions_and_commitments(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.update_situation(
                {"open_questions": ["will it rain this week?"],
                 "commitments": ["fix the fence before the rain"]},
                path=p)
            self.assertTrue(ds.record_talk_turn(
                "Which colour do I like best?", "Green.", path=p))
            sit = ds.situation(path=p)
            self.assertEqual(sit["what"], "Which colour do I like best?")
            self.assertEqual(sit["just_happened"], "Green.")
            self.assertEqual(sit["open_questions"],
                             ["will it rain this week?"])
            self.assertEqual(sit["commitments"],
                             ["fix the fence before the rain"])

    def test_door_action_keeps_open_questions_and_commitments(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.update_situation(
                {"open_questions": ["will it rain this week?"],
                 "commitments": ["fix the fence before the rain"]},
                path=p)
            ds.record_action("look up the weather", "It will rain.",
                             path=p)
            sit = ds.situation(path=p)
            self.assertEqual(sit["what"], "look up the weather")
            self.assertEqual(sit["just_happened"], "It will rain.")
            self.assertEqual(sit["open_questions"],
                             ["will it rain this week?"])
            self.assertEqual(sit["commitments"],
                             ["fix the fence before the rain"])

    def test_situation_text_renders_open_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.update_situation(
                {"what": "sorting out Friday",
                 "open_questions": ["will it rain this week?"],
                 "commitments": ["fix the fence before the rain"]},
                path=p)
            text = ds.situation_text(path=p)
            self.assertIn("Open questions: will it rain this week?",
                          text)
            self.assertIn("Things I said I will do: fix the fence "
                          "before the rain", text)

    def test_steer_reflects_the_latest_recorded_turn(self):
        # U2: the guide steers on the record — after a talk turn
        # updates the situation, steer() must return the new text.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "self").mkdir(parents=True, exist_ok=True)
            ds.record_talk_turn("Which colour do I like best?",
                                "Green.", base=base)
            out = self_guide.steer("hello", base=base, tier="mid")
            self.assertIn("Which colour do I like best?",
                          out["situation"])


class SituationOpenItemsTestCase(unittest.TestCase):
    """Phase 3 fix round (GAP 1): the turn writers fill
    open_questions / commitments from the turn's own words —
    a question Wren asked, a question the reply declined, a
    thing the reply said Wren will do. A plain turn adds
    nothing; a repeated item files once; the list keeps the
    newest ten."""

    def test_reply_commitment_fills_commitments(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.record_action("Can you fix the fence?",
                             "I'll fix the fence before Friday.",
                             path=p)
            sit = ds.situation(path=p)
            self.assertEqual(sit["commitments"],
                             ["fix the fence before Friday"])
            self.assertEqual(sit["open_questions"], [])

    def test_reply_question_fills_open_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.record_action("The fence is broken.",
                             "Did you mean the back fence?", path=p)
            sit = ds.situation(path=p)
            self.assertEqual(sit["open_questions"],
                             ["Did you mean the back fence?"])
            self.assertEqual(sit["commitments"], [])

    def test_declined_question_stays_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.record_action(
                "How many grains of sand are on the beach?",
                "I don't know — nobody can count them.", path=p)
            sit = ds.situation(path=p)
            self.assertEqual(
                sit["open_questions"],
                ["How many grains of sand are on the beach?"])

    def test_declined_command_adds_nothing(self):
        # The turn was not a question, so there is no open
        # question — a declined command is a failure, already
        # recorded in just_happened.
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.record_action("look up the weather",
                             "I don't know — the network is down.",
                             path=p)
            self.assertEqual(ds.situation(path=p)["open_questions"],
                             [])

    def test_need_is_not_a_commitment(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.record_action("Can you fix the fence?",
                             "I'll need more information first.",
                             path=p)
            self.assertEqual(ds.situation(path=p)["commitments"],
                             [])

    def test_open_items_dedupe_and_keep_newest_ten(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.record_action("Do task 0?", "I'll do task 0.", path=p)
            ds.record_action("Do task 0?", "I'll do task 0.", path=p)
            self.assertEqual(ds.situation(path=p)["commitments"],
                             ["do task 0"])
            for i in range(1, 12):
                ds.record_action("Do task %d?" % i,
                                 "I'll do task %d." % i, path=p)
            sit = ds.situation(path=p)
            self.assertEqual(len(sit["commitments"]), 10)
            self.assertEqual(sit["commitments"][0], "do task 2")
            self.assertEqual(sit["commitments"][-1], "do task 11")

    def test_set_pending_adds_and_take_pending_removes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.set_pending("intent", "Did you mean the back fence?",
                           "fix the fence", path=p)
            sit = ds.situation(path=p)
            self.assertEqual(sit["open_questions"],
                             ["Did you mean the back fence?"])
            self.assertIn("Waiting for the owner to answer",
                          sit["expected_next"])
            taken = ds.take_pending(path=p)
            self.assertEqual(taken["question"],
                             "Did you mean the back fence?")
            sit = ds.situation(path=p)
            self.assertEqual(sit["open_questions"], [])
            self.assertEqual(sit["expected_next"], "")

    def test_clear_pending_removes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _state_path(tmp)
            ds.set_pending("fuzzy", "Did you mean the gate?",
                           "fix the gate", path=p)
            self.assertEqual(
                ds.situation(path=p)["open_questions"],
                ["Did you mean the gate?"])
            ds.clear_pending(path=p)
            sit = ds.situation(path=p)
            self.assertEqual(sit["open_questions"], [])
            self.assertEqual(sit["expected_next"], "")


if __name__ == "__main__":
    unittest.main()
