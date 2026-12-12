"""Three brains running at once — parallel multitasking
(Bunny, Nov 13 ~16:49 CST).

What is proven here, with fakes and tiny models only:
- the shape gates (master / two-model switch /
  capability switches / RAM gate) decide together vs
  sequential, with the plain reason;
- the brains load at the same time, and one load failing
  leaves the others loaded;
- tasks genuinely OVERLAP in time (timed mocked brains:
  three 0.4s tasks finish in ~0.4s together, ~1.2s one at a
  time) — the overlap is measured, not claimed;
- the same-server generations still serialize (the
  per-server lock), while different-server generations
  overlap — proven against fake llama-servers;
- one brain failing leaves the other answers standing, and
  the failure is named plainly;
- the merged answer labels each part only when there is
  more than one part to tell apart.

No real model is ever loaded here: picks live in a tmp
tree's self/model_picks.json, the models are tiny fake GGUF
files, and generations run through a hook or a fake HTTP
server. Live proof of three big models overlapping on a
strong machine — and the sequential fallback on her T430 —
is device-gated. Tests never write state into the tree's
real self/.
"""

import json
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
                               make_models_dir)
from tools import brain, gpt4all_backend, model_picker
from tools import parallel_brains as pbmod
from tools import runner

SWITCHES_ON = {"master": True, "two_model": True,
               "parallel_all": True}
SWITCHES_RESPOND_ONLY = {"master": True, "two_model": True,
                         "parallel_respond": True}


def _completion(text, stop_type="eos", tokens=10):
    return {"content": text, "stop_type": stop_type,
            "timings": {"predicted_n": tokens, "predicted_ms": 100}}


class _FakeResp:
    """A urllib response stand-in: read() sleeps the delay,
    then returns the payload (released up front, so the read
    never blocks on the test)."""

    def __init__(self, payload, delay=0.0):
        self.payload = payload
        self.delay = delay
        self.closed = False

    def read(self):
        if self.delay:
            time.sleep(self.delay)
        if self.closed:
            raise ValueError("response closed")
        return json.dumps(self.payload).encode()

    def close(self):
        self.closed = True

    def release(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _slow_urlopen(delay):
    """A fake urlopen answering every request (completion and
    tokenize alike) with a slow completion-shaped reply."""

    def fake_urlopen(req, timeout=None):
        resp = _FakeResp(_completion("fake answer",
                                     stop_type="eos"), delay=delay)
        resp.release()
        return resp

    return fake_urlopen


class _NullCtx:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _StubGPTModel:
    """A stand-in for a loaded GPT4All model: generate()
    sleeps, then answers. No gpt4all package needed."""

    def __init__(self, delay=0.0, tag="stub"):
        self.delay = delay
        self.tag = tag

    def chat_session(self, system_prompt=None):
        return _NullCtx()

    def generate(self, prompt, max_tokens=None):
        time.sleep(self.delay)
        return "%s answer" % self.tag


class ParallelBrainsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.models = make_models_dir(
            self.root, [BRAIN_8B, BRAIN_3B, BRAIN_1B])
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        # (V35) The fake brains are zeros under the official
        # file names, so the V32 fingerprint check refuses
        # them — and routing then finds no model at all, so
        # no shape can be made. Shaping/loading/overlap is
        # what is proven here, not file validation (that is
        # test_runner's job, with real files), so the check
        # is stubbed: a file on disk looks whole, a missing
        # file still reports missing through the real check.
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

    # --- shape gates -------------------------------------------

    def test_shape_together_when_everything_allows(self):
        shape = pbmod.parallel_shape(
            SWITCHES_ON, self.models, base=self.root, ram_gb=64.0)
        self.assertEqual(shape["mode"], "together")
        self.assertFalse(shape["blocked"])
        self.assertEqual(shape["enabled"],
                         ["listen", "watch", "respond", "act"])
        self.assertEqual(len(shape["brains"]), 3)

    def test_shape_sequential_when_ram_is_small(self):
        shape = pbmod.parallel_shape(
            SWITCHES_ON, self.models, base=self.root, ram_gb=3.0)
        self.assertEqual(shape["mode"], "sequential")
        self.assertFalse(shape["blocked"])
        self.assertIn("does not fit", shape["reason"])
        self.assertIn("GB", shape["reason"])

    def test_shape_sequential_when_no_capability_is_on(self):
        shape = pbmod.parallel_shape(
            {"master": True, "two_model": True},
            self.models, base=self.root, ram_gb=64.0)
        self.assertEqual(shape["mode"], "sequential")
        self.assertIn("no parallel capability", shape["reason"])

    def test_shape_sequential_when_two_model_is_off(self):
        shape = pbmod.parallel_shape(
            {"master": True, "two_model": False,
             "parallel_all": True},
            self.models, base=self.root, ram_gb=64.0)
        self.assertEqual(shape["mode"], "sequential")
        self.assertIn("two-model switch is OFF", shape["reason"])

    def test_shape_blocked_when_master_is_off(self):
        shape = pbmod.parallel_shape(
            {"master": False, "two_model": True,
             "parallel_all": True},
            self.models, base=self.root, ram_gb=64.0)
        self.assertTrue(shape["blocked"])
        self.assertIn("Master switch is OFF",
                      shape["blocked_reason"])

    def test_shape_proceeds(self):
        shape = pbmod.parallel_shape(
            {"master": True, "two_model": True,
             "parallel_all": True},
            self.models, base=self.root, ram_gb=64.0)
        self.assertFalse(shape["blocked"])

    # --- loading -----------------------------------------------

    def test_load_brains_loads_all_three_at_once(self):
        seen = {}
        lock = threading.Lock()

        def loader(route):
            with lock:
                seen[route["model"]] = time.monotonic()
            time.sleep(0.2)
            return {"ok": True, "detail": "loaded"}

        out = pbmod.load_brains(
            SWITCHES_ON, self.models, base=self.root, ram_gb=64.0,
            loader=loader)
        self.assertEqual(out["mode"], "together")
        self.assertEqual(len(out["loaded"]), 3)
        self.assertEqual(out["failed"], [])
        starts = sorted(seen.values())
        # All three loads started within one sleep of each
        # other — they ran concurrently, not one after another.
        self.assertLess(starts[-1] - starts[0], 0.15)

    def test_load_brains_one_failure_leaves_the_rest(self):
        def loader(route):
            if route.get("file") == BRAIN_3B:
                return {"ok": False,
                        "error": "that model file is corrupt."}
            return {"ok": True, "detail": "loaded"}

        out = pbmod.load_brains(
            SWITCHES_ON, self.models, base=self.root, ram_gb=64.0,
            loader=loader)
        self.assertEqual(len(out["loaded"]), 2)
        self.assertEqual(len(out["failed"]), 1)
        self.assertEqual(out["failed"][0]["file"], BRAIN_3B)
        self.assertIn("corrupt", out["failed"][0]["error"])

    def test_load_brains_blocked_loads_nothing(self):
        called = []

        def loader(route):
            called.append(route)
            return {"ok": True, "detail": "loaded"}

        out = pbmod.load_brains(
            {"master": False, "two_model": True,
             "parallel_all": True},
            self.models, base=self.root, ram_gb=64.0, loader=loader)
        self.assertEqual(out["loaded"], [])
        self.assertEqual(called, [])

    # --- overlap: the proof that brains run at once ----------

    def _timed_hook(self, delay=0.4, fail_on=None):
        """A generate_fn hook: sleeps, records its time
        window per run, answers. fail_on names a model
        file that fails instead of answering."""
        windows = []
        lock = threading.Lock()

        def hook(route, prompt, max_tokens, temperature=0.7):
            model = route.get("file")
            start = time.monotonic()
            time.sleep(delay)
            end = time.monotonic()
            with lock:
                windows.append((start, end, model))
            if fail_on is not None and model == fail_on:
                return {"ok": False,
                        "error": "that brain gave up mid-thought."}
            return {"ok": True, "text": "answer from %s" % model,
                    "model": model, "backend": "hook"}

        hook.windows = windows
        return hook

    def test_three_tasks_overlap_in_time(self):
        hook = self._timed_hook(delay=0.4)
        tasks = [{"prompt": "first thing"},
                 {"prompt": "second thing"},
                 {"prompt": "third thing"}]
        started = time.monotonic()
        out = pbmod.run_parallel(
            tasks, SWITCHES_ON, self.models, base=self.root,
            ram_gb=64.0, generate_fn=hook)
        elapsed = time.monotonic() - started
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["mode"], "together")
        self.assertEqual(len(out["parts"]), 3)
        # Three 0.4s tasks in ~0.4s, not ~1.2s: they ran at
        # the same time. (Sequential would be >= 1.2s.)
        self.assertLess(elapsed, 0.9, "tasks did not overlap: "
                        "%.2fs for three 0.4s tasks" % elapsed)
        windows = [(s, e) for s, e, _m in hook.windows]
        self.assertEqual(len(windows), 3)
        # Every window overlaps every other: the latest start
        # is before the earliest end.
        self.assertLess(max(w[0] for w in windows),
                        min(w[1] for w in windows))
        # The merged text names each brain.
        self.assertIn("Brain 1", out["text"])
        self.assertIn("Brain 2", out["text"])
        self.assertIn("Brain 3", out["text"])

    def test_same_tasks_run_one_at_a_time_when_ram_is_small(self):
        hook = self._timed_hook(delay=0.4)
        tasks = [{"prompt": "first thing"},
                 {"prompt": "second thing"},
                 {"prompt": "third thing"}]
        started = time.monotonic()
        out = pbmod.run_parallel(
            tasks, SWITCHES_ON, self.models, base=self.root,
            ram_gb=3.0, generate_fn=hook)
        elapsed = time.monotonic() - started
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["mode"], "sequential")
        self.assertIn("does not fit", out["reason"])
        # Three 0.4s tasks one at a time: ~1.2s, not ~0.4s.
        self.assertGreaterEqual(elapsed, 1.1)
        windows = [(s, e) for s, e, _m in hook.windows]
        self.assertEqual(len(windows), 3)
        # No overlap: each window starts after the last ended
        # (within a small tolerance for thread handover).
        ordered = sorted(windows)
        for earlier, later in zip(ordered, ordered[1:]):
            self.assertGreaterEqual(later[0], earlier[1] - 0.05)
        # One brain did all three, so the merged text has no
        # brain labels to tell apart — it reads as one answer.
        self.assertNotIn("Brain 2", out["text"])

    def test_one_brain_failing_leaves_the_other_answers(self):
        hook = self._timed_hook(delay=0.1, fail_on=BRAIN_3B)
        tasks = [{"prompt": "first thing"},
                 {"prompt": "second thing"},
                 {"prompt": "third thing"}]
        out = pbmod.run_parallel(
            tasks, SWITCHES_ON, self.models, base=self.root,
            ram_gb=64.0, generate_fn=hook)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["parts"]), 3)
        self.assertEqual(len(out["failures"]), 1)
        self.assertEqual(out["failures"][0]["file"]
                         if "file" in out["failures"][0]
                         else out["failures"][0]["slot"], "brain2")
        self.assertIn("gave up mid-thought", out["text"])
        self.assertIn(BRAIN_8B, out["text"])
        self.assertIn(BRAIN_1B, out["text"])

    def test_capability_off_runs_sequentially_on_its_brain(self):
        seen = {}

        def hook(route, prompt, max_tokens, temperature=0.7):
            seen[prompt] = route.get("file")
            return {"ok": True, "text": "answer to %s" % prompt,
                    "model": route.get("model")}

        tasks = [{"prompt": "listen to the room",
                  "capability": "listen", "slot": "brain2"},
                 {"prompt": "answer the owner",
                  "capability": "respond", "slot": "brain"}]
        out = pbmod.run_parallel(
            tasks, SWITCHES_RESPOND_ONLY, self.models,
            base=self.root, ram_gb=64.0, generate_fn=hook)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["mode"], "together")
        # Listening is off, so it ran one at a time — but on
        # its assigned brain (Brain 2), not forced onto Brain
        # 1; responding is on, so it ran in the parallel batch
        # on Brain 1.
        self.assertEqual(seen["listen to the room"], BRAIN_3B)
        self.assertEqual(seen["answer the owner"], BRAIN_8B)

    def test_run_refuses_when_master_is_off(self):
        out = pbmod.run_parallel(
            [{"prompt": "hello"}],
            {"master": False, "two_model": True,
             "parallel_all": True},
            self.models, base=self.root, ram_gb=64.0,
            generate_fn=self._timed_hook())
        self.assertFalse(out["ok"])
        self.assertIn("Master switch is OFF", out["error"])
        self.assertEqual(out["parts"], [])

    def test_run_proceeds(self):
        out = pbmod.run_parallel(
            [{"prompt": "hello"}],
            {"master": True, "two_model": True,
             "parallel_all": True},
            self.models, base=self.root, ram_gb=64.0,
            generate_fn=self._timed_hook())
        self.assertTrue(out["ok"], out)

    # --- split + merge -----------------------------------------

    def test_run_split_maps_capabilities_to_brains(self):
        seen = {}

        def hook(route, prompt, max_tokens, temperature=0.7):
            seen[prompt] = route.get("file")
            return {"ok": True, "text": "did %s" % prompt,
                    "model": route.get("model")}

        out = pbmod.run_split(
            {"listen": "hear the room", "watch": "see the screen",
             "respond": "answer the owner"},
            SWITCHES_ON, self.models, base=self.root, ram_gb=64.0,
            generate_fn=hook)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["mode"], "together")
        self.assertEqual(seen["hear the room"], BRAIN_3B)
        self.assertEqual(seen["see the screen"], BRAIN_1B)
        self.assertEqual(seen["answer the owner"], BRAIN_8B)
        parts = {p["capability"]: p for p in out["parts"]}
        self.assertEqual(parts["listen"]["slot"], "brain2")
        self.assertEqual(parts["watch"]["slot"], "brain3")
        self.assertEqual(parts["respond"]["slot"], "brain")

    def test_merge_single_part_reads_bare(self):
        merged = pbmod.merge_results(
            [{"slot": "brain", "label": "Brain 1 — main brain",
              "capability": None, "model": "dolphin-8b",
              "ok": True, "text": "Just the answer.",
              "elapsed_seconds": 0.1, "backend": "hook"}],
            "sequential", "one at a time.")
        self.assertTrue(merged["ok"])
        self.assertEqual(merged["text"], "Just the answer.")
        self.assertEqual(merged["failures"], [])

    def test_merge_all_failing_is_a_failed_run(self):
        merged = pbmod.merge_results(
            [{"slot": "brain", "label": "Brain 1",
              "capability": None, "model": None, "ok": False,
              "error": "that brain gave up mid-thought.",
              "elapsed_seconds": 0.1, "backend": None}],
            "together", "together.")
        self.assertFalse(merged["ok"])
        self.assertIn("None of the brains could answer",
                      merged["text"])
        self.assertIn("gave up mid-thought", merged["text"])

    # --- status -------------------------------------------------

    def test_status_says_the_shape_in_plain_words(self):
        st = pbmod.status(SWITCHES_ON, self.models,
                          base=self.root, ram_gb=64.0)
        self.assertEqual(st["mode"], "together")
        self.assertIn("Parallel multitasking: together.",
                      st["text"])
        self.assertIn(BRAIN_8B, st["text"])
        self.assertIn("Parallel capabilities on: listen, watch, "
                      "respond, act.", st["text"])
        st2 = pbmod.status(SWITCHES_ON, self.models,
                           base=self.root, ram_gb=3.0)
        self.assertEqual(st2["mode"], "sequential")
        self.assertIn("does not fit", st2["text"])


class PerSlotLockTest(unittest.TestCase):
    """The lock change that makes overlap possible: one lock
    per generation slot, not one lock for the whole app."""

    def tearDown(self):
        runner.clear_stop()

    def test_lock_for_same_key_is_the_same_lock(self):
        self.assertIs(runner._lock_for(("llama", 1)),
                      runner._lock_for(("llama", 1)))
        self.assertIsNot(runner._lock_for(("llama", 1)),
                         runner._lock_for(("llama", 2)))
        self.assertIsNot(runner._lock_for(("llama", 1)),
                         runner._lock_for(("gpt4all", "1")))

    def test_generation_busy_reads_slot_locks(self):
        self.assertFalse(runner.generation_busy())
        lock = runner._lock_for(("llama", 4242))
        lock.acquire()
        try:
            self.assertTrue(runner.generation_busy())
        finally:
            lock.release()
        self.assertFalse(runner.generation_busy())
        with runner._GENERATION_LOCK:
            self.assertTrue(runner.generation_busy())
        self.assertFalse(runner.generation_busy())

    def _run_two(self, handles, delay):
        """Two generate_on_server calls in threads on the given
        fake handles, against a slow fake server. Returns
        (outputs, elapsed)."""
        outs = {}

        def run(name, handle):
            outs[name] = runner.generate_on_server(
                handle, "Say something.", 8192, 512)

        threads = [threading.Thread(target=run, args=(name, h),
                                    daemon=True)
                   for name, h in handles]
        started = time.monotonic()
        with mock.patch.object(runner.urllib.request, "urlopen",
                               _slow_urlopen(delay)):
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
        return outs, time.monotonic() - started

    def test_same_server_generations_serialize(self):
        handle = {"port": 1,
                  "server": {"path": "fake-server",
                             "mode": "server"},
                  "cmd": ["llama-server", "-m", "fake.gguf"]}
        outs, elapsed = self._run_two(
            [("a", handle), ("b", handle)], delay=0.5)
        self.assertTrue(outs["a"]["ok"], outs["a"])
        self.assertTrue(outs["b"]["ok"], outs["b"])
        # Two 0.5s reads (plus a 0.5s tokenize each) one after
        # the other on the same server: ~2s, not ~1s.
        self.assertGreaterEqual(elapsed, 1.7,
                                "same-server runs overlapped: %.2fs"
                                % elapsed)

    def test_different_server_generations_overlap(self):
        handles = []
        for port in (1, 2):
            handles.append((str(port),
                            {"port": port,
                             "server": {"path": "fake-server",
                                        "mode": "server"},
                             "cmd": ["llama-server", "-m",
                                     "fake.gguf"]}))
        outs, elapsed = self._run_two(handles, delay=0.5)
        self.assertTrue(outs["1"]["ok"], outs["1"])
        self.assertTrue(outs["2"]["ok"], outs["2"])
        # Two 0.5s reads (plus a 0.5s tokenize each) at the same
        # time on two servers: ~1s, not ~2s.
        self.assertLess(elapsed, 1.4,
                        "different-server runs did not overlap: "
                        "%.2fs" % elapsed)

    def test_gpt4all_handles_overlap_but_one_handle_serializes(self):
        def run_pair(handles):
            outs = {}

            def run(name, handle):
                outs[name] = gpt4all_backend.generate_on_handle(
                    handle, "Say something.", 8192, 512)

            threads = [threading.Thread(target=run, args=(n, h),
                                        daemon=True)
                       for n, h in handles]
            started = time.monotonic()
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
            return outs, time.monotonic() - started

        first = {"model": _StubGPTModel(delay=0.5, tag="first"),
                 "path": "/fake/first.gguf", "strategy": None}
        second = {"model": _StubGPTModel(delay=0.5, tag="second"),
                  "path": "/fake/second.gguf", "strategy": None}
        outs, elapsed = run_pair([("a", first), ("b", second)])
        self.assertTrue(outs["a"]["ok"], outs["a"])
        self.assertTrue(outs["b"]["ok"], outs["b"])
        self.assertLess(elapsed, 0.8,
                        "different GPT4All models did not overlap: "
                        "%.2fs" % elapsed)
        outs2, elapsed2 = run_pair([("a", first), ("b", first)])
        self.assertTrue(outs2["a"]["ok"], outs2["a"])
        self.assertTrue(outs2["b"]["ok"], outs2["b"])
        self.assertGreaterEqual(elapsed2, 0.9,
                                "one GPT4All model overlapped itself: "
                                "%.2fs" % elapsed2)


# --- Bigger-brain escalation (V36) -----------------------------------
# Proved with the 3B as stand-in decider: the 8B cannot run in
# this sandbox (4.92 GB, ~2 GB free), so 8B live proof is
# device-gated, never claimed. The pick logic itself — 8B when
# configured and present, else 3B, else the current brain — is
# proved here with fake model files and a stubbed generate.

def _decider_setup(tmp_root, names):
    """A tmp models dir holding the named fake brains, with the
    V32 file check stubbed (a file on disk looks whole) and the
    switch block off. Returns (models_dir, stop) — call stop()
    when done."""
    from test_model_picker import make_models_dir as _mk
    models = _mk(tmp_root, names)
    real_check = runner.check_model_file

    def _fake_check(path):
        try:
            if Path(path).is_file():
                return None
        except Exception:
            pass
        return real_check(path)

    check_patch = mock.patch.object(
        runner, "check_model_file", side_effect=_fake_check)
    check_patch.start()
    block_patch = mock.patch.object(
        brain, "switch_block", return_value=None)
    block_patch.start()

    def stop():
        block_patch.stop()
        check_patch.stop()

    return models, stop


def test_decider_is_8b_when_configured_and_present(tmp_path):
    models, stop = _decider_setup(tmp_path, [BRAIN_8B, BRAIN_3B,
                                             BRAIN_1B])
    try:
        seen = {}

        def gen(route, prompt, max_tokens, temperature=None):
            seen.update(route=route, prompt=prompt,
                        temperature=temperature)
            return {"ok": True, "text": "search",
                    "route": route, "backend": "llama"}

        out = pbmod.decide_with_bigger_brain(
            "Pick one: search, recall, ground, reply.",
            SWITCHES_ON, models_dir=models, generate_fn=gen)
        assert out["ok"] and out["text"] == "search"
        assert out["decider"] == "8B"
        assert seen["route"]["model"] == "dolphin-8b"
        assert seen["temperature"] == 0.0
    finally:
        stop()


def test_decider_is_3b_stand_in_when_no_8b(tmp_path):
    models, stop = _decider_setup(tmp_path, [BRAIN_3B, BRAIN_1B])
    try:
        out = pbmod.decide_with_bigger_brain(
            "Pick one: search, recall, ground, reply.",
            SWITCHES_ON, models_dir=models,
            generate_fn=lambda r, p, m, temperature=None: {
                "ok": True, "text": "recall"})
        assert out["ok"] and out["decider"] == "3B (stand-in)"
    finally:
        stop()


def test_decider_falls_back_to_current_brain(tmp_path):
    models, stop = _decider_setup(tmp_path, [BRAIN_1B])
    try:
        out = pbmod.decide_with_bigger_brain(
            "Pick one: search, recall, ground, reply.",
            SWITCHES_ON, models_dir=models,
            generate_fn=lambda r, p, m, temperature=None: {
                "ok": True, "text": "reply"})
        assert out["ok"] and out["decider"] == "dolphin-1b"
    finally:
        stop()


def test_decider_no_brain_is_ok_false_not_a_crash(tmp_path):
    models, stop = _decider_setup(tmp_path, [])
    try:
        out = pbmod.decide_with_bigger_brain(
            "Pick one: search, recall, ground, reply.",
            SWITCHES_ON, models_dir=models,
            generate_fn=lambda r, p, m, temperature=None: {
                "ok": True, "text": "reply"})
        assert not out["ok"] and out["text"] == ""
        assert "No brain" in out["error"]
    finally:
        stop()


def test_decider_failure_never_fails_the_turn(tmp_path):
    models, stop = _decider_setup(tmp_path, [BRAIN_3B, BRAIN_1B])
    try:
        # The decider raising, and the decider answering
        # not-ok: both come back ok=False, and the decider is
        # still named — the caller falls back to TRY.
        out = pbmod.decide_with_bigger_brain(
            "Pick one.", SWITCHES_ON, models_dir=models,
            generate_fn=lambda r, p, m, temperature=None: 1 / 0)
        assert not out["ok"] and out["decider"] == "3B (stand-in)"
        out = pbmod.decide_with_bigger_brain(
            "Pick one.", SWITCHES_ON, models_dir=models,
            generate_fn=lambda r, p, m, temperature=None: {
                "ok": False, "error": "the brain could not answer"})
        assert not out["ok"]
        assert "could not answer" in out["error"]
        out = pbmod.decide_with_bigger_brain(
            "Pick one.", SWITCHES_ON, models_dir=models,
            generate_fn=lambda r, p, m, temperature=None: {
                "ok": True, "text": "   "})
        assert not out["ok"] and "nothing usable" in out["error"]
        # No prompt at all is the same shape.
        out = pbmod.decide_with_bigger_brain(
            "   ", SWITCHES_ON, models_dir=models)
        assert not out["ok"]
    finally:
        stop()


def test_decider_blocked_by_master_off(tmp_path):
    models, stop = _decider_setup(tmp_path, [BRAIN_3B, BRAIN_1B])
    try:
        with mock.patch.object(
                brain, "switch_block",
                return_value="Master switch is OFF — nothing runs."):
            out = pbmod.decide_with_bigger_brain(
                "Pick one.", SWITCHES_ON, models_dir=models,
                generate_fn=lambda r, p, m, temperature=None: {
                    "ok": True, "text": "reply"})
        assert not out["ok"] and "Master" in out["error"]
    finally:
        stop()


def test_decider_uses_real_generate_path_at_temp_zero(tmp_path):
    # The real brain.generate call, monkeypatched at the seam:
    # temp 0, single-model, on the routed brain — no model is
    # loaded, the call itself is the stub.
    models, stop = _decider_setup(tmp_path, [BRAIN_3B, BRAIN_1B])
    try:
        seen = {}

        def fake_generate(task, prompt, models_dir=None,
                          temperature=None, **kw):
            seen.update(task=task, prompt=prompt,
                        temperature=temperature, kw=kw)
            return {"ok": True, "text": "ground",
                    "route": {"model": "dolphin-3b"}}

        with mock.patch.object(brain, "generate", fake_generate):
            out = pbmod.decide_with_bigger_brain(
                "Pick one: search, recall, ground, reply.",
                SWITCHES_ON, models_dir=models)
        assert out["ok"] and out["text"] == "ground"
        assert out["decider"] == "3B (stand-in)"
        assert seen["temperature"] == 0.0
        assert seen["kw"].get("force_single") is True
    finally:
        stop()


if __name__ == "__main__":
    unittest.main()
