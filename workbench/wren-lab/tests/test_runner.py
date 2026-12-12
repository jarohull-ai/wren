"""Tests for tools/runner.py server startup (Fix 5).

Stdlib unittest only. No real server is started: Popen and the
health wait are faked, so these tests run in seconds. Invented
examples only. Genderless language throughout.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import runner  # noqa: E402


class GenerateProgressTestCase(unittest.TestCase):
    def test_progress_reported_after_each_chunk(self):
        """Finding 7: a long answer reports after each chunk lands
        (parts, words so far, tokens, elapsed) instead of silence
        until the merged text returns."""
        calls = [
            {"ok": True, "text": "first part here",
             "truncated": True, "stop_type": "limit",
             "model_output_tokens": 10, "elapsed_seconds": 5.0},
            {"ok": True, "text": "second part done",
             "truncated": False, "stop_type": "eos",
             "model_output_tokens": 8, "elapsed_seconds": 4.0},
        ]
        seen = []
        handle = {"port": 12345,
                  "server": {"path": "/fake", "mode": "server"},
                  "cmd": []}
        with mock.patch.object(runner, "_post_completion",
                               side_effect=calls):
            result = runner.generate_on_server(
                handle, "tell me a long story", 4096, 512,
                max_continuations=3,
                on_progress=seen.append)
        self.assertTrue(result["ok"])
        self.assertIn("second part done", result["text"])
        self.assertEqual([s["parts"] for s in seen], [1, 2])
        self.assertEqual(seen[0]["words"], 3)
        self.assertEqual(seen[1]["words"], 6)
        self.assertEqual(seen[1]["tokens"], 18)
        self.assertAlmostEqual(seen[1]["elapsed_seconds"], 9.0)

    def test_failing_progress_callback_never_kills_generation(self):
        """Progress is a courtesy: a callback that raises must
        not lose the answer."""
        calls = [
            {"ok": True, "text": "only part",
             "truncated": False, "stop_type": "eos",
             "model_output_tokens": 5, "elapsed_seconds": 1.0},
        ]
        handle = {"port": 12345,
                  "server": {"path": "/fake", "mode": "server"},
                  "cmd": []}

        def _boom(_progress):
            raise RuntimeError("progress display broke")

        with mock.patch.object(runner, "_post_completion",
                               side_effect=calls):
            result = runner.generate_on_server(
                handle, "hello", 4096, 512,
                max_continuations=3, on_progress=_boom)
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "only part")


class RealTokeniserTestCase(unittest.TestCase):
    """Fixer #1 (research note #34): the FINAL prompt is
    verified against the running server's real tokeniser
    before sending, because chars/4 undercounts dense text
    by ~43% — the gap that refused every 1B memory turn
    (defect D). When the server cannot be asked, the
    estimate stands and the method says so; a turn is never
    blocked by the measuring itself."""

    def test_count_tokens_real_returns_none_without_a_server(self):
        # Port 1 listens to nothing: no crash, no guessed
        # count, just None.
        self.assertIsNone(runner.count_tokens_real("hello", 1))

    def test_shed_falls_back_to_estimate_without_a_server(self):
        text, method, real = runner._shed_to_real_budget(
            "a short prompt", 1536, 512, 1)
        self.assertEqual(text, "a short prompt")
        self.assertEqual(method, "estimate")
        self.assertIsNone(real)

    def test_generate_reports_estimate_method_without_a_server(self):
        calls = [{"ok": True, "text": "the roof is metal",
                  "truncated": False, "stop_type": "eos",
                  "model_output_tokens": 5, "elapsed_seconds": 1.0}]
        handle = {"port": 1,
                  "server": {"path": "/fake", "mode": "server"},
                  "cmd": []}
        with mock.patch.object(runner, "_post_completion",
                               side_effect=calls):
            result = runner.generate_on_server(
                handle, "What is the roof?", 1536, 512)
        self.assertTrue(result["ok"])
        self.assertEqual(result["prompt_tokens_method"], "estimate")
        self.assertEqual(result["prompt_tokens"],
                         result["prompt_estimate_tokens"])

    def test_verifier_sheds_one_block_when_the_real_count_is_over(self):
        # The chars/4 estimate fits (a short prompt), but the
        # real tokeniser says over budget — one context line
        # sheds and the turn goes through with the method
        # recorded as real.
        prompt = ("Memory row one about the garden.\n"
                  "Memory row two about the shed.\n\n"
                  "What does Mara like?")
        handle = {"port": 1,
                  "server": {"path": "/fake", "mode": "server"},
                  "cmd": []}
        calls = [{"ok": True, "text": "Mara likes blueberry bread.",
                  "truncated": False, "stop_type": "eos",
                  "model_output_tokens": 5, "elapsed_seconds": 1.0}]
        counts = [2000, 900]
        with mock.patch.object(
                runner, "count_tokens_real",
                side_effect=lambda *a, **k: counts.pop(0)), \
                mock.patch.object(runner, "_post_completion",
                                  side_effect=calls):
            result = runner.generate_on_server(
                handle, prompt, 1536, 512)
        self.assertTrue(result["ok"])
        self.assertEqual(result["prompt_tokens_method"], "real")
        self.assertEqual(result["prompt_tokens"], 900)

    def test_verifier_refuses_when_even_the_bare_request_is_over(self):
        prompt = ("Memory row one about the garden.\n\n"
                  "What does Mara like?")
        handle = {"port": 1,
                  "server": {"path": "/fake", "mode": "server"},
                  "cmd": []}
        with mock.patch.object(
                runner, "count_tokens_real",
                return_value=1500):
            result = runner.generate_on_server(
                handle, prompt, 1536, 512)
        self.assertFalse(result["ok"])
        self.assertIn("measured 1500 tokens", result["error"])
        self.assertIn("1024", result["error"])


def _write_valid_gguf_header(path):
    """A tiny GGUF file whose header reads as a real model
    (magic, version 3, one metadata entry, one tensor of
    1,000,000 parameters) — enough for the V31 pre-check to
    pass, without writing a multi-GB model."""
    import struct
    data = bytearray()
    data += b"GGUF"
    data += struct.pack("<I", 3)
    data += struct.pack("<Q", 1)
    data += struct.pack("<Q", 1)
    key = b"general.architecture"
    data += struct.pack("<Q", len(key))
    data += key
    data += struct.pack("<I", 8)
    data += struct.pack("<Q", 5)
    data += b"llama"
    tname = b"token_embd.weight"
    data += struct.pack("<Q", len(tname))
    data += tname
    data += struct.pack("<I", 1)
    data += struct.pack("<Q", 1_000_000)
    data += struct.pack("<I", 0)
    data += struct.pack("<Q", 0)
    Path(path).write_bytes(bytes(data))



def _server_launches(popen):
    """Popen calls that actually launched a server binary — not
    the once-per-process orphan scan's ``ps`` (subprocess.run
    goes through Popen), which lands in whichever test runs
    first and makes a raw call_count order-dependent."""
    return [c for c in popen.call_args_list
            if "llama-server" in str(c.args[0][0])]


class StartServerTestCase(unittest.TestCase):
    def setUp(self):
        # A real model file: the pre-check rejects a path that
        # is not a file (and, since V31, a file whose header
        # does not read as a model) before any server is
        # launched, so these tests use a file that passes it.
        self._tmp = tempfile.TemporaryDirectory()
        self.model = str(Path(self._tmp.name) / "TestBrain.gguf")
        _write_valid_gguf_header(self.model)
        # V32 fingerprint pinning refuses even a valid-header
        # file that is not a whole model — the same stub the
        # scheduler, parallel-brains and multimodel suites use:
        # a file on disk looks whole, a missing file still goes
        # through the real check. File validation itself stays
        # proven by test_runner with real files.
        real = runner.check_model_file

        def _fake(path):
            try:
                if Path(path).is_file():
                    return None
            except Exception:
                pass
            return real(path)

        self._check_patcher = mock.patch.object(
            runner, "check_model_file", side_effect=_fake)
        self._check_patcher.start()
        # Successful fake starts register in _ACTIVE_SERVERS —
        # clear them here so a test that starts a server never
        # leaks it into the next test file in the same process
        # (V30: two tests asserted "no servers running" and saw
        # these leftovers when the files ran in a different order).
        self._saved_servers = dict(runner._ACTIVE_SERVERS)
        runner._ACTIVE_SERVERS.clear()

    def tearDown(self):
        self._check_patcher.stop()
        runner._ACTIVE_SERVERS.clear()
        runner._ACTIVE_SERVERS.update(self._saved_servers)
        self._tmp.cleanup()

    def test_exited_server_is_retried_once(self):
        """Fix 5: a server that EXITS during startup with a
        transient cause (the observed case is a port taken
        between the check and the bind) is tried once more on
        a fresh port. The final message names the cause and
        the retry. (An out-of-memory kill, exit -9, is NOT
        retried — retrying it just repeats it — so the retry
        case uses exit 1, whose unrecognised log tail reads
        as transient. A bad model path no longer reaches this
        far: the V30 pre-check fails it before any launch —
        see test_runner_diagnostics.py.)"""
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = 1
        fake_proc.returncode = 1
        fake_server = {"path": "/fake/llama-server", "mode": "server"}
        with mock.patch.object(runner, "find_server",
                               return_value=fake_server), \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc) as popen:
            result = runner.start_server(self.model, 1024)
        self.assertEqual(len(_server_launches(popen)), 2)
        self.assertFalse(result["ok"])
        self.assertIn("exit code 1", result["error"])
        self.assertIn("Retried once", result["error"])
        self.assertIn("No text was generated", result["error"])

    def test_alive_but_unhealthy_server_is_not_retried(self):
        """Fix 5: a server that stays alive but never answers
        healthy is NOT retried — a second 600s wait would not
        help, so the failure comes back after the first wait."""
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        fake_server = {"path": "/fake/llama-server", "mode": "server"}
        with mock.patch.object(runner, "find_server",
                               return_value=fake_server), \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc) as popen, \
             mock.patch.object(
                 runner, "_wait_until_healthy",
                 return_value="llama-server did not become healthy "
                              "within 600s. Last command: fake"):
            result = runner.start_server(self.model, 1024)
        self.assertEqual(len(_server_launches(popen)), 1)
        self.assertFalse(result["ok"])
        self.assertIn("did not become healthy", result["error"])
        self.assertNotIn("Retried once", result["error"])

    def test_free_ram_figure_is_measured(self):
        """The free-RAM figure in failure messages is a real
        measurement, not a guess."""
        free = runner._free_ram_gb()
        self.assertIsNotNone(free)
        self.assertGreater(free, 0)
        self.assertIn("Free RAM:", runner._ram_note())

    def test_gpu_start_failure_falls_back_to_cpu(self):
        """A laptop whose discrete card powered off (or whose
        CUDA build refuses the card): the graphics-card runner
        is installed but cannot start. The model still answers,
        on the CPU, and the note says which binary ran it —
        instead of failing outright."""
        dying = mock.Mock()
        dying.poll.return_value = -9
        dying.returncode = -9
        healthy = mock.Mock()
        healthy.poll.return_value = None
        gpu_server = {"path": "/fake/bin/gpu/llama-server",
                      "mode": "server"}
        cpu_server = {"path": "/fake/bin/llama-server",
                      "mode": "server"}

        def _find(kind="cpu", backend=None):
            if kind == "gpu" and backend == "vulkan":
                return None  # no Vulkan spare in this world
            return gpu_server if kind == "gpu" else cpu_server

        def _popen(cmd, **kw):
            # The GPU binary's start dies; the CPU one lives.
            # (V33: the commands are told apart by the binary
            # path, not by -ngl — the GPU command no longer
            # carries -ngl 999; auto-fit decides the layers.)
            return dying if "/gpu/" in cmd[0] else healthy

        # Two health checks, not three (V36): an exit -9 is
        # an out-of-memory kill and is NOT retried, so the flow
        # is the graphics-card attempt once, then the fallback
        # once. (The extra fail was the old GPU retry, which
        # the -9 rule removed.)
        health = ["llama-server exited during startup (exit code -9).",
                  None]
        with mock.patch.object(runner, "find_server",
                               side_effect=_find), \
             mock.patch("subprocess.Popen",
                        side_effect=_popen) as popen, \
             mock.patch.object(runner, "_wait_until_healthy",
                               side_effect=health), \
             mock.patch("time.sleep"):
            result = runner.start_server(self.model, 1024,
                                         device="gpu")
        self.assertTrue(result["ok"])
        self.assertEqual(result["device"], "cpu")
        self.assertIn("could not start", result["device_note"])
        self.assertIn("CPU instead", result["device_note"])
        self.assertEqual(len(_server_launches(popen)), 2)

    def test_gpu_and_cpu_both_failing_names_both(self):
        """When the CPU fallback fails too, the error names
        both failures — never a silent CPU run, never a bare
        GPU error."""
        dying = mock.Mock()
        dying.poll.return_value = -9
        dying.returncode = -9
        gpu_server = {"path": "/fake/bin/gpu/llama-server",
                      "mode": "server"}
        cpu_server = {"path": "/fake/bin/llama-server",
                      "mode": "server"}

        def _find(kind="cpu", backend=None):
            if kind == "gpu" and backend == "vulkan":
                return None  # no Vulkan spare in this world
            return gpu_server if kind == "gpu" else cpu_server

        with mock.patch.object(runner, "find_server",
                               side_effect=_find), \
             mock.patch("subprocess.Popen",
                        return_value=dying) as popen, \
             mock.patch.object(
                 runner, "_wait_until_healthy",
                 return_value="llama-server exited during startup "
                              "(exit code -9)."), \
             mock.patch("time.sleep"):
            result = runner.start_server(self.model, 1024,
                                         device="gpu")
        self.assertFalse(result["ok"])
        self.assertIn("CPU fallback also failed", result["error"])
        self.assertIn("No text was generated", result["error"])
        # Two server launches (V36): GPU once, CPU once —
        # an exit -9 is not retried, so the old count of 4
        # (two attempts each) no longer applies.
        self.assertEqual(len(_server_launches(popen)), 2)

    def test_gpu_start_failure_falls_back_to_vulkan_spare(self):
        """A future card the CUDA build cannot load (Bunny, Nov
        16 ~19:41): the CUDA runner exits at startup, the
        Vulkan spare runs the model instead — before the CPU
        is ever tried. The note says which binary ran it."""
        dying = mock.Mock()
        dying.poll.return_value = -9
        dying.returncode = -9
        healthy = mock.Mock()
        healthy.poll.return_value = None
        cuda_server = {"path": "/fake/bin/gpu/llama-server",
                       "mode": "server"}
        vulkan_server = {"path": "/fake/bin/gpu-vulkan/llama-server",
                         "mode": "server"}
        cpu_server = {"path": "/fake/bin/llama-server",
                      "mode": "server"}

        def _find(kind="cpu", backend=None):
            if kind == "gpu" and backend == "vulkan":
                return vulkan_server
            return cuda_server if kind == "gpu" else cpu_server

        def _popen(cmd, **kw):
            # The CUDA binary dies; the Vulkan spare lives.
            return dying if cmd[0] == cuda_server["path"] else healthy

        # Two health checks, not three (V36): an exit -9 is
        # an out-of-memory kill and is NOT retried, so the flow
        # is the graphics-card attempt once, then the fallback
        # once. (The extra fail was the old GPU retry, which
        # the -9 rule removed.)
        health = ["llama-server exited during startup (exit code -9).",
                  None]
        with mock.patch.object(runner, "find_server",
                               side_effect=_find), \
             mock.patch("subprocess.Popen",
                        side_effect=_popen) as popen, \
             mock.patch.object(runner, "_wait_until_healthy",
                               side_effect=health), \
             mock.patch("time.sleep"):
            result = runner.start_server(self.model, 1024,
                                         device="gpu")
        self.assertTrue(result["ok"])
        self.assertEqual(result["device"], "gpu")
        self.assertEqual(result["server"], vulkan_server["path"])
        self.assertIn("Vulkan runner instead", result["device_note"])
        self.assertEqual(len(_server_launches(popen)), 2)

    def test_gpu_and_vulkan_both_failing_falls_back_to_cpu(self):
        """CUDA and Vulkan both refuse the card: the model
        still answers, on the CPU, and the note names both
        failures — never a silent CPU run."""
        dying = mock.Mock()
        dying.poll.return_value = -9
        dying.returncode = -9
        healthy = mock.Mock()
        healthy.poll.return_value = None
        cuda_server = {"path": "/fake/bin/gpu/llama-server",
                       "mode": "server"}
        vulkan_server = {"path": "/fake/bin/gpu-vulkan/llama-server",
                         "mode": "server"}
        cpu_server = {"path": "/fake/bin/llama-server",
                      "mode": "server"}

        def _find(kind="cpu", backend=None):
            if kind == "gpu" and backend == "vulkan":
                return vulkan_server
            return cuda_server if kind == "gpu" else cpu_server

        def _popen(cmd, **kw):
            # Both graphics-card binaries die; the CPU lives.
            # (V33 removed -ngl from the GPU command, so the
            # old "-ngl" in cmd test never matched — tell them
            # apart by the binary path, like the other tests.)
            return (dying if cmd[0] in (cuda_server["path"],
                                        vulkan_server["path"])
                    else healthy)

        # Three health checks (V36): CUDA fails, Vulkan fails,
        # the CPU inside the Vulkan retry answers — the outer
        # CPU fallback never runs.
        health = ["llama-server exited during startup (exit code -9).",
                  "llama-server exited during startup (exit code -9).",
                  None]
        with mock.patch.object(runner, "find_server",
                               side_effect=_find), \
             mock.patch("subprocess.Popen",
                        side_effect=_popen) as popen, \
             mock.patch.object(runner, "_wait_until_healthy",
                               side_effect=health), \
             mock.patch("time.sleep"):
            result = runner.start_server(self.model, 1024,
                                         device="gpu")
        self.assertTrue(result["ok"])
        self.assertEqual(result["device"], "cpu")
        self.assertIn("Vulkan runner could not start either",
                      result["device_note"])
        self.assertIn("CPU instead", result["device_note"])
        self.assertEqual(len(_server_launches(popen)), 3)

    def test_vulkan_primary_failure_does_not_retry_itself(self):
        """The primary runner IS the Vulkan one and it cannot
        start: the spare lookup finds the same binary, so it
        must not be retried — straight to the CPU."""
        dying = mock.Mock()
        dying.poll.return_value = -9
        dying.returncode = -9
        healthy = mock.Mock()
        healthy.poll.return_value = None
        vulkan_server = {"path": "/fake/bin/gpu-vulkan/llama-server",
                         "mode": "server"}
        cpu_server = {"path": "/fake/bin/llama-server",
                      "mode": "server"}

        def _find(kind="cpu", backend=None):
            # The Vulkan binary is both the primary and the
            # spare (same path) — the guard must catch that.
            if kind == "gpu":
                return vulkan_server
            return cpu_server

        def _popen(cmd, **kw):
            return dying if "-ngl" in cmd else healthy

        # Two health checks, not three (V36): an exit -9 is
        # an out-of-memory kill and is NOT retried, so the flow
        # is the graphics-card attempt once, then the fallback
        # once. (The extra fail was the old GPU retry, which
        # the -9 rule removed.)
        health = ["llama-server exited during startup (exit code -9).",
                  None]
        with mock.patch.object(runner, "find_server",
                               side_effect=_find), \
             mock.patch("subprocess.Popen",
                        side_effect=_popen) as popen, \
             mock.patch.object(runner, "_wait_until_healthy",
                               side_effect=health), \
             mock.patch("time.sleep"):
            result = runner.start_server(self.model, 1024,
                                         device="gpu")
        self.assertTrue(result["ok"])
        self.assertEqual(result["device"], "cpu")
        self.assertIn("could not start", result["device_note"])
        self.assertNotIn("Vulkan runner instead",
                         result["device_note"])
        self.assertEqual(len(_server_launches(popen)), 2)


class ServerReuseTestCase(unittest.TestCase):
    """server_for() reuse (V19): a model loaded at startup stays
    loaded across generations — generate_with_server must not
    kill a held server, and a vision server (with mmproj) is
    not the same server as a text server for the same file.

    No real server is started: held servers are fake records
    in _ACTIVE_SERVERS, generate_on_server is faked, and the
    vision HTTP reply is faked.
    """

    def setUp(self):
        self._saved = dict(runner._ACTIVE_SERVERS)
        runner._ACTIVE_SERVERS.clear()

    def tearDown(self):
        runner._ACTIVE_SERVERS.clear()
        runner._ACTIVE_SERVERS.update(self._saved)

    def _held(self, port, model, mmproj=None):
        handle = {"port": port,
                  "server": {"path": "/fake/llama-server",
                             "mode": "server"},
                  "proc": None, "model": model, "cmd": [],
                  "mmproj": mmproj}
        runner._ACTIVE_SERVERS[port] = handle
        return handle

    def test_server_for_returns_held_server_without_restart(self):
        handle = self._held(19191, "/tmp/x.gguf")
        with mock.patch.object(runner, "start_server") as started:
            got = runner.server_for("/tmp/x.gguf", 4096)
        started.assert_not_called()
        self.assertTrue(got["ok"])
        self.assertTrue(got["already"])
        self.assertIs(got["handle"], handle)
        self.assertEqual(got["port"], 19191)

    def test_server_for_restarts_a_dead_held_server(self):
        """A laptop that slept: the held server's process died
        while held. server_for drops the stale record and
        starts fresh instead of answering against a dead port."""
        dead_proc = mock.Mock()
        dead_proc.poll.return_value = 1
        handle = self._held(19191, "/tmp/x.gguf")
        handle["proc"] = dead_proc
        fresh = {"ok": True, "handle": {"port": 19192},
                 "port": 19192, "server": "/fake/llama-server",
                 "server_mode": "server", "device": "cpu",
                 "device_note": ""}
        with mock.patch.object(runner, "start_server",
                               return_value=fresh) as started:
            got = runner.server_for("/tmp/x.gguf", 4096)
        started.assert_called_once()
        self.assertTrue(got["ok"])
        self.assertFalse(got.get("already"))
        self.assertNotIn(19191, runner._ACTIVE_SERVERS)

    def test_server_for_mmproj_mismatch_does_not_reuse_text_server(self):
        self._held(19191, "/tmp/x.gguf", mmproj=None)
        with mock.patch.object(runner, "find_server",
                               return_value=None), \
             mock.patch.object(runner, "check_model_file",
                               return_value=None):
            got = runner.server_for("/tmp/x.gguf", 4096,
                                    mmproj="/tmp/x.mmproj")
        self.assertFalse(got["ok"])
        self.assertIn("No llama-server", got["error"])

    def test_generate_with_server_keeps_a_held_server(self):
        handle = self._held(19191, "/tmp/x.gguf")
        canned = {"ok": True, "text": "hello", "truncated": False}
        with mock.patch.object(runner, "generate_on_server",
                               return_value=canned) as gen:
            result = runner.generate_with_server(
                "/tmp/x.gguf", "hi", 4096, 256)
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "hello")
        gen.assert_called_once()
        self.assertIn(19191, runner._ACTIVE_SERVERS)
        self.assertIs(runner._ACTIVE_SERVERS[19191], handle)

    def test_generate_with_server_without_a_held_server_fails_plainly(self):
        with mock.patch.object(runner, "find_server",
                               return_value=None), \
             mock.patch.object(runner, "check_model_file",
                               return_value=None):
            result = runner.generate_with_server(
                "/tmp/x.gguf", "hi", 4096, 256)
        self.assertFalse(result["ok"])
        self.assertIn("No llama-server", result["error"])
        self.assertEqual(runner._ACTIVE_SERVERS, {})

    def test_generate_vision_keeps_a_held_vision_server(self):
        handle = self._held(19192, "/tmp/vl.gguf",
                            mmproj="/tmp/vl.mmproj")
        body = json.dumps({
            "choices": [{"message": {"content": "a cat on a mat"},
                         "finish_reason": "stop"}],
            "usage": {"completion_tokens": 5}}).encode()

        class FakeResp:
            def read(self):
                return body

            def close(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch.object(
                runner, "read_image_data_uri",
                return_value=("data:image/png;base64,AAA", None)), \
            mock.patch.object(runner.urllib.request, "urlopen",
                              return_value=FakeResp()):
            result = runner.generate_vision(
                "/tmp/vl.gguf", "/tmp/vl.mmproj", "/tmp/cat.png",
                "what is in this picture?", 4096, 256)
        self.assertTrue(result["ok"], result)
        self.assertIn("a cat", result["text"])
        self.assertIn(19192, runner._ACTIVE_SERVERS)
        self.assertIs(runner._ACTIVE_SERVERS[19192], handle)


class IsRunnableFileTestCase(unittest.TestCase):
    # V40.1 (Nov 24, 2026): os.access(X_OK) is meaningless on
    # Windows — it returns True for ANY existing file — so a
    # Linux ELF in a Windows tree passed the "executable"
    # check and failed only at spawn (the tester incident).
    # On Windows a candidate must be a .exe with MZ magic.
    def test_windows_exe_with_mz_magic_is_runnable(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "llama-server.exe"
            p.write_bytes(b"MZ fake windows")
            self.assertTrue(
                runner.is_runnable_file(p, is_windows=True))

    def test_windows_elf_is_not_runnable(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "llama-server"
            p.write_bytes(b"\x7fELF fake linux")
            self.assertFalse(
                runner.is_runnable_file(p, is_windows=True))

    def test_windows_exe_without_mz_is_not_runnable(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "llama-server.exe"
            p.write_bytes(b"not a PE file")
            self.assertFalse(
                runner.is_runnable_file(p, is_windows=True))

    def test_missing_file_is_not_runnable(self):
        self.assertFalse(runner.is_runnable_file(
            "/definitely/not/there/llama-server.exe",
            is_windows=True))
        self.assertFalse(runner.is_runnable_file(
            "/definitely/not/there/llama-server",
            is_windows=False))

    def test_posix_uses_the_exec_bit(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "llama-server"
            p.write_bytes(b"#!/bin/sh\n")
            p.chmod(0o644)
            self.assertFalse(
                runner.is_runnable_file(p, is_windows=False))
            p.chmod(0o755)
            self.assertTrue(
                runner.is_runnable_file(p, is_windows=False))


if __name__ == "__main__":
    unittest.main()
