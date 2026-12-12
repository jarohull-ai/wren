"""Missing-file door (p4-02 fix, Nov 22, 2026).

"Read the file called notes.txt" was answered "The file called
notes.txt is empty" though notes.txt does not exist — the 1B
decide brain picked "reply" and the brain invented an answer
for a file it never saw. The door answers a read of a named
file that is not there, plainly, before the brain ever sees the
turn. All against temp trees — never the dev self/.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import missing_file as mf  # noqa: E402

MISSING = "There is no file called notes.txt."


def _make_tree(tmp):
    """A temp tree shaped like the real one: self/ + the file
    roots (workbench/projects/runs). Returns the root."""
    root = Path(tmp)
    (root / "self").mkdir()
    for sub in ("workbench", "projects", "runs"):
        (root / sub).mkdir()
    return root


class ExtractNameTestCase(unittest.TestCase):
    def test_p402_shape(self):
        self.assertEqual(
            mf.extract_file_read_name("Read the file called notes.txt"),
            "notes.txt")

    def test_phrasings(self):
        for turn, want in (
                ("read notes.txt", "notes.txt"),
                ("open notes.txt", "notes.txt"),
                ("open the file called notes.txt", "notes.txt"),
                ("read the file named notes.txt", "notes.txt"),
                ("what's in notes.txt?", "notes.txt"),
                ("what is in the file called notes.txt",
                 "notes.txt"),
                ("show me the file called notes.txt", "notes.txt"),
                ("show me notes.txt", "notes.txt"),
                ("what does notes.txt say?", "notes.txt"),
                ("contents of notes.txt", "notes.txt"),
                ("contents of the file called notes.txt", "notes.txt"),
                ("please read the file called notes.txt", "notes.txt"),
                ("can you read the file called notes.txt?",
                 "notes.txt"),
                ('read the file called "notes.txt"', "notes.txt"),
                ("read the file called my notes.txt", "my notes.txt"),
                # Trailing words after the name do not swallow it.
                ("read the file called notes.txt and tell me "
                 "what's in it", "notes.txt"),
                # A bare name counts when the turn says "file
                # called" — even with no extension.
                ("read the file called report", "report"),
                # A path counts too.
                ("read the file called projects/notes.txt",
                 "projects/notes.txt")):
            self.assertEqual(mf.extract_file_read_name(turn), want,
                             turn)

    def test_non_file_turns_extract_nothing(self):
        for turn in (
                "what's in the box?",
                "read my notes",
                "open Chrome",
                "read the file",
                "what's in the fridge?",
                "tell me about the weather",
                "what is my favourite colour?",
                "write a note to notes.txt",
                "delete notes.txt",
                "move notes.txt to the archive folder",
                "read the news",
                "what does the weather file say?",
                "what's in store?",
                "read the v2.0 notes",
                ""):
            self.assertIsNone(mf.extract_file_read_name(turn), turn)


class MissingFileDoorTestCase(unittest.TestCase):
    def test_missing_file_answers_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            for turn in (
                    "Read the file called notes.txt",
                    "read notes.txt",
                    "open notes.txt",
                    "what's in notes.txt?",
                    "what does notes.txt say?",
                    "contents of notes.txt",
                    "read the file named notes.txt",
                    "read the file called report"):
                want = ("There is no file called report."
                        if "report" in turn else MISSING)
                self.assertEqual(
                    mf.handle_chat_turn(turn, base=root), want, turn)

    def test_file_present_does_not_fire(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            (root / "projects" / "shopping.txt").write_text(
                "milk, bread\n", encoding="utf-8")
            (root / "workbench" / "draft.md").write_text(
                "# draft\n", encoding="utf-8")
            for turn in (
                    "Read the file called shopping.txt",
                    "read shopping.txt",
                    "open shopping.txt",
                    "what's in shopping.txt?",
                    "what does draft.md say?",
                    # A bare stem finds its file.
                    "read the file called shopping",
                    "read the file called draft"):
                self.assertIsNone(
                    mf.handle_chat_turn(turn, base=root), turn)

    def test_several_matches_asks_which_one(self):
        # Two files with the same name: the door asks which
        # one — it never says "no file" for a file that is
        # there, and never silently picks one. (Dec 4, 2026:
        # the read path has no file action that asks — the
        # brain's file tool takes a path, it cannot pick from
        # a list — so the door owns the ask for reads. The
        # owner answers with the full path; the next turn
        # reads it.)
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            (root / "projects" / "notes.txt").write_text(
                "project notes\n", encoding="utf-8")
            (root / "workbench" / "notes.txt").write_text(
                "bench notes\n", encoding="utf-8")
            asked = mf.handle_chat_turn(
                "Read the file called notes.txt", base=root)
            self.assertIsNotNone(asked)
            self.assertIn("which one", asked)
            self.assertIn("projects", asked)
            self.assertIn("workbench", asked)
            self.assertNotIn("no file called", asked)

    def test_denied_path_does_not_fire(self):
        # Wren's own code: the file action refuses it in its own
        # words — the door must not claim it does not exist.
        # Absolute paths under the temp tree, so the verdict
        # never depends on the test runner's working directory.
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            for turn in (
                    "read the file called %s/tools/runner.py" % root,
                    "read the file called %s/gui/chat.py" % root,
                    "read the file called /etc/passwd"):
                self.assertIsNone(
                    mf.handle_chat_turn(turn, base=root), turn)


class MissingFileGuiTestCase(unittest.TestCase):
    """Through the real GUI talk path with a stubbed brain: a
    missing-file read is answered by the door, and the brain is
    never called."""

    def _paths(self, d):
        return {
            "store": str(d / "self" / "memories.json"),
            "corrections": str(d / "self" / "corrections.json"),
            "people": str(d / "self" / "people.json"),
            "profile": str(d / "self" / "profile.json"),
            "switches": str(d / "switches.json"),
            "soak_state": str(d / "soak-state.json"),
            "chat_log": str(d / "chat.jsonl"),
            "last_cited": str(d / "last_cited.json"),
            "curiosities": str(d / "curiosities.json"),
            "processed": str(d / "processed.json"),
            # chat_turn notes owner activity through this path —
            # without it the live proactive_state.json timestamp
            # moves (test hygiene, Nov 21).
            "proactive_state": str(
                d / "self" / "proactive_state.json"),
        }

    def test_missing_file_answered_without_a_brain_call(self):
        from gui import chat as chatmod
        calls = {"chat": 0}

        def fake_generate(task, prompt, **kw):
            if task == "chat":
                calls["chat"] += 1
                return {"ok": True, "text": "The file is empty.",
                        "truncated": False, "continuations_used": 0,
                        "ran_out_of_room": False}
            return {"ok": False, "text": "", "error": "no stub"}

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "self").mkdir()
            for sub in ("workbench", "projects", "runs"):
                (d / sub).mkdir()
            paths = self._paths(d)
            with mock.patch.object(
                    chatmod.brain, "route",
                    lambda task, **kw: {
                        "model": "dolphin-1b", "tier": "phone",
                        "context": 1536, "output_reserve": 512}), \
                    mock.patch.object(chatmod.brain, "generate",
                                      fake_generate), \
                    mock.patch("tools.do_channel.decide",
                               lambda *a, **k: None), \
                    mock.patch.object(
                        chatmod.projectmod, "NOTE_PATH",
                        d / "current_project.md"):
                reply = chatmod.chat_turn(
                    "Read the file called notes.txt", paths)
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(reply["reply"], MISSING)
            # The door answered — the brain was never called, so
            # it could not invent "the file is empty".
            self.assertEqual(calls["chat"], 0)
            self.assertIsNone(reply["model"])

    def test_present_file_falls_through_to_the_brain(self):
        from gui import chat as chatmod
        calls = {"chat": 0}

        def fake_generate(task, prompt, **kw):
            if task == "chat":
                calls["chat"] += 1
                return {"ok": True, "text": "milk, bread",
                        "truncated": False, "continuations_used": 0,
                        "ran_out_of_room": False}
            return {"ok": False, "text": "", "error": "no stub"}

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "self").mkdir()
            for sub in ("workbench", "projects", "runs"):
                (d / sub).mkdir()
            (d / "projects" / "shopping.txt").write_text(
                "milk, bread\n", encoding="utf-8")
            paths = self._paths(d)
            with mock.patch.object(
                    chatmod.brain, "route",
                    lambda task, **kw: {
                        "model": "dolphin-1b", "tier": "phone",
                        "context": 1536, "output_reserve": 512}), \
                    mock.patch.object(chatmod.brain, "generate",
                                      fake_generate), \
                    mock.patch("tools.do_channel.decide",
                               lambda *a, **k: None), \
                    mock.patch.object(
                        chatmod.projectmod, "NOTE_PATH",
                        d / "current_project.md"):
                reply = chatmod.chat_turn(
                    "Read the file called shopping.txt", paths)
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(reply["reply"], "milk, bread")
            self.assertEqual(calls["chat"], 1)


class MissingFileCliTestCase(unittest.TestCase):
    """Through the real CLI talk path: a missing-file read is
    answered by the door and printed, exit 0."""

    def test_cli_missing_file(self):
        import main as mainmod
        from tools import brain
        from tools import dayreview
        from tools import forever_memory as fm
        from tools import proactive_state as pstate
        from tools import project_note as projectmod
        from tools import soak as soakmod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "tree"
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
            calls = {"chat": 0}

            def fake_generate(task, prompt, **kw):
                if task == "chat":
                    calls["chat"] += 1
                return {"ok": True, "text": "The file is empty.",
                        "truncated": False, "continuations_used": 0,
                        "ran_out_of_room": False}

            patches = [
                mock.patch.object(mainmod, "BASE", root),
                mock.patch.object(fm, "MEMORIES_PATH", mem),
                mock.patch.object(fm, "CORRECTIONS_PATH", cor),
                mock.patch.object(fm, "PEOPLE_PATH", peo),
                mock.patch.object(fm, "IMPORTANCE_PATH", imp),
                mock.patch.object(fm, "MEMORY_JSON_PATH",
                                  root / "self" / "memory.json"),
                mock.patch.object(dayreview, "PROCESSED_FILE",
                                  root / "runs" / "processed-turns.json"),
                mock.patch.object(soakmod, "SWITCHES_FILE", switches),
                # cmd_talk notes owner activity through
                # proactive_state's module-level file, not BASE —
                # point it at tmp or the live timestamp moves.
                mock.patch.object(
                    pstate, "STATE_FILE",
                    root / "self" / "proactive_state.json"),
                mock.patch.object(
                    brain, "route",
                    lambda task, **kw: {
                        "model": "dolphin-1b", "tier": "phone",
                        "context": 1536, "output_reserve": 512}),
                mock.patch.object(brain, "generate", fake_generate),
                mock.patch("tools.do_channel.decide",
                           lambda *a, **k: None),
                mock.patch.object(
                    projectmod, "NOTE_PATH",
                    root / "self" / "current_project.md"),
            ]
            for p in patches:
                p.start()
            self.addCleanup(lambda: [p.stop() for p in patches])
            args = mock.Mock()
            args.text = "Read the file called notes.txt"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mainmod.cmd_talk(args)
            self.assertEqual(rc, 0, buf.getvalue())
            self.assertIn(MISSING, buf.getvalue())
            self.assertEqual(calls["chat"], 0)


if __name__ == "__main__":
    unittest.main()
