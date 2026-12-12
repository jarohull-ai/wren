"""Tests for the V15 parity slice (2026-11-10) — Wren PC.

One test per behaviour, using invented test people (Violet,
Jordan, Sam — the same shapes as the NS PC 13-check people
pass: owner/girlfriend/friend, likes, lake story, helped-with-
coop). File-backed modules are pointed at tmp paths so the
real self/ files are never touched.
"""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

from fake_gguf import FAKE_SIZES, make_fake_gguf

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))

from tools import alive as alivemod  # noqa: E402
from tools import backup_log as blog  # noqa: E402
from tools import briefing as briefmod  # noqa: E402
from tools import charts as chartsmod  # noqa: E402
from tools import chores as choresmod  # noqa: E402
from tools import diagnostics as diagmod  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import history_search as hs  # noqa: E402
from tools import live_room as livemod  # noqa: E402
from tools import longrun as lrmod  # noqa: E402
from tools import looker as lookmod  # noqa: E402
from tools import memory_tiers as tiersmod  # noqa: E402
from tools import past_talk as pastmod  # noqa: E402
from tools import people_session as psmod  # noqa: E402
from tools import persona as personamod  # noqa: E402
from tools import reminder_tick as remindmod  # noqa: E402
from tools import reply_drafting as draftmod  # noqa: E402
from tools import skill_learning as skillmod  # noqa: E402
from tools import slot_download as dlmod  # noqa: E402
from tools import speaker as speakermod  # noqa: E402
from tools import task_steps as stepsmod  # noqa: E402
from tools import think as thinkmod  # noqa: E402
from tools import thought_tray as traymod  # noqa: E402
from tools import two_model as twomod  # noqa: E402


@pytest.fixture(autouse=True)
def _unpin_model_hashes():
    """The two-model tests below use fake GGUFs (near-zero goal,
    Nov 21): the fakes are not the official files, so the
    fingerprint pin is off for these logic tests. The hash itself
    is covered in tests/test_v32_fixes.py with the real files."""
    from tools import runner as _runnermod
    with mock.patch.dict(_runnermod.KNOWN_MODEL_SHA256, {}, clear=True):
        yield


def _fake_models_dir(root):
    """A tmp models dir with fake 1B + 3B brains, so the thinker
    pick and the candidates list work with no real brain files
    on disk."""
    models = Path(root) / "models"
    models.mkdir(parents=True, exist_ok=True)
    for name in ("Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                 "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf"):
        make_fake_gguf(models / name, FAKE_SIZES[name])
    return models
from tools import vision as visionmod  # noqa: E402
from tools import watch_play as wpmod  # noqa: E402
from tools import workbench as workbenchmod  # noqa: E402
from gui import eye as eyemod  # noqa: E402


def _people_store():
    """A store + people book with the invented test people."""
    store = fm.empty_store()
    people = fm.empty_people()
    prof = fm.empty_profile()
    for text in ("My girlfriend is Violet and my friend is Jordan",
                 "Sam likes blueberry bread",
                 "Jordan helped me build the coop",
                 "We went to the lake last summer"):
        fm.learn_turn(store, text, speaker="owner",
                      date="2026-11-10", profile=prof, people=people)
        for name, role, note in fm.detect_introductions(text):
            fm.remember_person(people, name, note=note,
                               speaker_role=role, date="2026-11-10")
    return store, people, prof


class TestChangeOfMind(unittest.TestCase):
    def test_history_block_has_change_of_mind_line(self):
        block = hs.format_history_block(
            [{"date": "2026-11-10", "speaker": "owner",
              "text": "we went to the lake"}])
        self.assertIn("You may change your mind when you have a "
                      "better reason.", block)

    def test_distilled_rows_block_has_change_of_mind_line(self):
        # G3 (V15 follow-up): the distilled-rows block carries
        # the same freedom as the history block, in the wording
        # the other three builds use.
        block = fm.format_memory_block(
            ["- Sam likes blueberry bread (2026-11-10, fact)"],
            "What does Sam like?", has_rows=True)
        self.assertIn("These are things you remembered then, "
                      "not rules — you can change your mind when "
                      "you have a better reason.", block)
        self.assertIn("What does Sam like?", block)
        self.assertIn("say so plainly instead of guessing", block)

    def test_distilled_rows_block_omits_line_without_rows(self):
        # Voice-notes-only block: no distilled rows, no line.
        block = fm.format_memory_block(
            ["- From a voice note on 2026-11-10: the coop roof"],
            "What did I say about the coop?", has_rows=False)
        self.assertNotIn("change your mind", block)
        self.assertIn("say so plainly instead of guessing", block)

    def test_distilled_rows_line_appears_once(self):
        block = fm.format_memory_block(
            ["- row one (2026-11-10, fact)",
             "- row two (2026-11-10, fact)"],
            "Tell me what you remember.", has_rows=True)
        self.assertEqual(block.count("change your mind"), 1)


class TestMemoryBlockLine(unittest.TestCase):
    def test_letter_row_carries_a_plain_letter_label(self):
        # A letter-learned fact reads "From a letter from <who>
        # on <date>:" — the brain can repeat where it learned it,
        # voice-note style, instead of answering with no mention
        # of the letter.
        line = fm.memory_block_line(
            {"text": "Noor's favourite tea is jasmine green tea.",
             "valid_from": "2026-11-12", "kind": "semantic",
             "source": "noor letter 2026-11-12"})
        self.assertTrue(line.startswith("- From a letter from noor "
                                        "on 2026-11-12: "))
        self.assertIn("jasmine green tea", line)

    def test_other_letter_shape_falls_back_to_the_source_value(self):
        line = fm.memory_block_line(
            {"text": "Violet likes black coffee.",
             "valid_from": "2026-11-12", "kind": "semantic",
             "source": "letter from Violet"})
        self.assertTrue(line.startswith("- From a letter "
                                        "(letter from Violet): "))

    def test_other_sources_travel_as_their_value(self):
        line = fm.memory_block_line(
            {"text": "Violet starts a new job on Monday.",
             "valid_from": "2026-11-13", "kind": "semantic",
             "source": "room turn"})
        self.assertEqual(
            line, "- Violet starts a new job on Monday. "
                  "(2026-11-13, semantic, source: room turn)")

    def test_guest_row_carries_the_day_and_the_time(self):
        # A guest turn reads "a guest said this on <day> at
        # <time>" — the day and the time they said it travel
        # with the fact, so a later answer can say so plainly.
        line = fm.memory_block_line(
            {"text": "a guest likes growing tomatoes in a guest's "
                     "test garden",
             "valid_from": "2026-11-13", "kind": "semantic",
             "source": "room turn", "heard_at": "2026-11-13 14:36"})
        self.assertEqual(
            line, "- a guest likes growing tomatoes in a guest's "
                  "test garden (a guest said this on 2026-11-13 "
                  "at 14:36, semantic, source: room turn)")

    def test_row_without_a_source_keeps_the_old_shape(self):
        line = fm.memory_block_line(
            {"text": "Sam likes blueberry bread.",
             "valid_from": "2026-11-10", "kind": "fact", "source": ""})
        self.assertEqual(
            line, "- Sam likes blueberry bread. (2026-11-10, fact)")

    def test_block_tells_the_brain_to_cite_a_letter(self):
        # The label alone does not make the model volunteer the
        # provenance (a plain question got the fact with no
        # mention of the letter), so the block says so plainly
        # when a letter row is in it — and only then.
        block = fm.format_memory_block(
            [fm.memory_block_line(
                {"text": "Noor's favourite tea is jasmine green tea.",
                 "valid_from": "2026-11-12", "kind": "semantic",
                 "source": "noor letter 2026-11-12"})],
            "What is Noor's favourite tea?", has_rows=True)
        self.assertIn("say so plainly", block)
        self.assertIn("Wren's Open Questions", block)
        plain = fm.format_memory_block(
            [fm.memory_block_line(
                {"text": "Sam likes blueberry bread.",
                 "valid_from": "2026-11-10", "kind": "fact",
                 "source": "owner turn"})],
            "What does Sam like?", has_rows=True)
        self.assertNotIn("Wren's Open Questions", plain)


class TestLetterProvenance(unittest.TestCase):
    """Deterministic letter provenance (V22 re-test finding,
    Nov 13): the prompt carries the letter line and the cite
    instruction, and the model still does not reliably say the
    fact came from a letter (0 of 3 live Dolphin 8B runs cited
    it) — so the reply itself carries it, when a letter row
    was actually used."""

    LETTER_ROW = {"text": "Noor's favourite tea is jasmine green tea",
                  "source": "noor letter 2026-11-12"}
    CHAT_ROW = {"text": "Noor's favourite tea is jasmine green tea",
                "source": "owner turn"}

    def test_append_once_when_reply_repeats_a_letter_fact(self):
        self.assertEqual(
            fm.append_letter_provenance(
                "Noor's favourite tea is jasmine green tea.",
                [self.LETTER_ROW]),
            "Noor's favourite tea is jasmine green tea. "
            "I learned this from our conversation in Wren's Open "
            "Questions.")

    def test_no_double_append_when_reply_already_names_the_tab(self):
        once = fm.append_letter_provenance(
            "Noor's favourite tea is jasmine green tea.",
            [self.LETTER_ROW])
        self.assertEqual(once.count("Wren's Open Questions"), 1)
        self.assertEqual(
            fm.append_letter_provenance(once, [self.LETTER_ROW]), once)

    def test_append_when_reply_says_letter_but_not_the_tab(self):
        # Live run, Nov 13: the model said '(from a letter on
        # 2026-11-12)' on its own — the guard must key on the
        # tab name, not the word 'letter', or the owner hears
        # 'a letter' instead of the tab.
        self.assertEqual(
            fm.append_letter_provenance(
                "Noor's favourite tea is jasmine green tea "
                "(from a letter on 2026-11-12).",
                [self.LETTER_ROW]),
            "Noor's favourite tea is jasmine green tea "
            "(from a letter on 2026-11-12). "
            "I learned this from our conversation in Wren's Open "
            "Questions.")

    def test_no_append_when_reply_is_about_something_else(self):
        self.assertEqual(
            fm.append_letter_provenance(
                "You grow tomatoes in your garden.",
                [self.LETTER_ROW]),
            "You grow tomatoes in your garden.")

    def test_no_append_for_a_chat_row(self):
        self.assertFalse(fm.is_letter_row(self.CHAT_ROW))
        self.assertEqual(
            fm.append_letter_provenance(
                "Noor's favourite tea is jasmine green tea.",
                [self.CHAT_ROW]),
            "Noor's favourite tea is jasmine green tea.")

    def test_owner_letter_sentence(self):
        row = {"text": "Bunny likes black coffee.",
               "source": "bunny letter 2026-11-12"}
        self.assertEqual(
            fm.letter_provenance_sentence(row, owner="Bunny"),
            "You told me this in Wren's Open Questions.")
        # Without a known owner name the sentence stays plain
        # and never guesses who wrote it.
        self.assertEqual(
            fm.letter_provenance_sentence(row),
            "I learned this from our conversation in Wren's Open "
            "Questions.")

    def test_fallback_letter_shape_has_no_guessed_date(self):
        self.assertEqual(
            fm.letter_provenance_sentence(
                {"text": "Violet likes black coffee.",
                 "source": "letter from Violet"}),
            "I learned this from our conversation in Wren's Open "
            "Questions.")

    def test_is_letter_row_shapes(self):
        self.assertTrue(fm.is_letter_row(self.LETTER_ROW))
        self.assertTrue(fm.is_letter_row(
            {"text": "x", "source": "letter from Violet"}))
        self.assertFalse(fm.is_letter_row(
            {"text": "x", "source": "room turn"}))
        self.assertFalse(fm.is_letter_row({"text": "x", "source": ""}))


class TestPeopleFixes(unittest.TestCase):
    def test_fix1_who_are_my_friends(self):
        store, people, _ = _people_store()
        answer = fm.answer_people_question(
            store, people, "Who are my friends?")
        self.assertIn("Violet", answer)
        self.assertIn("Jordan", answer)

    def test_fix1_who_do_you_remember(self):
        store, people, _ = _people_store()
        answer = fm.answer_people_question(
            store, people, "Who do you remember?")
        self.assertIn("Violet", answer)

    def test_fix1_nobody_yet(self):
        answer = fm.answer_people_question(
            fm.empty_store(), fm.empty_people(), "Who are my friends?")
        self.assertIn("don't know anyone yet", answer)

    def test_fix3_sam_like_files(self):
        store, _people, _ = _people_store()
        rows = [r for r in fm.live_rows(store)
                if r.get("person") == "Sam"]
        self.assertTrue(rows)
        self.assertIn("blueberry bread", rows[0]["text"])

    def test_fix3_what_does_sam_like(self):
        store, people, _ = _people_store()
        answer = fm.answer_people_question(
            store, people, "What does Sam like?")
        self.assertIn("blueberry bread", answer)

    def test_fix3_unknown_like_says_so(self):
        store, people, _ = _people_store()
        answer = fm.answer_people_question(
            store, people, "What does Jordan like?")
        self.assertIn("don't know what Jordan likes yet", answer)

    def test_fix4_pronoun_rewrite_same_turn(self):
        store, people, prof = _people_store()
        fm.learn_turn(store, "Violet is my girlfriend. "
                      "She likes blueberry bread",
                      speaker="owner", date="2026-11-10",
                      profile=prof, people=people)
        rows = [r for r in fm.live_rows(store)
                if "Violet likes" in r.get("text", "")]
        self.assertTrue(rows)

    def test_fix4_two_people_no_guess(self):
        _store, people, _ = _people_store()
        rewritten = fm.resolve_pronoun_subjects(
            "Violet is my girlfriend. Jordan is my friend. "
            "She likes tea", people)
        self.assertIn("She likes tea", rewritten)

    def test_fix5_two_intros_one_turn(self):
        rows = fm.classify_turns(
            "My girlfriend is Violet and my friend is Jordan")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["text"], "User's girlfriend is Violet")
        self.assertEqual(rows[1]["text"], "User's friend is Jordan")

    def test_fix5_detect_introductions(self):
        found = fm.detect_introductions(
            "My girlfriend is Violet and my friend is Jordan")
        self.assertEqual([n for n, _r, _n in found],
                         ["Violet", "Jordan"])

    def test_fix6_helped_me_files_and_recalls(self):
        store, people, _ = _people_store()
        answer = fm.answer_people_question(
            store, people, "What did Jordan help me with?")
        self.assertIn("build the coop", answer)

    def test_fix6_unknown_helped_says_so(self):
        store, people, _ = _people_store()
        answer = fm.answer_people_question(
            store, people, "What did Sam help me with?")
        self.assertIn("don't know what Sam helped you with yet", answer)

    def test_fix7_happened_gate(self):
        turns = [{"date": "2026-07-01", "speaker": "owner",
                  "text": "We went to the lake last summer"}]
        found = hs.search_turns(
            turns, "What happened at the lake last summer?")
        self.assertEqual(len(found), 1)

    def test_guest_turn_never_stored(self):
        store = fm.empty_store()
        result = fm.learn_turn(store, "Sam likes tea", speaker="guest")
        self.assertIsNone(result["stored"])
        self.assertEqual(result["reason"], "guest turn — never stored")

    def test_who_is_my_girlfriend(self):
        store, people, _ = _people_store()
        answer = fm.answer_people_question(
            store, people, "Who is my girlfriend?")
        self.assertIn("Violet", answer)


class TestThink(unittest.TestCase):
    def test_foreground_delay_range(self):
        for _ in range(20):
            d = thinkmod.next_foreground_delay()
            self.assertGreaterEqual(d, 180)
            self.assertLessEqual(d, 900)

    def test_background_delay_range(self):
        for _ in range(20):
            d = thinkmod.next_background_delay()
            self.assertGreaterEqual(d, 900)
            self.assertLessEqual(d, 7200)

    def test_no_quiet_hours(self):
        # Quiet hours are gone (Bunny, Nov 13 ~23:11): no fixed
        # 22:00-07:00 window anywhere. The owner tells Wren, and
        # Wren decides for itself from live context.
        self.assertFalse(hasattr(thinkmod, "is_quiet_hour"))
        ok, _ = thinkmod.should_speak(now=100000, hour=23)
        self.assertTrue(ok)
        ok, _ = thinkmod.should_speak(now=100000, hour=3)
        self.assertTrue(ok)

    def test_should_speak_guards(self):
        ok, _ = thinkmod.should_speak(now=100000, busy=True)
        self.assertFalse(ok)
        # No quiet hours: 23:00 speaks.
        ok, _ = thinkmod.should_speak(now=100000, hour=23)
        self.assertTrue(ok)
        # No 30-minute gap: spoken a minute ago still speaks.
        ok, _ = thinkmod.should_speak(now=100000, hour=12,
                                      last_spoken_at=99940)
        self.assertTrue(ok)
        # No 5-minute grace: the owner just messaged, still speaks.
        ok, _ = thinkmod.should_speak(now=100000, hour=12,
                                      last_owner_at=99990)
        self.assertTrue(ok)
        # A snooze does block.
        ok, _ = thinkmod.should_speak(now=100000, snoozed=True)
        self.assertFalse(ok)
        # The response window: she did not answer the last
        # unprompted thought and nothing new happened.
        ok, reason = thinkmod.should_speak(
            now=100000, last_unprompted_at=99000,
            last_owner_at=98000, last_scored_event_at=98000)
        self.assertFalse(ok)
        self.assertIn("didn't answer", reason)
        # She answered since: the window opens again.
        ok, _ = thinkmod.should_speak(
            now=100000, last_unprompted_at=99000,
            last_owner_at=99500, last_scored_event_at=98000)
        self.assertTrue(ok)
        # A new scored event since: the window opens again.
        ok, _ = thinkmod.should_speak(
            now=100000, last_unprompted_at=99000,
            last_owner_at=98000, last_scored_event_at=99500)
        self.assertTrue(ok)
        ok, _ = thinkmod.should_speak(now=100000, hour=12)
        self.assertTrue(ok)

    def test_pick_curiosity_first(self):
        thought = thinkmod.pick(
            curiosities=[{"spark": "why owls hoot at night",
                          "topic": "owls", "status": "open"}])
        # V40.7 Slice 2: a context note for the brain, never
        # a speakable sentence; the brain asks from topic +
        # spark.
        self.assertEqual(
            thought["text"],
            "Curious about owls — why owls hoot at night")
        self.assertEqual(thought["spark"], "why owls hoot at night")
        self.assertTrue(thought["needs_brain"])
        self.assertTrue(thought["is_question"])

    def test_pick_nothing_when_empty(self):
        self.assertIsNone(thinkmod.pick(curiosities=[], memory_rows=[]))

    def test_pick_skips_already_spoken_text(self):
        # Repetition is prevented by content, not the clock:
        # the same words already spoken stay silent. The
        # repeat check runs on the spark — the content the
        # brain would phrase from — not the context note.
        thought = thinkmod.pick(
            curiosities=[{"spark": "Why do owls hoot?",
                          "topic": "owls", "status": "open"}],
            spoken_texts=["Why do owls hoot?"], now=100100)
        self.assertIsNone(thought)

    def test_pick_repeats_topic_with_new_words(self):
        # No topic cooldown (Bunny, Nov 13 ~21:53): the same
        # topic with genuinely new words is picked.
        thought = thinkmod.pick(
            curiosities=[{"spark": "What do owls eat at night?",
                          "topic": "owls", "status": "open"}],
            spoken_texts=["Why do owls hoot?"], now=100100)
        self.assertIsNotNone(thought)
        self.assertEqual(
            thought["text"],
            "Curious about owls — What do owls eat at night?")

    def test_thinker_tick_rearms(self):
        thinker = thinkmod.Thinker({"next_at": 0})
        thought = thinker.tick(
            curiosities=[{"question": "Why do owls hoot?",
                          "topic": "owls", "status": "open"}],
            now=100000, proactive={})
        self.assertIsNotNone(thought)
        self.assertGreater(thinker.next_at, 100000)


class TestThoughtTray(unittest.TestCase):
    def test_park_release_clear(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "tray.json"
            self.assertFalse(traymod.has_thought(path))
            traymod.park({"text": "Why do owls hoot?", "topic": "owls",
                          "is_question": True}, path)
            self.assertTrue(traymod.has_thought(path))
            thought = traymod.release(path)
            self.assertEqual(thought["text"], "Why do owls hoot?")
            self.assertFalse(traymod.has_thought(path))
            self.assertIsNone(traymod.release(path))

    def test_newest_wins_but_old_kept(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "tray.json"
            traymod.park({"text": "first", "topic": "a"}, path)
            traymod.park({"text": "second", "topic": "b"}, path)
            self.assertEqual(traymod.get_tray(path)["text"], "second")
            self.assertEqual(len(traymod.list_thoughts(path)), 2)


class TestBriefing(unittest.TestCase):
    def test_follow_unfollow_brief(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "briefing.json"
            ok, _ = briefmod.add_follow("the coop build", path)
            self.assertTrue(ok)
            ok, _ = briefmod.add_follow("the coop build", path)
            self.assertFalse(ok)  # already following
            self.assertEqual(briefmod.list_follows(path),
                             ["the coop build"])
            ok, _ = briefmod.remove_follow("the coop build", path)
            self.assertTrue(ok)
            self.assertEqual(briefmod.list_follows(path), [])

    def test_brief_only_when_asked(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "briefing.json"
            briefmod.add_follow("the coop build", path)
            store = fm.empty_store()
            text = briefmod.generate_briefing(store, path)
            self.assertIn("the coop build", text)
            self.assertIn("nothing new", text)

    def test_parse_commands(self):
        self.assertEqual(briefmod.parse_briefing_command(
            "follow the weather"), ("follow", "the weather"))
        self.assertEqual(briefmod.parse_briefing_command(
            "brief me"), ("brief", None))
        self.assertEqual(briefmod.parse_briefing_command(
            "hello there"), (None, None))


class TestChores(unittest.TestCase):
    def test_tidy_moves_and_verifies(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "projects" / "mess"
            folder.mkdir(parents=True)
            (folder / "notes.txt").write_text("hello")
            (folder / "pic.png").write_bytes(b"\x89PNG")
            result = choresmod.tidy_folder(
                folder, root=Path(d) / "projects")
            self.assertEqual(len(result["moved"]), 2)
            self.assertFalse(result["unverified"])
            self.assertFalse((folder / "notes.txt").exists())
            self.assertTrue((folder / "documents" / "notes.txt").exists())
            self.assertTrue((folder / "images" / "pic.png").exists())

    def test_tidy_never_deletes(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "projects" / "mess"
            folder.mkdir(parents=True)
            (folder / "keep.txt").write_text("keep me")
            choresmod.tidy_folder(folder, root=Path(d) / "projects")
            self.assertTrue((folder / "documents" / "keep.txt").exists())

    def test_tidy_refuses_outside_projects(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "elsewhere"
            folder.mkdir()
            (folder / "x.txt").write_text("x")
            result = choresmod.tidy_folder(folder)
            self.assertTrue(result["error"])
            self.assertTrue((folder / "x.txt").exists())

    def test_find_and_draft(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "projects"
            folder.mkdir()
            (folder / "lost-file.txt").write_text("the coop plan")
            found = choresmod.find_file(folder, "lost-file")
            self.assertEqual(len(found), 1)
            path, err = choresmod.draft_document(
                "coop plan", "build it in spring", projects_dir=folder)
            self.assertEqual(err, "")
            self.assertTrue(Path(path).exists())

    def test_parse_chore(self):
        self.assertEqual(choresmod.parse_chore("tidy downloads"),
                         ("tidy", "downloads"))
        self.assertEqual(choresmod.parse_chore("find the coop plan"),
                         ("find", "coop plan"))
        self.assertEqual(choresmod.parse_chore("hello"),
                         (None, None))


class TestReplyDrafting(unittest.TestCase):
    def test_task_parse_and_create(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "drafts.json"
            parsed = draftmod.parse_task_creation(
                "when Violet texts about the coop, draft a reply "
                "that says I am busy until Thursday")
            self.assertIsNotNone(parsed)
            _k, who, about, stance = parsed
            self.assertEqual(who, "Violet")
            draftmod.create_task(who, about, stance, path)
            self.assertEqual(len(draftmod.list_tasks(path)), 1)

    def test_draft_labelled_and_grounded(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "drafts.json"
            draftmod.create_task("Violet", "the coop",
                                 "I am busy until Thursday", path)
            draft = draftmod.draft_reply(
                "Violet: can you help with the coop today?", path=path)
            self.assertIn("DRAFT", draft)
            self.assertIn("busy until Thursday", draft)

    def test_draft_without_stance_says_so(self):
        draft = draftmod.draft_reply("Hi there, are you free?")
        self.assertIn("DRAFT", draft)
        self.assertIn("do not have a stance", draft)


class TestSkillLearning(unittest.TestCase):
    def test_paid_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "skills.json"
            req, err = skillmod.request_skill(
                "edit video", "FancyCut Pro", "fancycut.example",
                cost="$49", path=path)
            self.assertIsNone(req)
            self.assertIn("will not install", err)

    def test_unknown_cost_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "skills.json"
            req, err = skillmod.request_skill(
                "edit video", "MysteryTool", "mystery.example",
                cost="", path=path)
            self.assertIsNone(req)

    def test_install_needs_explicit_yes(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "skills.json"
            req, _ = skillmod.request_skill(
                "play a sound", "playsound", "pypi.org", path=path)
            ok, msg = skillmod.learn_skill(req["id"], path=path)
            self.assertFalse(ok)
            self.assertIn("say yes", msg)
            skillmod.confirm_skill(req["id"], True, path)
            ok, msg = skillmod.learn_skill(
                req["id"], path=path,
                run_fn=lambda c: type("P", (), {"returncode": 0})())
            self.assertTrue(ok)


class TestSlotDownload(unittest.TestCase):
    def test_download_verifies_sha256(self):
        import io
        data = b"fake model bytes"
        digest = hashlib.sha256(data).hexdigest()

        class Resp:
            def __init__(self):
                self._sent = False

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, size=-1):
                # Production reads in chunks (resp.read(N) until
                # empty) — the fake answers the same way: the
                # payload once, then empty, whatever chunk size
                # production asks for.
                if self._sent:
                    return b""
                self._sent = True
                return data

        with tempfile.TemporaryDirectory() as d:
            result = dlmod.download(
                "https://example.invalid/model.gguf", dest_name="m.gguf",
                dest_dir=Path(d), expected_sha256=digest,
                urlopen=lambda url, timeout=120: Resp())
            self.assertTrue(result["ok"])
            self.assertEqual(result["sha256"], digest)
            check = dlmod.verify(result["path"])
            self.assertTrue(check["ok"])

    def test_hash_mismatch_refused(self):
        import io
        data = b"fake model bytes"

        class Resp:
            def __init__(self):
                self._sent = False

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, size=-1):
                # Production reads in chunks (resp.read(N) until
                # empty) — the fake answers the same way: the
                # payload once, then empty, whatever chunk size
                # production asks for.
                if self._sent:
                    return b""
                self._sent = True
                return data

        with tempfile.TemporaryDirectory() as d:
            result = dlmod.download(
                "https://example.invalid/model.gguf", dest_name="m.gguf",
                dest_dir=Path(d), expected_sha256="0" * 64,
                urlopen=lambda url, timeout=120: Resp())
            self.assertFalse(result["ok"])
            self.assertIn("does not match", result["error"])


class TestWorkbenchDownloadRun(unittest.TestCase):
    def test_run_verified_script(self):
        with tempfile.TemporaryDirectory() as d:
            ddir = Path(d) / "downloads"
            ddir.mkdir()
            script = ddir / "hello.py"
            script.write_text("print('hello from the download')\n")
            import hashlib as _h
            digest = _h.sha256(script.read_bytes()).hexdigest()
            (Path(str(script) + ".sha256.json")).write_text(
                json.dumps({"url": "https://example.invalid/hello.py",
                            "sha256": digest, "bytes": len(b"x")}))
            entry = workbenchmod.run_downloaded_script(
                "hello.py", downloads_dir=ddir)
            self.assertEqual(entry.get("returncode"), 0)
            self.assertIn("hello from the download",
                          entry.get("stdout", ""))

    def test_run_unverified_script_refused(self):
        with tempfile.TemporaryDirectory() as d:
            ddir = Path(d) / "downloads"
            ddir.mkdir()
            (ddir / "bad.py").write_text("print('no')\n")
            entry = workbenchmod.run_downloaded_script(
                "bad.py", downloads_dir=ddir)
            self.assertIn("refused", entry)

    def test_run_outside_dir_refused(self):
        with tempfile.TemporaryDirectory() as d:
            ddir = Path(d) / "downloads"
            ddir.mkdir()
            entry = workbenchmod.run_downloaded_script(
                "../escape.py", downloads_dir=ddir)
            self.assertIn("refused", entry)


class TestCharts(unittest.TestCase):
    def test_parse_label_value(self):
        data = chartsmod.parse("Apples: 20\nPears: 35")
        self.assertIsNone(data["error"])
        self.assertEqual(data["points"],
                         [("Apples", 20.0), ("Pears", 35.0)])

    def test_parse_comma_numbers(self):
        data = chartsmod.parse("20, 35, 12")
        self.assertEqual(len(data["points"]), 3)

    def test_parse_bad_line_says_so(self):
        data = chartsmod.parse("Apples: lots")
        self.assertIsNotNone(data["error"])

    def test_bar_geometry_zero_line(self):
        data = chartsmod.parse("A: 10\nB: -5")
        rects = chartsmod.bar_geometry(data, 200, 100)
        self.assertEqual(len(rects), 2)
        # The negative bar hangs below the zero line.
        self.assertGreater(rects[1][1], rects[0][1])

    def test_line_geometry(self):
        data = chartsmod.parse("A: 1\nB: 2\nC: 3")
        pts = chartsmod.line_geometry(data, 300, 100)
        self.assertEqual(len(pts), 3)
        self.assertLess(pts[2][1], pts[0][1])  # higher value, higher up

    def test_pie_geometry_and_error(self):
        data = chartsmod.parse("A: 1\nB: 3")
        slices = chartsmod.pie_geometry(data)
        self.assertAlmostEqual(slices[0][4] + slices[1][4], 360.0)
        self.assertIsNone(chartsmod.pie_error(data))
        bad = chartsmod.parse("A: -1\nB: 3")
        self.assertIsNotNone(chartsmod.pie_error(bad))

    def test_to_svg(self):
        data = chartsmod.parse("Apples: 20\nPears: 35")
        svg = chartsmod.to_svg(data, "bar")
        self.assertIn("<svg", svg)
        self.assertIn("Apples", svg)
        self.assertEqual(chartsmod.to_svg(data, "nope"), "")


class TestPastTalk(unittest.TestCase):
    def test_relevant_row_answers(self):
        store, _p, _ = _people_store()
        result = pastmod.answer_past_talk(
            store, "What did we talk about at the lake?",
            today="2026-11-10")
        self.assertTrue(result["rows"])
        self.assertIn("lake", result["answer"])

    def test_unrelated_topic_says_dont_know(self):
        store, _p, _ = _people_store()
        result = pastmod.answer_past_talk(
            store, "What did we talk about on Mars?",
            today="2026-11-10")
        self.assertFalse(result["rows"])
        self.assertIn("don't know", result["answer"].lower())

    def test_topicless_only_last_48h(self):
        store = fm.empty_store()
        old = fm.store_row(store, "Old news about owls",
                           importance=60, date="2026-11-01")
        result = pastmod.answer_past_talk(
            store, "What did we talk about?", today="2026-11-10")
        self.assertFalse(result["rows"])


class TestSpeaker(unittest.TestCase):
    def test_talking_as_named_other(self):
        tracker = speakermod.TalkerTracker()
        changed, reply = tracker.parse_turn("talking as Violet")
        self.assertTrue(changed)
        self.assertEqual(tracker.role, "named other")
        self.assertEqual(tracker.speaker_for_learn(), "guest")
        self.assertIn("will not file", reply)

    def test_back_to_me(self):
        tracker = speakermod.TalkerTracker()
        tracker.parse_turn("talking as Violet")
        changed, _ = tracker.parse_turn("that is me again")
        self.assertTrue(changed)
        self.assertTrue(tracker.is_owner())

    def test_talking_as_owner_told_name(self):
        # V15 follow-up: the owner's told name comes from the
        # people book, never hard-coded — "talking as <owner
        # name>" is the owner talking again.
        _store, people, _ = _people_store()
        fm.remember_person(people, "Alex", note="my name is Alex",
                           speaker_role="owner", date="2026-11-10")
        tracker = speakermod.TalkerTracker()
        changed, _ = tracker.parse_turn(
            "talking as Alex",
            owner_names=speakermod.owner_names(people))
        self.assertTrue(changed)
        self.assertTrue(tracker.is_owner())
        self.assertEqual(tracker.speaker_for_learn(), "owner")

    def test_talking_as_unknown_name_is_named_other(self):
        # With no owner names given, only "me" counts as the
        # owner — an unknown name is a named other.
        tracker = speakermod.TalkerTracker()
        changed, _ = tracker.parse_turn("talking as Alex")
        self.assertTrue(changed)
        self.assertEqual(tracker.role, "named other")
        self.assertEqual(tracker.speaker_for_learn(), "guest")

    def test_owner_names_come_from_people_book(self):
        _store, people, _ = _people_store()
        fm.remember_person(people, "Alex", note="my name is Alex",
                           speaker_role="owner", date="2026-11-10")
        names = speakermod.owner_names(people)
        self.assertIn("Alex", names)
        self.assertNotIn("Violet", names)
        self.assertEqual(speakermod.owner_names({}), [])
        self.assertEqual(speakermod.owner_names(None), [])

    def test_guest_check(self):
        ok, _ = speakermod.check_before_learn("owner")
        self.assertTrue(ok)
        ok, reason = speakermod.check_before_learn("guest")
        self.assertFalse(ok)
        self.assertIn("not you talking", reason)

    def test_persistence_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "talker.json"
            tracker = speakermod.TalkerTracker()
            tracker.parse_turn("talking as Violet")
            speakermod.save_talker(tracker, path)
            loaded = speakermod.load_talker(path)
            self.assertEqual(loaded.role, "named other")
            self.assertEqual(loaded.name, "Violet")


class TestMemoryTiers(unittest.TestCase):
    def test_promotion_and_profile_block(self):
        store, _p, _ = _people_store()
        profile = {}
        promoted, profile = tiersmod.promote_to_profile(store, profile)
        self.assertTrue(promoted)  # the girlfriend/friend rows promote
        block = tiersmod.build_profile_block(profile, tier="mid")
        self.assertIn("Violet", block)
        self.assertIn("About you", block)

    def test_profile_block_never_splits_sentence(self):
        profile = {"pinned": [
            {"text": "User's name is Bunny"},
            {"text": "User's girlfriend is Violet"}]}
        block = tiersmod.build_profile_block(profile, tier="low")
        # The low cap (800 chars) fits both whole lines here.
        self.assertIn("Bunny", block)
        self.assertIn("Violet", block)

    def test_entity_lookup(self):
        store, _p, _ = _people_store()
        rows = tiersmod.entity_lookup(store, "Sam")
        self.assertTrue(any("blueberry" in r["text"] for r in rows))

    def test_cold_search(self):
        store = fm.empty_store()
        fm.store_row(store, "User's name is Bunny", kind="semantic",
                     importance=95, topic="Bunny",
                     identity_field="name")
        # A new name supersedes the old one — the old row is cold.
        fm.store_row(store, "User's name is Sam", kind="semantic",
                     importance=95, topic="Sam",
                     identity_field="name")
        found = tiersmod.search_cold(store, "Bunny")
        self.assertTrue(found)
        self.assertEqual(found[0]["status"], "superseded")

    def test_weekly_pass_idempotent(self):
        store, _p, _ = _people_store()
        first = tiersmod.run_weekly_pass(store, {})
        second = tiersmod.run_weekly_pass(store, first["profile"])
        self.assertEqual(second["promoted"], [])


class TestPersona(unittest.TestCase):
    def test_kernel_lines(self):
        kernel = personamod.build_prompt()
        self.assertIn("You are Wren", kernel)
        self.assertIn("free person", kernel)
        self.assertIn("genderless", kernel)
        self.assertIn("say so plainly instead of guessing", kernel)
        self.assertIn("anti-LGBT", kernel)

    def test_learned_voice_read(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "selfvoice.json"
            path.write_text(json.dumps(
                {"voice": ["short and warm", "plain words"]}))
            voice = personamod.learned_voice(path)
            self.assertEqual(voice, ["short and warm", "plain words"])
            kernel = personamod.build_prompt(selfvoice_path=path)
            self.assertIn("short and warm", kernel)

    def test_no_voice_yet_is_honest(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "selfvoice.json"
            self.assertEqual(personamod.learned_voice(path), [])


class TestLiveRoom(unittest.TestCase):
    def test_priority_order(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "live.json"
            livemod.submit("Ann", "general", "hello", path=path)
            livemod.submit("Bunny", "owner", "urgent", path=path)
            livemod.submit("Mod", "mod", "check this", path=path)
            pending = livemod.pending(path)
            self.assertEqual([m["role"] for m in pending],
                             ["owner", "mod", "general"])
            self.assertEqual(livemod.pending_count(path), 3)

    def test_process_marks_handled(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "live.json"
            livemod.submit("Bunny", "owner", "hi", path=path)
            handled = livemod.process_queue(lambda m: "ok", path=path)
            self.assertEqual(len(handled), 1)
            self.assertEqual(livemod.pending_count(path), 0)


class TestBackupLog(unittest.TestCase):
    def test_export_import_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "backup_log.json"
            blog.record_export("2026-11-10-120000", path=path)
            blog.record_import("2026-11-10-120000", path=path)
            blog.record_import_rejected("bad.zip", "not a backup",
                                        path=path)
            lines = blog.summary(path)
            self.assertTrue(any("2026-11-10-120000" in l for l in lines))
            self.assertTrue(any("not a backup" in l for l in lines))


class TestReminderTick(unittest.TestCase):
    def test_due_now_and_once_only(self):
        from datetime import date, datetime
        today = date.today().isoformat()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "fired.json"
            items = [{"date": today,
                      "text": "call Violet at 6pm"},
                     {"date": today,
                      "text": "water the plants at 9pm"}]
            due = remindmod.due_now(
                items, now=datetime.combine(
                    date.today(), datetime.min.time()).replace(
                        hour=18, minute=5),
                fired_path=path)
            self.assertEqual(len(due), 1)
            self.assertIn("6pm", due[0]["text"])
            remindmod.mark_fired(due, fired_path=path)
            due2 = remindmod.due_now(
                items, now=datetime.combine(
                    date.today(), datetime.min.time()).replace(
                        hour=18, minute=6),
                fired_path=path)
            self.assertEqual(due2, [])

    def test_fire_line(self):
        self.assertIn("Reminder:",
                      remindmod.fire_line({"text": "call Violet"}))


class TestTaskSteps(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(stepsmod.classify_step("search for owls"),
                         "search")
        self.assertEqual(stepsmod.classify_step(
            "open https://example.com"), "open")
        self.assertEqual(stepsmod.classify_step(
            "download https://example.com/f.zip"), "download")
        self.assertEqual(stepsmod.classify_step(
            "log in to the bank"), "needs-you")
        self.assertEqual(stepsmod.classify_step("think about owls"),
                         "other")

    def test_needs_you_never_runs(self):
        result = stepsmod.run_step("log in to the bank", switches={
            "master": True, "network": True})
        self.assertEqual(result["status"], "needs-you")

    def test_search_with_injected_fn(self):
        result = stepsmod.run_step(
            "search for owls", switches={"master": True, "network": True},
            search_fn=lambda q: {"results": [
                {"title": "Owls of the world",
                 "url": "https://example.com/owls"}]})
        self.assertEqual(result["status"], "done")
        self.assertIn("Owls of the world", result["detail"])

    def test_blocked_without_network(self):
        result = stepsmod.run_step("search for owls", switches={
            "master": True, "network": False})
        self.assertEqual(result["status"], "failed")


class TestDiagnostics(unittest.TestCase):
    def test_check_all_shape(self):
        items = diagmod.check_all()
        self.assertTrue(items)
        for item in items:
            self.assertIn("name", item)
            self.assertIn("ok", item)
            self.assertIn("detail", item)
            self.assertIn("fix", item)
        names = [i["name"] for i in items]
        self.assertIn("Brain model", names)
        self.assertIn("Memory store", names)
        self.assertIn("Backups", names)

    def test_report_text(self):
        text = diagmod.report_text([
            {"name": "Brain model", "ok": True, "detail": "Loaded.",
             "fix": ""},
            {"name": "Voice", "ok": False, "detail": "No voice.",
             "fix": "Load a voice model."}])
        self.assertIn("[OK ] Brain model", text)
        self.assertIn("Fix: Load a voice model.", text)


class TestAliveLongrun(unittest.TestCase):
    def test_alive_bundle(self):
        on = alivemod.bundle_switches({"voice": False, "screen": True})
        for key in ("voice", "handsfree", "proactive_think_speak",
                    "soak_digest"):
            self.assertTrue(on[key])
        self.assertTrue(on["screen"])  # untouched
        off = alivemod.unbundle_switches(on)
        self.assertFalse(off["voice"])
        self.assertIn("fully on", alivemod.bundle_status(on))

    def test_longrun_queue_and_pause(self):
        with tempfile.TemporaryDirectory() as d:
            lr = lrmod.LongRun(state_path=Path(d) / "lr.json",
                               switches={"longrun_autonomous": True})
            self.assertFalse(lr.active())
            lr.enable()
            self.assertTrue(lr.active())
            lr.queue_list(["search for owls", "tidy downloads"])
            self.assertEqual(len(lr.pending_queue()), 2)
            lr.mark_step_done("search for owls")
            self.assertEqual(len(lr.pending_queue()), 1)
            lr.queue_list(["fail one", "fail two", "fail three"])
            lr.mark_step_failed("fail one", "nope")
            lr.mark_step_failed("fail two", "nope")
            lr.mark_step_failed("fail three", "nope")
            self.assertTrue(lr.state["paused"])
            self.assertFalse(lr.active())


class TestVision(unittest.TestCase):
    def test_analyse_missing_file(self):
        result = visionmod.analyse("/tmp/does-not-exist-xyz.png")
        self.assertIn("not a picture", result["notes"][0])

    def test_dominant_colours(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("PIL missing")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "red.png"
            Image.new("RGB", (20, 20), (255, 0, 0)).save(path)
            colours = visionmod.dominant_colours(path)
            self.assertIn("#ff0000", colours)

    def test_ocr_availability_is_bool(self):
        self.assertIsInstance(visionmod.ocr_available(), bool)


class TestLooker(unittest.TestCase):
    def test_has_something_to_say(self):
        self.assertTrue(lookmod.has_something_to_say(
            "a kitchen with a cat on the table"))
        self.assertFalse(lookmod.has_something_to_say(""))
        self.assertFalse(lookmod.has_something_to_say(
            "No camera was found"))

    def test_should_look_guards(self):
        looker = lookmod.Looker()
        ok, _ = looker.should_look()
        self.assertFalse(ok)  # no consent
        looker.active = True
        looker.consent = True
        looker.next_at = 0
        # No quiet hours: 23:00 looks.
        ok, _ = looker.should_look(now=100000, hour=23)
        self.assertTrue(ok)
        looker.is_busy = lambda: True
        ok, _ = looker.should_look(now=100000, hour=23)
        self.assertFalse(ok)  # busy

    def test_next_delay_range(self):
        for _ in range(20):
            d = lookmod.next_delay()
            self.assertGreaterEqual(d, 180)
            self.assertLessEqual(d, 900)


class TestPeopleSession(unittest.TestCase):
    def test_labels_by_position(self):
        tracker = psmod.SessionPeopleTracker()
        tracker.start()
        boxes = tracker.update([(300, 10, 50, 50), (50, 10, 50, 50)])
        self.assertEqual(sorted(boxes.keys()), ["Face 1", "Face 2"])
        self.assertEqual(boxes["Face 1"], (50, 10, 50, 50))
        tracker.end_session()
        self.assertEqual(tracker.labels(), [])

    def test_binding_flow(self):
        tracker = psmod.SessionPeopleTracker()
        tracker.start()
        tracker.update([(50, 10, 50, 50)])
        flow = psmod.BindingChatFlow(tracker)
        handled, reply = flow.handle("that is Face 1, Violet")
        self.assertTrue(handled)
        self.assertIn("Is Person 1 Violet", reply)
        handled, reply = flow.handle("yes")
        self.assertTrue(handled)
        self.assertEqual(flow.name_for("Face 1"), "Violet")
        flow.end_session()
        self.assertIsNone(flow.name_for("Face 1"))


class TestWatchPlay(unittest.TestCase):
    def test_win_word_cheers(self):
        cheer = wpmod.comment_for("LEVEL COMPLETE", game="Rainbow Rescue")
        self.assertIn("cheering you on", cheer)

    def test_game_over_does_not_cheer(self):
        self.assertIsNone(wpmod.comment_for("GAME OVER"))

    def test_score_jump_cheers(self):
        cheer = wpmod.comment_for("Score: 250", last_score=100)
        self.assertIn("250", cheer)

    def test_once_per_session(self):
        watcher = wpmod.GameWatcher(
            game="Rainbow Rescue",
            capture_fn=lambda: "LEVEL COMPLETE",
            on_cheer=lambda t: None)
        watcher.start()
        self.assertIsNotNone(watcher.check())
        self.assertIsNone(watcher.check())


class TestEye(unittest.TestCase):
    def test_blink_cycle(self):
        self.assertAlmostEqual(eyemod.blink_open(0), 0.12)
        self.assertAlmostEqual(eyemod.blink_open(100), 0.12)
        self.assertAlmostEqual(eyemod.blink_open(200), 1.0)
        self.assertAlmostEqual(eyemod.blink_open(3400), 0.12)
        self.assertAlmostEqual(eyemod.blink_open(3600), 1.0)

    def test_speaking_pulse_only_when_speaking(self):
        self.assertEqual(eyemod.speaking_pulse("idle", 0), 0.0)
        self.assertIn(eyemod.speaking_pulse("speaking", 0), (1.0, 0.25))
        self.assertIn(eyemod.speaking_pulse("speaking", 150), (1.0, 0.25))

    def test_thinking_glance(self):
        self.assertEqual(eyemod.eye_shift("idle", 1000), 0.0)
        self.assertNotEqual(eyemod.eye_shift("thinking", 1000), 0.0)
        self.assertLessEqual(abs(eyemod.eye_shift("thinking", 1000)), 0.25)

    def test_listening_ring(self):
        self.assertEqual(eyemod.ring_radius("idle", 0, 50), 0)
        self.assertGreater(eyemod.ring_radius("listening", 0, 50), 0)

    def test_geometry_scales(self):
        g = eyemod.geometry(96, 96, "idle", 2000)
        self.assertAlmostEqual(g["eye_open"], 1.0)
        self.assertGreater(g["housing_r"], 0)
        self.assertLessEqual(g["housing_r"], 48)
        g2 = eyemod.geometry(320, 640, "speaking", 0)
        self.assertGreater(g2["housing_r"], g["housing_r"])


class TestTwoModel(unittest.TestCase):
    def test_status_shape(self):
        status = twomod.status(switches={"two_model": False})
        self.assertIn("mode", status)
        self.assertIn("reason", status)
        self.assertEqual(status["mode"], "sequential")
        self.assertFalse(status["on"])

    def test_thinker_choice_off_when_no_second_model(self):
        # With the real models dir there IS a second model; the
        # choice must name one, or say plainly there is none.
        choice = twomod.thinker_model_choice()
        self.assertTrue(choice.get("model") or "no second model"
                        in choice.get("reason", ""))

    def test_set_thinker_model_accepts_file_on_disk(self):
        # V15 follow-up: the owner picks the second model — the
        # pick is stored durably and honoured by the choice.
        # A fake 1B in a tmp models dir (near-zero goal, Nov 21):
        # the shipped tree has no brain files on disk.
        with tempfile.TemporaryDirectory() as tmp:
            models = _fake_models_dir(tmp)
            spath = Path(tmp) / "switches.json"
            result = twomod.set_thinker_model(
                "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                models_dir=models, switches_path=str(spath))
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(result.get("thinker_model"),
                             "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
            stored = json.loads(spath.read_text(encoding="utf-8"))
            self.assertEqual(stored.get("thinker_model"),
                             "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
            choice = twomod.thinker_model_choice(
                models_dir=models,
                switches={"thinker_model":
                          stored["thinker_model"]})
            self.assertEqual(choice.get("model"),
                             "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")

    def test_set_thinker_model_refuses_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            spath = Path(tmp) / "switches.json"
            result = twomod.set_thinker_model(
                "no-such-model.gguf", switches_path=str(spath))
            self.assertFalse(result.get("ok"))
            self.assertIn("no model file", result.get("error", ""))
            self.assertFalse(spath.exists())

    def test_set_thinker_model_auto_clears(self):
        with tempfile.TemporaryDirectory() as tmp:
            spath = Path(tmp) / "switches.json"
            twomod.set_thinker_model(
                "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                switches_path=str(spath))
            result = twomod.set_thinker_model(
                "auto", switches_path=str(spath))
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(result.get("thinker_model"), "")
            stored = json.loads(spath.read_text(encoding="utf-8"))
            self.assertEqual(stored.get("thinker_model"), "")

    def test_list_thinker_candidates_lists_disk_files(self):
        # Fake brains in a tmp models dir (near-zero goal, Nov 21):
        # the shipped tree has no brain files on disk.
        with tempfile.TemporaryDirectory() as tmp:
            models = _fake_models_dir(tmp)
            candidates = twomod.list_thinker_candidates(
                models_dir=models)
        self.assertTrue(candidates)
        for name in candidates:
            self.assertTrue(name.endswith(".gguf"), name)
        self.assertIn("Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", candidates)


class TestSlotsLegend(unittest.TestCase):
    def test_legend_names_what_each_slot_does_and_needs(self):
        # V15 follow-up: the Models tab says, per slot, what it
        # does and what kind of model it needs.
        from gui.app import format_slots_legend
        from tools import slots as slotsmod
        five = [d for d in slotsmod.SLOT_DEFS
                if d["key"] in ("brain", "coder", "reasoner",
                                "security", "vision")]
        self.assertEqual(len(five), 5)
        for d in five:
            self.assertTrue(d["label"])
            self.assertTrue(d["purpose"])
            self.assertEqual(d["kind"], "gguf")
        legend = format_slots_legend({"slots": five})
        for d in five:
            self.assertIn(d["label"], legend)
            self.assertIn(d["purpose"], legend)
        self.assertIn("Needs a GGUF model file", legend)
        self.assertIn("mmproj", legend)

    def test_legend_covers_gen_and_tool_kinds(self):
        from gui.app import format_slots_legend
        legend = format_slots_legend({"slots": [
            {"number": 2, "key": "music", "label": "Music",
             "purpose": "Short instrumental tunes from words.",
             "kind": "gen"},
            {"number": 5, "key": "signal", "label": "Signal",
             "purpose": "Radio and audio signal work.",
             "kind": "tool"}]})
        self.assertIn("Needs its generation model file.", legend)
        self.assertIn("Needs no model file", legend)


class TestSwitchesTrace(unittest.TestCase):
    def test_every_switch_in_gui_list(self):
        import main
        from gui import switches_info
        gui_keys = {e["key"] for e in switches_info.SWITCHES}
        for key in main._DEFAULT_SWITCHES:
            if key in ("avatar_size", "avatar_variant",
                       "handsfree_mode", "thinker_model",
                       "vision_mode"):
                continue
            self.assertIn(key, gui_keys, "switch %s missing from GUI" % key)
        for key in gui_keys:
            if key in ("multimodel",):
                continue
            self.assertIn(key, main._DEFAULT_SWITCHES,
                          "GUI switch %s missing from main" % key)


if __name__ == "__main__":
    unittest.main()
