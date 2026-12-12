"""Unit + live tests for the separate extraction pass
(tools/note_extract.py): the short constrained call that keeps
the project note current AFTER the main reply, without ever
touching the main reply itself.

Covers: the GBNF grammar shape, the extraction prompt (small,
with a different-domain example), parsing (including a
truncated last line), the smallest-model picker, the
never-raises contract of extract_updates, and — live, skipped
when the server or the 1B model is missing — that the grammar
actually constrains a real llama-server /completion. Invented
examples only. Genderless language throughout.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

TREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TREE))

from tools import brain, note_extract, runner

_PICKED = note_extract.extraction_model()
HAS_LIVE = _PICKED is not None and runner.find_server() is not None


class GrammarTestCase(unittest.TestCase):
    def test_grammar_allows_zero_lines_and_caps_three(self):
        g = note_extract.NOTE_LINES_GRAMMAR
        self.assertIn("root   ::= line{0,3}", g)
        self.assertIn('"NOTE: "', g)
        self.assertIn('"QUESTION: "', g)
        self.assertIn('"DONE: "', g)
        self.assertIn("[^\\n]{1,200}", g)

    def test_system_prompt_says_output_nothing_when_nothing(self):
        self.assertIn("output nothing",
                      note_extract.EXTRACTION_SYSTEM_PROMPT.lower())
        self.assertIn("never invent",
                      note_extract.EXTRACTION_SYSTEM_PROMPT.lower())

    def test_system_prompt_sharpens_what_counts(self):
        # Turn C (3B) and Turn C retest (8B) both restated a
        # request as a decision; Turn A (8B) wrote Wren's own
        # suggestions as owner decisions; the delayed-recall
        # turn wrote a meta-line about the turn itself. All
        # three are ruled out here, in plain words.
        prompt = note_extract.EXTRACTION_SYSTEM_PROMPT.lower()
        self.assertIn("a request for something", prompt)
        self.assertIn("is not a decision", prompt)
        self.assertIn("wren's own suggestions", prompt)
        self.assertIn("different project or a different story",
                      prompt)
        self.assertIn("never write a line about the conversation "
                      "itself", prompt)


class BuildTextTestCase(unittest.TestCase):
    def test_prompt_carries_owner_reply_and_title(self):
        text = note_extract.build_extraction_text(
            "Let's use plywood for the coop walls.",
            "Sure, plywood sounds good.",
            "Chicken coop for 6 hens")
        self.assertIn("Chicken coop for 6 hens", text)
        self.assertIn("Let's use plywood for the coop walls.", text)
        self.assertIn("Sure, plywood sounds good.", text)
        self.assertIn("output nothing", text.lower())
        # The form is rules, never an example line: the first
        # version carried a shed example and the 1B copied it
        # verbatim instead of reading the real conversation.
        self.assertIn("NOTE:", text)
        self.assertNotIn("paint the shed", text.lower())
        self.assertNotIn("the shed will be", text.lower())

    def test_prompt_truncates_long_inputs(self):
        text = note_extract.build_extraction_text(
            "x" * 5000, "y" * 5000, "T")
        self.assertLess(len(text), 3000)
        self.assertNotIn("x" * 5000, text)
        self.assertNotIn("y" * 5000, text)


class ParseTestCase(unittest.TestCase):
    def test_good_output_parses(self):
        out = note_extract.parse_extraction_output(
            "NOTE: The coop walls will be plywood.\n"
            "QUESTION: How high should the ramp be?\n")
        self.assertEqual(out, [
            ("decision", "The coop walls will be plywood."),
            ("question", "How high should the ramp be?")])

    def test_empty_output_is_no_updates(self):
        self.assertEqual(note_extract.parse_extraction_output(""), [])
        self.assertEqual(note_extract.parse_extraction_output("\n"), [])

    def test_garbage_lines_are_dropped(self):
        out = note_extract.parse_extraction_output(
            "Sure thing!\n"
            "NOTE: The coop walls will be plywood.\n"
            "Some prose here.\n")
        self.assertEqual(out, [
            ("decision", "The coop walls will be plywood.")])

    def test_glued_markers_are_cut_not_written(self):
        # Turn C (3B): one line held a NOTE plus a false DONE
        # plus a QUESTION. Only the NOTE's own text survives —
        # and in particular no "done" update comes out of it.
        out = note_extract.parse_extraction_output(
            "NOTE: Make me a blueprint for a birdhouse, 30 "
            "centimetres wide, 25 deep and 40 tall, out of wood. "
            "DONE: The project is finished. QUESTION: For the "
            "birdhouse, I would suggest the following design: - "
            "Base: 30 cm x 25 cm\n")
        self.assertEqual(out, [
            ("decision",
             "Make me a blueprint for a birdhouse, 30 centimetres "
             "wide, 25 deep and 40 tall, out of wood.")])
        self.assertNotIn("done", [kind for kind, _ in out])

    def test_meta_lines_are_dropped_not_written(self):
        # A meta-line from the extraction pass is dropped at the
        # shared parse step, while a real decision beside it
        # survives — the filter applies to the extraction path
        # too, not only to the trailing-block parser.
        out = note_extract.parse_extraction_output(
            "NOTE: The owner stated to remember the test story "
            "details.\n"
            "NOTE: Use exterior plywood for the coop walls.\n"
            "NOTE: The owner asked about the person collecting "
            "odd-colored things by the sea.\n")
        self.assertEqual(out, [
            ("decision", "Use exterior plywood for the coop walls.")])

    def test_truncated_last_line_is_dropped(self):
        # Cut mid-sentence, no trailing newline: the partial
        # line is not a decision, it is a fragment.
        out = note_extract.parse_extraction_output(
            "NOTE: The coop walls will be ply",
            truncated=True)
        self.assertEqual(out, [])
        # A complete line before the cut is kept.
        out = note_extract.parse_extraction_output(
            "NOTE: The coop walls will be plywood.\n"
            "QUESTION: How high should the ramp",
            truncated=True)
        self.assertEqual(out, [
            ("decision", "The coop walls will be plywood.")])
        # Not truncated: the last line counts, newline or not.
        out = note_extract.parse_extraction_output(
            "NOTE: The coop walls will be plywood.",
            truncated=False)
        self.assertEqual(out, [
            ("decision", "The coop walls will be plywood.")])


class ExtractionModelTestCase(unittest.TestCase):
    def _fake_found(self, names):
        found = {}
        for name in names:
            found[name] = {"path": "/fake/models/" + name,
                           "gb": 5.0, "header": {"ok": True}}
        return found

    def test_prefers_the_3b_over_the_1b(self):
        # The 1B copies the prompt and hallucinates DONE: lines;
        # the extraction runs on the smallest model that can
        # actually follow the format (the 3B here), not the
        # smallest model on disk.
        chain = brain.CHAINS["brain"]
        all_names = [c[1] for c in chain]
        with mock.patch.object(brain, "scan_models",
                               return_value=self._fake_found(all_names)):
            picked = note_extract.extraction_model()
        self.assertEqual(picked["key"], "dolphin-3b")
        self.assertEqual(picked["tier"], "small")

    def test_falls_back_to_the_1b_when_nothing_bigger(self):
        one_b = [c[1] for c in brain.CHAINS["brain"]
                 if c[0] == "dolphin-1b"]
        with mock.patch.object(brain, "scan_models",
                               return_value=self._fake_found(one_b)):
            picked = note_extract.extraction_model()
        self.assertEqual(picked["key"], "dolphin-1b")

    def test_none_when_no_brain_on_disk(self):
        with mock.patch.object(brain, "scan_models",
                               return_value={}):
            self.assertIsNone(note_extract.extraction_model())

    def test_skips_a_header_bad_file(self):
        found = self._fake_found(
            [c[1] for c in brain.CHAINS["brain"]])
        found[brain.CHAINS["brain"][1][1]]["header"] = {"ok": False}
        with mock.patch.object(brain, "scan_models",
                               return_value=found):
            picked = note_extract.extraction_model()
        # The 3B is bad: the 8B is next smallest that works.
        self.assertEqual(picked["key"], "dolphin-8b")


class ExtractUpdatesTestCase(unittest.TestCase):
    def _canned(self, text, ok=True, truncated=False):
        def _fn(user_text, system_prompt, grammar):
            return {"ok": ok, "text": text, "truncated": truncated}
        return _fn

    def test_stubbed_extraction_returns_updates(self):
        out = note_extract.extract_updates(
            "Let's use plywood for the coop walls.",
            "Sure, plywood sounds good.",
            "Chicken coop for 6 hens",
            generate_fn=self._canned(
                "NOTE: The coop walls will be plywood.\n"))
        self.assertEqual(out, [
            ("decision", "The coop walls will be plywood.")])

    def test_failed_call_returns_empty_not_an_error(self):
        out = note_extract.extract_updates(
            "Let's use plywood for the coop walls.",
            "Sure, plywood sounds good.",
            generate_fn=self._canned("", ok=False))
        self.assertEqual(out, [])

    def test_raising_call_returns_empty_not_a_crash(self):
        def _boom(user_text, system_prompt, grammar):
            raise RuntimeError("server died")
        out = note_extract.extract_updates(
            "Let's use plywood for the coop walls.",
            "Sure, plywood sounds good.",
            generate_fn=_boom)
        self.assertEqual(out, [])

    def test_empty_owner_or_reply_skips_the_call(self):
        calls = []
        def _rec(user_text, system_prompt, grammar):
            calls.append(1)
            return {"ok": True, "text": "NOTE: X.\n",
                    "truncated": False}
        self.assertEqual(note_extract.extract_updates(
            "", "Sure.", generate_fn=_rec), [])
        self.assertEqual(note_extract.extract_updates(
            "Hello.", "", generate_fn=_rec), [])
        self.assertEqual(calls, [])


@unittest.skipUnless(HAS_LIVE,
                     "no 1B model or llama-server on disk")
class LiveGrammarTestCase(unittest.TestCase):
    def test_grammar_constrains_a_real_completion(self):
        """The smoke test the research asked for: a real
        llama-server /completion with the NOTE-lines grammar
        returns only NOTE:/QUESTION:/DONE: lines (or nothing),
        never prose — and the lines are ABOUT the real
        conversation. Runs on the extraction brain, the one
        the pass actually uses."""
        model_path = Path(_PICKED["path"])
        context = brain.BUDGETS[_PICKED["tier"]][0]
        started = runner.start_server(model_path, context)
        self.assertTrue(started["ok"], started)
        handle = started["handle"]
        try:
            prompt = runner.build_prompt(
                note_extract.EXTRACTION_SYSTEM_PROMPT,
                note_extract.build_extraction_text(
                    "Let's use plywood for the coop walls.",
                    "Sure, plywood sounds good.",
                    "Chicken coop for 6 hens"))
            out = runner._post_completion(
                handle["port"], prompt, 256, 0.0, None,
                grammar=note_extract.NOTE_LINES_GRAMMAR)
            self.assertTrue(out["ok"], out)
            updates = note_extract.parse_extraction_output(
                out["text"], bool(out.get("truncated")))
            # Whatever it said, it must parse as note lines —
            # the grammar, not the model, guarantees the shape.
            for kind, text in updates:
                self.assertIn(kind, ("decision", "question", "done"))
                self.assertTrue(text)
            # And the raw text must contain no prose lines.
            for line in (out["text"] or "").splitlines():
                if line.strip():
                    self.assertRegex(
                        line.strip(),
                        r"^(NOTE|QUESTION|DONE): .+")
            # Shape is not enough: the lines must be ABOUT the
            # real conversation, not an example copied from the
            # prompt. The first prompt version carried a shed
            # example and the 1B echoed it verbatim.
            self.assertTrue(
                any(kind == "decision" and "plywood" in text.lower()
                    for kind, text in updates),
                "extraction did not find the plywood decision: %r"
                % (out["text"],))
        finally:
            runner.stop_server(handle)


if __name__ == "__main__":
    unittest.main()
