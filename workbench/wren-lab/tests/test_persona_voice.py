"""Learned voice tests (V28, item 8): adapt + personality
via memory — the owner teaches Wren how to sound, and it
remembers.

The voice file (self/selfvoice.json) was read-only until
now: nothing wrote it, and no chat door routed a
voice/style correction to it. These tests cover the writer
(tools/persona.py update_voice / correct_voice), the merge
in learned_voice, the chat door (tools/self_access.py), and
the guide steering tone from the voice. Invented examples
only. Genderless language throughout.
"""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import persona
from tools import self_access
from tools import self_guide

SWITCHES_ON = {"master": True}


class LearnedVoiceReadTestCase(unittest.TestCase):
    def _voice_file(self, data):
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "selfvoice.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return tmp, path

    def test_base_string_plus_learned_lines(self):
        tmp, path = self._voice_file(
            {"voice": "plain, direct.",
             "lines": ["keep it short", "be warm"]})
        try:
            self.assertEqual(persona.learned_voice(path),
                             ["plain, direct.", "keep it short",
                              "be warm"])
        finally:
            tmp.cleanup()

    def test_base_list_unchanged(self):
        tmp, path = self._voice_file(
            {"voice": ["short and warm", "plain words"]})
        try:
            self.assertEqual(persona.learned_voice(path),
                             ["short and warm", "plain words"])
        finally:
            tmp.cleanup()

    def test_missing_file_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(
                persona.learned_voice(Path(d) / "selfvoice.json"),
                [])

    def test_kernel_carries_learned_lines(self):
        tmp, path = self._voice_file(
            {"voice": "plain, direct.",
             "lines": ["keep it short", "be warm"]})
        try:
            kernel = persona.build_prompt(selfvoice_path=path)
            self.assertIn("keep it short", kernel)
            self.assertIn("be warm", kernel)
        finally:
            tmp.cleanup()

    def test_kernel_carries_todays_date(self):
        # Bug-hunt, Nov 16: with no date in the prompt the
        # brain invented one ("Today's date is 2023-05-14")
        # and counted 29 days to Christmas from Nov 16,
        # when it is 39. The kernel carries today, in plain
        # words, so the brain never has to guess a date.
        kernel = persona.build_prompt()
        today = date.today().strftime("%A %d %B %Y")
        self.assertIn("Today is %s." % today, kernel)


class VoiceWriterTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _voice_data(self):
        return json.loads(
            (self.base / "self" / "selfvoice.json").read_text(
                encoding="utf-8"))

    def test_writer_adds_a_learned_line(self):
        ok, _msg = persona.update_voice("Keep it short.",
                                        base=self.base)
        self.assertTrue(ok)
        data = self._voice_data()
        self.assertEqual(data["lines"], ["Keep it short."])

    def test_writer_leaves_the_base_voice_alone(self):
        (self.base / "self" / "selfvoice.json").write_text(
            json.dumps({"voice": "plain, direct.",
                        "directness": "high"}),
            encoding="utf-8")
        ok, _msg = persona.update_voice("Be warm.",
                                        base=self.base)
        self.assertTrue(ok)
        data = self._voice_data()
        self.assertEqual(data["voice"], "plain, direct.")
        self.assertEqual(data["directness"], "high")
        self.assertEqual(data["lines"], ["Be warm."])
        self.assertEqual(persona.learned_voice(
            self.base / "self" / "selfvoice.json"),
            ["plain, direct.", "Be warm."])

    def test_writer_caps_lines_at_eight(self):
        for i in range(9):
            ok, _msg = persona.update_voice(
                "Sound %d." % i, base=self.base)
            self.assertTrue(ok)
        data = self._voice_data()
        self.assertEqual(len(data["lines"]), 8)
        self.assertNotIn("Sound 0.", data["lines"])
        self.assertIn("Sound 8.", data["lines"])

    def test_writer_caps_chars_at_six_hundred(self):
        for i in range(7):
            ok, _msg = persona.update_voice(
                "x" * 100 + " %d" % i, base=self.base)
            self.assertTrue(ok)
        data = self._voice_data()
        self.assertEqual(len(data["lines"]), 5)
        self.assertNotIn("x" * 100 + " 0", data["lines"])
        self.assertIn("x" * 100 + " 6", data["lines"])

    def test_writer_refuses_a_duplicate(self):
        persona.update_voice("Keep it short.", base=self.base)
        ok, msg = persona.update_voice("Keep it short.",
                                       base=self.base)
        self.assertTrue(ok)
        self.assertIn("already", msg)
        data = self._voice_data()
        self.assertEqual(data["lines"].count("Keep it short."), 1)

    def test_brush_off_never_returns(self):
        ok, _msg = persona.update_voice("Sound formal.",
                                        base=self.base)
        self.assertTrue(ok)
        ok, msg = persona.correct_voice("Sound formal.",
                                        base=self.base)
        self.assertTrue(ok)
        self.assertIn("not how I should sound", msg)
        data = self._voice_data()
        self.assertNotIn("Sound formal.", data["lines"])
        self.assertIn("Sound formal.", data["brushed_off"])
        ok, msg = persona.update_voice("Sound formal.",
                                       base=self.base)
        self.assertFalse(ok)
        self.assertIn("brushed off", msg)
        data = self._voice_data()
        self.assertNotIn("Sound formal.", data["lines"])

    def test_correct_voice_of_a_line_never_learned(self):
        ok, msg = persona.correct_voice("Sound posh.",
                                        base=self.base)
        self.assertTrue(ok)
        self.assertIn("not in how I sound", msg)
        data = self._voice_data()
        self.assertIn("Sound posh.", data["brushed_off"])
        # And it can never be taught afterwards.
        ok, _msg = persona.update_voice("Sound posh.",
                                        base=self.base)
        self.assertFalse(ok)


class VoiceChatDoorTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _ask(self, text, speaker="owner"):
        return self_access.handle_chat_turn(
            text, switches=SWITCHES_ON, base=self.base,
            speaker=speaker)

    def _lines(self):
        path = self.base / "self" / "selfvoice.json"
        if not path.exists():
            return []
        return json.loads(path.read_text(
            encoding="utf-8")).get("lines") or []

    def test_say_it_shorter_is_taught(self):
        reply = self._ask("say it shorter")
        self.assertIsNotNone(reply)
        self.assertIn("how I sound now", reply)
        self.assertIn("say it shorter", [v.lower() for v in
                                         self._lines()])

    def test_sound_warmer_is_taught(self):
        self.assertIsNotNone(self._ask("sound warmer"))
        self.assertTrue(any("warmer" in v.lower()
                            for v in self._lines()))

    def test_talk_like_a_friend_is_taught(self):
        self.assertIsNotNone(self._ask("talk like a friend"))
        self.assertTrue(any("friend" in v.lower()
                            for v in self._lines()))

    def test_say_it_again_is_not_a_teaching(self):
        # "say it again" is a repeat, not a way of sounding —
        # it falls through to the brain untouched.
        self.assertIsNone(self._ask("say it again"))
        self.assertEqual(self._lines(), [])

    def test_sound_on_is_not_a_teaching(self):
        # "sound on" is the system-sound switch, not a voice.
        self.assertIsNone(self._ask("sound on"))
        self.assertEqual(self._lines(), [])

    def test_how_do_you_sound_reads_back(self):
        self._ask("say it shorter")
        self._ask("sound warmer")
        reply = self._ask("how do you sound")
        self.assertIsNotNone(reply)
        self.assertIn("shorter", reply.lower())
        self.assertIn("warmer", reply.lower())

    def test_how_do_you_sound_with_nothing_learned(self):
        reply = self._ask("how do you sound")
        self.assertIsNotNone(reply)
        self.assertIn("not learned", reply.lower())

    def test_dont_sound_so_formal_brushes_off(self):
        self._ask("sound formal")
        self.assertTrue(any("formal" in v.lower()
                            for v in self._lines()))
        reply = self._ask("don't sound formal")
        self.assertIsNotNone(reply)
        self.assertIn("not how I should sound", reply)
        self.assertFalse(any("formal" in v.lower()
                             for v in self._lines()))
        # And it never comes back.
        self.assertIsNotNone(self._ask("sound formal"))
        self.assertFalse(any("formal" in v.lower()
                             for v in self._lines()))

    def test_dont_say_it_shorter_brushes_off(self):
        self._ask("say it shorter")
        self.assertTrue(any("shorter" in v.lower()
                            for v in self._lines()))
        reply = self._ask("don't say it shorter")
        self.assertIsNotNone(reply)
        self.assertIn("not how I should sound", reply)
        self.assertFalse(any("shorter" in v.lower()
                             for v in self._lines()))

    def test_dont_sound_formal_again_brushes_off(self):
        self._ask("sound formal")
        reply = self._ask("don't sound formal again")
        self.assertIsNotNone(reply)
        self.assertIn("not how I should sound", reply)
        self.assertFalse(any("formal" in v.lower()
                             for v in self._lines()))

    def test_dont_sound_like_that_asks_which(self):
        reply = self._ask("don't sound like that")
        self.assertIsNotNone(reply)
        self.assertIn("which way of sounding", reply.lower())
        self.assertEqual(self._lines(), [])

    def test_dont_say_it_like_that_asks_which(self):
        reply = self._ask("don't say it like that")
        self.assertIsNotNone(reply)
        self.assertIn("which way of sounding", reply.lower())

    def test_voice_door_is_owner_only(self):
        self.assertIsNone(self._ask("say it shorter",
                                    speaker="stranger"))

    def test_ordinary_turn_falls_through(self):
        self.assertIsNone(self._ask("hello there"))
        self.assertIsNone(self._ask("what can you do"))


class VoiceSteersTestCase(unittest.TestCase):
    def test_voice_line_picks_the_tone(self):
        blank = {"lines": [], "dearest": [], "brushed_off": [],
                 "review_watermark": {"row_id": 0, "date": ""}}
        out = self_guide.steer("hello there", summary=blank,
                               switches=SWITCHES_ON,
                               voice=["keep it short"])
        self.assertEqual(out["tone"], "short")

    def test_voice_line_sets_the_swearing(self):
        blank = {"lines": [], "dearest": [], "brushed_off": [],
                 "review_watermark": {"row_id": 0, "date": ""}}
        out = self_guide.steer("hello there", summary=blank,
                               switches=SWITCHES_ON,
                               voice=["swear freely"])
        self.assertIs(out["swearing"], True)

    def test_summary_still_steers_without_a_voice(self):
        summary = {"lines": ["I like dry humour and short replies."],
                   "dearest": [], "brushed_off": [],
                   "review_watermark": {"row_id": 0, "date": ""}}
        out = self_guide.steer("hello there", summary=summary,
                               switches=SWITCHES_ON, voice=[])
        self.assertEqual(out["tone"], "short")


if __name__ == "__main__":
    unittest.main()
