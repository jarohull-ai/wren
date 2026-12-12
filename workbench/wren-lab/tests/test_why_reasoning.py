"""Why-reasoning tests (V5) — Wren reasons about WHY, on by
default, for reasoning-heavy tasks.

What this proves (with stubbed models — the model itself is
never faked as proof of reasoning):
- the primary prompt for a reasoning-heavy task carries the
  why-frame, and a light-chat prompt does not;
- the critic prompt carries the why-check (symptom vs cause,
  missing why is a finding);
- in a scenario where the what-only answer and the why answer
  DIFFER (a server that keeps crashing), the merged reply
  carries the why analysis, not just the what-only fix.

The generation functions are injected (generate_fn) or the
runner is patched, exactly like tests/test_multimodel.py, so
these run in seconds and prove the PROMPTS and the MERGE —
not that a model file generates text. Live proof against a
real model is a device test, not claimed here.
"""

import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import brain
from tools import runner

FAKE_MODELS = {
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf": 3 * 1024 ** 3,
    "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf": 3 * 1024 ** 3,
    "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf": 2 * 1024 ** 3,
    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": 1 * 1024 ** 3,
}


def make_fake_gguf(path, size_bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"GGUF")
        f.write(struct.pack("<IQQ", 3, 1, 1))
        f.truncate(size_bytes)


def make_models_dir(root, names):
    d = Path(root) / "models"
    for name in names:
        make_fake_gguf(d / name, FAKE_MODELS[name])
    return d


# The scenario where what-only and why DIFFER: a server that
# keeps crashing. What-only says "restart it". Why asks what
# makes it crash (full disk / overheating / bad config) and
# fixes that — restarting alone leaves the cause in place.
CRASH_PROMPT = "The server keeps crashing. What should I do?"
WHAT_ONLY = "Restart the server."
WHY_CRITIQUE = ("WHY: restarting only treats the symptom — the "
                "server will crash again. Find why it crashes "
                "first: check whether the disk is full, whether it "
                "is overheating, and whether the last config change "
                "broke it. Fix the cause, then restart.")


def fake_generate_factory(log=None):
    """Primary prompts get the what-only answer; critique prompts
    get the why analysis. Records every call in `log`."""
    def fake(route, prompt, max_tokens=None, temperature=0.7):
        if log is not None:
            log.append({"model": route["model"], "prompt": prompt,
                        "temperature": temperature})
        if "checking another model's answer" in prompt:
            return {"ok": True, "text": WHY_CRITIQUE,
                    "truncated": False}
        return {"ok": True, "text": WHAT_ONLY, "truncated": False}
    return fake


def _start_check_stub():
    """V32 fingerprint pinning refuses sparse fake brains at
    routing time — the same stub the scheduler, parallel-brains
    and multimodel suites use: a file on disk looks whole, a
    missing file still goes through the real check. File
    validation itself stays proven by test_runner with real
    files."""
    real = runner.check_model_file

    def _fake(path):
        try:
            if Path(path).is_file():
                return None
        except Exception:
            pass
        return real(path)

    patcher = mock.patch.object(runner, "check_model_file",
                                side_effect=_fake)
    patcher.start()
    return patcher


class WhyFrameTestCase(unittest.TestCase):
    def test_why_tasks_are_the_reasoning_heavy_set(self):
        self.assertEqual(brain.WHY_TASKS,
                         {"reason", "design", "engineering",
                          "physics", "math"})

    def test_why_frame_for_reasoning_tasks(self):
        for task in ("reason", "design", "engineering",
                     "physics", "math"):
            frame = brain.why_frame_for(task)
            self.assertIn("work out WHY", frame, task)
            self.assertIn("why each step is needed", frame, task)
            self.assertIn("why it fails", frame, task)

    def test_why_frame_empty_for_light_tasks(self):
        for task in ("chat", "general", "plan", "code", "security",
                     "review", "schematics", "vision", "unknown-task"):
            self.assertEqual(brain.why_frame_for(task), "", task)
            self.assertEqual(brain.apply_why_frame(task, "hello"),
                             "hello", task)

    def test_apply_why_frame_keeps_the_request(self):
        framed = brain.apply_why_frame("reason", CRASH_PROMPT)
        self.assertIn(brain.WHY_FRAME, framed)
        self.assertIn(CRASH_PROMPT, framed)


class WhyCritiqueTestCase(unittest.TestCase):
    def test_critique_prompt_carries_the_why_check(self):
        p = brain.build_critique_prompt(
            "reason", CRASH_PROMPT, WHAT_ONLY)
        self.assertIn("Do not answer the request again", p)
        self.assertIn(CRASH_PROMPT, p)
        self.assertIn(WHAT_ONLY, p)
        # The why section: symptom vs cause, missing why is a finding.
        self.assertIn("check WHY, not just WHAT", p)
        self.assertIn("why each step is needed", p)
        self.assertIn("symptom for a cause", p)
        self.assertIn("without asking why it happened", p)
        self.assertIn("A missing why is a finding", p)

    def test_critique_why_check_applies_to_any_task(self):
        # The critic checks why whatever it is checking — the
        # why section is part of the prompt, not gated on task.
        p = brain.build_critique_prompt("chat", "Hello.", "Hi.")
        self.assertIn("check WHY, not just WHAT", p)


class WhyMultimodelTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf"])
        self._check_patcher = _start_check_stub()

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def test_crashing_server_gets_the_why_answer(self):
        """The what-only answer and the why answer differ here,
        and the merged reply carries the why: the cause is looked
        for and fixed, not just the restart."""
        log = []
        out = brain.generate_multimodel(
            "reason", CRASH_PROMPT, models_dir=self.dir,
            generate_fn=fake_generate_factory(log=log))
        self.assertTrue(out["ok"], out)
        # The primary was asked with the why-frame in front.
        self.assertIn(brain.WHY_FRAME, log[0]["prompt"])
        self.assertIn(CRASH_PROMPT, log[0]["prompt"])
        # The critic was asked with the why-check in its prompt.
        self.assertIn("check WHY, not just WHAT", log[1]["prompt"])
        # The merged reply carries the why analysis, not just
        # the what-only fix.
        self.assertIn(WHAT_ONLY, out["text"])
        self.assertIn("Find why it crashes", out["text"])
        self.assertIn("Fix the cause", out["text"])
        self.assertTrue(out["multimodel"]["critique_found_issues"])
        self.assertTrue(out["multimodel"]["why_reasoning"])

    def test_light_task_multimodel_has_no_why_frame(self):
        """Even when multi-model is forced for a light task, the
        prompts carry no why-frame — light chat is untouched."""
        log = []
        out = brain.generate_multimodel(
            "chat", "Hello there.", models_dir=self.dir,
            generate_fn=fake_generate_factory(log=log))
        self.assertTrue(out["ok"], out)
        for entry in log:
            self.assertNotIn(brain.WHY_FRAME, entry["prompt"])
        self.assertFalse(out["multimodel"]["why_reasoning"])


class WhyGenerateTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
             "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        self._check_patcher = _start_check_stub()
        self.calls = []

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def _fake_runner(self, model_path, user_text, context,
                     output_reserve, temperature=0.7, **kw):
        self.calls.append({"model": str(model_path),
                           "temperature": temperature,
                           "prompt": user_text})
        if "checking another model's answer" in user_text:
            return {"ok": True, "text": WHY_CRITIQUE,
                    "truncated": False}
        return {"ok": True, "text": WHAT_ONLY, "truncated": False}

    def test_heavy_task_via_generate_is_framed_once(self):
        with mock.patch("tools.runner.generate_with_server",
                        side_effect=self._fake_runner):
            out = brain.generate("reason", CRASH_PROMPT,
                                 models_dir=self.dir)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls), 2)
        # Framed exactly once: the primary prompt carries one
        # why-frame, not two stacked copies.
        self.assertEqual(self.calls[0]["prompt"].count(
            brain.WHY_FRAME), 1)
        self.assertIn(CRASH_PROMPT, self.calls[0]["prompt"])
        self.assertIn("Fix the cause", out["text"])
        self.assertTrue(out["multimodel"]["why_reasoning"])

    def test_forced_single_heavy_task_is_still_framed(self):
        """A reasoning-heavy task forced single still reasons
        about why — the frame is not a multi-model feature."""
        with mock.patch("tools.runner.generate_with_server",
                        side_effect=self._fake_runner):
            out = brain.generate("reason", CRASH_PROMPT,
                                 models_dir=self.dir, force_single=True)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls), 1)
        self.assertIn(brain.WHY_FRAME, self.calls[0]["prompt"])
        self.assertTrue(out["multimodel"]["why_reasoning"])

    def test_light_task_via_generate_is_unframed(self):
        with mock.patch("tools.runner.generate_with_server",
                        side_effect=self._fake_runner):
            out = brain.generate("chat", "Hello there.",
                                 models_dir=self.dir)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0]["prompt"], "Hello there.")
        self.assertFalse(out["multimodel"]["why_reasoning"])


if __name__ == "__main__":
    unittest.main()
