"""Step-by-step reasoning tests (Stage 3 S3-6b) — Wren thinks
things through step by step, checks the reasoning, and says
plainly when it cannot work something out.

What this proves (with stubbed models — the model itself is
never faked as proof of reasoning):
- decomposition produces an explicit step list the rest of
  the path works through, visible in the record;
- a deliberately flawed step is caught by the checker, per
  step, and corrected;
- a failed check produces plain abstention ("I can't work
  this out"), never a made-up answer;
- a passed check with corrections merges them into the reply;
- the reasoner slot is swappable: a stub reasoning model can
  be slotted in and is actually used for the steps;
- the path runs on Dolphin today (the route resolves to the
  Dolphin model key — no model is loaded in any test);
- no model is fetched by the build (no download path exists
  in the new code).

The generation functions are injected (generate_fn), exactly
like tests/test_multimodel.py and tests/test_why_reasoning.py,
so these run in seconds and prove the PATH — the prompts, the
step record, the check, the merge, the abstention. Live proof
against a real model is a device test, not claimed here.
"""

import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import brain
from tools import runner
from tools import reasoning

FAKE_MODELS = {
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf": 3 * 1024 ** 3,
    "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf": 3 * 1024 ** 3,
    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": 1 * 1024 ** 3,
    "DeepSeek-R1-Distill-Qwen-14B-abliterated-Q4_K_M.gguf": 5 * 1024 ** 3,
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


CRASH_PROMPT = "The server keeps crashing. What should I do?"
DECOMPOSE_STEPS = ("1. Find why it crashes.\n"
                   "2. Check the numbers.\n"
                   "3. Fix the cause and restart.")


def make_stub(scenario="pass_clean", log=None):
    """A stub generation function dispatching on the prompt
    kind, so each stage of the path is driven separately:
    decompose, step work, synthesis, step-check. `log`
    records every call (model, kind, prompt). Scenarios:
    - pass_clean: the critic finds nothing.
    - pass_with_note: the critic passes with a note to merge.
    - flaw_step2_then_pass: step 2 is deliberately wrong
      ("2 + 2 = 5"); the first check catches it, the rework
      fixes it, the re-check passes.
    - always_fail: the check always fails.
    - critic_error: the critic pass itself errors.
    - step_fail: every step generation fails.
    - no_steps: the decompose reply lists no steps.
    """
    state = {"critic_calls": 0}

    def fake(route, prompt, max_tokens=None, temperature=0.7):
        kind = "other"
        if "Break this task into numbered steps" in prompt:
            kind = "decompose"
        elif "Reasoning step " in prompt and " of " in prompt:
            kind = "step"
        elif "Answer the original request using only the worked steps" in prompt:
            kind = "synthesis"
        elif "The reasoning, step by step" in prompt:
            kind = "critique"
        if log is not None:
            log.append({"model": route["model"], "kind": kind,
                        "prompt": prompt, "temperature": temperature})
        if kind == "decompose":
            if scenario == "no_steps":
                return {"ok": True, "text": "Just think about it.",
                        "truncated": False}
            return {"ok": True, "text": DECOMPOSE_STEPS,
                    "truncated": False}
        if kind == "step":
            if scenario == "step_fail":
                return {"ok": False, "error": "step model failed."}
            if "Reasoning step 2" in prompt:
                if "found this wrong" in prompt:
                    return {"ok": True,
                            "text": "Step 2 worked: 2 + 2 = 4.",
                            "truncated": False}
                if scenario == "flaw_step2_then_pass":
                    return {"ok": True,
                            "text": "Step 2 worked: 2 + 2 = 5.",
                            "truncated": False}
                return {"ok": True,
                        "text": "Step 2 worked: 2 + 2 = 4.",
                        "truncated": False}
            if "Reasoning step 1" in prompt:
                return {"ok": True,
                        "text": "Step 1 worked: check the disk, "
                                "the heat, and the last config change.",
                        "truncated": False}
            return {"ok": True,
                    "text": "Step 3 worked: fix the cause, then "
                            "restart.",
                    "truncated": False}
        if kind == "synthesis":
            worked = prompt.split("Worked steps:\n", 1)[-1]
            return {"ok": True,
                    "text": "ANSWER-BUILT-FROM-STEPS:\n" + worked,
                    "truncated": False}
        if kind == "critique":
            state["critic_calls"] += 1
            if scenario == "critic_error":
                return {"ok": False, "error": "critic down."}
            if scenario == "always_fail":
                return {"ok": True,
                        "text": "Step 1: FLAWED — the cause was "
                                "never looked for.\nVERDICT: FAIL",
                        "truncated": False}
            if scenario == "flaw_step2_then_pass":
                if state["critic_calls"] == 1:
                    return {"ok": True,
                            "text": "Step 1: OK\nStep 2: FLAWED — "
                                    "2 + 2 is 4, not 5.\n"
                                    "Step 3: OK\nVERDICT: FAIL",
                            "truncated": False}
                return {"ok": True,
                        "text": "Step 1: OK\nStep 2: OK\n"
                                "Step 3: OK\nVERDICT: PASS",
                        "truncated": False}
            if scenario == "pass_with_note":
                return {"ok": True,
                        "text": "Step 1: OK\nStep 2: OK — note the "
                                "units are metres.\nStep 3: OK\n"
                                "VERDICT: PASS",
                        "truncated": False}
            if "NOT WORKED" in prompt:
                return {"ok": True,
                        "text": "Step 1: FLAWED — no reasoning was "
                                "produced for this step.\n"
                                "VERDICT: FAIL",
                        "truncated": False}
            return {"ok": True,
                    "text": "NO CORRECTIONS — the reasoning looks "
                            "right.",
                    "truncated": False}
        return {"ok": True, "text": "stub reply.", "truncated": False}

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


class DecomposeTestCase(unittest.TestCase):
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

    def test_decompose_produces_an_explicit_step_list(self):
        dec = reasoning.decompose(
            "reason", CRASH_PROMPT,
            generate_fn=make_stub(), models_dir=self.dir)
        self.assertEqual(dec["decomposed_by"], "model")
        self.assertEqual(dec["steps"],
                         ["Find why it crashes.",
                          "Check the numbers.",
                          "Fix the cause and restart."])

    def test_decompose_fallback_is_marked_as_fallback(self):
        dec = reasoning.decompose(
            "reason", CRASH_PROMPT,
            generate_fn=make_stub("no_steps"), models_dir=self.dir)
        self.assertEqual(dec["decomposed_by"], "fallback")
        self.assertEqual(len(dec["steps"]), 1)
        self.assertIn(CRASH_PROMPT, dec["steps"][0])

    def test_parse_steps_ignores_prose(self):
        self.assertEqual(
            reasoning._parse_steps(
                "Here is my thinking:\n1. First thing.\n"
                "Some prose in between.\n2) Second thing.\n"
                "Step 3: Third thing.\n"),
            ["First thing.", "Second thing.", "Third thing."])
        self.assertEqual(reasoning._parse_steps("No steps here."),
                         [])


class StepCritiqueTestCase(unittest.TestCase):
    def test_critique_prompt_lists_each_step_with_its_work(self):
        prompt = reasoning.build_step_critique_prompt(
            "reason", CRASH_PROMPT,
            ["Find why it crashes.", "Check the numbers."],
            [{"ok": True, "text": "Checked the disk."},
             {"ok": True, "text": "2 + 2 = 4."}],
            "Fix the cause.")
        self.assertIn("checking another model's answer", prompt)
        self.assertIn("Step 1: Find why it crashes.", prompt)
        self.assertIn("Checked the disk.", prompt)
        self.assertIn("Step 2: Check the numbers.", prompt)
        self.assertIn("2 + 2 = 4.", prompt)
        self.assertIn("Fix the cause.", prompt)
        self.assertIn("Step 2: FLAWED", prompt)
        self.assertIn("VERDICT: PASS", prompt)
        self.assertIn("VERDICT: FAIL", prompt)
        # The why-check is per step, not just on the answer.
        self.assertIn("why behind it", prompt)
        self.assertIn("symptom for a cause", prompt)

    def test_critique_prompt_marks_an_unworked_step_a_flaw(self):
        prompt = reasoning.build_step_critique_prompt(
            "reason", CRASH_PROMPT, ["Only step."],
            [{"ok": False, "error": "step model failed."}],
            "No answer.")
        self.assertIn("NOT WORKED", prompt)

    def test_parse_step_check_verdicts(self):
        self.assertEqual(
            reasoning.parse_step_check(
                "Step 1: OK\nStep 2: OK\nVERDICT: PASS")["verdict"],
            "pass")
        failed = reasoning.parse_step_check(
            "Step 1: OK\nStep 2: FLAWED — wrong.\nVERDICT: FAIL")
        self.assertEqual(failed["verdict"], "fail")
        self.assertEqual(failed["failed_steps"], [2])
        # A flawed step fails the check even beside a PASS line.
        self.assertEqual(
            reasoning.parse_step_check(
                "Step 1: FLAWED — wrong.\nVERDICT: PASS")["verdict"],
            "fail")
        self.assertEqual(
            reasoning.parse_step_check(
                "NO CORRECTIONS — the reasoning looks right.")
            ["verdict"], "pass")
        # No verdict, no per-step lines, no no-corrections line:
        # unverified, not a pass.
        self.assertEqual(
            reasoning.parse_step_check("Looks fine to me.")
            ["verdict"], "unknown")
        self.assertEqual(
            reasoning.parse_step_check("")["verdict"], "unknown")


class ReasonPathTestCase(unittest.TestCase):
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

    def test_full_path_passes_and_records_the_steps(self):
        log = []
        out = reasoning.reason(
            "reason", CRASH_PROMPT, models_dir=self.dir,
            generate_fn=make_stub("pass_clean", log=log))
        self.assertTrue(out["ok"], out)
        self.assertFalse(out["abstained"])
        # The step list is in the record, and each step was
        # actually worked in turn (one generation per step).
        self.assertEqual(len(out["steps"]), 3)
        kinds = [e["kind"] for e in log]
        self.assertEqual(kinds.count("decompose"), 1)
        self.assertEqual(kinds.count("step"), 3)
        self.assertEqual(kinds.count("synthesis"), 1)
        self.assertEqual(kinds.count("critique"), 1)
        # The worked steps are in the answer, not hidden.
        self.assertIn("ANSWER-BUILT-FROM-STEPS", out["text"])
        self.assertIn("check the disk", out["text"])
        self.assertIn("Checked by", out["text"])
        self.assertEqual(out["reasoner_model"], "dolphin-8b")
        self.assertEqual(out["decomposed_by"], "model")
        self.assertFalse(out["corrections_applied"])

    def test_flawed_step_is_caught_and_corrected(self):
        out = reasoning.reason(
            "reason", CRASH_PROMPT, models_dir=self.dir,
            generate_fn=make_stub("flaw_step2_then_pass"))
        self.assertTrue(out["ok"], out)
        self.assertFalse(out["abstained"])
        # The first check caught step 2; the correction round
        # re-worked it and the re-check passed.
        self.assertEqual(out["correction_rounds"], 1)
        self.assertTrue(out["corrections_applied"])
        self.assertEqual(out["check"]["failed_steps"], [])
        self.assertEqual(out["check"]["verdict"], "pass")
        # The corrected step is in the answer; the flawed one
        # ("2 + 2 = 5") is not presented as the answer.
        self.assertIn("2 + 2 = 4", out["text"])
        self.assertNotIn("2 + 2 = 5", out["text"])

    def test_failed_check_abstains_plainly_never_a_made_up_answer(self):
        out = reasoning.reason(
            "reason", CRASH_PROMPT, models_dir=self.dir,
            generate_fn=make_stub("always_fail"))
        self.assertFalse(out["ok"])
        self.assertTrue(out["abstained"])
        self.assertIn("I can't work this out", out["text"])
        # No part of the would-be answer is smuggled out.
        self.assertNotIn("ANSWER-BUILT-FROM-STEPS", out["text"])
        self.assertNotIn("check the disk", out["text"])

    def test_passed_check_with_corrections_merges_them(self):
        out = reasoning.reason(
            "reason", CRASH_PROMPT, models_dir=self.dir,
            generate_fn=make_stub("pass_with_note"))
        self.assertTrue(out["ok"], out)
        self.assertFalse(out["abstained"])
        self.assertIn("ANSWER-BUILT-FROM-STEPS", out["text"])
        # The critic's note is merged into the reply.
        self.assertIn("units are metres", out["text"])
        self.assertTrue(out["critique_found_issues"])

    def test_step_failure_abstains_instead_of_guessing(self):
        out = reasoning.reason(
            "reason", CRASH_PROMPT, models_dir=self.dir,
            generate_fn=make_stub("step_fail"))
        self.assertFalse(out["ok"])
        self.assertTrue(out["abstained"])
        self.assertIn("I can't work this out", out["text"])
        self.assertNotIn("ANSWER-BUILT-FROM-STEPS", out["text"])

    def test_critic_failure_abstains_instead_of_unchecked_answer(self):
        out = reasoning.reason(
            "reason", CRASH_PROMPT, models_dir=self.dir,
            generate_fn=make_stub("critic_error"))
        self.assertFalse(out["ok"])
        self.assertTrue(out["abstained"])
        self.assertIn("I can't work this out", out["text"])
        self.assertNotIn("ANSWER-BUILT-FROM-STEPS", out["text"])

    def test_decompose_fallback_still_completes(self):
        out = reasoning.reason(
            "reason", CRASH_PROMPT, models_dir=self.dir,
            generate_fn=make_stub("no_steps"))
        # The fallback step is worked and checked like any other.
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["decomposed_by"], "fallback")
        self.assertEqual(len(out["steps"]), 1)


class ReasonerSlotTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._check_patcher = _start_check_stub()

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def test_path_runs_on_dolphin_today(self):
        """The reasoner slot resolves to the Dolphin model key
        when the 8B is on disk — no model is loaded, the route
        is only read. The models dir is a fake one (the real
        8B was deleted in Bunny's Nov 18 cleanup and is
        download-only now, so the test must not depend on the
        real disk having it)."""
        d = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf"])
        today = reasoning.reasoner_model_today(d)
        self.assertEqual(today["model"], "dolphin-8b")
        self.assertEqual(today["slot"], "reasoner")
        self.assertEqual(brain.route("reason", d)["model"], "dolphin-8b")
        self.assertTrue(reasoning.is_reasoning_task("reason"))
        self.assertFalse(reasoning.is_reasoning_task("chat"))

    def test_no_reasoner_model_on_disk_reports_plainly(self):
        """With no R1 and no 8B on disk (the state since the
        Nov 18 cleanup), the slot reports plainly that no brain
        is loaded for it — never a made-up model, never a crash.
        The caller must use rule tools and say so."""
        d = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        today = reasoning.reasoner_model_today(d)
        self.assertIsNone(today["model"])
        self.assertEqual(today["slot"], "reasoner")
        self.assertIn("NO BRAIN LOADED", today["status"])
        self.assertIsNone(brain.route("reason", d)["model"])

    def test_reasoner_slot_is_swappable(self):
        """A stub reasoning model slotted into the reasoner
        role is actually used for the steps — the slot takes
        a model key, and the choice is the key, not the code."""
        d = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
             "DeepSeek-R1-Distill-Qwen-14B-abliterated-Q4_K_M.gguf"])
        resolved = reasoning.resolve_reasoner_route(
            d, model_key="r1-14b-abliterated")
        self.assertTrue(resolved["ok"], resolved)
        self.assertEqual(resolved["route"]["model"],
                         "r1-14b-abliterated")
        log = []
        out = reasoning.reason(
            "reason", CRASH_PROMPT, models_dir=d,
            generate_fn=make_stub("pass_clean", log=log),
            reasoner_model="r1-14b-abliterated")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["reasoner_model"], "r1-14b-abliterated")
        step_models = {e["model"] for e in log
                       if e["kind"] in ("decompose", "step", "synthesis")}
        self.assertEqual(step_models, {"r1-14b-abliterated"})

    def test_unknown_reasoner_key_is_refused_plainly(self):
        d = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"])
        resolved = reasoning.resolve_reasoner_route(
            d, model_key="not-a-model")
        self.assertFalse(resolved["ok"])
        self.assertIn("not a reasoner-slot model", resolved["error"])

    def test_reasoner_model_not_on_disk_is_refused_not_fetched(self):
        d = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"])
        resolved = reasoning.resolve_reasoner_route(
            d, model_key="r1-14b-abliterated")
        self.assertFalse(resolved["ok"])
        self.assertIn("not on disk", resolved["error"])
        out = reasoning.reason(
            "reason", CRASH_PROMPT, models_dir=d,
            generate_fn=make_stub(),
            reasoner_model="r1-14b-abliterated")
        self.assertFalse(out["ok"])
        self.assertFalse(out["abstained"])
        self.assertIn("not on disk", out["error"])

    def test_no_model_is_downloaded_by_the_build(self):
        """The new code has no download path at all: no
        network fetch, no installer, no file fetcher."""
        source = (Path(reasoning.__file__).read_text())
        for forbidden in ("urlopen", "urllib", "requests.get",
                          "hf_hub_download", "slot_download",
                          "subprocess", "http://", "https://"):
            self.assertNotIn(forbidden, source, forbidden)
        # The candidate is named, never fetched: the word
        # "download" only appears in "NOT downloaded" /
        # "not downloaded" comments, never as an action.
        self.assertNotIn("download(", source)


class GenerateWiringTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
             "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        self._check_patcher = _start_check_stub()

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def test_generate_reasoning_flag_uses_the_reasoning_path(self):
        out = brain.generate(
            "reason", CRASH_PROMPT, models_dir=self.dir,
            reasoning=True, generate_fn=make_stub("pass_clean"))
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["reasoning"])
        self.assertEqual(len(out["steps"]), 3)
        self.assertEqual(out["reasoner_model"], "dolphin-8b")
        self.assertEqual(out["multimodel"]["mode"], "reasoning")

    def test_generate_reasoning_flag_ignored_for_light_tasks(self):
        """Ordinary chat is untouched: the flag does nothing
        for a light task, which runs the normal single path."""
        from unittest import mock

        calls = []

        def _fake_runner(model_path, user_text, context,
                         output_reserve, temperature=0.7, **kw):
            calls.append(user_text)
            return {"ok": True, "text": "Hi there.",
                    "truncated": False}

        with mock.patch("tools.runner.generate_with_server",
                        side_effect=_fake_runner):
            out = brain.generate("chat", "Hello there.",
                                 models_dir=self.dir, reasoning=True)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["text"], "Hi there.")
        self.assertEqual(len(calls), 1)
        self.assertNotIn("reasoning", out)


class ThinkTickWiringTestCase(unittest.TestCase):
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

    def test_think_tick_can_use_the_reasoning_path(self):
        """The think tick's generation function accepts a
        reasoning-heavy task and runs it through the
        step-by-step path; the thought is the reasoned text."""
        from tools import two_model as twomod

        status = {"mode": "together",
                  "thinker": "qwen-coder-7b-abliterated"}
        switches = {"two_model": True, "parallel_respond": True}
        thought = {"text": "Why does the server keep crashing?",
                   "topic": "server"}
        out, info = twomod.route_and_generate_thought(
            thought, status, switches,
            generate_fn=make_stub("pass_clean"),
            models_dir=self.dir, reasoning_task="reason")
        self.assertTrue(info["generated"])
        self.assertIn("ANSWER-BUILT-FROM-STEPS", out["text"])
        self.assertTrue(info["reasoning"]["ok"])
        self.assertEqual(info["reasoning"]["reasoner_model"],
                         "qwen-coder-7b-abliterated")

    def test_think_tick_reasoning_abstention_keeps_picked_thought(self):
        """A failed reasoning check on the think tick keeps
        the picked thought exactly as worded — never an
        empty slot, never a made-up answer."""
        from tools import two_model as twomod

        status = {"mode": "together",
                  "thinker": "qwen-coder-7b-abliterated"}
        switches = {"two_model": True, "parallel_respond": True}
        thought = {"text": "Why does the server keep crashing?",
                   "topic": "server"}
        out, info = twomod.route_and_generate_thought(
            thought, status, switches,
            generate_fn=make_stub("always_fail"),
            models_dir=self.dir, reasoning_task="reason")
        self.assertFalse(info["generated"])
        self.assertEqual(out["text"],
                         "Why does the server keep crashing?")
        self.assertEqual(out["generated_on"], "main")
        self.assertTrue(info["reasoning"]["abstained"])


if __name__ == "__main__":
    unittest.main()
