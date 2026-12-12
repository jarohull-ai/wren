"""Graceful error handling tests (the 2026-11-07 order).

Wren must NEVER crash out on an error: every failure is said
plainly, falls back safely, and keeps going. The owner's words are
saved before the brain is called, memory writes are atomic, corrupt
files start empty with the bad file kept aside, and no traceback
ever reaches the user.

Two shapes of test here, both on temp copies only — the live self/
and runs/ are never touched:
- library-level, with monkeypatched brains/writers and temp stores;
- real-CLI, running `python3 main.py ...` in a copied tree.
Invented examples only (The Neon Owls, Alex Rivera). Genderless
language throughout.
"""

import contextlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))

import main as mainmod
from tools import brain, curiosity
from tools import dayreview
from tools import forever_memory as fm
from tools import learn as learnmod
from tools import project_note as projectmod
from tools import safe_io
from tools import soak as soakmod

IGNORE = shutil.ignore_patterns(
    "models", "bin", "runs", "__pycache__", ".git",
    "phase7-scratch", "phase7-clean-test")

GARBAGE = "{ this is not json ,,,\n"
FAKE_ROUTE = {
    "task": "chat", "slot": "brain", "model": "dolphin-1b",
    "file": "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", "tier": "phone",
    "context": 1536, "output_reserve": 512, "prompt_budget": 1024,
    "on_disk": {"path": "/nonexistent/Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"},
    "fallback_chain": ["dolphin-1b"],
    "status": "routed to dolphin-1b",
}


def run_cli(cwd, *args):
    """Run main.py in the copied tree; return (rc, stdout+stderr)."""
    r = subprocess.run(
        [sys.executable, "main.py", *args],
        cwd=str(cwd), capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


def make_fake_gguf(path, size_bytes):
    """A sparse file with a valid GGUF header: big enough to pass
    the router's size gate, all zeros after the header."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"GGUF")
        f.write(struct.pack("<IQQ", 3, 1, 1))
        f.truncate(size_bytes)


class CliCopyTestCase(unittest.TestCase):
    """Real main.py in a temp copy of the tree."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "helper"
        shutil.copytree(SOURCE, self.root, ignore=IGNORE)

    def tearDown(self):
        self.tmp.cleanup()

    def _talk(self, text):
        return run_cli(self.root, "talk", text)

    # -- bar 4, live: brain fails mid-talk, turn already stored -----
    def test_cli_brain_failure_turn_still_stored(self):
        # A model file the router accepts, but no llama-server in
        # the copy (bin/ is excluded): generation fails honestly.
        # V32 fingerprint pinning refuses a fake (zeros) model, so
        # the real 1B is HARDLINKED in — same inode, no extra disk
        # or quota cost — and the router accepts it.
        real = (SOURCE / "models"
                / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
        if not real.is_file():
            self.skipTest("1B model file not on disk here")
        dest = (self.root / "models"
                / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(real, dest)
        except OSError:
            shutil.copyfile(real, dest)
        rc, out = self._talk(
            "I really love The Neon Owls, they are my favourite band")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("The brain could not answer", out)
        # V40.7 Slice 2: the failure REPLY is plain human
        # wording — no model name, no error code, no raw
        # error text. (The route status line above it may
        # still name the model; it is a status line, not
        # Wren's words.)
        reply_line = [ln for ln in out.splitlines()
                      if "The brain could not answer" in ln]
        self.assertEqual(len(reply_line), 1, out)
        self.assertNotIn("dolphin-1b", reply_line[0])
        self.assertNotIn("server died", reply_line[0])
        self.assertNotIn("[", reply_line[0])
        self.assertIn("already saved in memory", out)
        self.assertIn("Say it again", out)
        store = json.loads(
            (self.root / "self" / "memories.json").read_text())
        self.assertTrue(any("Neon Owls" in r["text"]
                            for r in store["rows"]), out)

    # -- bar 3, live: corrupt memory files ---------------------------
    def test_cli_corrupt_memories_starts_empty_and_keeps_file(self):
        (self.root / "self" / "memories.json").write_text(GARBAGE)
        rc, out = run_cli(self.root, "memory", "list")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("could not read", out)
        self.assertIn("starting from an empty one", out)
        kept = list((self.root / "self").glob("memories.json.corrupt-*"))
        self.assertEqual(len(kept), 1, out)
        self.assertEqual(kept[0].read_text(), GARBAGE)
        # And talk still works afterwards, on the fresh empty store.
        rc, out = self._talk("I really love The Neon Owls")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Traceback", out)

    def test_cli_corrupt_corrections_people_importance(self):
        for name in ("corrections.json", "people.json", "importance.json"):
            (self.root / "self" / name).write_text(GARBAGE)
        rc, out = self._talk("I really love The Neon Owls")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("could not read", out)
        for name in ("corrections.json", "people.json", "importance.json"):
            kept = list((self.root / "self").glob(name + ".corrupt-*"))
            self.assertEqual(len(kept), 1, (name, out))
            self.assertEqual(kept[0].read_text(), GARBAGE)

    def test_cli_corrupt_switches_uses_defaults(self):
        (self.root / "self" / "switches.json").write_text(GARBAGE)
        rc, out = run_cli(self.root, "status")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("could not read", out)
        self.assertIn("master=True", out)

    # -- bar 5, live: no model at all --------------------------------
    def test_cli_no_brain_loaded_is_plain_not_a_crash(self):
        rc, out = run_cli(self.root, "brain", "status")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("NO BRAIN LOADED", out)
        rc, out = self._talk("I really love The Neon Owls")
        self.assertEqual(rc, 0, out)
        # V40.7 Slice 2: the exact plain message, no brackets,
        # no parroting.
        self.assertIn("no brain is loaded, you have to load an LLM",
                      out)
        self.assertNotIn("You said:", out)

    # -- bar 8, live: corrupt soak state ----------------------------
    def test_cli_corrupt_soak_state_and_digest(self):
        (self.root / "runs").mkdir(exist_ok=True)
        (self.root / "runs" / "soak-state.json").write_text(GARBAGE)
        rc, out = run_cli(self.root, "soak", "status")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("could not read", out)
        kept = list((self.root / "runs").glob("soak-state.json.corrupt-*"))
        self.assertEqual(len(kept), 1, out)
        # A digest over the (now empty) buffer still runs cleanly.
        rc, out = run_cli(self.root, "soak", "digest", "--force")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Traceback", out)


class LibraryTestCase(unittest.TestCase):
    """Library-level fault injection, all in temp dirs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.mem = self.dir / "memories.json"
        self.cor = self.dir / "corrections.json"
        self.peo = self.dir / "people.json"
        self.imp = self.dir / "importance.json"
        self.store = fm.empty_store()

    def tearDown(self):
        self.tmp.cleanup()

    # -- bar 3: corrupt loaders --------------------------------------
    def test_corrupt_memories_loads_empty_keeps_file(self):
        self.mem.write_text(GARBAGE)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            data = fm.load_memories(self.mem)
        self.assertEqual(data, fm.empty_store())
        self.assertIn("could not read", buf.getvalue())
        self.assertIn("empty one", buf.getvalue())
        kept = list(self.dir.glob("memories.json.corrupt-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), GARBAGE)

    def test_corrupt_wrong_shape_loads_empty_keeps_file(self):
        # Valid JSON, wrong shape: a list where a store belongs.
        self.mem.write_text("[1, 2, 3]")
        with contextlib.redirect_stdout(io.StringIO()):
            data = fm.load_memories(self.mem)
        self.assertEqual(data, fm.empty_store())
        self.assertEqual(len(list(self.dir.glob("memories.json.corrupt-*"))), 1)
        # And a dict with a non-list "rows" is wrong shape too.
        self.cor.write_text('{"entries": "not a list"}')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(fm.load_corrections(self.cor),
                             fm.empty_corrections())

    def test_corrupt_corrections_people_profile(self):
        for path, loader, empty in (
                (self.cor, fm.load_corrections, fm.empty_corrections),
                (self.peo, fm.load_people, fm.empty_people),
                (self.imp, fm.load_profile, fm.empty_profile)):
            path.write_text(GARBAGE)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(loader(path), empty())
            self.assertIn("could not read", buf.getvalue())
            kept = list(self.dir.glob(path.name + ".corrupt-*"))
            self.assertEqual(len(kept), 1, path.name)
            self.assertEqual(kept[0].read_text(), GARBAGE)

    def test_corrupt_legacy_memory_json_imports_nothing(self):
        legacy = self.dir / "memory.json"
        legacy.write_text(GARBAGE)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            count = fm.migrate_from_memory_json(self.store, legacy)
        self.assertEqual(count, 0)
        self.assertIn("could not read", buf.getvalue())
        self.assertEqual(self.store["rows"], [])

    # -- bar 2: failed writes leave the good file intact -------------
    def test_failed_memory_write_keeps_previous_file(self):
        fm.save_memories(self.store, self.mem)
        before = self.mem.read_bytes()
        fm.store_row(self.store, "I really love The Neon Owls",
                     kind="semantic", importance=75, confidence=95,
                     source="test", topic="The Neon Owls")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), mock.patch.object(
                safe_io, "atomic_write",
                side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                fm.save_memories(self.store, self.mem)
        self.assertEqual(self.mem.read_bytes(), before)
        self.assertIn("could not save", buf.getvalue())
        self.assertIn("previous file is unchanged", buf.getvalue())
        # No stray temp file left behind either.
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_failed_soak_state_write_keeps_previous_file(self):
        state_path = self.dir / "soak-state.json"
        soakmod.save_state(soakmod.empty_state(), state_path)
        before = state_path.read_bytes()
        state = {"entries": [{"type": "turn", "text": "hello"}],
                 "watched": []}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), mock.patch.object(
                safe_io, "atomic_write",
                side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                soakmod.save_state(state, state_path)
        self.assertEqual(state_path.read_bytes(), before)
        self.assertIn("could not save", buf.getvalue())

    # -- bar 4/5: brain failure, in-process talk ---------------------
    def test_talk_brain_raises_turn_already_stored(self):
        root = self.dir / "tree"
        (root / "self").mkdir(parents=True)
        (root / "runs").mkdir(parents=True)
        switches = root / "self" / "switches.json"
        switches.write_text(json.dumps(
            {"master": True, "tools": True, "security": True,
             "network": False,
             "soak_digest": False}))
        mem, cor, peo, imp = (root / "self" / n for n in
                              ("memories.json", "corrections.json",
                               "people.json", "importance.json"))
        processed = root / "runs" / "processed-turns.json"
        patches = [
            mock.patch.object(mainmod, "BASE", root),
            mock.patch.object(fm, "MEMORIES_PATH", mem),
            mock.patch.object(fm, "CORRECTIONS_PATH", cor),
            mock.patch.object(fm, "PEOPLE_PATH", peo),
            mock.patch.object(fm, "IMPORTANCE_PATH", imp),
            mock.patch.object(fm, "MEMORY_JSON_PATH",
                              root / "self" / "memory.json"),
            mock.patch.object(dayreview, "PROCESSED_FILE", processed),
            mock.patch.object(soakmod, "SWITCHES_FILE", switches),
            mock.patch.object(brain, "route", return_value=dict(FAKE_ROUTE)),
            mock.patch.object(brain, "generate",
                              side_effect=RuntimeError("server died")),
            # The talk path writes the project note through
            # project_note's own NOTE_PATH (not main.BASE), so
            # point it at the tmp tree or the real dev-tree
            # note gets test lines in it (2026-11-09).
            mock.patch.object(projectmod, "NOTE_PATH",
                              root / "self" / "current_project.md"),
        ]
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        args = mock.Mock()
        args.text = ("I really love The Neon Owls, they are my "
                     "favourite band")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mainmod.cmd_talk(args)
        out = buf.getvalue()
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("The brain could not answer", out)
        # V40.7 Slice 2: the failure REPLY is plain human
        # wording — no model name, no error code, no raw
        # error text. (The route status line above it may
        # still name the model; it is a status line, not
        # Wren's words.)
        reply_line = [ln for ln in out.splitlines()
                      if "The brain could not answer" in ln]
        self.assertEqual(len(reply_line), 1, out)
        self.assertNotIn("dolphin-1b", reply_line[0])
        self.assertNotIn("server died", reply_line[0])
        self.assertNotIn("[", reply_line[0])
        self.assertIn("already saved in memory", out)
        self.assertIn("Say it again", out)
        stored = fm.load_memories(mem)
        self.assertTrue(any("Neon Owls" in r["text"]
                            for r in stored["rows"]), out)

    def test_talk_appends_letter_provenance(self):
        # V22 re-test finding (Nov 13): the model does not
        # reliably say a letter-learned fact came from a letter,
        # so the CLI talk reply itself carries it — exactly once,
        # when the reply repeats the letter fact.
        root = self.dir / "tree"
        (root / "self").mkdir(parents=True)
        (root / "runs").mkdir(parents=True)
        switches = root / "self" / "switches.json"
        switches.write_text(json.dumps(
            {"master": True, "tools": True, "security": True,
             "network": False,
             "soak_digest": False}))
        mem, cor, peo, imp = (root / "self" / n for n in
                              ("memories.json", "corrections.json",
                               "people.json", "importance.json"))
        processed = root / "runs" / "processed-turns.json"
        store = fm.empty_store()
        fm.store_row(store,
                     "Noor's favourite tea is jasmine green tea",
                     kind="semantic", importance=70, confidence=70,
                     source="noor letter 2026-11-12", topic="",
                     date="2026-11-12")
        fm.save_memories(store, mem)
        patches = [
            mock.patch.object(mainmod, "BASE", root),
            mock.patch.object(fm, "MEMORIES_PATH", mem),
            mock.patch.object(fm, "CORRECTIONS_PATH", cor),
            mock.patch.object(fm, "PEOPLE_PATH", peo),
            mock.patch.object(fm, "IMPORTANCE_PATH", imp),
            mock.patch.object(fm, "MEMORY_JSON_PATH",
                              root / "self" / "memory.json"),
            mock.patch.object(dayreview, "PROCESSED_FILE", processed),
            mock.patch.object(soakmod, "SWITCHES_FILE", switches),
            mock.patch.object(brain, "route",
                              return_value=dict(FAKE_ROUTE)),
            mock.patch.object(
                brain, "generate",
                return_value={"ok": True, "text":
                              "Noor's favourite tea is jasmine "
                              "green tea."}),
            mock.patch.object(projectmod, "NOTE_PATH",
                              root / "self" / "current_project.md"),
        ]
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        args = mock.Mock()
        args.text = "What is Noor's favourite tea?"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mainmod.cmd_talk(args)
        out = buf.getvalue()
        self.assertEqual(rc, 0, out)
        self.assertIn("Noor's favourite tea is jasmine green tea.",
                      out)
        self.assertIn("I learned this from our conversation in "
                      "Wren's Open Questions.", out)
        self.assertEqual(out.count("Wren's Open Questions"), 1)

    def test_talk_prompt_tells_brain_not_to_guess(self):
        # The Tomas recall miss (2026-11-09): the model never saw
        # the fact and invented an answer instead of saying it
        # does not know. The talk prompt must carry the
        # say-so-plainly instruction alongside the memory block.
        root = self.dir / "tree"
        (root / "self").mkdir(parents=True)
        (root / "runs").mkdir(parents=True)
        switches = root / "self" / "switches.json"
        switches.write_text(json.dumps(
            {"master": True, "tools": True, "security": True,
             "network": False,
             "soak_digest": False}))
        mem, cor, peo, imp = (root / "self" / n for n in
                              ("memories.json", "corrections.json",
                               "people.json", "importance.json"))
        processed = root / "runs" / "processed-turns.json"
        captured = {}
        hit = [{"row": {"id": 1,
                        "text": "I really love The Neon Owls, they "
                                "are my favourite band",
                        "valid_from": "2026-11-09",
                        "kind": "semantic"}}]
        real_retrieve = fm.retrieve

        def fake_retrieve(store, query, **kwargs):
            if "Neon Owls" in (query or ""):
                return hit
            return real_retrieve(store, query, **kwargs)

        def fake_generate(task, prompt, **kwargs):
            captured["prompt"] = prompt
            captured["kwargs"] = kwargs
            return {"ok": True, "text": "The Neon Owls are a band."}

        patches = [
            mock.patch.object(mainmod, "BASE", root),
            mock.patch.object(fm, "MEMORIES_PATH", mem),
            mock.patch.object(fm, "CORRECTIONS_PATH", cor),
            mock.patch.object(fm, "PEOPLE_PATH", peo),
            mock.patch.object(fm, "IMPORTANCE_PATH", imp),
            mock.patch.object(fm, "MEMORY_JSON_PATH",
                              root / "self" / "memory.json"),
            mock.patch.object(dayreview, "PROCESSED_FILE", processed),
            mock.patch.object(soakmod, "SWITCHES_FILE", switches),
            mock.patch.object(brain, "route", return_value=dict(FAKE_ROUTE)),
            mock.patch.object(brain, "generate", side_effect=fake_generate),
            mock.patch.object(fm, "retrieve", side_effect=fake_retrieve),
            # The talk path writes the project note through
            # project_note's own NOTE_PATH (not main.BASE), so
            # point it at the tmp tree or the real dev-tree
            # note gets test lines in it (2026-11-09).
            mock.patch.object(projectmod, "NOTE_PATH",
                              root / "self" / "current_project.md"),
        ]
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        args = mock.Mock()
        args.text = "What do you remember about The Neon Owls?"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mainmod.cmd_talk(args)
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertIn("Things I remember that may be relevant:",
                      captured["prompt"])
        self.assertIn("If the answer to the owner's message is not "
                      "in the memories above, say so plainly instead "
                      "of guessing.", captured["prompt"])
        # Finding 7: the talk path passes a progress callback to
        # the brain, so a long answer reports as it goes.
        self.assertTrue(callable(captured["kwargs"].get("on_progress")))

    def test_talk_introduction_creates_person_record(self):
        # Fix 4: "My name is Alex Rivera" records the person, and
        # the next turn's prompt carries "You are talking to Alex
        # Rivera." as a line outside the memory top-k — so the
        # brain names the owner instead of paraphrasing
        # generically. (V12: invented name — the packager's scrub
        # turns the real name into "the owner", which the parser
        # does not detect as a name.)
        root = self.dir / "tree"
        (root / "self").mkdir(parents=True)
        (root / "runs").mkdir(parents=True)
        switches = root / "self" / "switches.json"
        switches.write_text(json.dumps(
            {"master": True, "tools": True, "security": True,
             "network": False,
             "soak_digest": False}))
        mem, cor, peo, imp = (root / "self" / n for n in
                              ("memories.json", "corrections.json",
                               "people.json", "importance.json"))
        processed = root / "runs" / "processed-turns.json"
        captured = {}

        def fake_generate(task, prompt, **kwargs):
            captured.setdefault("prompts", []).append((task, prompt))
            return {"ok": True, "text": "Hello."}

        patches = [
            mock.patch.object(mainmod, "BASE", root),
            mock.patch.object(fm, "MEMORIES_PATH", mem),
            mock.patch.object(fm, "CORRECTIONS_PATH", cor),
            mock.patch.object(fm, "PEOPLE_PATH", peo),
            mock.patch.object(fm, "IMPORTANCE_PATH", imp),
            mock.patch.object(fm, "MEMORY_JSON_PATH",
                              root / "self" / "memory.json"),
            mock.patch.object(dayreview, "PROCESSED_FILE", processed),
            mock.patch.object(soakmod, "SWITCHES_FILE", switches),
            mock.patch.object(brain, "route", return_value=dict(FAKE_ROUTE)),
            mock.patch.object(brain, "generate", side_effect=fake_generate),
            # The talk path writes the project note through
            # project_note's own NOTE_PATH (not main.BASE), so
            # point it at the tmp tree or the real dev-tree
            # note gets test lines in it (2026-11-09).
            mock.patch.object(projectmod, "NOTE_PATH",
                              root / "self" / "current_project.md"),
        ]
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            args = mock.Mock()
            args.text = "My name is Alex Rivera"
            self.assertEqual(mainmod.cmd_talk(args), 0, buf.getvalue())
            args.text = "What do you remember about Alex Rivera?"
            self.assertEqual(mainmod.cmd_talk(args), 0, buf.getvalue())
        book = fm.load_people(peo)
        record = fm.lookup_person(book, "Alex Rivera")
        self.assertIsNotNone(record, book)
        self.assertEqual(record["roles"]["owner"], 1)
        # Turn 1 ("My name is Alex Rivera") is consumed by the
        # correction pass as an identity correction, so only
        # turn 2 reaches the brain for a reply — and its prompt
        # must carry the identity line. (V36: the do-channel's
        # decide call also touches the brain on turn 1, with
        # task "decide" — a decision, not a reply — so the count
        # is over the "chat" prompts only.)
        chat_prompts = [p for t, p in captured["prompts"]
                        if t == "chat"]
        self.assertEqual(len(chat_prompts), 1)
        self.assertIn("You are talking to Alex Rivera.",
                      chat_prompts[0])

    def test_brain_generate_names_model_on_runner_failure(self):
        with mock.patch.object(brain, "route",
                               return_value=dict(FAKE_ROUTE)), \
             mock.patch("tools.runner.generate_with_server",
                        return_value={"ok": False,
                                      "error": "llama-server exited "
                                               "during startup (exit 1)"}):
            out = brain.generate("chat", "hello")
        self.assertFalse(out["ok"])
        self.assertIn("llama-server exited", out["error"])
        self.assertEqual(out["route"]["model"], "dolphin-1b")

    def test_brain_generate_names_model_on_runner_exception(self):
        with mock.patch.object(brain, "route",
                               return_value=dict(FAKE_ROUTE)), \
             mock.patch("tools.runner.generate_with_server",
                        side_effect=RuntimeError("boom")):
            out = brain.generate("chat", "hello")
        self.assertFalse(out["ok"])
        self.assertIn("dolphin-1b", out["error"])
        self.assertIn("could not answer", out["error"])

    def test_brain_status_with_missing_models_dir(self):
        st = brain.status(models_dir=self.dir / "no-such-models-dir")
        self.assertIsNone(st["slots"]["brain"]["model"])
        self.assertIn("NO BRAIN LOADED", st["slots"]["brain"]["status"])

    # -- bar 6: missing dependency disables itself plainly -----------
    def test_broken_embedder_falls_back_to_keyword_only(self):
        fm.store_row(self.store, "I really love The Neon Owls",
                     kind="semantic", importance=75, confidence=95,
                     source="test", topic="The Neon Owls")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            hits = fm.retrieve(self.store, "Neon Owls",
                               embedder=lambda q: 1 / 0)
        self.assertTrue(any("Neon Owls" in h["row"]["text"]
                            for h in hits))
        self.assertIn("embedder could not run", buf.getvalue())
        self.assertIn("keywords only", buf.getvalue())

    def test_learn_unknown_topic_is_plain_not_a_crash(self):
        r = learnmod.learn("a topic no free tool covers at all xyzzy",
                           skills_path=self.dir / "skills.json")
        self.assertFalse(r["ok"])
        self.assertIn("do not know", r["message"])

    def test_learn_missing_tool_fails_plainly(self):
        # "freecad" is in the catalog but not installed here: the
        # smoke check says so plainly instead of crashing.
        r = learnmod.learn(
            "3d modelling", say_so={"by": "owner", "date": "2026-11-07",
                                    "tool": "FreeCAD"},
            skills_path=self.dir / "skills.json",
            memories_path=self.dir / "memories.json")
        self.assertIn(r["status"], ("failed", "proposed", "learned"))
        self.assertIsInstance(r["message"], str)

    # -- bar 7: top-level safety net ---------------------------------
    def test_top_level_unexpected_exception_is_plain(self):
        argv = ["main.py", "status"]
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(mainmod, "cmd_status",
                               side_effect=RuntimeError("kaboom")), \
             contextlib.redirect_stdout(buf):
            rc = mainmod.main()
        out = buf.getvalue()
        self.assertEqual(rc, 1, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("Something went wrong", out)
        self.assertIn("nothing was lost", out)

    # -- bar 8: soak / digest / correction parser fault injection ----
    def test_digest_corrupt_state_unreadable_file_garbage_text(self):
        state_path = self.dir / "soak-state.json"
        store_path = self.dir / "memories.json"
        corr_path = self.dir / "corrections.json"
        peo_path = self.dir / "people.json"
        switches_path = self.dir / "switches.json"
        switches_path.write_text(json.dumps({"soak_digest": True}))
        # Corrupt state file.
        state_path.write_text(GARBAGE)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            state = soakmod.load_state(state_path)
        self.assertEqual(state, soakmod.empty_state())
        self.assertIn("could not read", buf.getvalue())
        # A watched file that becomes a directory before digest:
        # unreadable at digest time, noted, never a crash.
        watched = self.dir / "watched.txt"
        watched.write_text("some notes about The Neon Owls\n")
        state = soakmod.load_state(state_path)
        ok, _msg = soakmod.watch_file(state, str(watched))
        self.assertTrue(ok)
        soakmod.save_state(state, state_path)
        watched.unlink()
        watched.mkdir()
        # Polling now sees the change and soaks a file event for it.
        soakmod.check_watched(state, date="2026-11-07")
        # Garbage turn text, including control characters, a lone
        # question mark, and a very long run.
        soakmod.append_turn(
            state, {"date": "2026-11-07", "speaker": "owner",
                    "text": "\x00\x01 weird \U0001f600 text ???"},
            False)
        soakmod.append_turn(
            state, {"date": "2026-11-07", "speaker": "owner",
                    "text": "x" * 9000}, False)
        soakmod.append_turn(
            state, {"date": "2026-11-07", "speaker": "owner",
                    "text": "I really love The Neon Owls"}, False)
        soakmod.save_state(state, state_path)
        rep = soakmod.digest(
            state_path=state_path, store_path=store_path,
            corrections_path=corr_path, people_path=peo_path,
            switches_path=switches_path,
            reviews_dir=self.dir / "runs",
            processed_path=self.dir / "processed.json",
            curiosities_path=self.dir / "curiosities.json",
            memory_path=self.dir / "memory.json",
            date="2026-11-07", force=True)
        self.assertTrue(rep["ok"], rep)
        self.assertIn("watched.txt", " ".join(rep["files_unreadable"]))
        self.assertTrue(rep["conservation_holds"], rep)

    def test_digest_with_failing_save_still_returns_report(self):
        state_path = self.dir / "soak-state.json"
        switches_path = self.dir / "switches.json"
        switches_path.write_text(json.dumps({"soak_digest": True}))
        state = soakmod.empty_state()
        soakmod.append_turn(
            state, {"date": "2026-11-07", "speaker": "owner",
                    "text": "I really love The Neon Owls"}, False)
        soakmod.save_state(state, state_path)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), mock.patch.object(
                safe_io, "atomic_write",
                side_effect=OSError("disk full")):
            rep = soakmod.digest(
                state_path=state_path,
                store_path=self.dir / "memories.json",
                corrections_path=self.dir / "corrections.json",
                people_path=self.dir / "people.json",
                switches_path=switches_path,
                reviews_dir=self.dir / "runs",
                processed_path=self.dir / "processed.json",
                curiosities_path=self.dir / "curiosities.json",
                memory_path=self.dir / "memory.json",
                date="2026-11-07", force=True)
        self.assertTrue(rep["ok"], rep)
        self.assertIn("could not save", buf.getvalue())

    def test_correction_parser_never_raises_on_garbage(self):
        store = fm.empty_store()
        log = fm.empty_corrections()
        people = fm.empty_people()
        for text in ("", " ", "!!!???", "\x00\x01\x02",
                     "forget ", "forget it", "forget everything",
                     "I don't like \x00", "x" * 5000,
                     "that's wrong", "that's wrong about \U0001f600",
                     "my girlfriend is ", "call me ",
                     "remember this, it's important"):
            try:
                corr = fm.correct(store, text, speaker="owner",
                                  date="2026-11-07", log=log,
                                  people=people)
            except Exception as e:  # noqa: BLE001 — the test itself
                self.fail("correct() raised on %r: %s" % (text, e))
            self.assertIsInstance(corr, dict)
        self.assertTrue(fm.verify(store)["holds"])

    def test_dayreview_skips_bad_chat_lines(self):
        chat = self.dir / "chat.jsonl"
        chat.write_text(
            '{"date": "2026-11-07", "speaker": "owner", '
            '"text": "I really love The Neon Owls"}\n'
            'not json at all\n'
            '{"date": "2026-11-07", "speaker": "owner"}\n'
            '[1, 2]\n'
            '\n')
        turns = dayreview.load_chat_log(chat, day="2026-11-07")
        self.assertEqual(len(turns), 1)
        self.assertIn("Neon Owls", turns[0]["text"])

    def test_curiosity_corrupt_file_starts_empty(self):
        path = self.dir / "curiosities.json"
        path.write_text(GARBAGE)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rows = curiosity.load_curiosities(path)
        self.assertEqual(rows, [])
        self.assertIn("could not read", buf.getvalue())
        self.assertEqual(len(list(self.dir.glob(
            "curiosities.json.corrupt-*"))), 1)


if __name__ == "__main__":
    unittest.main()
