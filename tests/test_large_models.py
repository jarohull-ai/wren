"""Any-size brains (V37): Wren PC must accept ANY size model —
1B up to 70B and beyond — as long as the hardware can handle
it. The only limit is the hardware (RAM/VRAM), never the code.

These tests prove the LOADING path, not inference (a real 70B
cannot run in this sandbox): a large GGUF passes validation,
is listed and accepted by the picker, can be assigned to any
brain slot, and the advisor reports correctly. The files are
sparse (truncate is free, no disk is used) with a real,
well-formed header — a 40 GB file costs a few KB of header
writes. The names are deliberately NOT pinned (no official
SHA-256), exactly like a real 70B download: validation is the
header + tail, and the fingerprint pin only ever applies to
the three default brains.

Validation is NOT weakened here: the damaged-large-file tests
prove a 40 GB file with a cut tail, bad magic, or a corrupt
tokenizer string is still refused.
"""

import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tools import brain, model_picker, runner

GB = 1024 ** 3


def _s(b):
    b = b if isinstance(b, bytes) else b.encode()
    return struct.pack("<Q", len(b)) + b


def make_large_gguf(path, size_bytes, params, vocab=0):
    """A valid sparse GGUF at ``path``: a well-formed header
    (general.architecture + the llama KV keys the advisor
    reads, an optional tokenizer.ggml.tokens string array of
    ``vocab`` entries like a real Llama file) and one Q4_K
    tensor with ``params`` elements, truncated (sparse) to
    ``size_bytes``. The tensor data is zeros — the tail check
    only checks the data ends inside the file, never reads it.
    Returns the path."""
    data = bytearray()
    data += b"GGUF"
    data += struct.pack("<I", 3)      # version
    data += struct.pack("<Q", 1)      # tensor count
    kv = [(b"general.architecture", 8, _s(b"llama")),
          (b"llama.block_count", 4, struct.pack("<I", 80)),
          (b"llama.attention.head_count_kv", 4,
           struct.pack("<I", 8)),
          (b"llama.attention.head_dim", 4,
           struct.pack("<I", 128))]
    metadata_kv = len(kv) + (1 if vocab else 0)
    data += struct.pack("<Q", metadata_kv)
    for key, vtype, val in kv:
        data += _s(key)
        data += struct.pack("<I", vtype)
        data += val
    if vocab:
        data += _s(b"tokenizer.ggml.tokens")
        data += struct.pack("<I", 9)   # array
        data += struct.pack("<I", 8)   # string elements
        data += struct.pack("<Q", vocab)
        for i in range(vocab):
            data += _s(b"tok%d" % i)
    tname = b"token_embd.weight"
    data += _s(tname)
    data += struct.pack("<I", 1)
    data += struct.pack("<Q", params)
    data += struct.pack("<I", 12)      # Q4_K
    data += struct.pack("<Q", 0)       # offset
    pad = (-len(data)) % 32
    data += b"\x00" * pad
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(bytes(data))
        f.truncate(size_bytes)
    return Path(path)


def make_corrupt_tokenizer_gguf(path):
    """A small GGUF whose tokenizer array has one string with
    a length past the end of the file — the header walk must
    refuse it, even though the length prefix is the only
    thing wrong."""
    data = bytearray()
    data += b"GGUF"
    data += struct.pack("<I", 3)
    data += struct.pack("<Q", 1)
    data += struct.pack("<Q", 2)
    data += _s(b"general.architecture")
    data += struct.pack("<I", 8) + _s(b"llama")
    data += _s(b"tokenizer.ggml.tokens")
    data += struct.pack("<I", 9)
    data += struct.pack("<I", 8)
    data += struct.pack("<Q", 2)
    data += _s(b"tok0")
    data += struct.pack("<Q", 2_000_000)  # length, no body
    tname = b"token_embd.weight"
    data += _s(tname)
    data += struct.pack("<I", 1)
    data += struct.pack("<Q", 1_000_000)
    data += struct.pack("<I", 12)
    data += struct.pack("<Q", 0)
    pad = (-len(data)) % 32
    data += b"\x00" * pad
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(bytes(data))
        f.truncate(1024 * 1024)
    return Path(path)


class LargeModelTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.models = self.dir / "models"
        self.models.mkdir()
        self.f70 = make_large_gguf(
            self.models / "Dolphin3.0-Llama3.1-70B-Q4_K_M.gguf",
            40 * GB, 70_000_000_000, vocab=128_256)
        self.f30 = make_large_gguf(
            self.models / "Dolphin3.0-Llama3.2-30B-Q4_K_M.gguf",
            18 * GB, 30_000_000_000)
        self.f120 = make_large_gguf(
            self.models / "Huge-120B-Q4_K_M.gguf",
            100 * GB, 120_000_000_000)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_size_cap_40gb_file_loads(self):
        """The core claim: a 40 GB / 70B file is not rejected
        for size alone — validation passes it."""
        self.assertIsNone(runner.check_model_file(self.f70))
        measured = brain.gguf_parameter_count(self.f70)
        self.assertTrue(measured["ok"])
        self.assertEqual(measured["parameters"], 70_000_000_000)
        self.assertEqual(
            brain.tier_for_parameters(measured["parameters"]),
            "large")

    def test_no_size_cap_beyond_70b(self):
        """Beyond 70B too: a 100 GB / 120B file passes the
        same validation — there is no cap at 70B either."""
        self.assertIsNone(runner.check_model_file(self.f120))
        measured = brain.gguf_parameter_count(self.f120)
        self.assertTrue(measured["ok"])
        self.assertEqual(measured["parameters"], 120_000_000_000)

    def test_70b_in_picker_and_slots(self):
        """The picker lists the 70B, and it can be assigned
        to Brain 1, Brain 2 and Brain 3 — no slot is
        restricted to a size."""
        self.assertIn("Dolphin3.0-Llama3.1-70B-Q4_K_M.gguf",
                      model_picker.list_choices(self.models))
        for slot, name in (
                ("brain", "Dolphin3.0-Llama3.1-70B-Q4_K_M.gguf"),
                ("brain2", "Dolphin3.0-Llama3.2-30B-Q4_K_M.gguf"),
                ("brain3", "Huge-120B-Q4_K_M.gguf")):
            result = model_picker.set_pick(slot, name,
                                           models_dir=self.models)
            self.assertTrue(result["ok"], result)
            route = model_picker.picked_route(slot,
                                              models_dir=self.models)
            self.assertIsNotNone(route)
            self.assertEqual(route["tier"], "large")
        routed = brain.route("chat", models_dir=self.models)
        self.assertEqual(
            routed["file"], "Dolphin3.0-Llama3.1-70B-Q4_K_M.gguf")
        self.assertEqual(routed["tier"], "large")

    def test_three_large_brains_shape(self):
        """Three large brains: sequential on a small machine
        (with the plain numbers), together on a big one —
        the shape is RAM maths, never a size refusal."""
        for slot, name in (
                ("brain", "Dolphin3.0-Llama3.1-70B-Q4_K_M.gguf"),
                ("brain2", "Dolphin3.0-Llama3.2-30B-Q4_K_M.gguf"),
                ("brain3", "Huge-120B-Q4_K_M.gguf")):
            self.assertTrue(model_picker.set_pick(
                slot, name, models_dir=self.models)["ok"])
        small = model_picker.brains_status(self.models, ram_gb=6.0)
        self.assertEqual(small["mode"], "sequential")
        self.assertGreater(small["total_gb"], 100)
        big = model_picker.brains_status(self.models, ram_gb=512.0)
        self.assertEqual(big["mode"], "together")
        self.assertIn("fits in", big["reason"])

    def test_advisor_reports_large_model(self):
        """The advisor reports a 70B honestly — about 49 GB
        needed (file + context KV) against measured free RAM
        — and advises, never blocks."""
        warning = runner.ram_fit_warning(self.f70, 16384)
        self.assertIsNotNone(warning)
        self.assertIn("48.86 GB", warning)
        self.assertIn("will still be tried", warning)
        self.assertGreater(
            brain.resident_cost_gb(40.0, 16384), 40.0)

    def test_damaged_large_file_still_refused(self):
        """Validation was NOT weakened to let big files in: a
        40 GB file with a cut tail, bad magic, or a corrupt
        tokenizer string is still refused."""
        cut = make_large_gguf(
            self.models / "Cut-70B-Q4_K_M.gguf",
            1024 * 1024, 70_000_000_000)
        self.assertIsNotNone(runner.check_model_file(cut))
        self.assertIn("runs past the end",
                      runner.check_model_file(cut))
        bad = self.models / "Bad-70B-Q4_K_M.gguf"
        bad.write_bytes(b"NOPE" + b"\x00" * 100)
        self.assertIn("GGUF header",
                      runner.check_model_file(bad))
        corrupt = make_corrupt_tokenizer_gguf(
            self.models / "Corrupt-70B-Q4_K_M.gguf")
        problem = runner.check_model_file(corrupt)
        self.assertIsNotNone(problem)
        self.assertIn("damaged", problem)

    def test_header_walk_fast_on_big_vocab(self):
        """Validation scales: the 128K-token tokenizer in the
        70B header validates in well under 2s (string bodies
        are seeked past, not read and decoded)."""
        started = time.time()
        self.assertIsNone(runner.check_model_file(self.f70))
        self.assertLess(time.time() - started, 2.0)

    def test_startup_wait_scales_with_size(self):
        """The server startup wait scales with the model file:
        600s for an unknown or small model, 1200s for the
        40 GB 70B — a live-but-still-loading big model is
        never failed by the clock."""
        self.assertEqual(runner._startup_wait_seconds(None), 600)
        self.assertEqual(
            runner._startup_wait_seconds("/no/such/file.gguf"), 600)
        small = make_large_gguf(
            self.models / "Small-Q4_K_M.gguf", 1024 * 1024,
            1_000_000)
        self.assertEqual(runner._startup_wait_seconds(small), 600)
        self.assertEqual(runner._startup_wait_seconds(self.f70),
                         1200)
        self.assertEqual(runner._startup_wait_seconds(self.f120),
                         3000)

    def test_startup_wait_deadline_is_the_scaled_value(self):
        """The scaled deadline is the one _wait_until_healthy
        actually waits out (fake clock: no 20-minute test)."""
        class AliveProc:
            def poll(self):
                return None

        clock = [0.0]

        def fake_time():
            clock[0] += 10.0
            return clock[0]

        def fake_urlopen(*a, **k):
            raise ConnectionError("not up yet")

        with mock.patch.object(runner.time, "time", fake_time), \
                mock.patch.object(runner.time, "sleep",
                                  lambda s: None), \
                mock.patch.object(runner.urllib.request, "urlopen",
                                  fake_urlopen):
            err = runner._wait_until_healthy(
                AliveProc(), 12345,
                ["llama-server", "-m", "70b.gguf"],
                model_path=self.f70)
        self.assertIn("1200s", err)
        self.assertNotIn("600s", err)

    def test_defaults_unchanged(self):
        """Allowing larger models did not change the defaults:
        1B/3B/8B remain known brains with their sizes and
        download links — and V40.10 added the 4B starter and
        the R1-7B-Uncensored i1 the same way (URL + bytes +
        SHA-256 pin, all verified live)."""
        self.assertEqual(runner.KNOWN_MODEL_BYTES, {
            "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": 807697440,
            "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf": 2019382400,
            "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf": 4920749472,
            "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf": 2707514688,
            "DeepSeek-R1-Distill-Qwen-7B-Uncensored.i1-Q4_K_M.gguf":
                4681088032,
        })
        for name in runner.KNOWN_MODEL_BYTES:
            self.assertIn(name, runner.KNOWN_MODEL_URLS)

    def test_smallest_recommended_is_the_4b_starter(self):
        """V40.10: the 'try a smaller brain' offer points at
        the 4B starter, never at the 1B/3B — they are still
        verified for existing installs but no longer
        recommended."""
        self.assertEqual(
            runner.SMALLEST_RECOMMENDED_BRAIN,
            "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf")
        offer = runner._smaller_brain_offer(
            "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf")
        self.assertIn("Qwen 4B abliterated (the starter)", offer)
        self.assertIn("2.71 GB", offer)
        self.assertNotIn("Dolphin 1B", offer)
        self.assertNotIn("Dolphin 3B", offer)
        already = runner._smaller_brain_offer(
            "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf")
        self.assertIn("already the smallest brain Wren recommends",
                      already)


if __name__ == "__main__":
    unittest.main()
