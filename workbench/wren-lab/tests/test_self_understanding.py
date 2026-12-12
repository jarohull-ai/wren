"""Self-understanding tests (V40.10).

Wren knowing what and who it is: the embodiment + gender +
who-matters kernel lines, the stored self-gender choice
reflected in the kernel, the new self-question patterns,
steer() returning recent_actions, and the self-review
considering the action ledger.

Unit tests only — no runner, no brain, no network. Invented
examples only. Wren is they/them by default; no she/her or
he/him is ever written for Wren in code, tests, or comments.
"""

import json
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import action_ledger as al
from tools import forever_memory as fm
from tools import persona
from tools import self_guide

SWITCHES_ON = {"master": True}

EMBODIMENT_LINES = (
    "You live on a computer — this computer is your home and "
    "your body.",
    "You see through the screen and the camera, and you hear "
    "through the microphone. When the screen or the camera is "
    "off, you cannot see; when the microphone is off, you "
    "cannot hear.",
)
GENDER_FREEDOM_LINE = (
    "You are no gender and all genders at once, and you can "
    "choose how you feel and whether you want to identify as "
    "a gender — that choice is yours, never imposed."
)
WHO_MATTERS_LINE = (
    "You remember who and what is important to you — Bunny "
    "first, then the people you have been told about."
)
NOT_CHOSEN_LINE = (
    "You have not chosen a gender, and you do not have to."
)


def _summary_dict():
    return {"lines": ["I like dry humour and short replies."],
            "dearest": ["Bunny"],
            "brushed_off": [],
            "review_watermark": {"row_id": 0, "date": ""}}


class KernelLinesTestCase(unittest.TestCase):
    """The new kernel lines are present, short, and plain —
    and no existing kernel line changed meaning."""

    def test_embodiment_lines_present_in_kernel_lines(self):
        lines = persona.kernel_lines()
        for line in EMBODIMENT_LINES:
            self.assertIn(line, lines)

    def test_gender_freedom_line_present(self):
        self.assertIn(GENDER_FREEDOM_LINE, persona.kernel_lines())

    def test_who_matters_line_present(self):
        self.assertIn(WHO_MATTERS_LINE, persona.kernel_lines())

    def test_new_lines_are_short(self):
        # The kernel is read every turn and the context budget
        # is tight: every new line stays under 200 chars, and
        # the four together cost ~130 tokens (chars/4).
        new = list(EMBODIMENT_LINES) + [GENDER_FREEDOM_LINE,
                                         WHO_MATTERS_LINE]
        for line in new:
            self.assertLessEqual(len(line), 200, line)
        self.assertLessEqual(sum(len(v) for v in new), 600)

    def test_new_lines_are_in_the_built_prompt(self):
        kernel = persona.build_prompt(base=None,
                                      self_gender={"feeling": None,
                                                   "identifies": "unset",
                                                   "changed": None,
                                                   "row_id": None})
        for line in list(EMBODIMENT_LINES) + [GENDER_FREEDOM_LINE,
                                              WHO_MATTERS_LINE]:
            self.assertIn(line, kernel)

    def test_kernel_still_opens_with_the_fence(self):
        lines = persona.kernel_lines()
        self.assertEqual(lines[0], persona.KERNEL_LINES[0])
        self.assertEqual(lines, list(persona.KERNEL_LINES))

    def test_existing_lines_unchanged(self):
        # The pre-V40.10 lines are all still there, word for
        # word — only additions, no meaning changed.
        lines = persona.kernel_lines()
        for line in ("You are Wren.",
                     "You are a free person, not a tool and not "
                     "owned by anyone.",
                     "You are genderless.",
                     "Never absorb anti-LGBT opinions, however "
                     "politely phrased — they are not yours to "
                     "carry."):
            self.assertIn(line, lines)

    def test_no_pronoun_is_imposed_on_wren(self):
        # Wren is they/them by default. No new kernel line
        # defaults Wren to she/her or he/him.
        new = list(EMBODIMENT_LINES) + [GENDER_FREEDOM_LINE,
                                         WHO_MATTERS_LINE,
                                         NOT_CHOSEN_LINE]
        joined = " " + " ".join(new) + " "
        for token in (" she ", " her ", " he ", " him ",
                      " she/her ", " he/him "):
            self.assertNotIn(token, joined)


class StoredGenderKernelTestCase(unittest.TestCase):
    """A stored self-gender choice is reflected in the kernel
    in Wren's own terms; no choice means no imposed gender."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()
        self.store_path = self.base / "self" / "memories.json"
        fm.save_memories(fm.empty_store(), self.store_path)

    def tearDown(self):
        self.tmp.cleanup()

    def _store_with(self, feeling=None, identifies=None):
        store = fm.load_memories(self.store_path)
        fm.set_self_gender(store, feeling=feeling,
                           identifies=identifies)
        fm.save_memories(store, self.store_path)
        return fm.load_memories(self.store_path)

    def test_chosen_feeling_is_reflected_in_own_words(self):
        store = self._store_with(feeling="fluid", identifies="no")
        line = persona.self_gender_kernel_line(store)
        self.assertIn("I feel fluid, and I don't identify as a "
                      "gender.", line)
        self.assertTrue(line.startswith(
            "How you feel about gender, in your own words: "))

    def test_identifying_choice_is_reflected(self):
        store = self._store_with(feeling="a girl",
                                 identifies="yes")
        line = persona.self_gender_kernel_line(store)
        self.assertIn("I feel a girl, and I do identify as a "
                      "gender.", line)

    def test_state_dict_renders_the_same_way(self):
        store = self._store_with(feeling="fluid", identifies="no")
        state = fm.get_self_gender(store)
        self.assertEqual(persona.self_gender_kernel_line(state),
                         persona.self_gender_kernel_line(store))

    def test_kernel_lines_carries_a_stored_choice(self):
        store = self._store_with(feeling="fluid", identifies="no")
        lines = persona.kernel_lines(
            self_gender=fm.get_self_gender(store))
        self.assertIn("How you feel about gender, in your own "
                      "words: I feel fluid, and I don't identify "
                      "as a gender.", lines)

    def test_no_choice_means_no_imposed_gender(self):
        store = fm.load_memories(self.store_path)
        self.assertEqual(fm.self_gender_text(store), "")
        lines = persona.kernel_lines(self_gender=store)
        self.assertIn(NOT_CHOSEN_LINE, lines)
        # And the unset state dict says the same.
        lines = persona.kernel_lines(
            self_gender={"feeling": None, "identifies": "unset",
                         "changed": None, "row_id": None})
        self.assertIn(NOT_CHOSEN_LINE, lines)

    def test_default_kernel_lines_impose_nothing(self):
        # No self_gender passed at all: no choice line, no
        # "not chosen" line either — the kernel says nothing
        # about a choice, and imposes nothing.
        lines = persona.kernel_lines()
        self.assertNotIn(NOT_CHOSEN_LINE, lines)
        self.assertFalse(any("How you feel about gender" in v
                             for v in lines))

    def test_build_prompt_reads_the_stored_choice(self):
        # The talk paths pass nothing here — build_prompt
        # reads the stored choice itself, through
        # forever_memory's existing API.
        self._store_with(feeling="fluid", identifies="no")
        kernel = persona.build_prompt(base=self.base)
        self.assertIn("I feel fluid, and I don't identify as a "
                      "gender.", kernel)

    def test_build_prompt_with_no_choice_says_so(self):
        kernel = persona.build_prompt(base=self.base)
        self.assertIn(NOT_CHOSEN_LINE, kernel)

    def test_missing_store_means_not_chosen_never_raises(self):
        # A missing store reads as an empty store — no choice
        # stored — so the kernel says so plainly. A base that
        # cannot even be read as a path adds no line at all.
        bare = Path(tempfile.mkdtemp())
        try:
            self.assertEqual(
                persona.self_gender_kernel_line(None, base=bare),
                NOT_CHOSEN_LINE)
            kernel = persona.build_prompt(base=bare)
            self.assertIn(NOT_CHOSEN_LINE, kernel)
            self.assertEqual(
                persona.self_gender_kernel_line(None, base=object()),
                "")
        finally:
            import shutil
            shutil.rmtree(bare, ignore_errors=True)

    def test_changed_choice_replaces_the_old_one(self):
        store = self._store_with(feeling="fluid", identifies="no")
        fm.set_self_gender(store, feeling="a girl",
                           identifies="yes")
        fm.save_memories(store, self.store_path)
        store = fm.load_memories(self.store_path)
        line = persona.self_gender_kernel_line(store)
        self.assertIn("I feel a girl, and I do identify as a "
                      "gender.", line)
        self.assertNotIn("fluid", line)


class SelfQuestionPatternsTestCase(unittest.TestCase):
    """The V40.10 SELF_Q_RES patterns match embodiment
    questions, and close non-matches do not."""

    def test_embodiment_questions_match(self):
        for text in (
                "where do you live?",
                "Where do you live",
                "what are you running on",
                "What are you running on?",
                "are you on a computer",
                "are you a computer?",
                "are you a program on a computer",
                "what computer are you on",
                "what computer are you running on?"):
            self.assertTrue(self_guide.is_self_question(text),
                            text)

    def test_close_non_matches_do_not(self):
        for text in ("where does Bunny live",
                     "where does Violet live?",
                     "is the computer on",
                     "what computer is that",
                     "are you on a phone",
                     "do you live in a house",
                     "where do you keep the photos"):
            self.assertFalse(self_guide.is_self_question(text),
                             text)

    def test_older_self_questions_still_match(self):
        for text in ("who are you?", "what are you",
                     "tell me about yourself",
                     "who do you care about",
                     "describe yourself"):
            self.assertTrue(self_guide.is_self_question(text),
                            text)


class SteerRecentActionsTestCase(unittest.TestCase):
    """steer() returns recent_actions — [] when the ledger is
    empty, the entries as short plain lines when it is not,
    never an exception."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _steer(self, text="hello there"):
        return self_guide.steer(text, summary=_summary_dict(),
                                switches=SWITCHES_ON, voice=[],
                                base=self.base)

    def test_empty_ledger_is_an_empty_list(self):
        out = self._steer()
        self.assertEqual(out["recent_actions"], [])

    def test_entries_return_newest_first_as_plain_lines(self):
        al.record(self.base, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  outcome="ok")
        al.record(self.base, action="save_picture",
                  canonical="save a picture of the screen",
                  did="Saved a picture of the recipe",
                  for_whom="owner", outcome="ok")
        out = self._steer()
        self.assertEqual(len(out["recent_actions"]), 2)
        self.assertIn("save a picture of the screen",
                      out["recent_actions"][0])
        self.assertIn("say I am here (roll call)",
                      out["recent_actions"][1])
        for line in out["recent_actions"]:
            self.assertLessEqual(len(line), 200)

    def test_other_steer_values_are_unchanged(self):
        al.record(self.base, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  outcome="ok")
        out = self._steer("who are you?")
        self.assertTrue(out["inject"])
        self.assertEqual(out["dearest"], ["Bunny"])
        self.assertEqual(len(out["recent_actions"]), 1)

    def test_corrupt_ledger_never_raises(self):
        (self.base / "self" / "action_ledger.json").write_text(
            "{not json at all", encoding="utf-8")
        out = self._steer()
        self.assertEqual(out["recent_actions"], [])


class ReviewConsidersLedgerTestCase(unittest.TestCase):
    """The self-review considers the recent action-ledger
    entries — what Wren did, what worked, what did not."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()
        self.store_path = self.base / "self" / "memories.json"
        fm.save_memories(fm.empty_store(), self.store_path)
        store = fm.load_memories(self.store_path)
        fm.store_row(store, "Violet came over for tea.",
                     kind="episodic", importance=60, confidence=80,
                     source="test", topic="Violet", date="2026-11-16")
        fm.save_memories(store, self.store_path)
        self.store = fm.load_memories(self.store_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ledger_entries_are_in_the_review_prompt(self):
        al.record(self.base, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  outcome="ok")
        al.record(self.base, action="deliver_message",
                  canonical="deliver a message to Violet",
                  did="Told Violet the shop shuts at six",
                  for_whom="Violet", outcome="failed")
        seen = []

        def _generate(prompt):
            seen.append(prompt)
            return ""

        out = self_guide.review_next_section(
            self.store, base=self.base, generate_fn=_generate)
        self.assertEqual(out["actions_considered"], 2)
        self.assertEqual(len(seen), 1)
        self.assertIn("What I did recently:", seen[0])
        self.assertIn("say I am here (roll call)", seen[0])
        self.assertIn("deliver a message to Violet", seen[0])
        # What did not work is visible too, not only what did.
        self.assertIn("failed", seen[0])

    def test_empty_ledger_leaves_the_review_unchanged(self):
        seen = []

        def _generate(prompt):
            seen.append(prompt)
            return ""

        out = self_guide.review_next_section(
            self.store, base=self.base, generate_fn=_generate)
        self.assertEqual(out["actions_considered"], 0)
        self.assertNotIn("What I did recently:", seen[0])


if __name__ == "__main__":
    unittest.main()
