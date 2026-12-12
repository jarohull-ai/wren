"""Tests for tools/needs.py (V4).

Stdlib unittest only. Invented examples only — never real personal
data. Genderless language throughout.

The brain path is tested with the brain stubbed out (models ARE on
disk in this tree, so a real brain call would try to start a local
model server — slow and flaky in a unit test). The no-brain
fallback is the behaviour that must hold: it says so plainly.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import needs  # noqa: E402

SHELF = "build a small wooden shelf"


class AssessTestCase(unittest.TestCase):
    def test_all_five_sections_present_and_nonempty(self):
        r = needs.assess(SHELF)
        self.assertEqual(list(r["sections"].keys()), list(needs.SECTIONS))
        for key in needs.SECTIONS:
            self.assertTrue(r["sections"][key], key)
            self.assertTrue(all(isinstance(x, str) and x
                                for x in r["sections"][key]), key)

    def test_generic_job_still_gets_five_sections(self):
        r = needs.assess("organise the garage")
        for key in needs.SECTIONS:
            self.assertTrue(r["sections"][key], key)

    def test_domain_detection(self):
        self.assertIn("woodworking", needs.assess(SHELF)["domains"])
        self.assertIn("electronics",
                      needs.assess("wire a blinking LED circuit")["domains"])
        self.assertIn("repair",
                      needs.assess("fix a leaking tap")["domains"])
        self.assertIn("software",
                      needs.assess("build a small app")["domains"])
        self.assertEqual(needs.assess("organise the garage")["domains"],
                         ["general"])

    def test_domain_items_join_the_base_items(self):
        r = needs.assess(SHELF)
        tools = " ".join(r["sections"]["tools"])
        self.assertIn("Clamps", tools)
        self.assertIn("tape measure", tools)
        r = needs.assess("wire a blinking LED circuit")
        self.assertTrue(any("Multimeter" in t
                            for t in r["sections"]["tools"]))

    def test_estimates_are_labeled_estimates(self):
        r = needs.assess(SHELF)
        self.assertIn("ESTIMATE", r["estimates"]["time"])
        self.assertIn("ESTIMATE", r["estimates"]["cost"])
        self.assertIn("No live prices", r["estimates"]["note"])

    def test_sourcing_is_generic_no_live_prices(self):
        r = needs.assess(SHELF)
        joined = " ".join(r["sourcing"]).lower()
        self.assertTrue("none checked here" in joined
                        or "none are checked here" in joined, joined)
        self.assertNotIn("http", joined)

    def test_unknowns_flag_missing_measurements(self):
        r = needs.assess(SHELF)
        self.assertTrue(any("measure" in u.lower()
                            for u in r["unknowns"]))
        r = needs.assess("build a shelf 120cm wide")
        self.assertFalse(any("No sizes" in u for u in r["unknowns"]))

    def test_short_job_is_flagged_as_generic(self):
        r = needs.assess("fix it")
        self.assertTrue(any("very short" in u for u in r["unknowns"]))

    def test_no_brain_fallback_says_so(self):
        r = needs.assess(SHELF, use_brain=False)
        self.assertFalse(r["brain_used"])
        self.assertIn("no brain loaded", r["source"].lower())
        self.assertIn("template", r["source"].lower())
        self.assertEqual(r["brain_notes"], [])

    def test_brain_unavailable_falls_back_and_says_so(self):
        # Patch the attributes on the real brain module: patching
        # sys.modules does NOT work here, because `from tools import
        # brain` in the module under test returns the already-bound
        # `tools.brain` attribute when main (or any earlier test)
        # has imported it — the sys.modules patch is bypassed and
        # a real model server gets started instead. Attribute
        # patching works regardless of import order.
        with mock.patch("tools.brain.route",
                        return_value={"model": None}):
            r = needs.assess(SHELF, use_brain=True)
        self.assertFalse(r["brain_used"])
        self.assertIn("no brain loaded", r["source"].lower())
        for key in needs.SECTIONS:
            self.assertTrue(r["sections"][key], key)

    def test_brain_failure_falls_back_and_says_so(self):
        with mock.patch("tools.brain.route",
                        side_effect=RuntimeError("server is down")):
            r = needs.assess(SHELF, use_brain=True)
        self.assertFalse(r["brain_used"])
        self.assertIn("template", r["source"].lower())

    def test_brain_notes_are_labeled_when_present(self):
        with mock.patch("tools.brain.route",
                        return_value={"model": "test-model"}), \
             mock.patch("tools.brain.generate",
                        return_value={"ok": True, "text":
                                      "Check the wall is solid\n"
                                      "Keep the receipt\n"}):
            r = needs.assess(SHELF, use_brain=True)
        self.assertTrue(r["brain_used"])
        self.assertEqual(len(r["brain_notes"]), 2)
        text = needs.render_text(r)
        self.assertIn("Extra notes from the model", text)


class RenderTestCase(unittest.TestCase):
    def test_render_contains_all_five_headings(self):
        text = needs.render_text(needs.assess(SHELF))
        for heading in ("1. Requirements", "2. Parts and materials",
                        "3. Tools", "4. Steps", "5. Knowledge"):
            self.assertIn(heading, text, heading)
        for heading in ("Constraints", "Unknowns", "Sourcing hints",
                        "Time and cost", "Safety"):
            self.assertIn(heading, text, heading)

    def test_render_says_template_only_without_brain(self):
        text = needs.render_text(needs.assess(SHELF))
        self.assertIn("template only", text)


class GenerateFilesTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_generate_needs_writes_a_real_file(self):
        r = needs.generate_needs(SHELF, out_dir=self.out)
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["files"]), 1)
        self.assertEqual(Path(r["files"][0]).name,
                         "needs_build_a_small_wooden_shelf.txt")
        text = Path(r["files"][0]).read_text()
        self.assertIn("1. Requirements", text)
        self.assertIn("5. Knowledge", text)
        self.assertIn("ESTIMATE", text)

    def test_slugify_is_file_safe(self):
        self.assertEqual(needs.slugify("Fix the Tap! (kitchen)"),
                         "fix_the_tap_kitchen")
        self.assertEqual(needs.slugify(""), "job")


if __name__ == "__main__":
    unittest.main()
