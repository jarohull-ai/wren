"""Last-turn questions (Phase 2 fix round, Nov 21, 2026).

"What did I just ask you about?" was answered from stale memory rows
(the chicken-coop reflection rows) instead of the situation model,
which correctly said the sand question — and a plain brain turn never
updated the situation at all, so "what" went stale after any brain
turn. The door answers from the situation record; record_talk_turn
keeps that record current. All against temp trees — never the dev
self/.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import dialogue_state as ds  # noqa: E402
from tools import last_turn as lt  # noqa: E402

SAND = "How many grains of sand are on the beach?"


def _set_situation(base, what, just_happened=""):
    state = ds.load_state(base=base)
    state["situation"]["what"] = what
    state["situation"]["just_happened"] = just_happened
    ds.save_state(state, base=base)


class LastTurnDoorTestCase(unittest.TestCase):
    def test_p307_shape_answers_from_the_situation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _set_situation(base, SAND,
                           "I don't know the exact number.")
            self.assertEqual(
                lt.handle_chat_turn("What did I just ask you about?",
                                    base=base),
                "You just asked: %s" % SAND)

    def test_paraphrases(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _set_situation(base, SAND)
            for turn in (
                    "What did I just ask?",
                    "What did I ask you about?",
                    "What did I ask you last?",
                    "What have I just asked you?",
                    "What was my last question?",
                    "What was the last question?",
                    "What did I just say?",
                    "What was I just asking about?",
                    "Remind me what I just asked",
                    "Please, what did I just ask you about?"):
                self.assertEqual(
                    lt.handle_chat_turn(turn, base=base),
                    "You just asked: %s" % SAND, turn)

    def test_talking_about_answers_from_the_situation(self):
        # D23 (fix round, Nov 21): p4-04 live answered "What were
        # we just talking about?" with the chicken-coop design
        # when the last turn was "What is my name?" — the same
        # stale-rows failure as p3-07, one turn later. The door
        # answers it from the situation record now.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _set_situation(base, "What is my name?")
            for turn in (
                    "What were we just talking about?",
                    "What were we talking about?",
                    "What are we talking about?",
                    "What was I just talking about?",
                    "What was I talking about?"):
                self.assertEqual(
                    lt.handle_chat_turn(turn, base=base),
                    "We were talking about: What is my name?", turn)

    def test_talking_about_topic_object_and_you_fall_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _set_situation(base, SAND)
            for turn in (
                    "What were we talking about the shelter?",
                    "What were you talking about?",
                    "What are we talking about tomorrow?"):
                self.assertIsNone(
                    lt.handle_chat_turn(turn, base=base), turn)

    def test_topic_object_falls_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _set_situation(base, SAND)
            for turn in (
                    "What did I ask you about the shelter?",
                    "What did I ask you about yesterday?",
                    "What did I just ask you about the shelter?",
                    "What is my favourite colour?",
                    "Tell me about the weather."):
                self.assertIsNone(
                    lt.handle_chat_turn(turn, base=base), turn)

    def test_empty_situation_falls_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertIsNone(
                lt.handle_chat_turn("What did I just ask you about?",
                                    base=base))


class RecordTalkTurnTestCase(unittest.TestCase):
    def test_records_a_new_turn(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertTrue(ds.record_talk_turn(
                "Which colour do I like best?", "Green.", base=base))
            sit = ds.situation(base=base)
            self.assertEqual(sit["what"],
                             "Which colour do I like best?")
            self.assertEqual(sit["just_happened"], "Green.")

    def test_skips_a_turn_already_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _set_situation(base, "Look up the capital of France",
                           "Tried research: Paris is the capital.")
            # A do-channel observe line already recorded this turn
            # — the talk reply must not overwrite it.
            self.assertFalse(ds.record_talk_turn(
                "Look up the capital of France",
                "Paris is the capital of France.", base=base))
            sit = ds.situation(base=base)
            self.assertEqual(sit["just_happened"],
                             "Tried research: Paris is the capital.")

    def test_skips_empty_reply_and_empty_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertFalse(ds.record_talk_turn("Hello?", "", base=base))
            self.assertFalse(ds.record_talk_turn("", "Hello.", base=base))
            self.assertEqual(ds.situation(base=base)["what"], "")


class LastTurnChatTurnTestCase(unittest.TestCase):
    """Through the real GUI talk path with a stubbed brain: a brain
    turn records the situation, and the next "what did I just ask"
    is answered from it without a brain call."""

    def test_brain_turn_records_then_door_answers(self):
        from gui import chat as chatmod
        calls = {"chat": 0}

        def fake_generate(task, prompt, **kw):
            if task == "chat":
                calls["chat"] += 1
                return {"ok": True, "text": "Green.",
                        "truncated": False, "continuations_used": 0,
                        "ran_out_of_room": False}
            return {"ok": False, "text": "", "error": "no stub"}

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "self").mkdir()
            # The store lives under self/ (like production) so
            # _tree_base(paths) resolves the base to d — a store
            # directly under d would resolve the base to /tmp.
            paths = {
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
                # chat_turn notes owner activity through this
                # path — without it the live proactive_state.json
                # timestamp moves (test hygiene, Nov 21).
                "proactive_state": str(
                    d / "self" / "proactive_state.json"),
            }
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
                first = chatmod.chat_turn(
                    "Which colour do I like best?", paths)
            self.assertTrue(first["ok"], first)
            self.assertEqual(first["reply"], "Green.")
            self.assertEqual(calls["chat"], 1)
            sit = ds.situation(base=str(d))
            self.assertEqual(sit["what"], "Which colour do I like best?")
            self.assertEqual(sit["just_happened"], "Green.")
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
                second = chatmod.chat_turn(
                    "What did I just ask you about?", paths)
            self.assertTrue(second["ok"], second)
            self.assertEqual(
                second["reply"],
                "You just asked: Which colour do I like best?")
            # The door answered — the brain was never called again.
            self.assertEqual(calls["chat"], 1)
            self.assertIsNone(second["model"])

    def test_talking_about_answered_from_record_no_second_brain_call(self):
        # Phase 3 (U3): "What were we just talking about?" after a
        # brain turn is answered from the situation record — the
        # brain is never called again.
        from gui import chat as chatmod
        calls = {"chat": 0}

        def fake_generate(task, prompt, **kw):
            if task == "chat":
                calls["chat"] += 1
                return {"ok": True, "text": "Green.",
                        "truncated": False, "continuations_used": 0,
                        "ran_out_of_room": False}
            return {"ok": False, "text": "", "error": "no stub"}

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "self").mkdir()
            paths = {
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
                "proactive_state": str(
                    d / "self" / "proactive_state.json"),
            }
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
                first = chatmod.chat_turn(
                    "Which colour do I like best?", paths)
            self.assertTrue(first["ok"], first)
            self.assertEqual(first["reply"], "Green.")
            self.assertEqual(calls["chat"], 1)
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
                second = chatmod.chat_turn(
                    "What were we just talking about?", paths)
            self.assertTrue(second["ok"], second)
            self.assertEqual(
                second["reply"],
                "We were talking about: Which colour do I like best?")
            # The door answered — the brain was never called again.
            self.assertEqual(calls["chat"], 1)
            self.assertIsNone(second["model"])


class LastTurnCliTestCase(unittest.TestCase):
    def test_cli_talk_turn_records_the_plain_text(self):
        # D21 (found live in the E5 run, Nov 21): the CLI's
        # record_talk_turn call did " ".join(a.text or []) — but
        # the talk parser takes ONE "text" argument, a plain
        # string, so join() spaced its characters and the
        # situation's "what" became "W h a t d i d I ..." — which
        # the door then echoed back spaced. The GUI passes the
        # raw string and was never affected. A string a.text
        # (the real CLI shape) must record as-is.
        import contextlib
        import io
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
                mock.patch.object(
                    brain, "generate",
                    lambda task, prompt, **kw: {
                        "ok": True, "text": "Green.",
                        "truncated": False, "continuations_used": 0,
                        "ran_out_of_room": False}),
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
            args.text = "Which colour do I like best?"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mainmod.cmd_talk(args)
            self.assertEqual(rc, 0, buf.getvalue())
            sit = ds.situation(base=str(root))
            self.assertEqual(sit["what"],
                             "Which colour do I like best?")
            self.assertNotIn("W h a t", sit["what"])


if __name__ == "__main__":
    unittest.main()
