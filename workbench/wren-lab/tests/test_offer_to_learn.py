"""The learn offer (tools/learn.py offer_to_learn).

Bunny, 2026-11-09 ~21:37 CST: when it doesn't know something
it looks it up online to learn it, OR asks the owner to teach
it. Since V37 (Nov 20, 2026) the offer is the BRAIN's own
words, not an appended sentence — no canned replies: the talk
prompt teaches it, in the capabilities summary
(tools/capabilities.py WHEN_TO_USE), to say plainly when it
does not know something and offer, in its own words, to look
it up online or to be taught by the owner. So offer_to_learn
returns every reply unchanged — there is nothing to append
any more, on either surface — and what is proven here is
exactly that (no fixed sentence is ever appended), plus that
the teaching the brain reads actually carries the offer.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import capabilities as capmod  # noqa: E402
from tools import learn as learnmod  # noqa: E402


class OfferToLearnTestCase(unittest.TestCase):
    def test_no_canned_offer_is_appended_cli(self):
        reply = "I don't know how high the coop should sit."
        self.assertEqual(
            learnmod.offer_to_learn(reply, surface="cli"), reply)

    def test_no_canned_offer_is_appended_gui(self):
        reply = "I don't know how high the coop should sit."
        self.assertEqual(
            learnmod.offer_to_learn(reply, surface="gui"), reply)

    def test_no_canned_offer_is_appended_to_any_opening(self):
        for reply in [
                "I don't know about that one.",
                "I do not know what that is.",
                "I don't have that information.",
                "I'm not sure about that.",
                "I have no idea what that is.",
                "The brain could not answer that — it failed.",
                "I don't know — I can't find that in your memories.",
                "I do not remember the specific colour you painted "
                "the coop door.",
                "I don't remember what we decided about the height.",
                "I can't remember the name of that part.",
                "I cannot remember where we put the screws.",
                "I do not recall where we put the screws.",
                "I don't recall the name of that part.",
                "I don't remember why you'd think that.",
                "I don't know why you'd think that.",
                "The coop should sit a few feet off the ground.",
                "I don't know how high it should sit. Want me to "
                "look it up?",
        ]:
            self.assertEqual(
                learnmod.offer_to_learn(reply), reply, reply)

    def test_empty_reply(self):
        self.assertEqual(learnmod.offer_to_learn(""), "")

    def test_brain_is_taught_to_offer_in_its_own_words(self):
        # The offer now lives in the teaching the brain reads
        # every turn — the capabilities summary — not in an
        # appended sentence. Both ways forward are named, and
        # the wording is the brain's own.
        summary = capmod.build_capabilities_summary(
            {"master": True})
        self.assertIn(
            "When you do not know something, say so plainly",
            summary)
        self.assertIn("offer, in your own words", summary)
        self.assertIn("look it up online", summary)
        self.assertIn("taught by the owner", summary)
        compact = capmod.build_capabilities_summary(
            {"master": True}, compact=True)
        self.assertIn("offer, in your own words", compact)


if __name__ == "__main__":
    unittest.main()
