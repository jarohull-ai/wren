"""V33 runner gaps: the tests for what the comprehensive sweep
left open and V33 built in tools/runner.py.

- Gap 1: runtime no-AVX2 refusal in start_server (install-time
  only before V33).
- Gap 4: Windows 11 Smart App Control diagnosis (exit
  0xC0E90002) + the launch-time permission-error branch.
- Gap 6: runner re-validation at every start (cheap --version
  re-check when the record is missing or the binary changed).
- Gap 7: no -ngl on the GPU path (auto-fit) — the command test
  itself lives in tests/test_gpu.py; this file checks the
  CPU-with-GPU-binary -ngl 0 is untouched.
- Gap 8: pre-launch RAM fit check as a WARNING only — it never
  refuses, and the start still goes ahead.
- Gap 10: diagnosis branch for unknown architecture /
  unsupported model version.
- Gap 11: split-GGUF shard message.
- Gap 17: Windows Job Object for orphan servers (non-Windows
  behaviour here; the Windows attach cannot run in this
  sandbox).
"""

import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import gen_slots
from tools import runner
from tools import runner_choice as rc
from tests.fake_gguf import make_fake_gguf


def _tiny_gguf_with_kv(path, blocks, kv_heads, head_dim):
    """A minimal valid GGUF whose header carries the three
    llama.* KV keys, so _gguf_kv_bytes_per_token can be proven
    against known numbers. One tiny tensor; the file is a few
    hundred bytes."""
    data = bytearray()
    data += b"GGUF"
    data += struct.pack("<I", 3)
    data += struct.pack("<Q", 1)   # one tensor
    data += struct.pack("<Q", 4)   # four metadata entries
    for key, value in (
            ("general.architecture", "llama"),
            ("llama.block_count", blocks),
            ("llama.attention.head_count_kv", kv_heads),
            ("llama.attention.head_dim", head_dim)):
        kb = key.encode()
        data += struct.pack("<Q", len(kb))
        data += kb
        if isinstance(value, str):
            data += struct.pack("<I", 8)
            vb = value.encode()
            data += struct.pack("<Q", len(vb))
            data += vb
        else:
            data += struct.pack("<I", 4)
            data += struct.pack("<I", value)
    tname = b"token_embd.weight"
    data += struct.pack("<Q", len(tname))
    data += tname
    data += struct.pack("<I", 1)
    data += struct.pack("<Q", 1_000_000)
    data += struct.pack("<I", 12)  # Q4_K
    data += struct.pack("<Q", 0)
    pad = (-len(data)) % 32
    data += b"\x00" * pad
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(bytes(data))
        f.truncate(1024 * 1024)
    return Path(path)


class Avx2RefusalTest(unittest.TestCase):
    def test_refuses_when_no_avx2(self):
        with mock.patch.object(
                gen_slots, "probe_hardware",
                return_value={"has_avx2": False}):
            msg = runner.llama_avx2_refusal()
        self.assertIsNotNone(msg)
        self.assertIn("AVX2", msg)
        self.assertIn("GPT4All", msg)

    def test_passes_when_avx2_present(self):
        with mock.patch.object(
                gen_slots, "probe_hardware",
                return_value={"has_avx2": True}):
            self.assertIsNone(runner.llama_avx2_refusal())

    def test_passes_when_unknown(self):
        with mock.patch.object(
                gen_slots, "probe_hardware",
                return_value={"has_avx2": None}):
            self.assertIsNone(runner.llama_avx2_refusal())

    def test_env_override_allows(self):
        with mock.patch.object(
                gen_slots, "probe_hardware",
                return_value={"has_avx2": False}), \
                mock.patch.dict(os.environ,
                                {"WREN_ALLOW_LLAMA_NO_AVX2": "1"}):
            self.assertIsNone(runner.llama_avx2_refusal())

    def test_file_override_allows(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "self").mkdir()
            (base / "self" / "allow-llama-no-avx2.json").write_text(
                json.dumps({"allowed": True}), encoding="utf-8")
            with mock.patch.object(
                    gen_slots, "probe_hardware",
                    return_value={"has_avx2": False}), \
                    mock.patch.object(runner, "BASE", base):
                self.assertIsNone(runner.llama_avx2_refusal())

    def test_start_server_refuses_before_launch(self):
        # The refusal fires in start_server, before any binary
        # is launched: the fake server is never started.
        # find_generic_server is patched too: since the
        # hardware-swap build (Nov 21) a plain runner sits in
        # bin/, and start_server would switch to it instead of
        # refusing — the test's condition is "no plain runner
        # installed", so the fake must cover that path as well.
        with mock.patch.object(
                gen_slots, "probe_hardware",
                return_value={"has_avx2": False}), \
                mock.patch.object(runner, "check_model_file",
                                  return_value=None), \
                mock.patch.object(
                    runner, "find_server",
                    return_value={"path": "/fake/bin/llama-server",
                                  "mode": "server", "kind": "cpu"}), \
                mock.patch.object(
                    runner, "find_generic_server",
                    return_value=None), \
                mock.patch.object(
                    runner, "revalidate_runner") as reval:
            out = runner.start_server("/m/model.gguf", 4096)
        self.assertFalse(out["ok"])
        self.assertIn("AVX2", out["error"])
        self.assertIn("GPT4All", out["error"])
        # The re-validation never ran: the refusal came first.
        reval.assert_not_called()


class RevalidateRunnerTest(unittest.TestCase):
    def _version_run(self, version="version: 1234 (test)"):
        run = mock.Mock()
        run.return_value = mock.Mock(
            returncode=0,
            stdout=(version + "\n").encode("utf-8"))
        return run

    def test_matching_record_skips_version_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "llama-server"
            binary.write_bytes(b"fake")
            binary.chmod(0o755)
            st = binary.stat()
            rc.record_runner_build(
                base, str(binary), version="version: 1",
                tag="b12359", verified=True, real_load=True,
                source="test", size=st.st_size, mtime=st.st_mtime)
            run = mock.Mock(side_effect=AssertionError(
                "--version must not run when the record matches"))
            server = {"path": str(binary), "mode": "server",
                      "kind": "cpu"}
            with mock.patch.object(runner, "BASE", base):
                self.assertIsNone(
                    runner.revalidate_runner(server, run=run))
            run.assert_not_called()

    def test_missing_record_runs_version_and_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "llama-server"
            binary.write_bytes(b"fake")
            binary.chmod(0o755)
            run = self._version_run()
            server = {"path": str(binary), "mode": "server",
                      "kind": "cpu"}
            with mock.patch.object(runner, "BASE", base):
                self.assertIsNone(
                    runner.revalidate_runner(server, run=run))
            run.assert_called_once()
            rec = rc.read_record(base)
            self.assertEqual(rec["runner_path"], str(binary))
            self.assertEqual(rec["runner_version"],
                             "version: 1234 (test)")
            self.assertEqual(rec["runner_size"],
                             binary.stat().st_size)
            # A second call now skips the run: the record matches.
            run2 = mock.Mock(side_effect=AssertionError(
                "second run must be skipped"))
            with mock.patch.object(runner, "BASE", base):
                self.assertIsNone(
                    runner.revalidate_runner(server, run=run2))

    def test_changed_binary_is_rechecked(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "llama-server"
            binary.write_bytes(b"v1")
            binary.chmod(0o755)
            st = binary.stat()
            rc.record_runner_build(
                base, str(binary), version="version: 1",
                tag="b12359", verified=True, real_load=True,
                source="test", size=st.st_size, mtime=st.st_mtime)
            binary.write_bytes(b"v2-longer-binary")
            run = self._version_run("version: 2")
            server = {"path": str(binary), "mode": "server",
                      "kind": "cpu"}
            with mock.patch.object(runner, "BASE", base):
                self.assertIsNone(
                    runner.revalidate_runner(server, run=run))
            run.assert_called_once()
            self.assertEqual(rc.read_record(base)["runner_version"],
                             "version: 2")

    def test_version_failure_refuses_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "llama-server"
            binary.write_bytes(b"fake")
            binary.chmod(0o755)
            run = mock.Mock()
            run.return_value = mock.Mock(returncode=1, stdout=b"")
            server = {"path": str(binary), "mode": "server",
                      "kind": "cpu"}
            with mock.patch.object(runner, "BASE", base):
                msg = runner.revalidate_runner(server, run=run)
            self.assertIsNotNone(msg)
            self.assertIn("cannot start", msg)
            self.assertIn("Reinstall the runner", msg)

    def test_gpu_binary_is_not_revalidated(self):
        run = mock.Mock(side_effect=AssertionError(
            "GPU binaries are not recorded, so no --version runs"))
        server = {"path": "/fake/bin/gpu/llama-server",
                  "mode": "server", "kind": "gpu"}
        self.assertIsNone(runner.revalidate_runner(server, run=run))
        run.assert_not_called()

    def test_version_read_from_stderr(self):
        # V33: llama-server prints --version to STDERR, not
        # stdout — a stdout-only reader returns "" for a good
        # runner and every start is refused. The real binary
        # in this tree prints there too.
        run = mock.Mock()
        run.return_value = mock.Mock(
            returncode=0, stdout=b"",
            stderr=b"version: 0.8.0-dev (build 1)\n")
        self.assertEqual(
            runner._runner_version_output("/fake/llama-server",
                                          run=run),
            "version: 0.8.0-dev (build 1)")
        # Stdout still wins when it has the version.
        run.return_value = mock.Mock(
            returncode=0, stdout=b"version: 1.0\n", stderr=b"")
        self.assertEqual(
            runner._runner_version_output("/fake/llama-server",
                                          run=run),
            "version: 1.0")


class RamFitWarningTest(unittest.TestCase):
    def test_warns_when_it_will_not_fit(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "model.gguf"
            model.write_bytes(b"x" * (1024 * 1024))
            with mock.patch.object(runner, "_free_ram_gb",
                                  return_value=0.5):
                msg = runner.ram_fit_warning(model, 8192)
        self.assertIsNotNone(msg)
        self.assertIn("0.5 GB is free", msg)
        self.assertIn("will still be tried", msg)
        self.assertIn("smallest brain", msg)
        self.assertIn("smaller context", msg)

    def test_silent_when_it_fits(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "model.gguf"
            model.write_bytes(b"x" * (1024 * 1024))
            with mock.patch.object(runner, "_free_ram_gb",
                                  return_value=100.0):
                self.assertIsNone(runner.ram_fit_warning(model, 8192))

    def test_silent_when_free_ram_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "model.gguf"
            model.write_bytes(b"x" * (1024 * 1024))
            with mock.patch.object(runner, "_free_ram_gb",
                                  return_value=None):
                self.assertIsNone(runner.ram_fit_warning(model, 8192))

    def test_kv_from_header(self):
        # 2 layers x 4 KV heads x 64 head dim x K+V x 2 bytes
        # = 2048 bytes per token.
        with tempfile.TemporaryDirectory() as tmp:
            model = _tiny_gguf_with_kv(Path(tmp) / "m.gguf",
                                       blocks=2, kv_heads=4,
                                       head_dim=64)
            self.assertEqual(
                runner._gguf_kv_bytes_per_token(model), 2048)

    def test_kv_default_for_unreadable_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "m.gguf"
            model.write_bytes(b"not a gguf at all")
            self.assertEqual(
                runner._gguf_kv_bytes_per_token(model),
                runner._KV_BYTES_PER_TOKEN_DEFAULT)

    def test_warning_is_not_a_refusal(self):
        # The warning travels on a successful start, and the
        # start still happens: prove it through start_server
        # with a stubbed healthy launch.
        with tempfile.TemporaryDirectory() as tmp:
            model = make_fake_gguf(
                Path(tmp) / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
            server = {"path": "/fake/bin/llama-server",
                      "mode": "server", "kind": "cpu"}
            fake_proc = mock.Mock()
            fake_proc.poll.return_value = None
            with mock.patch.object(
                    runner, "check_model_file",
                    return_value=None), \
                    mock.patch.object(
                        runner, "_free_ram_gb",
                        return_value=0.1), \
                    mock.patch.object(
                        gen_slots, "probe_hardware",
                        return_value={"has_avx2": True}), \
                    mock.patch.object(runner, "find_server",
                                      return_value=server), \
                    mock.patch.object(runner, "revalidate_runner",
                                      return_value=None), \
                    mock.patch.object(runner, "free_port",
                                      return_value=51049), \
                    mock.patch.object(
                        runner, "open_server_log",
                        return_value=(None, None)), \
                    mock.patch("subprocess.Popen",
                               return_value=fake_proc), \
                    mock.patch.object(
                        runner, "_wait_until_healthy",
                        return_value=None):
                out = runner.start_server(str(model), 8192)
            self.assertTrue(out["ok"], out)
            self.assertIn("will still be tried",
                          out.get("warning") or "")
            runner.stop_server(out["handle"])


class ArchVersionTest(unittest.TestCase):
    def test_load_failure_names_newer_runner(self):
        # The file must pass check_model_file (as it does at a
        # real start, which checks before launching): the arch
        # branch is the file-is-fine-but-the-runner-is-old case.
        with tempfile.TemporaryDirectory() as tmp:
            model = make_fake_gguf(
                Path(tmp) / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
            with mock.patch.dict(runner.KNOWN_MODEL_SHA256, {}, clear=True):
                msg = runner.diagnose_server_exit(
                    1, "error loading model: unknown architecture 'qwen3'",
                    str(model))
        self.assertIn("needs a newer runner", msg)
        self.assertIn("Reinstall the runner", msg)

    def test_standalone_arch_line_names_newer_runner(self):
        msg = runner.diagnose_server_exit(
            1, "llama_model_load: unsupported model version 5",
            "/m/model.gguf")
        self.assertIn("needs a newer runner", msg)

    def test_not_retried(self):
        self.assertFalse(runner._startup_failure_is_transient(
            1, "unknown architecture 'foo'"))


class ShardTest(unittest.TestCase):
    def test_missing_sibling_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = make_fake_gguf(
                Path(tmp) / "model-00001-of-00003.gguf",
                size_bytes=1024 * 1024, params=1_000_000)
            msg = runner.check_model_file(first)
        self.assertIsNotNone(msg)
        self.assertIn("model-00002-of-00003.gguf", msg)
        self.assertIn("model-00003-of-00003.gguf", msg)
        self.assertIn("same folder", msg)

    def test_all_pieces_present_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in (1, 2, 3):
                make_fake_gguf(
                    Path(tmp) / ("model-%05d-of-00003.gguf" % i),
                    size_bytes=1024 * 1024, params=1_000_000)
            self.assertIsNone(runner.check_model_file(
                Path(tmp) / "model-00001-of-00003.gguf"))

    def test_later_piece_says_load_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            second = Path(tmp) / "model-00002-of-00003.gguf"
            second.write_bytes(b"raw tensor data, no header")
            msg = runner.check_model_file(second)
        self.assertIsNotNone(msg)
        self.assertIn("first piece", msg)
        self.assertIn("00001", msg)


class SmartAppControlTest(unittest.TestCase):
    def test_exit_code_names_sac(self):
        msg = runner.diagnose_server_exit(
            runner._SAC_EXIT_CODE, "", "/m/model.gguf")
        self.assertIn("Smart App Control", msg)
        self.assertIn("cannot be turned back on", msg)
        self.assertIn("reinstalling Windows", msg)

    def test_log_words_name_sac(self):
        msg = runner.diagnose_server_exit(
            1, "blocked by Smart App Control (0xC0E90002)",
            "/m/model.gguf")
        self.assertIn("Smart App Control", msg)

    def test_sac_exit_code_value(self):
        # 0xC0E90002 as a signed 32-bit exit code.
        self.assertEqual(runner._SAC_EXIT_CODE, -1058000894)

    def test_not_retried(self):
        self.assertFalse(runner._startup_failure_is_transient(
            runner._SAC_EXIT_CODE, ""))


class JobObjectTest(unittest.TestCase):
    def test_noop_off_windows(self):
        if os.name == "nt":
            self.skipTest("Windows-only behaviour differs")
        proc = mock.Mock()
        self.assertIsNone(runner._attach_job_object(proc))
        self.assertIsNone(runner._attach_job_object(None))
        # Closing a handle without a job never raises.
        runner._close_job_handle({})
        runner._close_job_handle(None)
        runner._close_job_handle({"job_handle": None})


class GpuCommandTest(unittest.TestCase):
    def test_gpu_binary_on_cpu_still_gets_ngl_zero(self):
        server = {"path": "/fake/bin/gpu/llama-server",
                  "mode": "server", "kind": "gpu"}
        cmd = runner.build_server_command(
            server, "/m/model.gguf", 4096, 8080, device="cpu")
        self.assertIn("-ngl", cmd)
        self.assertEqual(cmd[cmd.index("-ngl") + 1], "0")


if __name__ == "__main__":
    unittest.main()
