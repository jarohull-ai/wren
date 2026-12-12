"""CLI talk-turn wonder wiring (V34).

The V33 repeated-wonder fix was wired into the GUI chat turn but
not into the CLI `talk` command: main.py cmd_talk called
next_curiosity() and printed the wonder without ever calling
mark_asked(), so the same question showed every turn, and the
brain-pick loop was never retired on the CLI path. These tests
prove the CLI turn now does both, exactly like the GUI: a spoken
wonder is marked asked, and a brain that loaded and answered
retires the brain-pick loop before the next wonder is offered.

In-process cmd_talk with a stubbed brain, on a temp tree only —
the live self/ and runs/ are never touched. Invented examples
only. Genderless language throughout.
"""

import contextlib
import io
import json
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
from tools import project_note as projectmod
from tools import soak as soakmod

FAKE_ROUTE = {
    "task": "chat", "slot": "brain", "model": "dolphin-1b",
    "file": "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", "tier": "phone",
    "context": 1536, "output_reserve": 512, "prompt_budget": 1024,
    "on_disk": {"path": "/nonexistent/Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"},
    "fallback_chain": ["dolphin-1b"],
    "status": "routed to dolphin-1b",
}

BRAIN_PICK_ROW = {
    "id": 1,
    "topic": "The owner picks a brain (GGUF size / machine).",
    "question": "What happened with the owner picks a brain "
                "(GGUF size / machine)?",
    "source": "open loop: The owner picks a brain (GGUF size / machine).",
    "status": "open",
    "created": "2026-11-08",
    "cooldown_until": None,
    "answer": None,
    "answer_source": None,
}

OTHER_ROW = {
    "id": 2,
    "topic": "Whether to plant tomatoes this spring.",
    "question": "What happened with whether to plant tomatoes "
                "this spring?",
    "source": "open loop: Whether to plant tomatoes this spring.",
    "status": "open",
    "created": "2026-11-08",
    "cooldown_until": None,
    "answer": None,
    "answer_source": None,
}


def _stub_generate(task, prompt, **kw):
    """The stub brain: a short reply normally; for a curiosity
    phrasing prompt, words built from the facts it was given —
    the way a real brain phrases from topic + spark (V40.7
    Slice 2). The facts ride the prompt's first line, so the
    stub echoes them."""
    marker = "Something you are curious about: "
    prompt = prompt or ""
    if marker in prompt:
        facts = prompt.split(marker, 1)[1].split("\n", 1)[0].strip()
        return {"ok": True, "text": "By the way — %s" % facts}
    return {"ok": True, "text": "A short test reply."}


class CliCuriosityTestCase(unittest.TestCase):
    """cmd_talk marks wonders asked and retires resolved loops."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "tree"
        (self.root / "self").mkdir(parents=True)
        (self.root / "runs").mkdir(parents=True)
        switches = self.root / "self" / "switches.json"
        switches.write_text(json.dumps(
            {"master": True, "tools": True, "security": True,
             "network": False,
             "soak_digest": False}))
        self.mem = self.root / "self" / "memories.json"
        self.cor = self.root / "self" / "corrections.json"
        self.peo = self.root / "self" / "people.json"
        self.imp = self.root / "self" / "importance.json"
        self.cpath = self.root / "self" / "curiosities.json"
        self.mpath = self.root / "self" / "memory.json"
        self.processed = self.root / "runs" / "processed-turns.json"
        self._seed_curiosities()
        self._seed_memory()

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_curiosities(self):
        self.cpath.write_text(json.dumps(
            {"curiosities": [dict(BRAIN_PICK_ROW), dict(OTHER_ROW)]}))

    def _seed_memory(self):
        self.mpath.write_text(json.dumps(
            {"open_loops": [
                "The owner picks a brain (GGUF size / machine).",
                "Whether to plant tomatoes this spring."]}))

    def _rows(self):
        return {r["id"]: r for r in
                json.loads(self.cpath.read_text())["curiosities"]}

    def _loops(self):
        return json.loads(self.mpath.read_text()).get("open_loops", [])

    def _patches(self, route=None, generate=None):
        # The curiosity module reads its own SELF_DIR-based paths,
        # not main.BASE, so all three constants are pointed at the
        # temp tree alongside the memory paths.
        return [
            mock.patch.object(mainmod, "BASE", self.root),
            mock.patch.object(fm, "MEMORIES_PATH", self.mem),
            mock.patch.object(fm, "CORRECTIONS_PATH", self.cor),
            mock.patch.object(fm, "PEOPLE_PATH", self.peo),
            mock.patch.object(fm, "IMPORTANCE_PATH", self.imp),
            mock.patch.object(fm, "MEMORY_JSON_PATH", self.mpath),
            mock.patch.object(dayreview, "PROCESSED_FILE", self.processed),
            mock.patch.object(soakmod, "SWITCHES_FILE",
                              self.root / "self" / "switches.json"),
            mock.patch.object(curiosity, "SELF_DIR", self.root / "self"),
            mock.patch.object(curiosity, "CURIOSITIES_FILE", self.cpath),
            mock.patch.object(curiosity, "MEMORIES_FILE", self.mpath),
            mock.patch.object(brain, "route",
                              return_value=dict(route if route is not None
                                                else FAKE_ROUTE)),
            mock.patch.object(brain, "generate", side_effect=generate)
            if generate is not None else
            mock.patch.object(brain, "generate",
                              side_effect=_stub_generate),
            mock.patch.object(projectmod, "NOTE_PATH",
                              self.root / "self" / "current_project.md"),
        ]

    def _talk(self, text):
        args = mock.Mock()
        args.text = text
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mainmod.cmd_talk(args)
        return rc, buf.getvalue()

    def test_model_answer_retires_brain_pick_and_marks_next_asked(self):
        # Turn 1: a real model answer retires the brain-pick loop
        # BEFORE the next wonder is offered, so the offered wonder
        # is the other one — and it is marked asked on the spot.
        # V40.7 Slice 2: the offer is the BRAIN's words, phrased
        # from the topic + spark — never the fixed
        # "Something I'm curious about" frame.
        patches = self._patches()
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        rc, out = self._talk("Hello there")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Something I'm curious about", out)
        self.assertIn("By the way — Whether to plant tomatoes", out)
        self.assertIn("plant tomatoes", out)
        self.assertNotIn("picks a brain", out)
        rows = self._rows()
        self.assertEqual(rows[1]["status"], "answered")
        self.assertEqual(rows[1]["answer"],
                         "A brain is loaded and answering.")
        self.assertTrue(rows[2].get("asked"))
        self.assertNotIn("picks a brain", " ".join(self._loops()))
        # Turn 2: nothing left to offer — the answered one is gone
        # and the asked one is skipped, so no wonder repeats.
        rc, out = self._talk("Hello again")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("By the way", out)
        self.assertNotIn("picks a brain", out)

    def test_failed_brain_does_not_retire_and_leaves_wonder_unasked(self):
        # A brain that could not answer is not proof the loop is
        # closed: the brain-pick wonder stays open. V40.7 Slice 2:
        # the offer is the brain's words, so a brain that cannot
        # answer offers NOTHING — the wonder is not marked asked,
        # and it waits to be offered again when a brain is loaded
        # (the same rule as the GUI chat turn).
        patches = self._patches(
            generate=RuntimeError("server died"))
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        rc, out = self._talk("Hello there")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Something I'm curious about", out)
        self.assertNotIn("picks a brain", out)
        self.assertIn("The brain could not answer", out)
        rows = self._rows()
        self.assertEqual(rows[1]["status"], "open")
        self.assertFalse(rows[1].get("asked"))
        self.assertIn("picks a brain", " ".join(self._loops()))

    def test_no_brain_no_retirement(self):
        # A rule reply with no brain loaded is not proof either:
        # the loop stays open. V40.7 Slice 2: with no brain
        # there are no words to offer — the wonder is not
        # marked asked, and it waits for a brain (the same
        # rule as the GUI chat turn). The plain no-brain
        # message is the reply instead.
        patches = self._patches(route={"model": None},
                                generate=RuntimeError("no brain loaded"))
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        rc, out = self._talk("Hello there")
        self.assertEqual(rc, 0, out)
        self.assertIn("no brain is loaded, you have to load an LLM", out)
        self.assertNotIn("Something I'm curious about", out)
        rows = self._rows()
        self.assertEqual(rows[1]["status"], "open")
        self.assertFalse(rows[1].get("asked"))
        self.assertIn("picks a brain", " ".join(self._loops()))


if __name__ == "__main__":
    unittest.main()
