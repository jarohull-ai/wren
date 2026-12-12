"""Tests for tools/voice_notes.py (Wren V6: quick voice notes).

Stdlib unittest only. No microphone anywhere — note creation and
surfacing are tested with text phrases, exactly as the voice loop
hands them over after transcription. Every store is in-memory or
in a temp dir; the real self/ dir is never touched.
Genderless language throughout; no personal names anywhere.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm  # noqa: E402
from tools import voice_notes as vn  # noqa: E402

D = "2026-11-08"


def fresh():
    return fm.empty_store()


class TriggerTestCase(unittest.TestCase):
    def test_remember_this_with_colon(self):
        self.assertEqual(
            vn.extract_note_text("remember this: buy more tea"),
            "buy more tea")

    def test_remember_this_without_colon(self):
        self.assertEqual(
            vn.extract_note_text("remember this buy more tea"),
            "buy more tea")

    def test_note_this_and_make_a_note(self):
        self.assertEqual(vn.extract_note_text("note this: call the bank"),
                         "call the bank")
        self.assertEqual(
            vn.extract_note_text("make a note: the shelf is 200mm wide"),
            "the shelf is 200mm wide")

    def test_write_a_note_and_write_this_down(self):
        # D17 (Phase 2 live, Nov 21): "Write a note: ..." fell
        # through to make-a-way because only "make a note" was
        # listed — the same ask in plainer words.
        self.assertEqual(
            vn.extract_note_text(
                "Write a note: the garden needs watering on Sunday"),
            "the garden needs watering on sunday")
        self.assertEqual(
            vn.extract_note_text("write this down: call the bank"),
            "call the bank")

    def test_trigger_alone_has_nothing_to_keep(self):
        self.assertIsNone(vn.extract_note_text("remember this"))
        self.assertIsNone(vn.extract_note_text("remember this:"))
        self.assertIsNone(vn.extract_note_text("note this:   "))
        self.assertFalse(vn.is_note_request("remember this"))

    def test_plain_remember_is_not_a_note(self):
        # Ordinary talk ("remember when...") is not a voice note —
        # the normal memory judge decides whether to keep it.
        self.assertIsNone(vn.extract_note_text(
            "remember when we built the shelf"))
        self.assertIsNone(vn.extract_note_text("I remember the storm"))
        self.assertFalse(vn.is_note_request("remember the good old days"))

    def test_empty_and_blank_are_not_notes(self):
        self.assertIsNone(vn.extract_note_text(""))
        self.assertIsNone(vn.extract_note_text("   "))
        self.assertFalse(vn.is_note_request(""))

    def test_trigger_forgiving_phrasing(self):
        # Forgiving (Nov 14): the trigger may sit anywhere in
        # the turn, with politeness around it.
        self.assertEqual(
            vn.extract_note_text("hey, remember this: buy more tea"),
            "buy more tea")
        self.assertEqual(
            vn.extract_note_text("can you remember this, buy more tea"),
            "buy more tea")
        self.assertEqual(
            vn.extract_note_text("please note this: call the bank"),
            "call the bank")
        # A negation before the trigger keeps nothing.
        self.assertIsNone(vn.extract_note_text(
            "don't remember this: buy more tea"))
        # The trigger alone, with politeness, still has
        # nothing to keep.
        self.assertIsNone(vn.extract_note_text("please remember this"))


class AddNoteTestCase(unittest.TestCase):
    def test_add_note_stores_voice_note_row(self):
        store = fresh()
        row = vn.add_note(store, "remember this: buy more tea", date=D)
        self.assertIsNotNone(row)
        self.assertEqual(row["kind"], "voice_note")
        self.assertEqual(row["text"], "buy more tea")
        self.assertEqual(row["created"], D)
        self.assertEqual(row["status"], "live")
        self.assertEqual(row["importance"], vn.NOTE_IMPORTANCE)
        self.assertEqual(row["confidence"], 100)
        self.assertEqual(row["source"], "voice note")
        # The trigger words are not part of the stored note.
        self.assertNotIn("remember this", row["text"])

    def test_add_note_non_request_returns_none_and_stores_nothing(self):
        store = fresh()
        self.assertIsNone(vn.add_note(store, "hello there", date=D))
        self.assertEqual(store["rows"], [])

    def test_add_note_tags_a_friends_like_with_person_and_polarity(self):
        # V36, Nov 18 (multi-brain live test): "Remember that my
        # friend Sam likes to paint" stored the note but the row
        # carried no person and no polarity, so the question
        # "What does Sam like to do?" answered "you haven't told
        # me" even though the fact was told. A note whose words
        # classify as a person's like files the tag with it —
        # the note itself keeps its own words, kind and
        # importance; only the person/polarity/topic are added.
        store = fresh()
        row = vn.add_note(store,
                          "Remember that my friend Sam likes to paint",
                          date=D)
        self.assertIsNotNone(row)
        self.assertEqual(row["kind"], "voice_note")
        self.assertEqual(row["text"], "my friend sam likes to paint")
        self.assertEqual(row.get("person"), "Sam")
        self.assertEqual(row.get("polarity"), "like")

    def test_add_note_plain_note_gets_no_person_tag(self):
        # No name in the note, no tag — the tag comes only from
        # the words themselves, never guessed.
        store = fresh()
        row = vn.add_note(store, "remember this: buy more tea", date=D)
        self.assertIsNotNone(row)
        self.assertIsNone(row.get("person"))
        self.assertIsNone(row.get("polarity"))

    def test_add_note_trigger_alone_stores_nothing(self):
        store = fresh()
        self.assertIsNone(vn.add_note(store, "remember this", date=D))
        self.assertEqual(store["rows"], [])

    def test_notes_never_fade_like_all_memory(self):
        # Conservation: a stored note is a live row in the forever
        # store, counted by verify(), never dropped by age.
        store = fresh()
        vn.add_note(store, "remember this: buy more tea", date=D)
        self.assertTrue(fm.verify(store)["holds"])
        self.assertEqual(fm.verify(store)["live"], 1)

    def test_note_round_trips_through_a_temp_file(self):
        store = fresh()
        row = vn.add_note(store, "remember this: buy more tea", date=D)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memories.json"
            fm.save_memories(store, path)
            reloaded = fm.load_memories(path)
        kept = fm.get_row(reloaded, row["id"])
        self.assertIsNotNone(kept)
        self.assertEqual(kept["kind"], "voice_note")
        self.assertEqual(kept["text"], "buy more tea")


class ListNotesTestCase(unittest.TestCase):
    def _seeded(self):
        store = fresh()
        vn.add_note(store, "remember this: buy more tea", date="2026-11-06")
        vn.add_note(store, "remember this: call the bank", date="2026-11-07")
        vn.add_note(store, "remember this: water the plants",
                    date="2026-11-08")
        return store

    def test_list_newest_first(self):
        notes = vn.list_notes(self._seeded())
        self.assertEqual([n["text"] for n in notes],
                         ["water the plants", "call the bank",
                          "buy more tea"])

    def test_list_excludes_other_kinds(self):
        store = self._seeded()
        fm.store_row(store, "User likes: the storm", kind="semantic",
                     importance=75, confidence=95, source="seed",
                     topic="the storm", date=D)
        self.assertEqual(len(vn.list_notes(store)), 3)

    def test_list_excludes_hidden_notes(self):
        store = self._seeded()
        notes = vn.list_notes(store)
        fm.hide_row(store, notes[0]["id"], date=D)
        self.assertEqual(len(vn.list_notes(store)), 2)
        self.assertNotIn("water the plants",
                         [n["text"] for n in vn.list_notes(store)])

    def test_format_notes_has_dates(self):
        text = vn.format_notes(self._seeded())
        self.assertIn("2026-11-08", text)
        self.assertIn("water the plants", text)
        self.assertIn("2026-11-06", text)

    def test_format_notes_empty_is_plain(self):
        text = vn.format_notes(fresh())
        self.assertIn("No voice notes yet", text)
        self.assertIn("remember this", text)


class NotesQuestionTestCase(unittest.TestCase):
    def test_question_forms_recognised(self):
        for q in ("what did I note?", "what were my notes?",
                  "what are my notes?", "show my notes",
                  "list my notes", "my notes",
                  "what notes did I take?"):
            self.assertTrue(vn.is_notes_question(q), q)

    def test_other_questions_are_not_notes_questions(self):
        for q in ("what did I like?", "what is the weather?",
                  "show me my memories", "what did I say?"):
            self.assertFalse(vn.is_notes_question(q), q)

    def test_answer_lists_the_notes(self):
        store = fresh()
        vn.add_note(store, "remember this: buy more tea", date=D)
        answer = vn.answer_notes_question(store)
        self.assertIn("buy more tea", answer)
        self.assertIn(D, answer)


class RecallTestCase(unittest.TestCase):
    def _seeded(self):
        store = fresh()
        vn.add_note(store, "remember this: buy more tea for the shelf",
                    date="2026-11-06")
        vn.add_note(store, "remember this: call the bank about the loan",
                    date="2026-11-07")
        return store

    def test_recall_matches_on_topic(self):
        hits = vn.recall_notes_for(self._seeded(), "do we need more tea?")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["row"]["text"],
                         "buy more tea for the shelf")

    def test_recall_finds_nothing_unrelated(self):
        self.assertEqual(
            vn.recall_notes_for(self._seeded(), "what about the weather"),
            [])

    def test_recall_needs_a_content_word(self):
        # Little words alone ("the", "and") never recall a note.
        self.assertEqual(
            vn.recall_notes_for(self._seeded(), "the and of"), [])

    def test_recall_says_plainly_it_came_from_a_voice_note(self):
        store = self._seeded()
        hits = vn.recall_notes_for(store, "the bank loan")
        self.assertEqual(len(hits), 1)
        line = vn.format_recall(hits[0])
        self.assertIn("voice note", line)
        self.assertIn("2026-11-07", line)
        self.assertIn("call the bank about the loan", line)

    def test_notes_for_reply_returns_plain_lines(self):
        lines = vn.notes_for_reply(self._seeded(), "do we need more tea?")
        self.assertEqual(len(lines), 1)
        self.assertIn("From a voice note on", lines[0])

    def test_notes_for_reply_empty_when_nothing_matches(self):
        self.assertEqual(
            vn.notes_for_reply(self._seeded(), "what about the weather"),
            [])


class HandleTurnTestCase(unittest.TestCase):
    def test_note_request_is_stored_and_answered_noted(self):
        store = fresh()
        result = vn.handle_turn(store, "remember this: buy more tea",
                                date=D)
        self.assertEqual(result["action"], "stored")
        self.assertEqual(result["reply"], "Noted.")
        self.assertIsNotNone(result["row"])
        self.assertEqual(len(store["rows"]), 1)

    def test_notes_question_is_listed_not_stored(self):
        store = fresh()
        vn.add_note(store, "remember this: buy more tea", date=D)
        before = len(store["rows"])
        result = vn.handle_turn(store, "what did I note?")
        self.assertEqual(result["action"], "listed")
        self.assertIn("buy more tea", result["reply"])
        self.assertEqual(len(store["rows"]), before)

    def test_ordinary_turn_passes_through(self):
        store = fresh()
        result = vn.handle_turn(store, "hello, how are you?", date=D)
        self.assertEqual(result["action"], "none")
        self.assertEqual(result["reply"], "")
        self.assertEqual(store["rows"], [])

    def test_trigger_alone_says_plainly_nothing_was_kept(self):
        store = fresh()
        result = vn.handle_turn(store, "remember this", date=D)
        self.assertEqual(result["action"], "none")
        self.assertIn("nothing after", result["reply"].lower())
        self.assertEqual(store["rows"], [])


class FileHelperTestCase(unittest.TestCase):
    def test_add_note_to_file_uses_temp_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memories.json"
            result = vn.add_note_to_file("remember this: buy more tea",
                                         memories_path=path, date=D)
            self.assertEqual(result["reply"], "Noted.")
            self.assertIsNotNone(result["row"])
            reloaded = fm.load_memories(path)
            self.assertEqual(len(vn.list_notes(reloaded)), 1)

    def test_add_note_to_file_non_note_stores_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memories.json"
            result = vn.add_note_to_file("hello there", memories_path=path,
                                         date=D)
            self.assertIsNone(result["row"])
            self.assertFalse(path.exists())

    def test_list_notes_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memories.json"
            vn.add_note_to_file("remember this: buy more tea",
                                memories_path=path, date=D)
            text = vn.list_notes_from_file(path)
        self.assertIn("buy more tea", text)
        self.assertIn(D, text)


if __name__ == "__main__":
    unittest.main()
