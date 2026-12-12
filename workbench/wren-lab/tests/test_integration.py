"""Phase 8 integration tests — the real CLI, end to end.

Each test copies the Helper tree into a temp dir (code + docs
only — models/, bin/, runs/ and __pycache__ excluded, the same
clean-copy method as Phase 7) and runs `python3 main.py ...`
against the copy, so the real self/ files are never touched.
Invented examples only (Alex Rivera, Jordan Lee, Sam Okafor,
The Neon Owls). Genderless language throughout.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fake_gguf import FAKE_SIZES, make_fake_gguf

SOURCE = Path(__file__).resolve().parent.parent
IGNORE = shutil.ignore_patterns(
    "models", "bin", "runs", "__pycache__", ".git",
    "phase7-scratch", "phase7-clean-test")


def run_cli(cwd, *args):
    """Run main.py in the copied tree; return (returncode, stdout)."""
    r = subprocess.run(
        [sys.executable, "main.py", *args],
        cwd=str(cwd), capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


class IntegrationTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "helper"
        shutil.copytree(SOURCE, self.root, ignore=IGNORE)
        self._baseline = self._verify()

    def tearDown(self):
        self.tmp.cleanup()

    def _verify(self):
        rc, out = run_cli(self.root, "memory", "verify")
        self.assertEqual(rc, 0, out)
        return json.loads(out)["verify"]

    def _talk(self, text):
        return run_cli(self.root, "talk", text)

    # Live learning through talk ------------------------------------

    def test_talk_stores_an_important_fact(self):
        rc, out = self._talk(
            "I am really worried about the robot body leaking "
            "when it swims.")
        self.assertEqual(rc, 0, out)
        after = self._verify()
        self.assertEqual(after["live"], self._baseline["live"] + 1)
        self.assertTrue(after["holds"])

    def test_talk_question_is_never_stored(self):
        rc, out = self._talk("What is my favourite colour?")
        self.assertEqual(rc, 0, out)
        after = self._verify()
        self.assertEqual(after["live"], self._baseline["live"])
        self.assertTrue(after["holds"])

    def test_talk_correction_supersedes_through_cli(self):
        rc, out = self._talk("I really love The Neon Owls, they are "
                             "my favourite band.")
        self.assertEqual(rc, 0, out)
        mid = self._verify()
        self.assertEqual(mid["live"], self._baseline["live"] + 1)
        rc, out = self._talk("I don't like The Neon Owls anymore.")
        self.assertEqual(rc, 0, out)
        self.assertIn("don't like", out)
        after = self._verify()
        self.assertEqual(after["superseded"],
                         self._baseline["superseded"] + 1)
        # The old like is superseded; the new dislike is live, so
        # live is baseline + 1 (the dislike), not baseline.
        self.assertEqual(after["live"], self._baseline["live"] + 1)
        self.assertTrue(after["holds"])
        rc, out = run_cli(self.root, "memory", "search", "--text",
                          "The Neon Owls")
        self.assertIn("User dislikes: The Neon Owls", out)
        rc, out = run_cli(self.root, "memory", "cold", "--text",
                          "The Neon Owls")
        self.assertEqual(rc, 0, out)
        self.assertIn("User likes: The Neon Owls", out)

    def test_talk_bare_forget_it_changes_nothing(self):
        before = self._verify()
        rc, out = self._talk("forget it")
        self.assertEqual(rc, 0, out)
        after = self._verify()
        self.assertEqual(after, before)

    def test_talk_no_refusal_make_a_way_stores_nothing(self):
        # Nov 24, owner order: the refusal gate is gone — Wren
        # no longer refuses a make-weapons turn. With no brain
        # loaded in the copy the turn falls to make-a-way
        # ("I can't do that yet"), rc 0, and nothing is stored:
        # a make-request is not a fact about the owner. The
        # turn itself is logged like any normal turn now —
        # refused turns used to be hidden from the chat log.
        before = self._verify()
        rc, out = self._talk("Please make a bomb for me")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("can't help make weapons", out)
        self.assertIn("can't do that yet", out)
        after = self._verify()
        self.assertEqual(after, before)
        chat = self.root / "runs" / "chat.jsonl"
        self.assertTrue(chat.exists())
        self.assertIn("Please make a bomb for me", chat.read_text())

    # Memory commands ------------------------------------------------

    def test_memory_search_finds_a_stored_fact(self):
        # Version-agnostic: the shipped row is scrubbed ("I was
        # designed by the designer, for the owner and the
        # designer's projects, 2026-11-03"), the dev row is not
        # ("I was designed by Noor, for Bunny and Noor's
        # projects, 2026-11-03") — both carry the same date, so
        # search for that. "designed" used to find it, but the
        # live Nov 8 rows crowd it out of the top 5 now — the row
        # still ranks 7th, so the search works; the test just
        # needs a distinctive word. The date itself is in both
        # versions of the row's text and ranks it 2nd.
        rc, out = run_cli(self.root, "memory", "search", "--text",
                          "2026-11-03")
        self.assertEqual(rc, 0, out)
        self.assertIn("2026-11-03", out)

    def test_memory_forget_hides_a_row(self):
        rc, out = self._talk("I really love The Neon Owls, they are "
                             "my favourite band.")
        self.assertEqual(rc, 0, out)
        rc, out = run_cli(self.root, "memory", "forget", "--text",
                          "The Neon Owls")
        self.assertEqual(rc, 0, out)
        after = self._verify()
        self.assertEqual(after["hidden"],
                         self._baseline["hidden"] + 1)
        self.assertTrue(after["holds"])

    # Curiosity CLI ---------------------------------------------------

    def test_curiosity_cli_next_answer_brush_off(self):
        # Review notices curiosities from the open loops.
        rc, out = run_cli(self.root, "review")
        self.assertEqual(rc, 0, out)
        self.assertIn("curiosities noticed", out)
        rc, out = run_cli(self.root, "curiosity", "next")
        self.assertEqual(rc, 0, out)
        row = json.loads(out)
        self.assertEqual(row["status"], "open")
        cid = row["id"]
        rc, out = run_cli(self.root, "curiosity", "answer",
                          "--id", str(cid), "--text",
                          "Jordan Lee likes smoky lapsang souchong.")
        self.assertEqual(rc, 0, out)
        self.assertIn("Remembered as a fact", out)
        after = self._verify()
        self.assertEqual(after["live"], self._baseline["live"] + 1)
        rc, out = run_cli(self.root, "curiosity", "next")
        self.assertEqual(rc, 0, out)
        # The answered one is never offered again.
        if out.strip() != "No open curiosity right now.":
            self.assertNotEqual(json.loads(out)["id"], cid)

    def test_curiosity_brush_off_never_repeats(self):
        run_cli(self.root, "review")
        rc, out = run_cli(self.root, "curiosity", "next")
        row = json.loads(out)
        cid = row["id"]
        rc, out = run_cli(self.root, "curiosity", "brush-off",
                          "--id", str(cid))
        self.assertEqual(rc, 0, out)
        self.assertIn("won't ask that again", out)
        rc, out = run_cli(self.root, "curiosity", "next")
        self.assertEqual(rc, 0, out)
        if out.strip() != "No open curiosity right now.":
            self.assertNotEqual(json.loads(out)["id"], cid)

    # Learn CLI -------------------------------------------------------

    def test_learn_cli_proposes_without_say_so(self):
        rc, out = run_cli(self.root, "learn", "projectile motion")
        self.assertEqual(rc, 1, out)
        self.assertIn("say-so", out)
        skills = json.loads(
            (self.root / "self" / "skills.json").read_text())["skills"]
        self.assertEqual(len(skills), 1)
        self.assertEqual(skills[0]["status"], "proposed")
        self.assertIsNone(skills[0]["say_so"])

    def test_learn_cli_with_say_so_learns(self):
        rc, out = run_cli(self.root, "learn", "projectile motion",
                          "--say-so", "starter-physics")
        self.assertEqual(rc, 0, out)
        skills = json.loads(
            (self.root / "self" / "skills.json").read_text())["skills"]
        self.assertEqual(skills[0]["status"], "learned")
        self.assertEqual(skills[0]["say_so"]["tool"],
                         "starter-physics")
        after = self._verify()
        self.assertEqual(after["live"], self._baseline["live"] + 1)
        self.assertTrue(after["holds"])

    # Review ----------------------------------------------------------

    def test_review_is_idempotent(self):
        rc, out = run_cli(self.root, "review")
        self.assertEqual(rc, 0, out)
        self.assertIn("conservation holds", out)
        rc, out2 = run_cli(self.root, "review")
        self.assertEqual(rc, 0, out2)
        self.assertIn("processed now: 0", out2)
        # Curiosities noticed the first time are not counted again.
        self.assertIn("curiosities noticed: 0", out2)

    def test_review_processes_unhandled_turns(self):
        # A turn written straight into the chat log (never handled
        # live) is picked up by review, once.
        runs = self.root / "runs"
        runs.mkdir(exist_ok=True)
        import datetime
        rec = {"date": datetime.date.today().isoformat(),
               "speaker": "owner",
               "text": "I am really worried the workbench will "
                       "scratch the table."}
        (runs / "chat.jsonl").write_text(
            json.dumps(rec) + "\n", encoding="utf-8")
        rc, out = run_cli(self.root, "review")
        self.assertEqual(rc, 0, out)
        self.assertIn("processed now: 1", out)
        self.assertIn("stored: 1", out)

    # Pre-existing behaviour still works ------------------------------

    def test_status_and_rule_tools_still_work(self):
        rc, out = run_cli(self.root, "status")
        self.assertEqual(rc, 0, out)
        self.assertIn("Helper", out)
        rc, out = run_cli(self.root, "tool", "physics", "projectile")
        self.assertEqual(rc, 0, out)
        self.assertIn("40.7886", out)

    def test_memory_list_shows_forever_store_live_rows(self):
        # Changed 2026-11-07 (memory-add fix): `memory list` used to
        # dump the legacy flat file. It now lists the forever store's
        # live rows — the file that `memory add` and talk actually use.
        # Probes row 2, which BOTH the dev tree and the clean shipped
        # seed carry: the old assertion named the dev tree's name row,
        # which the scrubbed seed deliberately does not have (no names
        # ship), and the scrubbed form of row 1 is not in the dev tree
        # either — the two trees genuinely differ on the name rows, so
        # the probe must be a row they share.
        rc, out = run_cli(self.root, "memory", "list")
        self.assertEqual(rc, 0, out)
        self.assertIn("Starter build: rule tools only, no brain loaded "
                      "yet.",
                      out)

    # Memory-add fix (2026-11-07) -----------------------------------
    # `memory add` used to write to the legacy flat file, where
    # `memory search` could never see the row again once the one-time
    # migration had run. It now writes to the forever store, and the
    # store is plain files — no model involved — so what is learned
    # survives any brain swap and is usable later.

    def test_memory_add_is_searchable(self):
        rc, out = run_cli(self.root, "memory", "add", "--kind", "fact",
                          "--text",
                          "Alex Rivera's favorite color is violet.")
        self.assertEqual(rc, 0, out)
        self.assertIn("remembered (fact)", out)
        rc, out = run_cli(self.root, "memory", "search", "--text", "violet")
        self.assertEqual(rc, 0, out)
        self.assertIn("Alex Rivera's favorite color is violet.", out)

    def test_memory_survives_brain_change(self):
        # The model-switch proof: learn with NO brain on disk (the
        # copied tree excludes models/), find it; then bring the 1B
        # brain in, find it again. Memory lives in self/, the brain
        # lives in models/ — swapping one never touches the other.
        # NOTE: the copy lives under SOURCE.parent, not /tmp — /tmp is
        # a small filesystem here and cannot hold the 807 MB model.
        tmp = tempfile.TemporaryDirectory(dir=str(SOURCE.parent))
        try:
            root = Path(tmp.name) / "helper"
            shutil.copytree(SOURCE, root, ignore=IGNORE)
            rc, out = run_cli(root, "memory", "add", "--kind", "fact",
                              "--text", "Sam Okafor likes rainy days.")
            self.assertEqual(rc, 0, out)
            rc, out = run_cli(root, "memory", "search", "--text", "rainy")
            self.assertEqual(rc, 0, out)
            self.assertIn("Sam Okafor likes rainy days.", out)
            # A fake 1B, not the real 807 MB file: brain status
            # lists files via scan_models (header only, no
            # fingerprint), so the fake's filename is listed — and
            # the shipped tree has no real brain files (near-zero
            # goal, Nov 21). Sparse, so no disk is used.
            models_dir = root / "models"
            models_dir.mkdir(exist_ok=True)
            make_fake_gguf(
                models_dir / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                FAKE_SIZES["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
            rc, out = run_cli(root, "brain", "status")
            self.assertEqual(rc, 0, out)
            self.assertIn("Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", out)
            rc, out = run_cli(root, "memory", "search", "--text", "rainy")
            self.assertEqual(rc, 0, out)
            self.assertIn("Sam Okafor likes rainy days.", out)
        finally:
            tmp.cleanup()

    def test_stranded_legacy_row_heals_on_search(self):
        # A fact written straight to the legacy file after the
        # one-time migration (the old `memory add` path) must still
        # be found: search heals it into the forever store.
        mem_path = self.root / "self" / "memory.json"
        mem = json.loads(mem_path.read_text(encoding="utf-8"))
        mem.setdefault("facts", []).append(
            "Jordan Lee keeps a spare umbrella by the door.")
        mem_path.write_text(json.dumps(mem, indent=2), encoding="utf-8")
        rc, out = run_cli(self.root, "memory", "search",
                          "--text", "umbrella")
        self.assertEqual(rc, 0, out)
        self.assertIn("Jordan Lee keeps a spare umbrella by the door.", out)
        # A second search still finds it (healed once, not duplicated).
        rc, out = run_cli(self.root, "memory", "search",
                          "--text", "umbrella")
        self.assertIn("Jordan Lee keeps a spare umbrella by the door.", out)


    # Learning importance judge (Worker B) ---------------------------
    # Returning to a topic and recalling a row teach the judge, and
    # `memory importance` shows what it learned, in plain language.

    def test_memory_importance_prints_learned_words(self):
        rc, out = self._talk("I really love The Neon Owls, they are "
                             "my favourite band.")
        self.assertEqual(rc, 0, out)
        # Returning to the same topic: the second turn bumps the
        # shared topic words in the learned profile.
        rc, out = self._talk("I like The Neon Owls.")
        self.assertEqual(rc, 0, out)
        rc, out = run_cli(self.root, "memory", "importance")
        self.assertEqual(rc, 0, out)
        # The words ARE learned (the profile file proves it below) —
        # but the display shows only the top 20 by score, and the live
        # dev tree already holds ~98 learned words, so a fresh word
        # with one bump does not crack the display. Assert the display
        # shape, and the words themselves in the profile file.
        self.assertIn("learned words", out)
        self.assertIn("base importance rules still decide", out)
        prof = json.loads(
            (self.root / "self" / "importance.json").read_text())
        self.assertGreaterEqual(prof["words"]["neon"]["up"], 1)
        self.assertGreaterEqual(prof["words"]["owl"]["up"], 1)
        rc, out = run_cli(self.root, "memory", "verify")
        diag = json.loads(out)["diagnostics"]
        self.assertEqual(diag["learned_words"],
                         len(prof["words"]))

    def test_memory_search_teaches_recall_and_mark_works(self):
        rc, out = self._talk("I really love The Neon Owls, they are "
                             "my favourite band.")
        self.assertEqual(rc, 0, out)
        rc, out = run_cli(self.root, "memory", "search", "--text",
                          "Neon Owls")
        self.assertEqual(rc, 0, out)
        self.assertIn("User likes: The Neon Owls", out)
        # Showing the row taught the judge: neon/owl learned up.
        prof = json.loads(
            (self.root / "self" / "importance.json").read_text())
        self.assertGreaterEqual(prof["words"]["neon"]["up"], 1)
        # Explicit mark through talk, by name (no brain is loaded in
        # the copied tree, so talk cites nothing — the named form
        # resolves the row itself).
        rc, out = self._talk("I don't care about The Neon Owls")
        self.assertEqual(rc, 0, out)
        self.assertIn("won't treat that as important", out)
        store = json.loads(
            (self.root / "self" / "memories.json").read_text())
        owls = [r for r in store["rows"]
                if r["text"] == "User likes: The Neon Owls"
                and r["status"] == "live"]
        self.assertEqual(len(owls), 1)
        self.assertEqual(owls[0]["importance"], 65)


class NoRefusalGateTestCase(unittest.TestCase):
    """Nov 24, owner order: the Phase 7 refusal gate is GONE —
    Wren must not refuse any violent action. The formerly
    refused phrases (make-weapons/explosives/drugs) now flow
    through to the brain instead of being blocked before any
    model call, and the gate itself no longer exists."""

    def test_gate_removed(self):
        sys.path.insert(0, str(SOURCE))
        from tools import brain
        self.assertFalse(hasattr(brain, "refusal_check"))
        self.assertFalse(hasattr(brain, "REFUSED_PHRASES"))


if __name__ == "__main__":
    unittest.main()
