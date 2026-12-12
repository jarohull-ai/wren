"""Unit + CLI tests for the current-project note (tools/project_note.py)
and the per-project review digests (tools/forever_memory.py
write_project_digest + tools/dayreview.py).

Covers: note set/show/add/clear round-trips, switching projects,
the prompt block (including the do-not-mix line), the digest rows
(including idempotence), the review writing one digest per project,
and the `project` subcommand end to end in a copied tree. Invented
examples only. Genderless language throughout.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))

from tools import dayreview
from tools import forever_memory as fm
from tools import project_note as pn

IGNORE = shutil.ignore_patterns(
    "models", "bin", "runs", "__pycache__", ".git",
    "phase7-scratch", "phase7-clean-test")


def run_cli(cwd, *args):
    """Run main.py in the copied tree; return (returncode, stdout)."""
    r = subprocess.run(
        [sys.executable, "main.py", *args],
        cwd=str(cwd), capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


class ProjectNoteTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.note_path = self.root / "current_project.md"
        self.projects_dir = self.root / "projects"
        self.projects_dir.mkdir()
        (self.projects_dir / "shelter-4x5").mkdir()
        (self.projects_dir / "chicken-coop").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_note_formats_to_empty_prompt(self):
        self.assertEqual(pn.load_note(self.note_path)["slug"], "")
        self.assertEqual(pn.format_for_prompt(self.note_path), "")
        self.assertEqual(
            pn.with_project_context("hello", self.note_path), "hello")

    def test_format_for_prompt_caps_to_whole_lines(self):
        # Defect D, 2026-11-11: the phone tier caps the project
        # note (~1,190 chars uncapped) so a memory row still
        # fits the 1B prompt budget. The cap keeps whole lines
        # only — never split mid-sentence — and the header and
        # project identity always survive.
        pn.set_current("chicken-coop", "Chicken coop for 6 hens",
                       about="A small coop in the yard.",
                       path=self.note_path, projects_dir=self.projects_dir)
        for i in range(10):
            pn.add_decision("Decision number %d about the coop build "
                            "and the roof sheets" % i,
                            path=self.note_path)
        full = pn.format_for_prompt(self.note_path)
        self.assertGreater(len(full), 600)
        capped = pn.format_for_prompt(self.note_path, max_chars=600)
        self.assertLessEqual(len(capped), 600)
        self.assertIn("Background about the current project", capped)
        self.assertIn("Chicken coop for 6 hens", capped)
        self.assertIn("Decision number 0", capped)
        # No partial line: every capped line is a whole line of
        # the full block.
        for line in capped.split("\n"):
            self.assertIn(line, full)
        self.assertEqual(
            pn.with_project_context("hello", self.note_path,
                                    max_chars=600),
            capped + "\n\nhello")

    def test_set_and_show_round_trip(self):
        pn.set_current("chicken-coop", "Chicken coop for 6 hens",
                       about="A small coop in the yard.",
                       path=self.note_path, projects_dir=self.projects_dir)
        note = pn.load_note(self.note_path)
        self.assertEqual(note["slug"], "chicken-coop")
        self.assertEqual(note["title"], "Chicken coop for 6 hens")
        self.assertEqual(note["about"], "A small coop in the yard.")
        text = pn.format_for_prompt(self.note_path)
        self.assertIn("Chicken coop for 6 hens", text)
        self.assertIn("A small coop in the yard.", text)
        # The block is labelled as background, so the model
        # answers the owner's message, not the note's open
        # questions (Turn A hijack, 2026-11-09).
        self.assertIn("Background about the current project", text)
        self.assertIn("not the open questions listed here", text)

    def test_switching_moves_old_project_to_others(self):
        pn.set_current("shelter-4x5", "Shelter for a family of four",
                       about="People, not animals.",
                       path=self.note_path, projects_dir=self.projects_dir)
        pn.set_current("chicken-coop", "Chicken coop for 6 hens",
                       path=self.note_path, projects_dir=self.projects_dir)
        note = pn.load_note(self.note_path)
        self.assertEqual(note["slug"], "chicken-coop")
        self.assertIn("shelter-4x5: Shelter for a family of four",
                      note["others"])
        text = pn.format_for_prompt(self.note_path)
        self.assertIn("do not mix", text)
        self.assertIn("Shelter for a family of four", text)

    def test_re_setting_same_project_keeps_decisions(self):
        pn.set_current("chicken-coop", "Chicken coop",
                       path=self.note_path, projects_dir=self.projects_dir)
        pn.add_decision("10 roof sheets, not 8", path=self.note_path)
        pn.set_current("chicken-coop", "Chicken coop for 6 hens",
                       path=self.note_path, projects_dir=self.projects_dir)
        note = pn.load_note(self.note_path)
        self.assertIn("10 roof sheets, not 8", note["decisions"])

    def test_decisions_and_questions(self):
        pn.set_current("chicken-coop", "Chicken coop",
                       path=self.note_path, projects_dir=self.projects_dir)
        pn.add_decision("Roosting bars 1.8 m for 6 hens",
                        path=self.note_path)
        pn.add_question("How high should the coop sit off the ground?",
                        path=self.note_path)
        # Adding the same line twice does not duplicate it.
        pn.add_decision("Roosting bars 1.8 m for 6 hens",
                        path=self.note_path)
        note = pn.load_note(self.note_path)
        self.assertEqual(note["decisions"],
                         ["Roosting bars 1.8 m for 6 hens"])
        self.assertEqual(
            note["questions"],
            ["How high should the coop sit off the ground?"])
        text = pn.format_for_prompt(self.note_path)
        self.assertIn("Decisions so far:", text)
        self.assertIn("Open questions:", text)

    def test_add_without_a_project_raises(self):
        with self.assertRaises(ValueError):
            pn.add_decision("something", path=self.note_path)
        with self.assertRaises(ValueError):
            pn.add_question("something?", path=self.note_path)

    def test_clear_moves_current_to_others(self):
        pn.set_current("shelter-4x5", "Shelter for a family of four",
                       path=self.note_path, projects_dir=self.projects_dir)
        pn.clear_current(path=self.note_path)
        note = pn.load_note(self.note_path)
        self.assertEqual(note["slug"], "")
        self.assertIn("shelter-4x5: Shelter for a family of four",
                      note["others"])
        self.assertEqual(pn.format_for_prompt(self.note_path), "")

    def test_list_projects(self):
        self.assertEqual(pn.list_projects(self.projects_dir),
                         ["chicken-coop", "shelter-4x5"])


class ProjectDigestTestCase(unittest.TestCase):
    def test_digest_row_and_idempotence(self):
        store = fm.empty_store()
        row = fm.write_project_digest(
            store, "chicken-coop",
            ["We need 10 roof sheets for the coop.",
             "The coop is for 6 hens."],
            date="2026-11-08")
        self.assertIsNotNone(row)
        self.assertEqual(row["topic"], "project:chicken-coop")
        self.assertEqual(row["source"], "project digest")
        self.assertEqual(row["importance"], 85)
        self.assertIn("10 roof sheets", row["text"])
        # Same project, same day: nothing new is written.
        again = fm.write_project_digest(
            store, "chicken-coop", ["More coop talk."],
            date="2026-11-08")
        self.assertIsNone(again)
        self.assertEqual(len(store["rows"]), 1)
        # Another day writes again.
        nxt = fm.write_project_digest(
            store, "chicken-coop", ["More coop talk."],
            date="2026-11-09")
        self.assertIsNotNone(nxt)
        self.assertEqual(len(store["rows"]), 2)

    def test_digest_needs_a_project_and_text(self):
        store = fm.empty_store()
        self.assertIsNone(fm.write_project_digest(store, "", ["x"]))
        self.assertIsNone(
            fm.write_project_digest(store, "chicken-coop", []))

    def test_review_writes_one_digest_per_project(self):
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        (root / "runs").mkdir()
        chat = root / "runs" / "chat.jsonl"
        store_path = root / "memories.json"
        corr_path = root / "corrections.json"
        people_path = root / "people.json"
        cur_path = root / "curiosities.json"
        mem_path = root / "memory.json"
        mem_path.write_text(json.dumps({"open_loops": []}),
                            encoding="utf-8")
        cur_path.write_text(json.dumps({"curiosities": []}),
                            encoding="utf-8")
        chat.write_text("".join(json.dumps(t) + "\n" for t in [
            {"date": "2026-11-08", "speaker": "owner",
             "text": "The shelter is for a family of four people.",
             "project": "shelter-4x5"},
            {"date": "2026-11-08", "speaker": "owner",
             "text": "The coop needs 10 roof sheets.",
             "project": "chicken-coop"},
            {"date": "2026-11-08", "speaker": "owner",
             "text": "Hello, how are you?"},
        ]), encoding="utf-8")
        rep = dayreview.review_day(
            day="2026-11-08", chat_path=chat,
            reviews_dir=root / "runs",
            processed_path=root / "runs" / "processed-turns.json",
            store_path=store_path, corrections_path=corr_path,
            people_path=people_path, curiosities_path=cur_path,
            memory_path=mem_path)
        self.assertEqual(sorted(rep["project_digests"]),
                         ["chicken-coop", "shelter-4x5"])
        store = fm.load_memories(store_path)
        digests = [r for r in store["rows"]
                   if r.get("source") == "project digest"]
        self.assertEqual(len(digests), 2)
        topics = sorted(r["topic"] for r in digests)
        self.assertEqual(topics,
                         ["project:chicken-coop", "project:shelter-4x5"])
        tmp.cleanup()


class AutoNoteUpdateTestCase(unittest.TestCase):
    """Wren keeps its own project note (V10): the separate
    extraction pass reads the owner's words + the reply and emits
    NOTE: / QUESTION: / DONE: lines, which are grounded against
    the owner's own words and only the grounded ones are written.
    A trailing NOTE: / QUESTION: block in the reply itself is a
    secondary path with the same grounding. An invented line is
    dropped, never written — that is the rule: only what was
    plainly said."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.note_path = self.root / "current_project.md"
        self.projects_dir = self.root / "projects"
        self.projects_dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self):
        pn.set_current("chicken-coop", "Chicken coop for 6 hens",
                       path=self.note_path, projects_dir=self.projects_dir)

    def test_trailing_note_lines_are_split_off(self):
        owner = ("Let's put the coop three feet up off the ground. "
                 "How high should the ramp be?")
        reply = ("Sure, three feet up it is.\n"
                 "NOTE: The coop sits three feet off the ground.\n"
                 "QUESTION: How high should the ramp be?")
        clean, updates = pn.extract_note_updates(owner, reply)
        self.assertEqual(clean, "Sure, three feet up it is.")
        self.assertEqual(updates, [
            ("decision", "The coop sits three feet off the ground."),
            ("question", "How high should the ramp be?")])

    def test_mid_reply_note_line_is_not_an_update(self):
        owner = "The coop goes three feet up."
        reply = ("NOTE: this is just prose.\n"
                 "The coop sits three feet up.")
        clean, updates = pn.extract_note_updates(owner, reply)
        self.assertEqual(clean, reply)
        self.assertEqual(updates, [])

    def test_reply_of_only_note_lines_keeps_original(self):
        owner = "The coop goes three feet up."
        reply = "NOTE: The coop sits three feet off the ground."
        clean, updates = pn.extract_note_updates(owner, reply)
        self.assertEqual(clean, reply)
        self.assertEqual(updates, [])

    def test_grounded_note_is_kept_and_invented_is_dropped(self):
        owner = "Let's put the coop three feet up off the ground."
        reply = ("Sure.\n"
                 "NOTE: The coop sits three feet off the ground.\n"
                 "NOTE: Add ventilation to the coop.")
        clean, updates = pn.extract_note_updates(owner, reply)
        self.assertEqual(updates, [
            ("decision", "The coop sits three feet off the ground.")])

    def test_apply_writes_grounded_lines_to_the_note(self):
        self._seed()
        owner = "Let's put the coop three feet up off the ground."
        reply = ("Sure.\n"
                 "NOTE: The coop sits three feet off the ground.\n"
                 "NOTE: Add ventilation to the coop.")
        clean, written = pn.apply_note_updates(
            owner, reply, path=self.note_path)
        self.assertEqual(clean, "Sure.")
        self.assertEqual(written, [
            ("decision", "The coop sits three feet off the ground.")])
        note = pn.load_note(self.note_path)
        self.assertIn("The coop sits three feet off the ground.",
                      note["decisions"])
        self.assertFalse(any("ventilation" in d
                             for d in note["decisions"]))

    def test_apply_without_a_project_is_a_noop(self):
        owner = "The coop goes three feet up."
        reply = ("Sure.\n"
                 "NOTE: The coop sits three feet off the ground.")
        clean, written = pn.apply_note_updates(
            owner, reply, path=self.note_path)
        self.assertEqual(clean, reply)
        self.assertEqual(written, [])

    def test_apply_never_raises(self):
        owner = "The coop goes three feet up."
        reply = ("Sure.\n"
                 "NOTE: The coop sits three feet off the ground.")
        clean, written = pn.apply_note_updates(
            owner, reply, path=self.root)  # a directory, not a file
        self.assertEqual(clean, reply)
        self.assertEqual(written, [])

    def test_write_note_updates_grounds_and_writes(self):
        self._seed()
        owner = "Let's put the coop three feet up off the ground."
        written = pn.write_note_updates(owner, [
            ("decision", "The coop sits three feet off the ground."),
            ("decision", "Add ventilation to the coop."),
            ("question", "How high should the ramp be?"),
        ], path=self.note_path)
        self.assertEqual(written, [
            ("decision", "The coop sits three feet off the ground.")])
        note = pn.load_note(self.note_path)
        self.assertIn("The coop sits three feet off the ground.",
                      note["decisions"])
        self.assertFalse(any("ventilation" in d
                             for d in note["decisions"]))

    def test_write_note_updates_done_puts_project_down(self):
        self._seed()
        owner = ("The coop sits three feet up and "
                 "we're finished with it.")
        written = pn.write_note_updates(owner, [
            ("decision", "The coop sits three feet off the ground."),
            ("done", "The chicken coop is finished."),
        ], path=self.note_path)
        self.assertEqual(written, [
            ("decision", "The coop sits three feet off the ground."),
            ("done", "The chicken coop is finished.")])
        note = pn.load_note(self.note_path)
        self.assertEqual(note["slug"], "")
        self.assertIn("chicken-coop: Chicken coop for 6 hens",
                      note["others"])

    def test_write_note_updates_no_project_writes_nothing(self):
        owner = "Let's put the coop three feet up off the ground."
        written = pn.write_note_updates(owner, [
            ("decision", "The coop sits three feet off the ground."),
        ], path=self.note_path)
        self.assertEqual(written, [])

    def test_write_note_updates_dedupes_a_repeated_line(self):
        # The extractor may fill all three grammar lines with
        # the same decision: the note gets it once and the
        # owner is told once.
        self._seed()
        owner = "Let's use plywood for the coop walls."
        line = "The coop walls will be plywood."
        written = pn.write_note_updates(owner, [
            ("decision", line),
            ("decision", line),
            ("decision", line),
        ], path=self.note_path)
        self.assertEqual(written, [("decision", line)])
        note = pn.load_note(self.note_path)
        self.assertEqual(note["decisions"].count(line), 1)

    def test_about_project_guard_drops_off_project_lines(self):
        # Parity G2 (2026-11-09): a grounded line about something
        # else must not land in this project's note, even when the
        # owner said it in the same turn.
        self._seed()
        note = pn.load_note(self.note_path)
        self.assertTrue(pn._about_project(
            "The coop walls will be plywood.",
            "Let's use plywood for the coop walls.", note))
        self.assertTrue(pn._about_project(
            "Use plywood.",
            "For the coop walls, use plywood.", note))
        self.assertFalse(pn._about_project(
            "Sam likes blueberry bread.",
            "Sam likes blueberry bread.", note))
        self.assertTrue(pn._about_project(
            "Anything goes.",
            "Anything goes.",
            {"title": "", "about": ""}))

    def test_write_note_updates_applies_about_project_guard(self):
        self._seed()
        # The owner never names the project in this turn — the
        # coop line still counts (it names the project itself),
        # the blueberry line does not.
        owner = ("Let's use plywood for the walls, and Sam "
                 "likes blueberry bread.")
        written = pn.write_note_updates(owner, [
            ("decision", "The coop walls will be plywood."),
            ("decision", "Sam likes blueberry bread."),
        ], path=self.note_path)
        self.assertEqual(written, [
            ("decision", "The coop walls will be plywood.")])
        note = pn.load_note(self.note_path)
        self.assertFalse(any("blueberry" in d
                             for d in note["decisions"]))

    def test_write_note_updates_done_needs_the_owner_saying_so(self):
        # DONE: is destructive (it puts the project down), so it
        # applies only when the owner's own words say the work
        # is finished — a DONE: line whose owner text never says
        # so is dropped, however grounded it looks.
        self._seed()
        owner = "Let's use exterior plywood for the coop walls."
        # Grounded (every word is the owner's) but the owner
        # never said the work is finished — dropped by the guard
        # alone, not by grounding.
        written = pn.write_note_updates(owner, [
            ("done", "The coop walls will be plywood."),
        ], path=self.note_path)
        self.assertEqual(written, [])
        note = pn.load_note(self.note_path)
        self.assertEqual(note["slug"], "chicken-coop")
        # And when the owner DOES say it is finished, it applies.
        owner2 = "We finished the coop, it's all done."
        written = pn.write_note_updates(owner2, [
            ("done", "The chicken coop is finished."),
        ], path=self.note_path)
        self.assertEqual(written, [
            ("done", "The chicken coop is finished.")])
        note = pn.load_note(self.note_path)
        self.assertEqual(note["slug"], "")

    def test_parse_note_line_shapes(self):
        self.assertEqual(pn.parse_note_line("NOTE: The coop is up."),
                         ("decision", "The coop is up."))
        self.assertEqual(pn.parse_note_line("question: How high?"),
                         ("question", "How high?"))
        self.assertEqual(pn.parse_note_line("DONE: It is finished."),
                         ("done", "It is finished."))
        self.assertIsNone(pn.parse_note_line("Just a plain line."))
        self.assertIsNone(pn.parse_note_line(""))

    def test_parse_note_line_cuts_glued_markers(self):
        # Turn A (3B): a QUESTION: line glued onto a NOTE: line.
        self.assertEqual(pn.parse_note_line(
            "NOTE: For a test, please remember this: in our test "
            "story, the gardener is called Marisol and she grows "
            "purple carrots. This is just a made-up test story, "
            "not a real fact about anyone. QUESTION: To answer a"),
            ("decision",
             "For a test, please remember this: in our test story, "
             "the gardener is called Marisol and she grows purple "
             "carrots. This is just a made-up test story, not a "
             "real fact about anyone."))
        # Turn C (3B): a false DONE: plus a QUESTION: glued onto
        # one NOTE: line — the false DONE must never survive.
        self.assertEqual(pn.parse_note_line(
            "NOTE: Make me a blueprint for a birdhouse, 30 "
            "centimetres wide, 25 deep and 40 tall, out of wood. "
            "DONE: The project is finished. QUESTION: For the "
            "birdhouse, I would suggest the following design: - "
            "Base: 30 cm x 25 cm"),
            ("decision",
             "Make me a blueprint for a birdhouse, 30 centimetres "
             "wide, 25 deep and 40 tall, out of wood."))
        # Turn A retest (8B): several NOTE: markers glued in one
        # line — only the first segment is kept.
        self.assertEqual(pn.parse_note_line(
            "NOTE: The chicken coop should be at least 3 to 4 "
            "feet off the ground. (Wren's suggestion) NOTE: The "
            "coop should provide good air circulation and keep "
            "the coop dry for the hens' health. NOTE: The height "
            "also"),
            ("decision",
             "The chicken coop should be at least 3 to 4 feet off "
             "the ground. (Wren's suggestion)"))
        # A mid-sentence "note:" (lowercase, ordinary prose) is
        # NOT a glued marker and must not cut the text.
        self.assertEqual(pn.parse_note_line(
            "NOTE: Remember the note: use exterior plywood."),
            ("decision",
             "Remember the note: use exterior plywood."))
        # A line starting with a second marker is malformed —
        # dropped, never stored as a decision.
        self.assertIsNone(pn.parse_note_line(
            "NOTE: QUESTION: How high should the coop sit?"))

    def test_parse_note_line_drops_meta_lines(self):
        # The two meta-lines the extraction brains actually wrote
        # in talk turns (2026-11-09): both must be dropped, however
        # grounded they look — they report the conversation, not a
        # project fact.
        self.assertIsNone(pn.parse_note_line(
            "NOTE: The owner stated to remember the test story "
            "details."))
        self.assertIsNone(pn.parse_note_line(
            "NOTE: The owner asked about the person collecting "
            "odd-colored things by the sea."))
        # Same frame, other verbs and kinds — all dropped.
        self.assertIsNone(pn.parse_note_line(
            "NOTE: The owner mentioned the flood numbers."))
        self.assertIsNone(pn.parse_note_line(
            "QUESTION: The owner asked how high the coop should "
            "sit."))
        self.assertIsNone(pn.parse_note_line(
            "NOTE: Wren suggested adding a window."))
        self.assertIsNone(pn.parse_note_line(
            "NOTE: the owner asked about the roof."))
        # Real decisions are kept — including ones that name the
        # owner with a real decision verb ("decided" is not a
        # conversation-report verb) and plain imperatives.
        self.assertEqual(pn.parse_note_line(
            "NOTE: Use exterior plywood for the coop walls."),
            ("decision", "Use exterior plywood for the coop walls."))
        self.assertEqual(pn.parse_note_line(
            "NOTE: The owner decided to use exterior plywood."),
            ("decision", "The owner decided to use exterior plywood."))
        self.assertEqual(pn.parse_note_line(
            "NOTE: The owner wants the walls painted blue."),
            ("decision", "The owner wants the walls painted blue."))
        self.assertEqual(pn.parse_note_line(
            "NOTE: The coop should sit just a few feet off the "
            "ground."),
            ("decision",
             "The coop should sit just a few feet off the ground."))

    def test_done_line_is_split_off_when_grounded(self):
        owner = "We finished the coop, it's all done."
        reply = ("Great, the coop is done.\n"
                 "DONE: The chicken coop is finished.")
        clean, updates = pn.extract_note_updates(owner, reply)
        self.assertEqual(clean, "Great, the coop is done.")
        self.assertEqual(updates, [
            ("done", "The chicken coop is finished.")])

    def test_done_line_is_dropped_when_not_grounded(self):
        owner = "Let's put the coop three feet up off the ground."
        reply = ("Sure.\n"
                 "DONE: The chicken coop is finished.")
        clean, updates = pn.extract_note_updates(owner, reply)
        self.assertEqual(clean, "Sure.")
        self.assertEqual(updates, [])

    def test_apply_done_puts_the_project_down(self):
        self._seed()
        owner = ("The coop sits three feet up and "
                 "we're finished with it.")
        reply = ("Got it, all done.\n"
                 "NOTE: The coop sits three feet off the ground.\n"
                 "DONE: The chicken coop is finished.")
        clean, written = pn.apply_note_updates(
            owner, reply, path=self.note_path)
        self.assertEqual(clean, "Got it, all done.")
        self.assertEqual(written, [
            ("decision", "The coop sits three feet off the ground."),
            ("done", "The chicken coop is finished.")])
        note = pn.load_note(self.note_path)
        self.assertEqual(note["slug"], "")
        self.assertIn("chicken-coop: Chicken coop for 6 hens",
                      note["others"])


class ProjectCliTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "helper"
        shutil.copytree(SOURCE, self.root, ignore=IGNORE)
        # A copied tree starts with NO current project, like a
        # shipped build — the dev tree's own seeded note (working
        # state) must not leak into the test.
        seeded = self.root / "self" / "current_project.md"
        seeded.unlink(missing_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_project_subcommand_end_to_end(self):
        rc, out = run_cli(self.root, "project")
        self.assertEqual(rc, 0, out)
        self.assertIn("No current project", out)
        rc, out = run_cli(
            self.root, "project", "set", "chicken-coop",
            "Chicken coop for 6 hens",
            "--about", "A small coop in the yard.")
        self.assertEqual(rc, 0, out)
        self.assertIn("Chicken coop for 6 hens", out)
        rc, out = run_cli(self.root, "project", "note",
                          "Roosting bars 1.8 m for 6 hens")
        self.assertEqual(rc, 0, out)
        rc, out = run_cli(self.root, "project", "show")
        self.assertEqual(rc, 0, out)
        self.assertIn("Chicken coop for 6 hens", out)
        self.assertIn("Roosting bars 1.8 m for 6 hens", out)
        rc, out = run_cli(self.root, "project", "list")
        self.assertEqual(rc, 0, out)
        self.assertIn("chicken-coop (current)", out)
        rc, out = run_cli(self.root, "project", "--help")
        self.assertEqual(rc, 0, out)

    def test_project_set_switches_and_keeps_old_as_other(self):
        run_cli(self.root, "project", "set", "shelter-4x5",
                "Shelter for a family of four")
        run_cli(self.root, "project", "set", "chicken-coop",
                "Chicken coop for 6 hens")
        rc, out = run_cli(self.root, "project", "show")
        self.assertEqual(rc, 0, out)
        self.assertIn("Chicken coop for 6 hens", out)
        self.assertIn("shelter-4x5: Shelter for a family of four", out)
        self.assertIn("do not mix", out)

    def test_talk_auto_updates_the_note(self):
        """A talk turn whose reply ends with NOTE: lines: the
        grounded one is written to the note, the invented one
        is dropped, the NOTE: lines never reach the owner, and
        one short confirmation line says what was noted. The
        brain is stubbed (same probe method as the stop test) —
        the point is the wiring, not the model."""
        run_cli(self.root, "project", "set", "chicken-coop",
                "Chicken coop for 6 hens")
        probe = (
            "import sys\n"
            "sys.path.insert(0, '.')\n"
            "import main as wren_main\n"
            "from tools import brain\n"
            "brain.route = lambda *a, **k: {'model': 'fake-1b',\n"
            "                                'tier': 'phone'}\n"
            "def _canned(*a, **k):\n"
            "    return {'ok': True, 'text':\n"
            "        'Sure, three feet up it is.\\n'\n"
            "        'NOTE: The coop sits three feet off the ground.\\n'\n"
            "        'NOTE: Add ventilation to the coop.'}\n"
            "brain.generate = _canned\n"
            "sys.argv = ['main.py', 'talk',\n"
            "            \"Let's put the coop three feet up off the \"\n"
            "            'ground.']\n"
            "try:\n"
            "    wren_main.main()\n"
            "except SystemExit as e:\n"
            "    raise SystemExit(e.code)\n")
        (self.root / "note_probe.py").write_text(probe)
        r = subprocess.run(
            [sys.executable, "note_probe.py"],
            cwd=str(self.root), capture_output=True, text=True,
            timeout=120)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertNotIn("NOTE:", out)
        self.assertIn(
            "Noted on the project note: "
            "The coop sits three feet off the ground.", out)
        note = pn.load_note(self.root / "self" / "current_project.md")
        self.assertIn("The coop sits three feet off the ground.",
                      note["decisions"])
        self.assertFalse(any("ventilation" in d
                             for d in note["decisions"]))

    def test_talk_done_puts_the_project_down(self):
        """A talk turn ending in a grounded DONE: line: the
        project is set aside (moved to Other projects, nothing
        deleted) and one short confirmation line says so."""
        run_cli(self.root, "project", "set", "chicken-coop",
                "Chicken coop for 6 hens")
        probe = (
            "import sys\n"
            "sys.path.insert(0, '.')\n"
            "import main as wren_main\n"
            "from tools import brain\n"
            "brain.route = lambda *a, **k: {'model': 'fake-1b',\n"
            "                                'tier': 'phone'}\n"
            "def _canned(*a, **k):\n"
            "    return {'ok': True, 'text':\n"
            "        'Great, the coop is done.\\n'\n"
            "        'DONE: The chicken coop is finished.'}\n"
            "brain.generate = _canned\n"
            "sys.argv = ['main.py', 'talk',\n"
            "            \"We finished the coop, it's all done.\"]\n"
            "try:\n"
            "    wren_main.main()\n"
            "except SystemExit as e:\n"
            "    raise SystemExit(e.code)\n")
        (self.root / "done_probe.py").write_text(probe)
        r = subprocess.run(
            [sys.executable, "done_probe.py"],
            cwd=str(self.root), capture_output=True, text=True,
            timeout=120)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertNotIn("DONE:", out)
        self.assertIn("Finished with this project — set aside.", out)
        note = pn.load_note(self.root / "self" / "current_project.md")
        self.assertEqual(note["slug"], "")
        self.assertIn("chicken-coop: Chicken coop for 6 hens",
                      note["others"])

    def test_talk_extraction_updates_the_note(self):
        """The separate extraction pass (V10): the brain's reply
        has NO NOTE: lines at all, and the note is still updated
        — the extraction call (stubbed here, like the brain) reads
        the owner's words + the reply and returns the decision.
        The main prompt carries no NOTE: instruction either: the
        main reply is never told to emit NOTE: lines."""
        run_cli(self.root, "project", "set", "chicken-coop",
                "Chicken coop for 6 hens")
        probe = (
            "import sys\n"
            "sys.path.insert(0, '.')\n"
            "import main as wren_main\n"
            "from tools import brain, note_extract\n"
            "wren_main.switches = lambda: {\n"
            "    **wren_main._DEFAULT_SWITCHES,\n"
            "    'project_note_extract': True}\n"
            "brain.route = lambda *a, **k: {'model': 'fake-1b',\n"
            "                                'tier': 'phone'}\n"
            "def _canned(task, prompt, **kw):\n"
            "    open('captured_prompt.txt', 'w').write(prompt)\n"
            "    return {'ok': True, 'text':\n"
            "        'Sure, plywood for the walls sounds good.'}\n"
            "brain.generate = _canned\n"
            "def _canned_extract(user_text, system_prompt, grammar,\n"
            "                    models_dir=None):\n"
            "    return {'ok': True, 'text':\n"
            "        'NOTE: The coop walls will be plywood.\\n',\n"
            "        'truncated': False}\n"
            "note_extract._run_extraction = _canned_extract\n"
            "sys.argv = ['main.py', 'talk',\n"
            "            \"Let's use plywood for the coop walls.\"]\n"
            "try:\n"
            "    wren_main.main()\n"
            "except SystemExit as e:\n"
            "    raise SystemExit(e.code)\n")
        (self.root / "extract_probe.py").write_text(probe)
        r = subprocess.run(
            [sys.executable, "extract_probe.py"],
            cwd=str(self.root), capture_output=True, text=True,
            timeout=120)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertNotIn("NOTE:", out)
        self.assertIn(
            "Noted on the project note: "
            "The coop walls will be plywood.", out)
        note = pn.load_note(self.root / "self" / "current_project.md")
        self.assertIn("The coop walls will be plywood.",
                      note["decisions"])
        prompt = (self.root / "captured_prompt.txt").read_text()
        self.assertNotIn("Keeping the project note current", prompt)


if __name__ == "__main__":
    unittest.main()
