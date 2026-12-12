"""Teaching-intent detection in Wren (tools/forever_memory.py correct()).

Bunny, 2026-11-09 ~21:20 CST, all builds ~21:30: watch & learn
has NO switch — Wren should recognize when its owner is teaching
it something and learn, every time, not only on the exact words
"watch me do this". Learning comes from the owner + its own
research — never from strangers. The reply IS the ask: the owner
confirms by running `watch record <name>` (CLI, Noor's Wren) or
tapping "Watch me do this" (GUI Tools tab, Bunny's Wren) — the
say-so is the gate, and master still blocks
recording itself. Both surfaces call fm.correct(), so one hook
covers both.

- An owner turn that sounds like teaching returns the watch ask
  as the reply (no brain call, no correction parsing).
- "watch me play" is NOT teaching (that is the watch_play
  feature) — no ask, normal path.
- A guest turn never triggers it (correct() refuses guests first).
- A "what if" hypothetical is not teaching.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm  # noqa: E402

D = "2026-11-07"


def fresh():
    return fm.empty_store(), fm.empty_corrections(), fm.empty_people()


class TeachingIntentTestCase(unittest.TestCase):
    def test_owner_teaching_returns_the_watch_ask(self):
        store, log, people = fresh()
        res = fm.correct(store, "let me show you how I sort the parts bins",
                         date=D, log=log, people=people)
        self.assertIn("teaching me", res["reply_text"])
        self.assertIn("watch record", res["reply_text"])
        self.assertIn("Watch me do this", res["reply_text"])

    def test_each_teaching_phrasing_is_heard(self):
        phrases = [
            "watch how I do this",
            "watch me do this",
            "I'll show you how to fold it",
            "here's how you open the coop door",
            "do it like this",
            "the way to do this is to lift first",
            "let me teach you the song",
            "I'll teach you how to fold it",
            "I can show you the way I do it",
            "can you watch me do this?",
        ]
        for phrase in phrases:
            store, log, people = fresh()
            res = fm.correct(store, phrase, date=D, log=log, people=people)
            self.assertTrue(res["reply_text"], phrase)
            self.assertIn("teaching me", res["reply_text"], phrase)

    def test_watch_me_play_is_not_teaching(self):
        store, log, people = fresh()
        res = fm.correct(store, "watch me play this level",
                         date=D, log=log, people=people)
        self.assertEqual(res["reply_text"], "")

    def test_plain_chat_is_not_teaching(self):
        store, log, people = fresh()
        res = fm.correct(store, "hello, how are you today?",
                         date=D, log=log, people=people)
        self.assertEqual(res["reply_text"], "")

    def test_guest_teaching_is_refused(self):
        store, log, people = fresh()
        res = fm.correct(store, "let me show you how I sort the parts bins",
                         speaker="guest", date=D, log=log, people=people)
        self.assertEqual(res["reply_text"], "")
        self.assertIn("guest", res.get("reason", ""))

    def test_what_if_is_not_teaching(self):
        store, log, people = fresh()
        res = fm.correct(store, "what if I show you how to fold it?",
                         date=D, log=log, people=people)
        self.assertEqual(res["reply_text"], "")


if __name__ == "__main__":
    unittest.main()
