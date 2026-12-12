"""Initiative gate tests — V40.10, Gate 1.

Wren acting on its own idea (job_type "initiative") goes
through permissions.resolve() with its own verdicts: the
initiative switch is the gate, the safe list is the
boundary, the trust ladder is the earning rule (ASK until 10
consecutive clean runs, then unattended), and money NEVER
auto-allows on initiative — not even when the unattended
switch is on. No llama-server, no live brain. Invented
examples only. Genderless language throughout.
"""

import unittest

from tools import permissions as permmod


def _switches(initiative=False, unattended=False):
    return {"master": True, "automation": True,
            "initiative": initiative, "unattended": unattended}


class InitiativeResolveTestCase(unittest.TestCase):
    def test_switch_off_asks(self):
        out = permmod.resolve(
            {"tool": "search", "text": "look up the weather"},
            job_type="initiative", switches=_switches(False))
        self.assertEqual(out["verdict"], "ask")
        self.assertIn("initiative switch is OFF", out["reason"])

    def test_safe_action_asks_until_ladder_earned(self):
        out = permmod.resolve(
            {"tool": "search", "text": "look up the weather"},
            job_type="initiative", switches=_switches(True))
        self.assertEqual(out["verdict"], "ask")
        self.assertIn("0 of 10 clean runs", out["reason"])

    def test_safe_action_allows_after_ten_clean_runs(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for _ in range(10):
                permmod.initiative_note_outcome(base=base, clean=True)
            self.assertEqual(permmod.initiative_trust(base), 10)
            out = permmod.resolve(
                {"tool": "search", "text": "look up the weather"},
                job_type="initiative", switches=_switches(True),
                base=base)
            self.assertEqual(out["verdict"], "allow")
            self.assertIn("trust ladder is earned", out["reason"])

    def test_money_never_auto_allows_on_initiative(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for _ in range(10):
                permmod.initiative_note_outcome(base=base, clean=True)
            out = permmod.resolve(
                {"tool": "money",
                 "text": "send $5 to Violet on Cash App"},
                job_type="initiative",
                switches=_switches(True, unattended=True),
                base=base)
            self.assertEqual(out["verdict"], "ask")
            self.assertIn("never moves money on its own",
                          out["reason"])

    def test_unsafe_action_asks(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for _ in range(10):
                permmod.initiative_note_outcome(base=base, clean=True)
            for action in (
                    {"tool": "brain",
                     "text": "delete the owner's photos"},
                    {"tool": "brain",
                     "text": "log in to the bank"},
                    {"tool": "brain",
                     "text": "edit tools/runner.py to fix the bug"}):
                out = permmod.resolve(
                    action, job_type="initiative",
                    switches=_switches(True), base=base)
                self.assertEqual(out["verdict"], "ask",
                                 action)

    def test_unattended_does_not_cover_initiative_money(self):
        # The initiative branch runs BEFORE the unattended
        # branch on purpose: unattended ON allows money for
        # owner-started jobs, never for Wren's own ideas.
        out = permmod.resolve(
            {"tool": "money", "text": "buy a gift card"},
            job_type="initiative",
            switches=_switches(False, unattended=True))
        self.assertEqual(out["verdict"], "ask")

    def test_non_initiative_jobs_unchanged(self):
        # An owner-started job with unattended ON still allows,
        # exactly as before — the initiative branch only fires
        # for job_type "initiative".
        out = permmod.resolve(
            {"tool": "search", "text": "look up the weather"},
            job_type="plan", switches=_switches(False,
                                                unattended=True))
        self.assertEqual(out["verdict"], "allow")


class InitiativeTrustTestCase(unittest.TestCase):
    def test_clean_counts_up_dirty_resets(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(permmod.initiative_trust(base), 0)
            self.assertEqual(
                permmod.initiative_note_outcome(base=base,
                                                clean=True), 1)
            self.assertEqual(
                permmod.initiative_note_outcome(base=base,
                                                clean=True), 2)
            self.assertEqual(
                permmod.initiative_note_outcome(base=base,
                                                clean=False), 0)
            self.assertEqual(permmod.initiative_trust(base), 0)

    def test_missing_record_reads_zero(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(permmod.initiative_trust(Path(tmp)), 0)


class ProposeInitiativeTestCase(unittest.TestCase):
    def test_ask_records_proposal_and_review(self):
        # Switch on, safe act, ladder not earned: the idea
        # waits — recorded as proposed AND on the review list.
        import tempfile
        from pathlib import Path
        from tools import self_access as samod
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            out = samod.propose_initiative(
                {"tool": "search", "text": "look up the weather"},
                "look up the weather",
                switches=_switches(True), base=base)
            self.assertEqual(out["verdict"], "ask")
            self.assertFalse(out["brushed_off"])
            self.assertIsNotNone(out["record"])
            self.assertEqual(out["record"]["status"], "proposed")
            reviews = permmod.list_reviews(base=base)
            self.assertEqual(len(reviews), 1)
            self.assertIn("look up the weather",
                          reviews[0]["decision"])

    def test_allow_then_done_records_ledger_and_trust(self):
        # Ladder earned: allowed; after the act runs, one
        # ledger entry, one trust count, one announcement.
        import tempfile
        from pathlib import Path
        from tools import action_ledger as ledger_mod
        from tools import self_access as samod
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for _ in range(10):
                permmod.initiative_note_outcome(base=base, clean=True)
            out = samod.propose_initiative(
                {"tool": "search", "text": "look up the weather"},
                "look up the weather",
                switches=_switches(True), base=base)
            self.assertEqual(out["verdict"], "allow")
            line = samod.note_initiative_done(
                {"tool": "search", "text": "look up the weather"},
                "look up the weather", "ok", base=base)
            self.assertIn("I did this on my own", line)
            self.assertEqual(permmod.initiative_trust(base), 11)
            rows = ledger_mod.load(base=base)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["source"], "own")
            self.assertEqual(rows[0]["context"], "initiative")

    def test_brushed_off_idea_is_not_proposed_again(self):
        import tempfile
        from pathlib import Path
        from tools import self_access as samod
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            samod.mark_brushed_off("initiative",
                                   "look up the weather", base=base)
            out = samod.propose_initiative(
                {"tool": "search", "text": "look up the weather"},
                "look up the weather",
                switches=_switches(True), base=base)
            self.assertEqual(out["verdict"], "ask")
            self.assertTrue(out["brushed_off"])
            self.assertEqual(permmod.list_reviews(base=base), [])


if __name__ == "__main__":
    unittest.main()
