"""All-slots scheduler — the decider that plans jobs across
the three brains plus the specialists on purpose (Bunny,
Nov 13 ~18:58 CST).

What is proven here, with fakes and tiny models only:
- the plan gates (master / two-model switch /
  capability switches / per-job RAM gate / physical-core
  gate) decide together vs sequential, with the plain reason;
- waves never hold more than three language models at once,
  and a tune/picture job always runs on its own step, never
  in a language-model wave;
- jobs genuinely OVERLAP in time when the plan is together
  (timed mocked brains: three 0.4s jobs finish in ~0.4s
  together, ~1.2s one at a time) — and the concurrency cap
  is measured, never claimed (a counting hook watches the
  peak concurrent generations);
- one brain failing to load hands its jobs to Brain 1, and a
  missing specialist model fails that job plainly while the
  rest still run;
- master OFF refuses the run, and nothing
  generates at all.

No real model is ever loaded here: picks live in a tmp
tree's self/model_picks.json, the models are tiny fake GGUF
files, and generations run through hooks. Live proof of
three big models overlapping on a strong machine — and the
sequential fallback on her T430 — is device-gated. Tests
never write state into the tree's real self/.
"""

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from test_model_picker import (BRAIN_1B, BRAIN_3B, BRAIN_8B,
                               CODER_FILE, VISION_FILE,
                               make_fake_gguf, make_models_dir)
from tools import model_picker, scheduler
from tools import runner

REASONER_FILE = "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf"
CYBER_FILE = "Dolphin3.0-Llama3.1-8B-abliterated.Q4_K_M.gguf"

SWITCHES_ON = {"master": True, "two_model": True,
               "parallel_all": True, "music_gen": True,
               "image_gen": True}


def _timed_generate(delay=0.4):
    """A generate hook that sleeps, then answers — so
    overlap is measured in time, not claimed."""

    def generate_fn(route, prompt, max_tokens, temperature=0.7):
        time.sleep(delay)
        return {"ok": True,
                "text": "answer for %s" % (prompt or "")}

    return generate_fn


def _ok_loader(route, models_dir=None, base=None):
    return {"ok": True, "already": False,
            "detail": "loaded (test hook)"}


def _ok_gen(kind, prompt, output_path, **kwargs):
    return {"ok": True, "path": output_path}


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.models = make_models_dir(
            self.root, [BRAIN_8B, BRAIN_3B, BRAIN_1B,
                        CODER_FILE, VISION_FILE])
        make_fake_gguf(self.models / REASONER_FILE, 3 * 1024 ** 3)
        make_fake_gguf(self.models / CYBER_FILE, 3 * 1024 ** 3)
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        # (V35) The fake brains are zeros under the official
        # file names, so the V32 fingerprint check refuses
        # them — and routing then finds no model at all, so
        # no plan can be made. Planning is what is proven
        # here, not file validation (that is test_runner's
        # job, with real files), so the check is stubbed: a
        # file on disk looks whole, a missing file still
        # reports missing through the real check.
        self._real_check = runner.check_model_file
        self._check_patcher = mock.patch.object(
            runner, "check_model_file",
            side_effect=self._fake_check_model_file)
        self._check_patcher.start()

    def _fake_check_model_file(self, path):
        try:
            if Path(path).is_file():
                return None
        except Exception:
            pass
        return self._real_check(path)

    def tearDown(self):
        self._check_patcher.stop()
        runner.clear_stop()
        self.tmp.cleanup()

    def _jobs(self, n_brains=3):
        jobs = [{"kind": "brain", "prompt": "job %d" % i}
                for i in range(n_brains)]
        return jobs

    # --- the plan gates --------------------------------------

    def test_plan_together_when_everything_allows(self):
        made = scheduler.plan(
            self._jobs(3), SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(made["mode"], "together")
        self.assertEqual(len(made["waves"]), 1)
        self.assertEqual(len(made["waves"][0]["jobs"]), 3)
        self.assertEqual(made["waves"][0]["kind"], "llm")
        self.assertEqual(made["failed"], [])

    def test_plan_caps_waves_at_three(self):
        jobs = self._jobs(3) + [
            {"kind": "specialist", "slot": "coder",
             "prompt": "write it"},
            {"kind": "specialist", "slot": "reasoner",
             "prompt": "derive it"}]
        made = scheduler.plan(
            jobs, SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(made["mode"], "together")
        self.assertEqual([len(w["jobs"]) for w in made["waves"]],
                         [3, 2])
        for wave in made["waves"]:
            self.assertLessEqual(len(wave["jobs"]), 3)

    def test_plan_sequential_when_ram_is_small(self):
        made = scheduler.plan(
            self._jobs(3), SWITCHES_ON, self.models,
            base=self.root, ram_gb=7.0, cores=8)
        self.assertEqual(made["mode"], "sequential")
        self.assertIn("GB", made["reason"])
        self.assertEqual([len(w["jobs"]) for w in made["waves"]],
                         [1, 1, 1])

    def test_plan_sequential_when_cores_are_few(self):
        # Her T430, by design: 2 cores, RAM to spare — still
        # sequential, with the cores named in the reason.
        made = scheduler.plan(
            self._jobs(3), SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=2)
        self.assertEqual(made["mode"], "sequential")
        self.assertIn("2 physical cores", made["reason"])

    def test_plan_sequential_when_no_parallel_switch(self):
        off = dict(SWITCHES_ON)
        off["parallel_all"] = False
        made = scheduler.plan(
            self._jobs(3), off, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(made["mode"], "sequential")
        self.assertIn("parallel", made["reason"].lower())
        off2 = dict(SWITCHES_ON)
        off2["two_model"] = False
        made2 = scheduler.plan(
            self._jobs(3), off2, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(made2["mode"], "sequential")
        self.assertIn("two-model", made2["reason"])

    def test_plan_blocked_when_master_off(self):
        made = scheduler.plan(
            self._jobs(2), {"master": False}, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertTrue(made["blocked"])
        self.assertEqual(made["waves"], [])
        self.assertEqual(made["mode"], "sequential")

    def test_plan_single_llm_job_is_sequential(self):
        made = scheduler.plan(
            self._jobs(1), SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(made["mode"], "sequential")
        self.assertIn("one language-model job", made["reason"])

    # --- generation jobs --------------------------------------

    def test_gen_jobs_run_on_their_own_step(self):
        jobs = (self._jobs(2)
                + [{"kind": "music", "prompt": "calm tune"}]
                + [{"kind": "specialist", "slot": "coder",
                    "prompt": "write it"}])
        made = scheduler.plan(
            jobs, SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(made["mode"], "together")
        self.assertEqual(
            [(w["kind"], len(w["jobs"])) for w in made["waves"]],
            [("llm", 2), ("gen", 1), ("llm", 1)])
        for wave in made["waves"]:
            if wave["kind"] == "gen":
                self.assertEqual(wave["jobs"][0]["kind"], "music")

    def test_gen_job_fails_when_its_switch_is_off(self):
        off = dict(SWITCHES_ON)
        off["music_gen"] = False
        jobs = (self._jobs(2)
                + [{"kind": "music", "prompt": "calm tune"}])
        made = scheduler.plan(
            jobs, off, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(len(made["waves"]), 1)
        self.assertEqual(len(made["failed"]), 1)
        self.assertIn("music_gen switch is OFF",
                      made["failed"][0]["error"])

    def test_gen_job_kept_when_it_does_not_fit(self):
        # V30: a 60 GB tune is never failed for RAM — it is kept,
        # runs on its own step, and the plan says plainly that
        # it may not fit. The brains still run.
        jobs = (self._jobs(2)
                + [{"kind": "music", "prompt": "calm tune"}])
        made = scheduler.plan(
            jobs, SWITCHES_ON, self.models, base=self.root,
            ram_gb=64.0, cores=8,
            gen_estimates={"music": 60.0})
        self.assertEqual(len(made["failed"]), 0)
        gen_waves = [w for w in made["waves"] if w["kind"] == "gen"]
        self.assertEqual(len(gen_waves), 1)
        note = gen_waves[0]["jobs"][0].get("ram_note", "")
        self.assertIn("needs about", note)
        self.assertIn("64.00", note)
        self.assertIn("own step", note)

    # --- failures that stay local ------------------------------

    def test_specialist_job_missing_model_fails_plainly(self):
        # A models dir with no vision file: the vision chain
        # has no brain fallback, so the vision job fails
        # while the brain jobs still plan. (The coder chain
        # falls back to the brain files by design, so a
        # missing coder file alone does not fail the job.)
        # The bare dir lives under its own root — the setUp
        # models dir already holds a vision file.
        bare_root = self.root / "bare"
        bare = make_models_dir(
            bare_root, [BRAIN_8B, BRAIN_3B, BRAIN_1B])
        jobs = (self._jobs(2)
                + [{"kind": "specialist", "slot": "vision",
                    "prompt": "describe this"}])
        made = scheduler.plan(
            jobs, SWITCHES_ON, bare,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(len(made["waves"]), 1)
        self.assertEqual(len(made["failed"]), 1)
        self.assertIn("Vision", made["failed"][0]["error"])
        self.assertIn("no model", made["failed"][0]["error"])

    def test_unknown_kind_and_slot_become_failed_parts(self):
        jobs = [{"kind": "dance", "prompt": "spin"},
                {"kind": "specialist", "slot": "alchemy",
                 "prompt": "turn lead to gold"},
                {"kind": "brain", "prompt": "hello"}]
        made = scheduler.plan(
            jobs, SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(len(made["failed"]), 2)
        self.assertEqual(len(made["waves"]), 1)
        self.assertEqual(made["waves"][0]["jobs"][0]["prompt"],
                         "hello")

    def test_cpu_cores_measures_something(self):
        measured = scheduler.cpu_cores()
        self.assertIsNotNone(measured["cores"])
        self.assertGreaterEqual(measured["cores"], 1)
        self.assertIn("how", measured)

    # --- the run ----------------------------------------------

    def test_run_three_timed_jobs_overlap(self):
        out = scheduler.run(
            self._jobs(3), SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8,
            generate_fn=_timed_generate(0.4), loader=_ok_loader)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["mode"], "together")
        self.assertEqual(len(out["parts"]), 3)
        # Three 0.4s jobs together finish in well under 1.2s.
        self.assertLess(out["elapsed_seconds"], 0.9)

    def test_run_sequential_jobs_do_not_overlap(self):
        out = scheduler.run(
            self._jobs(3), SWITCHES_ON, self.models,
            base=self.root, ram_gb=7.0, cores=8,
            generate_fn=_timed_generate(0.4), loader=_ok_loader)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["mode"], "sequential")
        self.assertEqual(len(out["parts"]), 3)
        # Three 0.4s jobs one at a time take at least 1.2s.
        self.assertGreaterEqual(out["elapsed_seconds"], 1.1)
        # Sequential runs everything on Brain 1.
        self.assertTrue(all(p["label"].startswith("Brain 1")
                            for p in out["parts"]))

    def test_run_cap_never_exceeded(self):
        # Five language-model jobs, timed: the peak number
        # generating at the same instant never passes three.
        peak = {"current": 0, "max": 0}
        lock = threading.Lock()

        def counting(route, prompt, max_tokens, temperature=0.7):
            with lock:
                peak["current"] += 1
                peak["max"] = max(peak["max"], peak["current"])
            try:
                time.sleep(0.3)
                return {"ok": True, "text": "answer"}
            finally:
                with lock:
                    peak["current"] -= 1

        jobs = self._jobs(3) + [
            {"kind": "specialist", "slot": "coder",
             "prompt": "write it"},
            {"kind": "specialist", "slot": "reasoner",
             "prompt": "derive it"}]
        out = scheduler.run(
            jobs, SWITCHES_ON, self.models, base=self.root,
            ram_gb=64.0, cores=8, generate_fn=counting,
            loader=_ok_loader)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["parts"]), 5)
        self.assertLessEqual(peak["max"], 3)
        self.assertGreaterEqual(peak["max"], 2)

    def test_run_one_brain_failing_hands_jobs_to_brain1(self):
        def failing_brain2(route, models_dir=None, base=None):
            if (route or {}).get("file") == BRAIN_3B:
                return {"ok": False,
                        "error": "Brain 2 could not be loaded."}
            return {"ok": True, "detail": "loaded (test hook)"}

        out = scheduler.run(
            self._jobs(3), SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8,
            generate_fn=_timed_generate(0.05),
            loader=failing_brain2)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["parts"]), 3)
        # The Brain 2 job ran on Brain 1 instead, and says so.
        labels = [p["label"] for p in out["parts"]]
        self.assertIn("Brain 1 — main brain", labels)
        self.assertTrue(all(p["ok"] for p in out["parts"]))

    def test_run_specialist_labelled_with_its_slot(self):
        jobs = [{"kind": "brain", "prompt": "hello"},
                {"kind": "specialist", "slot": "coder",
                 "prompt": "write it"}]
        out = scheduler.run(
            jobs, SWITCHES_ON, self.models, base=self.root,
            ram_gb=64.0, cores=8,
            generate_fn=_timed_generate(0.05), loader=_ok_loader)
        self.assertTrue(out["ok"], out)
        coder = [p for p in out["parts"]
                 if p["slot"] == "coder"]
        self.assertEqual(len(coder), 1)
        self.assertEqual(coder[0]["label"], "Programming")
        self.assertIn("Programming", out["text"])

    def test_run_refuses_when_master_off(self):
        seen = {"called": False}

        def spying(route, prompt, max_tokens, temperature=0.7):
            seen["called"] = True
            return {"ok": True, "text": "should not run"}

        out = scheduler.run(
            self._jobs(2), {"master": False}, self.models,
            base=self.root, ram_gb=64.0, cores=8,
            generate_fn=spying, loader=_ok_loader)
        self.assertFalse(out["ok"])
        self.assertEqual(out["parts"], [])
        self.assertFalse(seen["called"])

    def test_run_gen_job_uses_hook_and_labels_it(self):
        jobs = [{"kind": "brain", "prompt": "hello"},
                {"kind": "music", "prompt": "calm tune"}]
        out = scheduler.run(
            jobs, SWITCHES_ON, self.models, base=self.root,
            ram_gb=64.0, cores=8,
            generate_fn=_timed_generate(0.05), loader=_ok_loader,
            gen_fn=_ok_gen, gen_estimates={"music": 2.4})
        self.assertTrue(out["ok"], out)
        music = [p for p in out["parts"] if p["slot"] == "music"]
        self.assertEqual(len(music), 1)
        self.assertEqual(music[0]["label"], "Music")
        self.assertIn("saved at", music[0]["text"])

    def test_run_missing_specialist_still_runs_the_rest(self):
        bare_root = self.root / "bare"
        bare = make_models_dir(
            bare_root, [BRAIN_8B, BRAIN_3B, BRAIN_1B])
        jobs = (self._jobs(2)
                + [{"kind": "specialist", "slot": "vision",
                    "prompt": "describe this"}])
        out = scheduler.run(
            jobs, SWITCHES_ON, bare, base=self.root,
            ram_gb=64.0, cores=8,
            generate_fn=_timed_generate(0.05), loader=_ok_loader)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["parts"]), 3)
        bad = [p for p in out["parts"] if not p["ok"]]
        self.assertEqual(len(bad), 1)
        self.assertIn("no model", bad[0]["error"])

    # --- status, parsing, formatting --------------------------

    def test_status_says_the_shape(self):
        st = scheduler.status(SWITCHES_ON, self.models,
                              base=self.root, ram_gb=64.0,
                              cores=8)
        self.assertIn("Scheduler", st["text"])
        self.assertIn("RAM", st["text"])
        self.assertIn("Cores", st["text"])
        self.assertIn("three language models", st["text"])

    def test_parse_cli_job(self):
        self.assertEqual(
            scheduler.parse_cli_job("coder:fix the bug"),
            {"kind": "specialist", "slot": "coder",
             "prompt": "fix the bug"})
        self.assertEqual(
            scheduler.parse_cli_job("music:calm tune"),
            {"kind": "music", "prompt": "calm tune"})
        self.assertEqual(
            scheduler.parse_cli_job("brain2:hello there"),
            {"kind": "brain", "slot": "brain2",
             "prompt": "hello there"})
        self.assertEqual(
            scheduler.parse_cli_job("hello there"),
            {"kind": "brain", "prompt": "hello there"})
        # A colon that is not a known kind stays a prompt.
        self.assertEqual(
            scheduler.parse_cli_job("note: remember this"),
            {"kind": "brain", "prompt": "note: remember this"})

    def test_format_plan_shows_waves_and_failures(self):
        jobs = (self._jobs(2)
                + [{"kind": "music", "prompt": "calm tune"}])
        made = scheduler.plan(
            jobs, SWITCHES_ON, self.models, base=self.root,
            ram_gb=64.0, cores=8)
        text = scheduler.format_plan(made)
        self.assertIn("Scheduler: together.", text)
        self.assertIn("Wave 1", text)
        self.assertIn("Step 2", text)
        off = dict(SWITCHES_ON)
        off["music_gen"] = False
        made2 = scheduler.plan(
            jobs, off, self.models, base=self.root,
            ram_gb=64.0, cores=8)
        self.assertIn("Cannot run", scheduler.format_plan(made2))


if __name__ == "__main__":
    unittest.main()
