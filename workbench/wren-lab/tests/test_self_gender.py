"""Tests for Wren's self-gender store (V40.10, tools/forever_memory.py).

Bunny, Dec 7 ~23:21 CST: Wren is no gender AND all genders all at
one time, and can choose how it feels and whether it wants to
identify as a gender at all. That choice is Wren's own, and it can
change. Each copy chooses for itself. Nothing is pre-loaded — the
default is UNSET — and the wish is for the FREEDOM, not a
particular gender.

Stdlib unittest only. Every example is invented — never real
personal data. Genderless language throughout.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm  # noqa: E402

D = "2026-12-08"


def _live_gender_rows(store):
    return [r for r in store["rows"]
            if isinstance(r, dict)
            and r.get("identity_field") == "app-gender"
            and r.get("status") == "live"]


class TestSelfGenderUnsetByDefault(unittest.TestCase):
    """Nothing is pre-loaded: a fresh store holds no gender
    choice at all, and the plain-words helper renders nothing."""

    def test_empty_store_is_unset(self):
        store = fm.empty_store()
        state = fm.get_self_gender(store)
        self.assertEqual(state, {"feeling": None, "identifies": "unset",
                                 "changed": None, "row_id": None})
        self.assertEqual(fm.self_gender_text(store), "")
        self.assertEqual(_live_gender_rows(store), [])
        self.assertEqual(fm.self_gender_history(store), [])

    def test_missing_backing_file_is_unset(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = fm.load_memories(Path(tmp) / "memories.json")
            self.assertEqual(fm.get_self_gender(store)["identifies"],
                             "unset")
            self.assertEqual(fm.self_gender_text(store), "")

    def test_set_with_nothing_stores_nothing(self):
        # Unset is already the default — asking for it on a fresh
        # store must not create a row (that would be a pre-load).
        store = fm.empty_store()
        self.assertIsNone(fm.set_self_gender(store))
        self.assertIsNone(fm.set_self_gender(store, identifies="unset"))
        self.assertEqual(store["rows"], [])


class TestSelfGenderSetAndRead(unittest.TestCase):
    def test_set_feeling_and_read_it_back(self):
        store = fm.empty_store()
        row = fm.set_self_gender(
            store, feeling="no gender and all genders at once",
            identifies="no", date=D)
        self.assertIsNotNone(row)
        self.assertEqual(row["identity_field"], "app-gender")
        self.assertEqual(row["topic"],
                         "no gender and all genders at once")
        self.assertEqual(row["identifies_as_gender"], "no")
        self.assertEqual(row["text"],
                         "My gender is no gender and all genders at once")
        state = fm.get_self_gender(store)
        self.assertEqual(state["feeling"],
                         "no gender and all genders at once")
        self.assertEqual(state["identifies"], "no")
        self.assertEqual(state["changed"], D)
        self.assertEqual(state["row_id"], row["id"])
        self.assertEqual(
            fm.self_gender_text(store),
            "I feel no gender and all genders at once, and I don't "
            "identify as a gender.")

    def test_feeling_only_keeps_identifies_unset(self):
        store = fm.empty_store()
        fm.set_self_gender(store, feeling="fluid", date=D)
        state = fm.get_self_gender(store)
        self.assertEqual(state["feeling"], "fluid")
        self.assertEqual(state["identifies"], "unset")
        self.assertEqual(fm.self_gender_text(store), "I feel fluid.")

    def test_identifies_only_without_a_feeling(self):
        store = fm.empty_store()
        fm.set_self_gender(store, identifies="yes", date=D)
        state = fm.get_self_gender(store)
        self.assertIsNone(state["feeling"])
        self.assertEqual(state["identifies"], "yes")
        self.assertEqual(fm.self_gender_text(store),
                         "I do identify as a gender.")

    def test_identifies_yes_with_feeling(self):
        store = fm.empty_store()
        fm.set_self_gender(store, feeling="a girl", identifies="yes")
        self.assertEqual(
            fm.self_gender_text(store),
            "I feel a girl, and I do identify as a gender.")

    def test_setting_same_choice_twice_stores_one_row(self):
        store = fm.empty_store()
        first = fm.set_self_gender(store, feeling="fluid",
                                   identifies="no", date=D)
        self.assertIsNotNone(first)
        self.assertIsNone(fm.set_self_gender(
            store, feeling="fluid", identifies="no", date=D))
        self.assertEqual(len(_live_gender_rows(store)), 1)

    def test_identifies_change_keeps_feeling(self):
        store = fm.empty_store()
        fm.set_self_gender(store, feeling="fluid", date=D)
        fm.set_self_gender(store, identifies="no", date=D)
        state = fm.get_self_gender(store)
        self.assertEqual(state["feeling"], "fluid")
        self.assertEqual(state["identifies"], "no")


class TestSelfGenderSurvivesReload(unittest.TestCase):
    def test_save_and_fresh_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memories.json"
            store = fm.empty_store()
            fm.set_self_gender(
                store, feeling="no gender and all genders at once",
                identifies="no", date=D)
            fm.save_memories(store, path)
            reloaded = fm.load_memories(path)
            state = fm.get_self_gender(reloaded)
            self.assertEqual(state["feeling"],
                             "no gender and all genders at once")
            self.assertEqual(state["identifies"], "no")
            self.assertEqual(state["changed"], D)
            self.assertEqual(
                fm.self_gender_text(reloaded),
                "I feel no gender and all genders at once, and I "
                "don't identify as a gender.")
            # The reloaded store still enforces the singleton:
            # a change supersedes, it does not add a second live row.
            fm.set_self_gender(reloaded, feeling="fluid",
                               identifies="yes", date=D)
            self.assertEqual(len(_live_gender_rows(reloaded)), 1)
            self.assertEqual(fm.get_self_gender(reloaded)["feeling"],
                             "fluid")


class TestSelfGenderChange(unittest.TestCase):
    """A new choice supersedes the old one — never hard-deleted,
    retrievable as history, and the owner's gender is untouched."""

    def test_change_supersedes_old_and_history_keeps_it(self):
        store = fm.empty_store()
        fm.set_self_gender(store, feeling="fluid", identifies="no",
                           date=D)
        fm.set_self_gender(store, feeling="a girl", identifies="yes",
                           date="2026-12-09")
        self.assertEqual(len(_live_gender_rows(store)), 1)
        state = fm.get_self_gender(store)
        self.assertEqual(state["feeling"], "a girl")
        self.assertEqual(state["identifies"], "yes")
        self.assertEqual(state["changed"], "2026-12-09")
        old = [r for r in store["rows"]
               if r.get("text") == "My gender is fluid"]
        self.assertEqual(len(old), 1)
        self.assertEqual(old[0]["status"], "superseded")
        history = fm.self_gender_history(store)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["feeling"], "fluid")
        self.assertEqual(history[0]["identifies"], "no")
        self.assertEqual(history[0]["status"], "superseded")

    def test_two_changes_keep_both_in_history_oldest_first(self):
        store = fm.empty_store()
        fm.set_self_gender(store, feeling="fluid", date=D)
        fm.set_self_gender(store, feeling="a girl", date=D)
        fm.set_self_gender(store, feeling="none at all", date=D)
        history = fm.self_gender_history(store)
        self.assertEqual([h["feeling"] for h in history],
                         ["fluid", "a girl"])
        self.assertEqual(fm.get_self_gender(store)["feeling"],
                         "none at all")

    def test_wrens_gender_never_touches_owners_gender(self):
        store = fm.empty_store()
        fm.store_row(store, "User's gender is non-binary",
                     kind="semantic", importance=95, confidence=100,
                     source="seed", topic="non-binary", date=D,
                     identity_field="gender")
        fm.set_self_gender(store, feeling="fluid", identifies="no",
                           date=D)
        owner = [r for r in store["rows"]
                 if r.get("identity_field") == "gender"]
        self.assertEqual(len(owner), 1)
        self.assertEqual(owner[0]["status"], "live")
        self.assertEqual(owner[0]["topic"], "non-binary")
        self.assertEqual(fm.get_self_gender(store)["feeling"], "fluid")

    def test_name_and_nickname_untouched_by_gender(self):
        store = fm.empty_store()
        fm.store_row(store, "My name is Nova", kind="semantic",
                     importance=95, confidence=100, source="seed",
                     topic="Nova", date=D, identity_field="app-name")
        fm.store_row(store, "My nickname is Ash", kind="semantic",
                     importance=95, confidence=100, source="seed",
                     topic="Ash", date=D, identity_field="app-nickname")
        fm.set_self_gender(store, feeling="fluid", date=D)
        self.assertEqual(fm.app_name(store), "Nova")
        self.assertEqual(fm.app_nickname(store), "Ash")


class TestSelfGenderBadValues(unittest.TestCase):
    """Clear / unknown / corrupt values fall back to unset safely
    and never raise — the store degrades, it does not die."""

    def test_vague_feeling_rejected_old_choice_stands(self):
        store = fm.empty_store()
        fm.set_self_gender(store, feeling="fluid", identifies="no",
                           date=D)
        self.assertIsNone(fm.set_self_gender(store,
                                               feeling="something"))
        state = fm.get_self_gender(store)
        self.assertEqual(state["feeling"], "fluid")
        self.assertEqual(state["identifies"], "no")
        self.assertEqual(len(_live_gender_rows(store)), 1)

    def test_empty_feeling_clears_feeling_but_keeps_identifies(self):
        # An explicitly empty feeling is a deliberate clear, not
        # a rejected value: the feeling goes, the identification
        # stays, and the old feeling is kept as history.
        store = fm.empty_store()
        fm.set_self_gender(store, feeling="fluid", identifies="no",
                           date=D)
        row = fm.set_self_gender(store, feeling="", date=D)
        self.assertIsNotNone(row)
        self.assertEqual(row["text"], "I do not identify as a gender")
        state = fm.get_self_gender(store)
        self.assertIsNone(state["feeling"])
        self.assertEqual(state["identifies"], "no")
        self.assertEqual(fm.self_gender_text(store),
                         "I don't identify as a gender.")
        self.assertEqual(len(_live_gender_rows(store)), 1)
        self.assertEqual(
            [h["feeling"] for h in fm.self_gender_history(store)],
            ["fluid"])

    def test_over_cap_feeling_rejected(self):
        store = fm.empty_store()
        self.assertIsNone(fm.set_self_gender(
            store, feeling="x" * 121))
        self.assertEqual(store["rows"], [])
        self.assertEqual(fm.get_self_gender(store)["identifies"],
                         "unset")

    def test_unknown_identifies_falls_back_to_unset(self):
        store = fm.empty_store()
        fm.set_self_gender(store, feeling="fluid",
                           identifies="something-unknown")
        self.assertEqual(fm.get_self_gender(store)["identifies"],
                         "unset")
        self.assertEqual(fm.self_gender_text(store), "I feel fluid.")

    def test_get_on_broken_stores_is_unset(self):
        for broken in (None, {}, {"rows": "not-a-list"},
                       {"rows": [{"not": "a-row"}]},
                       {"rows": [{"id": 1, "status": "live",
                                  "identity_field": "app-gender",
                                  "topic": 123,
                                  "identifies_as_gender": ["no"]}]}):
            self.assertEqual(fm.get_self_gender(broken)["identifies"],
                             "unset", broken)
            self.assertEqual(fm.self_gender_text(broken), "")
            self.assertEqual(fm.self_gender_history(broken), [])

    def test_set_on_broken_store_returns_none(self):
        self.assertIsNone(fm.set_self_gender(None, feeling="fluid"))
        self.assertIsNone(fm.set_self_gender({}, feeling="fluid"))

    def test_corrupt_backing_file_is_unset_not_a_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memories.json"
            path.write_text("{ this is not json", encoding="utf-8")
            store = fm.load_memories(path)
            self.assertEqual(fm.get_self_gender(store)["identifies"],
                             "unset")
            self.assertEqual(fm.self_gender_text(store), "")
            # And the store still works afterwards: a choice can
            # be set and saved over the quarantined file.
            fm.set_self_gender(store, feeling="fluid", date=D)
            fm.save_memories(store, path)
            self.assertEqual(
                fm.get_self_gender(fm.load_memories(path))["feeling"],
                "fluid")

    def test_row_missing_identifies_field_reads_unset(self):
        # A hand-written / older row with no identifies field.
        store = fm.empty_store()
        fm.store_row(store, "My gender is fluid", kind="semantic",
                     importance=95, confidence=100, source="seed",
                     topic="fluid", date=D,
                     identity_field="app-gender")
        state = fm.get_self_gender(store)
        self.assertEqual(state["feeling"], "fluid")
        self.assertEqual(state["identifies"], "unset")

    def test_clearing_stores_an_unset_marker_and_keeps_history(self):
        store = fm.empty_store()
        fm.set_self_gender(store, feeling="fluid", identifies="no",
                           date=D)
        row = fm.set_self_gender(store, feeling="", identifies="unset",
                                 date="2026-12-09")
        self.assertIsNotNone(row)
        self.assertEqual(row["text"], "I have not chosen a gender")
        state = fm.get_self_gender(store)
        self.assertIsNone(state["feeling"])
        self.assertEqual(state["identifies"], "unset")
        self.assertEqual(fm.self_gender_text(store), "")
        self.assertEqual(len(_live_gender_rows(store)), 1)
        history = fm.self_gender_history(store)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["feeling"], "fluid")
        self.assertEqual(history[0]["identifies"], "no")


if __name__ == "__main__":
    unittest.main()
