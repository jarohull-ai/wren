"""Multi-model policy tests (V4) — heavy tasks through more than
one model, light tasks single, RAM-honest mode, and plain
reporting.

The real runner is never called here: generation is faked with
a hook (generate_fn) or with patched runner lifecycle calls,
so these tests run in seconds and prove the POLICY — routing,
mode choice, critique merging, reporting — not that a model
file generates text. Live proof against real models is in
TESTS_MULTIMODEL_V4.md. Invented examples only. Genderless
language throughout.
"""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import brain
from tools import runner


# V32 fingerprint pinning refuses the sparse fake brains at
# routing time (a file on disk looks whole only when the
# check is stubbed — the same stub the scheduler and
# parallel-brains suites use; file validation itself stays
# proven by test_runner with real files). A missing file
# still goes through the real check.
def _start_check_stub(testcase):
    real = runner.check_model_file

    def _fake(path):
        try:
            if Path(path).is_file():
                return None
        except Exception:
            pass
        return real(path)

    testcase._check_patcher = mock.patch.object(
        runner, "check_model_file", side_effect=_fake)
    testcase._check_patcher.start()

# Sparse fake GGUFs: a valid header, truncated to a size that
# passes the router's half-size gate. No real weights, no disk
# cost beyond the header.
FAKE_MODELS = {
    # (filename, sparse size in bytes)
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


PRIMARY_TEXT = "Use a 10 mm steel plate, bolted at the corners."
CRITIQUE_TEXT = ("WRONG: the plate must be 12 mm for this load — "
                 "a 10 mm plate will bend. Also missing: the "
                 "bolt size.")
NO_CORRECTIONS = "NO CORRECTIONS — the answer looks right."


def fake_generate_factory(critique_text=CRITIQUE_TEXT, log=None):
    """A fake single-pass brain: primary prompts get the primary
    answer, critique prompts get the critique. Records every
    call (model, prompt, temperature) in `log` when given."""
    def fake(route, prompt, max_tokens=None, temperature=0.7):
        if log is not None:
            log.append({"model": route["model"],
                        "prompt": prompt,
                        "temperature": temperature})
        if "checking another model's answer" in prompt:
            return {"ok": True, "text": critique_text,
                    "truncated": False}
        return {"ok": True, "text": PRIMARY_TEXT, "truncated": False}
    return fake


class RoutingTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
             "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
             "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])

        _start_check_stub(self)

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def test_heavy_tasks_are_the_documented_set(self):
        self.assertEqual(brain.HEAVY_TASKS, {
            "design", "schematics", "engineering",
            "reason", "math", "physics", "security", "review"})

    def test_schematics_routes_to_coder(self):
        r = brain.route("schematics", self.dir)
        self.assertEqual(r["slot"], "coder")
        self.assertEqual(r["model"], "qwen-coder-7b-abliterated")

    def test_pick_critic_is_a_different_model(self):
        pick = brain.pick_critic("design", self.dir)
        self.assertEqual(pick["primary"]["model"], "dolphin-8b")
        self.assertEqual(pick["critic"]["model"],
                         "qwen-coder-7b-abliterated")
        self.assertNotEqual(pick["primary"]["file"],
                            pick["critic"]["file"])
        self.assertFalse(pick["weak_check"])

    def test_pick_critic_weak_when_only_one_model_on_disk(self):
        one = make_models_dir(
            self.tmp.name + "-one",
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"])
        pick = brain.pick_critic("design", one)
        self.assertTrue(pick["weak_check"])
        self.assertEqual(pick["critic"]["model"],
                         pick["primary"]["model"])
        self.assertIn("weak check", pick["reason"])

    def test_pick_critic_no_model_is_plain(self):
        empty = Path(self.tmp.name) / "empty-models"
        empty.mkdir()
        pick = brain.pick_critic("design", empty)
        self.assertIsNone(pick["primary"]["model"])
        self.assertIsNone(pick["critic"])


class RamModeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf"])

        _start_check_stub(self)

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def test_resident_cost_is_weights_plus_kv_plus_overhead(self):
        # 8B file (~3.0 GB on disk here, sparse) at 8K context:
        # weights + ~1 GB KV + 0.5 GB overhead.
        cost = brain.resident_cost_gb(4.92, 8192)
        self.assertAlmostEqual(cost, 4.92 + 1.0 + 0.5, places=1)
        # A small model at a short context costs far less.
        small = brain.resident_cost_gb(0.81, 1536)
        self.assertLess(small, 2.0)

    def test_low_ram_is_sequential(self):
        pick = brain.pick_critic("design", self.dir)
        d = brain.decide_multimodel_mode(
            pick["primary"], pick["critic"], ram_gb=7.7)
        self.assertEqual(d["mode"], "sequential")
        self.assertIn("does not fit", d["reason"])
        self.assertGreater(d["total_gb"], 7.7)

    def test_high_ram_is_together(self):
        pick = brain.pick_critic("design", self.dir)
        d = brain.decide_multimodel_mode(
            pick["primary"], pick["critic"], ram_gb=64)
        self.assertEqual(d["mode"], "together")
        self.assertIn("fits", d["reason"])
        self.assertLessEqual(d["total_gb"], 64)

    def test_unmeasured_ram_is_sequential(self):
        pick = brain.pick_critic("design", self.dir)
        with mock.patch.object(brain, "system_ram_gb",
                               return_value=None):
            d = brain.decide_multimodel_mode(
                pick["primary"], pick["critic"], ram_gb=None)
        self.assertEqual(d["mode"], "sequential")
        self.assertIsNone(d["ram_gb"])
        self.assertIn("could not be measured", d["reason"])

    def test_same_file_critic_is_sequential(self):
        pick = brain.pick_critic("design", self.dir)
        d = brain.decide_multimodel_mode(
            pick["primary"], pick["primary"], ram_gb=64)
        self.assertEqual(d["mode"], "sequential")
        self.assertIn("only one model file", d["reason"])

    def test_same_name_different_folders_are_two_models(self):
        # Two files with the same bare name in different folders
        # are two models: the old bare-name compare called them
        # one and forced sequential.
        primary = {"model": "Dolphin3.0-Llama3.2-3B-Q4_K_M",
                   "file": "model.gguf", "context": 4096,
                   "on_disk": {"gb": 2.0,
                               "path": "/models/a/model.gguf"}}
        critic = {"model": "Dolphin3.0-Llama3.2-3B-Q4_K_M",
                  "file": "model.gguf", "context": 4096,
                  "on_disk": {"gb": 2.0,
                              "path": "/models/b/model.gguf"}}
        d = brain.decide_multimodel_mode(primary, critic, ram_gb=64)
        self.assertEqual(d["mode"], "together")

    def test_same_path_two_route_dicts_is_one_model(self):
        # The same on-disk path under two different route dicts
        # is still one model — the identity is the path, not
        # the dict object.
        primary = {"model": "Dolphin3.0-Llama3.2-3B-Q4_K_M",
                   "file": "model.gguf", "context": 4096,
                   "on_disk": {"gb": 2.0,
                               "path": "/models/a/model.gguf"}}
        critic = dict(primary)
        critic["on_disk"] = dict(primary["on_disk"])
        d = brain.decide_multimodel_mode(primary, critic, ram_gb=64)
        self.assertEqual(d["mode"], "sequential")
        self.assertIn("only one model file", d["reason"])

    def test_vision_mmproj_missing_dir_is_none(self):
        self.assertIsNone(brain.vision_mmproj(
            Path(self.tmp.name) / "no-such-dir", "qwen25vl-7b"))

    def test_vision_mmproj_unreadable_dir_is_none_not_a_crash(self):
        # A models path that exists but cannot be listed (here a
        # plain file, so iterdir raises) is a missing projector,
        # not a crash — the caller reports it plainly.
        blocker = Path(self.tmp.name) / "not-a-dir"
        blocker.write_text("x", encoding="utf-8")
        self.assertIsNone(brain.vision_mmproj(blocker, "qwen25vl-7b"))


class CritiqueMergeTestCase(unittest.TestCase):
    def test_critique_prompt_checks_only_never_reanswers(self):
        p = brain.build_critique_prompt(
            "design", "How thick should the plate be?", PRIMARY_TEXT)
        self.assertIn("Do not answer the request again", p)
        self.assertIn("How thick should the plate be?", p)
        self.assertIn(PRIMARY_TEXT, p)
        self.assertIn("NO CORRECTIONS", p)

    def test_merge_keeps_primary_and_prints_critique(self):
        merged = brain.merge_with_critique(
            PRIMARY_TEXT, CRITIQUE_TEXT, "dolphin-8b",
            "qwen-coder-7b-abliterated")
        self.assertTrue(merged["critique_found_issues"])
        self.assertFalse(merged["critique_empty"])
        self.assertIn(PRIMARY_TEXT, merged["text"])
        self.assertIn("12 mm", merged["text"])
        self.assertIn("qwen-coder-7b-abliterated", merged["text"])

    def test_merge_no_corrections_adds_checked_note(self):
        merged = brain.merge_with_critique(
            PRIMARY_TEXT, NO_CORRECTIONS, "dolphin-8b",
            "qwen-coder-7b-abliterated")
        self.assertFalse(merged["critique_found_issues"])
        self.assertIn(PRIMARY_TEXT, merged["text"])
        self.assertIn("no corrections found", merged["text"])

    def test_merge_empty_critique_says_unchecked(self):
        merged = brain.merge_with_critique(
            PRIMARY_TEXT, "", "dolphin-8b",
            "qwen-coder-7b-abliterated")
        self.assertTrue(merged["critique_empty"])
        self.assertIn("unchecked", merged["text"])

    def test_merge_weak_check_labels_itself(self):
        merged = brain.merge_with_critique(
            PRIMARY_TEXT, CRITIQUE_TEXT, "dolphin-8b", "dolphin-8b",
            weak_check=True)
        self.assertIn("weak check", merged["text"])


class GenerateMultimodelTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf"])

        _start_check_stub(self)

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def test_heavy_task_runs_two_models_and_merges(self):
        log = []
        out = brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=self.dir,
            generate_fn=fake_generate_factory(log=log))
        self.assertTrue(out["ok"], out)
        self.assertIn(PRIMARY_TEXT, out["text"])
        self.assertIn("12 mm", out["text"])
        self.assertEqual(out["multimodel"]["primary_model"],
                         "dolphin-8b")
        self.assertEqual(out["multimodel"]["critic_model"],
                         "qwen-coder-7b-abliterated")
        self.assertEqual(out["multimodel"]["models_used"],
                         ["dolphin-8b", "qwen-coder-7b-abliterated"])
        self.assertTrue(out["multimodel"]["critique_found_issues"])
        # Two passes, different models, critic at temperature 0.
        self.assertEqual(len(log), 2)
        self.assertEqual(log[0]["model"], "dolphin-8b")
        self.assertEqual(log[0]["temperature"], 0.7)
        self.assertEqual(log[1]["model"], "qwen-coder-7b-abliterated")
        self.assertEqual(log[1]["temperature"], 0.0)
        # The critic saw the primary's answer.
        self.assertIn(PRIMARY_TEXT, log[1]["prompt"])

    def test_low_ram_report_says_sequential_honestly(self):
        out = brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=self.dir, ram_gb=7.7,
            generate_fn=fake_generate_factory())
        self.assertEqual(out["multimodel"]["mode"], "sequential")
        self.assertFalse(out["multimodel"]["loaded_together"])
        self.assertIn("does not fit", out["multimodel"]["reason"])

    def test_high_ram_with_hook_reports_sequential_not_together(self):
        # The hook runs one model at a time, so even with RAM to
        # spare the report must not claim together.
        out = brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=self.dir, ram_gb=64,
            generate_fn=fake_generate_factory())
        self.assertEqual(out["multimodel"]["mode"], "sequential")
        self.assertIn("test hook", out["multimodel"]["reason"])

    def test_no_corrections_still_reports_both_models(self):
        out = brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=self.dir,
            generate_fn=fake_generate_factory(
                critique_text=NO_CORRECTIONS))
        self.assertTrue(out["ok"])
        self.assertFalse(out["multimodel"]["critique_found_issues"])
        self.assertIn("no corrections found", out["text"])

    def test_weak_check_merges_and_labels(self):
        one = make_models_dir(
            self.tmp.name + "-one",
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"])
        out = brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=one,
            generate_fn=fake_generate_factory())
        self.assertTrue(out["ok"])
        self.assertTrue(out["multimodel"]["weak_check"])
        self.assertEqual(out["multimodel"]["models_used"],
                         ["dolphin-8b"])
        self.assertIn("weak check", out["text"])

    def test_critic_failure_still_returns_primary_unchecked(self):
        def flaky(route, prompt, max_tokens=None, temperature=0.7):
            if "checking another model's answer" in prompt:
                return {"ok": False, "error": "critic blew up"}
            return {"ok": True, "text": PRIMARY_TEXT,
                    "truncated": False}
        out = brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=self.dir, generate_fn=flaky)
        self.assertTrue(out["ok"], out)
        self.assertIn(PRIMARY_TEXT, out["text"])
        self.assertIn("unchecked", out["text"])
        self.assertEqual(out["multimodel"]["critic_failed"],
                         "critic blew up")

    def test_primary_failure_is_a_failure(self):
        def broken(route, prompt, max_tokens=None, temperature=0.7):
            return {"ok": False, "error": "server would not start"}
        out = brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=self.dir, generate_fn=broken)
        self.assertFalse(out["ok"])
        self.assertIn("dolphin-8b", out["error"])
        self.assertIn("nothing for the critic to check", out["error"])

    def test_no_model_on_disk_is_plain(self):
        empty = Path(self.tmp.name) / "empty-models"
        empty.mkdir()
        out = brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=empty,
            generate_fn=fake_generate_factory())
        self.assertFalse(out["ok"])
        self.assertIn("NO BRAIN LOADED", out["error"])


class TogetherRunTestCase(unittest.TestCase):
    """The together mechanism: both servers started BEFORE
    either pass runs, both stopped after. The runner lifecycle
    is faked, so no model loads — this proves the ordering,
    which is what 'together' means here."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf"])
        self.events = []

        _start_check_stub(self)

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def _fake_start(self, model_path, context, port=None, mmproj=None):
        self.events.append(("start", str(model_path)))
        n = len([e for e in self.events if e[0] == "start"])
        return {"ok": True,
                "handle": {"port": 9000 + n,
                           "server": {"path": "fake-server",
                                      "mode": "server"},
                           "proc": None, "model": str(model_path),
                           "cmd": []},
                "port": 9000 + n, "server": "fake-server",
                "server_mode": "server"}

    def _fake_generate_on(self, handle, user_text, context,
                          output_reserve, timeout_s=300,
                          temperature=0.7):
        self.events.append(("generate", handle["port"]))
        if "checking another model's answer" in user_text:
            return {"ok": True, "text": CRITIQUE_TEXT,
                    "truncated": False}
        return {"ok": True, "text": PRIMARY_TEXT, "truncated": False}

    def _fake_stop(self, handle):
        port = handle.get("port") if isinstance(handle, dict) else handle
        self.events.append(("stop", port))

    def test_together_starts_both_before_either_generates(self):
        with mock.patch("tools.runner.start_server",
                        side_effect=self._fake_start), \
             mock.patch("tools.runner.generate_on_server",
                        side_effect=self._fake_generate_on), \
             mock.patch("tools.runner.stop_server",
                        side_effect=self._fake_stop):
            out = brain.generate_multimodel(
                "design", "How thick should the plate be?",
                models_dir=self.dir, ram_gb=64)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["multimodel"]["mode"], "together")
        self.assertTrue(out["multimodel"]["loaded_together"])
        self.assertIn("12 mm", out["text"])
        starts = [i for i, e in enumerate(self.events)
                  if e[0] == "start"]
        generates = [i for i, e in enumerate(self.events)
                     if e[0] == "generate"]
        stops = [i for i, e in enumerate(self.events)
                 if e[0] == "stop"]
        self.assertEqual(len(starts), 2)
        self.assertEqual(len(generates), 2)
        self.assertEqual(len(stops), 2)
        # Both servers up before the first pass runs.
        self.assertLess(max(starts), min(generates))
        # Both stopped after the last pass runs.
        self.assertGreater(min(stops), max(generates))

    def test_together_stops_both_when_critic_start_fails(self):
        def failing_start(model_path, context, port=None, mmproj=None):
            if "Qwen" in str(model_path):
                self.events.append(("start", str(model_path)))
                return {"ok": False,
                        "error": "critic server would not start"}
            return self._fake_start(model_path, context)
        with mock.patch("tools.runner.start_server",
                        side_effect=failing_start), \
             mock.patch("tools.runner.stop_server",
                        side_effect=self._fake_stop):
            out = brain.generate_multimodel(
                "design", "How thick should the plate be?",
                models_dir=self.dir, ram_gb=64)
        self.assertFalse(out["ok"])
        self.assertEqual(out["multimodel"]["mode"], "together")
        # The primary server that did start was still stopped.
        self.assertEqual(
            [e for e in self.events if e[0] == "stop"], [("stop", 9001)])


class GenerateRoutingTestCase(unittest.TestCase):
    """brain.generate() itself: heavy goes multi, light stays
    single, and the owner can force single either way."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
             "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        self.calls = []

        _start_check_stub(self)

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def _fake_runner(self, model_path, user_text, context,
                     output_reserve, temperature=0.7, **kw):
        self.calls.append({"model": str(model_path),
                           "temperature": temperature,
                           "prompt": user_text})
        if "checking another model's answer" in user_text:
            return {"ok": True, "text": CRITIQUE_TEXT,
                    "truncated": False}
        return {"ok": True, "text": PRIMARY_TEXT, "truncated": False}

    def test_heavy_task_via_generate_is_multimodel(self):
        with mock.patch("tools.runner.generate_with_server",
                        side_effect=self._fake_runner):
            out = brain.generate("design",
                                 "How thick should the plate be?",
                                 models_dir=self.dir)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(out["multimodel"]["mode"], "sequential")
        self.assertIn("12 mm", out["text"])

    def test_light_task_via_generate_is_single(self):
        with mock.patch("tools.runner.generate_with_server",
                        side_effect=self._fake_runner):
            out = brain.generate("chat", "Hello there.",
                                 models_dir=self.dir)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(out["multimodel"]["mode"], "single")
        self.assertIn("light task", out["multimodel"]["reason"])

    def test_force_single_keeps_heavy_task_fast(self):
        with mock.patch("tools.runner.generate_with_server",
                        side_effect=self._fake_runner):
            out = brain.generate(
                "design", "How thick should the plate be?",
                models_dir=self.dir, force_single=True)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(out["multimodel"]["mode"], "single")
        self.assertIn("forced", out["multimodel"]["reason"])

    def test_explicit_multimodel_true_runs_light_task_multi(self):
        with mock.patch("tools.runner.generate_with_server",
                        side_effect=self._fake_runner):
            out = brain.generate("chat", "Hello there.",
                                 models_dir=self.dir, multimodel=True)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls), 2)

    def test_switch_off_keeps_heavy_task_single(self):
        with mock.patch("tools.runner.generate_with_server",
                        side_effect=self._fake_runner), \
             mock.patch.object(brain, "multimodel_enabled",
                               return_value=False):
            out = brain.generate(
                "design", "How thick should the plate be?",
                models_dir=self.dir)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(out["multimodel"]["mode"], "single")
        self.assertIn("switch is off", out["multimodel"]["reason"])


class SwitchTestCase(unittest.TestCase):
    def test_enabled_defaults_on_when_file_missing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(
                brain.multimodel_enabled(Path(d) / "switches.json"))

    def test_set_multimodel_round_trips_and_keeps_other_keys(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "switches.json"
            path.write_text(json.dumps(
                {"master": True}))
            r = brain.set_multimodel(False, switches_path=path)
            self.assertTrue(r["ok"])
            self.assertFalse(r["multimodel"])
            saved = json.loads(path.read_text())
            self.assertFalse(saved["multimodel"])
            self.assertTrue(saved["master"])
            self.assertFalse(brain.multimodel_enabled(path))
            r = brain.set_multimodel(True, switches_path=path)
            self.assertTrue(brain.multimodel_enabled(path))

    def test_enabled_reads_corrupt_file_as_on(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "switches.json"
            path.write_text("{not json")
            self.assertTrue(brain.multimodel_enabled(path))


class StatusViewTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf"])

        _start_check_stub(self)

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def test_multimodel_status_names_heavy_tasks_and_mode(self):
        st = brain.multimodel_status(models_dir=self.dir)
        self.assertTrue(st["enabled"])
        self.assertEqual(st["heavy_tasks"], sorted(brain.HEAVY_TASKS))
        self.assertEqual(st["loaded_now"], [])
        rep = st["representative_pair"]
        self.assertEqual(rep["task"], "design")
        self.assertEqual(rep["primary_model"], "dolphin-8b")
        self.assertEqual(rep["critic_model"],
                         "qwen-coder-7b-abliterated")
        # This sandbox has ~7.7 GB RAM: the 8B + 7B pair cannot
        # sit together here, and the view must say so.
        self.assertEqual(rep["mode"], "sequential")

    def test_multimodel_status_with_no_models_is_plain(self):
        empty = Path(self.tmp.name) / "empty-models"
        empty.mkdir()
        st = brain.multimodel_status(models_dir=empty)
        rep = st["representative_pair"]
        self.assertIsNone(rep["primary_model"])
        self.assertIn("no model on disk", rep["note"])

    def test_brain_status_carries_multimodel_section(self):
        st = brain.status(models_dir=self.dir)
        self.assertIn("multimodel", st)
        self.assertIn("design", st["multimodel"]["heavy_tasks"])

    def test_last_run_is_recorded(self):
        brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=self.dir,
            generate_fn=fake_generate_factory())
        st = brain.multimodel_status(models_dir=self.dir)
        last = st["last_run"]
        self.assertEqual(last["task"], "design")
        self.assertEqual(last["primary_model"], "dolphin-8b")
        self.assertTrue(last["critique_found_issues"])


if __name__ == "__main__":
    unittest.main()
