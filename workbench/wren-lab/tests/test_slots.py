"""Model slots tree tests (V5) — registry, hardware gate, music +
picture runners, CLI commands, GUI tree.

The real runner is never started here: GGUF load/release go
through injected runner hooks, and the gen runners use tiny
injected pipelines, so these tests run in seconds and prove the
SLOT LOGIC — registry, status, state machine, clamps, refusal
paths — not that a multi-GB model generates. Live proof against
real models is out of reach in this sandbox (no torch, no model
files, 7.75 GiB RAM — below the gate's 8 GiB floor; see
TESTS_SLOTS_V5.md). Tests never write state into the tree's
self/ — switches files and model dirs live in tmp dirs, and the
CLI tests patch the slot functions instead of starting servers.
"""

import argparse
import importlib.util
import json
import os
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from fake_gguf import FAKE_SIZES, make_fake_gguf

from PIL import Image

from tools import brain, gen_slots, image_gen, music_gen, runner, slots

# --- shared fakes ---------------------------------------------------

# The fake models are the real sizes (see tests/fake_gguf.py):
# the tensor's Q4_K data must fit inside the file for V32's
# tail check to pass, and the measured tier must match the
# chain tier.
FAKE_MODELS = FAKE_SIZES


@pytest.fixture(autouse=True)
def _unpin_model_hashes():
    """The fakes are not the official files: the fingerprint pin
    is off for these logic tests (the hash itself is covered in
    tests/test_v32_fixes.py with the real files)."""
    with mock.patch.dict(runner.KNOWN_MODEL_SHA256, {}, clear=True):
        yield


def make_models_dir(root, names):
    d = Path(root) / "models"
    for name in names:
        make_fake_gguf(d / name, FAKE_MODELS[name])
    return d


def switches_file(tmp_path, **overrides):
    path = Path(tmp_path) / "switches.json"
    data = {"master": True,
            "music_gen": False, "image_gen": False}
    data.update(overrides)
    path.write_text(json.dumps(data))
    return str(path)


MODERN_PROBE = {
    "cpu_flags": ["avx2", "avx", "sse4_1"], "has_avx2": True,
    "total_ram_bytes": 16 * 1024 ** 3, "cpu_count": 8,
    "machine": "x86_64", "system": "Linux",
}
T430_PROBE = {
    "cpu_flags": ["avx", "sse4_1"], "has_avx2": False,
    "total_ram_bytes": 4 * 1024 ** 3, "cpu_count": 2,
    "machine": "x86_64", "system": "Linux",
}
UNKNOWN_PROBE = {
    "cpu_flags": None, "has_avx2": None,
    "total_ram_bytes": None, "cpu_count": 0,
    "machine": "x86_64", "system": "Linux",
}
LOW_RAM_PROBE = dict(MODERN_PROBE, total_ram_bytes=4 * 1024 ** 3)


def _write_fake_safetensors(path, exact_bytes=None):
    """A minimal VALID safetensors file: one tiny F32 tensor —
    8-byte header length, a JSON header, 4 bytes of data — then
    (when exact_bytes is given) sparse-truncated to that size,
    so the wholeness gate's exact-size check passes without
    writing gigabytes to disk. Same recipe as
    tests/test_media_picker.py::_write_fake_safetensors."""
    header = json.dumps(
        {"weight": {"dtype": "F32", "shape": [1],
                    "data_offsets": [0, 4]}}).encode("utf-8")
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(header)))
        fh.write(header)
        fh.write(b"\x00\x00\x00\x00")
    if (exact_bytes is not None
            and exact_bytes > os.path.getsize(path)):
        os.truncate(path, exact_bytes)


def complete_gen_dir(tmp_path, which, variant_key="sd-turbo"):
    """A model dir with every file the runner checks for.
    Picture weight files are minimal VALID safetensors fakes,
    sparse-truncated to the exact size the wholeness gate
    expects — the Nov 24 gate refuses a folder whose weight
    files are not whole, so a 30-byte fake no longer loads.
    `variant_key` picks which picture variant the dir is built
    for (default sd-turbo); a test that hands the runner a
    different variant must build the dir for that variant, or
    the gate refuses it before the runner ever sees it."""
    files = (music_gen.MODEL_FILES if which == "music"
             else image_gen.MODEL_FILES)
    info = (None if which == "music"
            else image_gen.VARIANTS[variant_key])
    d = Path(tmp_path) / ("musicgen-small" if which == "music"
                          else info["dir"])
    sizes = (image_gen.FOLDER_WEIGHT_SIZES.get(info["repo"], {})
             if which == "image" else {})
    for name in files:
        p = d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if which == "image" and p.suffix == ".safetensors":
            _write_fake_safetensors(p, sizes.get(name))
        else:
            p.write_bytes(b"fake weights, not a real model")
    return d


class FakeImagePipe:
    """Injected picture pipeline: records the call, returns a
    small real PIL image."""

    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        img = Image.new("RGB", (64, 64), "purple")

        class _Result:
            images = [img]

        return _Result()


class FakeMusicPipe:
    """Injected music pipeline: records the call, returns 2 s of
    silence at 32 kHz."""

    def __init__(self):
        self.calls = []

    def __call__(self, model_dir=None):
        # Lets the instance itself stand in as the factory.
        return self

    def generate_audio(self, prompt, duration_s):
        self.calls.append({"prompt": prompt, "duration_s": duration_s})
        return [0.0] * (32000 * 2), 32000


class FakeRunner:
    """A canned GEN runner for registry tests."""

    def __init__(self, state="not_loaded", detail="not loaded yet"):
        self.state = state
        self.detail = detail
        self.loads = 0
        self.releases = 0
        self.switches_path = None

    def status(self):
        return {"state": self.state, "ok": self.state == "loaded",
                "model_repo": "fake/repo", "model_dir": "/tmp/fake",
                "detail": self.detail, "error": "", "explain": ""}

    def load(self):
        self.loads += 1
        if self.state == "not_loaded":
            self.state = "loaded"
            return True, "fake model loaded."
        return False, self.detail

    def release(self):
        self.releases += 1
        self.state = "not_loaded"


# --- hardware gate ---------------------------------------------------

class GateTestCase(unittest.TestCase):
    def test_modern_pc_passes(self):
        ok, reasons = gen_slots.hardware_gate(MODERN_PROBE)
        self.assertTrue(ok)
        self.assertEqual(reasons, [])

    def test_t430_class_refused_naming_avx2(self):
        ok, reasons = gen_slots.hardware_gate(T430_PROBE)
        self.assertFalse(ok)
        text = " ".join(reasons)
        self.assertIn("AVX2", text)
        self.assertIn("T430", text)

    def test_low_ram_passes_with_advice(self):
        # V30: RAM never fails the gate — a 4 GiB machine still
        # tries the model. The advice names the RAM instead.
        ok, reasons = gen_slots.hardware_gate(LOW_RAM_PROBE)
        self.assertTrue(ok)
        self.assertEqual(reasons, [])
        self.assertIn("4.0 GiB", gen_slots.ram_advice(LOW_RAM_PROBE))
        self.assertIn("try it anyway",
                      gen_slots.ram_advice(LOW_RAM_PROBE))

    def test_unknown_ram_passes_but_unknown_avx2_still_fails(self):
        # V30: unknown RAM alone never fails the gate. This
        # probe also has unknown AVX2, so it still fails — on
        # the AVX2 reason only, never on RAM.
        ok, reasons = gen_slots.hardware_gate(UNKNOWN_PROBE)
        self.assertFalse(ok)
        text = " ".join(reasons)
        self.assertIn("AVX2", text)
        self.assertNotIn("RAM", text)
        self.assertIn("could not measure",
                      gen_slots.ram_advice(UNKNOWN_PROBE))

    def test_real_sandbox_probe_reports_honestly(self):
        probe = gen_slots.probe_hardware()
        ok, reasons = gen_slots.hardware_gate(probe)
        # V30: the sandbox has AVX2, so the gate passes even
        # though this sandbox has less than 8 GiB of RAM —
        # RAM never fails the gate.
        self.assertTrue(ok)
        self.assertEqual(reasons, [])

    def test_library_check_never_imports(self):
        self.assertFalse(gen_slots.library_available("torch"))
        self.assertTrue(gen_slots.library_available("json"))
        self.assertEqual(gen_slots.missing_libraries("torch", "json"),
                         ["torch"])


# --- registry ---------------------------------------------------------

class RegistryTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.empty_models = Path(self.tmp.name) / "empty-models"
        self.empty_models.mkdir()
        self.sw = switches_file(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_all_eight_slots_present_with_labels(self):
        rows = slots.list_slots(models_dir=self.empty_models,
                                switches_path=self.sw)
        self.assertEqual(len(rows), 8)
        self.assertEqual([r["number"] for r in rows],
                         [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(
            [r["label"] for r in rows],
            ["Main brain", "Music", "Picture", "Programming", "Signal",
             "Security", "Vision", "Reasoner"])
        self.assertEqual(
            [r["kind"] for r in rows],
            ["gguf", "gen", "gen", "gguf", "tool", "gguf", "gguf",
             "gguf"])
        for row in rows:
            self.assertIn(row["status"], slots.STATUSES)
            self.assertTrue(row["purpose"])

    def test_find_slot_by_number_key_and_digit_string(self):
        self.assertEqual(slots.find_slot(1)["key"], "brain")
        self.assertEqual(slots.find_slot("music")["number"], 2)
        self.assertEqual(slots.find_slot("3")["key"], "image")
        self.assertIsNone(slots.find_slot("nope"))
        self.assertIsNone(slots.find_slot(99))

    def test_register_slot_adds_room_for_more(self):
        added = slots.register_slot(
            {"number": 9, "key": "sketch",
             "label": "Sketch", "purpose": "A future slot.",
             "kind": "tool"})
        try:
            self.assertEqual(added["key"], "sketch")
            self.assertEqual(slots.find_slot(9)["key"], "sketch")
            self.assertEqual(len(slots.SLOT_DEFS), 9)
        finally:
            slots.SLOT_DEFS[:] = [d for d in slots.SLOT_DEFS
                                  if d["key"] != "sketch"]
        with self.assertRaises(ValueError):
            slots.register_slot({"number": 1, "key": "dup",
                                 "label": "x", "purpose": "x",
                                 "kind": "tool"})
        with self.assertRaises(ValueError):
            slots.register_slot({"number": 10, "key": "brain",
                                 "label": "x", "purpose": "x",
                                 "kind": "tool"})
        with self.assertRaises(ValueError):
            slots.register_slot({"number": 10, "key": "weird",
                                 "label": "x", "purpose": "x",
                                 "kind": "telepathy"})

    def test_gguf_missing_model_when_nothing_on_disk(self):
        rows = {r["key"]: r for r in slots.list_slots(
            models_dir=self.empty_models, switches_path=self.sw)}
        self.assertEqual(rows["brain"]["status"], "missing_model")
        self.assertIn("NO BRAIN LOADED", rows["brain"]["detail"])
        self.assertEqual(rows["vision"]["status"], "missing_model")

    def test_gguf_waiting_when_model_on_disk_no_server(self):
        d = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"])
        rows = {r["key"]: r for r in slots.list_slots(
            models_dir=d, switches_path=self.sw)}
        self.assertEqual(rows["brain"]["status"], "waiting")
        self.assertEqual(rows["brain"]["model"],
                         "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf")
        self.assertEqual(rows["brain"]["tier"], "medium")
        self.assertGreater(rows["brain"]["estimated_ram_gb"], 4.0)
        # The estimate reuses the router's own maths.
        route = brain.route("chat", d)
        self.assertEqual(
            rows["brain"]["estimated_ram_gb"],
            brain.resident_cost_gb(route["on_disk"]["gb"],
                                   route["context"]))

    def test_gguf_loaded_only_while_server_runs(self):
        d = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"])
        route = brain.route("chat", d)
        fake_active = [{"port": 8123,
                        "model": route["on_disk"]["path"]}]
        with mock.patch.object(slots.runner, "active_servers",
                               return_value=fake_active):
            rows = {r["key"]: r for r in slots.list_slots(
                models_dir=d, switches_path=self.sw)}
        self.assertEqual(rows["brain"]["status"], "loaded")
        self.assertIn("8123", rows["brain"]["detail"])

    def test_vision_warns_when_mmproj_missing(self):
        d = make_models_dir(
            self.tmp.name,
            ["Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf"])
        rows = {r["key"]: r for r in slots.list_slots(
            models_dir=d, switches_path=self.sw)}
        self.assertEqual(rows["vision"]["status"], "waiting")
        self.assertIn("mmproj", rows["vision"]["detail"])

    def test_slots_enabled(self):
        sw = switches_file(self.tmp.name, music_gen=True,
                           image_gen=True)
        rows = slots.list_slots(models_dir=self.empty_models,
                                switches_path=sw)
        self.assertTrue(all(r["status"] != "disabled" for r in rows))

    def test_master_off_disables_every_slot(self):
        sw = switches_file(self.tmp.name, master=False)
        rows = slots.list_slots(models_dir=self.empty_models,
                                switches_path=sw)
        self.assertTrue(all(r["status"] == "disabled" for r in rows))

    def test_signal_slot_is_a_tool_with_no_model(self):
        rows = {r["key"]: r for r in slots.list_slots(
            models_dir=self.empty_models, switches_path=self.sw)}
        sig = rows["signal"]
        self.assertEqual(sig["kind"], "tool")
        self.assertEqual(sig["status"], "loaded")
        self.assertEqual(sig["model_files"], [])
        self.assertEqual(sig["estimated_ram_gb"], 0.0)
        ok, detail = slots.load_slot("signal", switches_path=self.sw)
        self.assertTrue(ok)
        self.assertIn("on demand", detail)
        ok, detail = slots.release_slot("signal", switches_path=self.sw)
        self.assertTrue(ok)
        self.assertIn("nothing to release", detail)

    def test_summary_counts_and_ram_honesty(self):
        summary = slots.slots_summary(models_dir=self.empty_models,
                                      switches_path=self.sw)
        self.assertEqual(summary["loaded"], ["signal"])
        self.assertEqual(summary["loaded_count"], 1)
        self.assertEqual(summary["waiting_count"], 7)
        self.assertEqual(summary["estimated_loaded_gb"], 0.0)
        # No GGUF model is on disk, so only the two GEN slots carry
        # an estimate (music ~2.7 GB + picture ~4.5 GB — V37: the
        # default picture model is SD 1.5, ~4.3 GB folder + 0.5 GB
        # overhead, up from SD Turbo's ~4.1 GB).
        self.assertAlmostEqual(summary["estimated_all_gb"], 7.18,
                               places=1)
        self.assertIsNotNone(summary["system_ram_gb"])
        text = slots.format_slots_summary(summary)
        self.assertIn("Loaded now (1): signal", text)
        self.assertIn("Waiting (7)", text)
        self.assertIn("measured RAM", text)

    def test_gen_slot_status_maps_runner_states(self):
        fake_music = FakeRunner(state="loaded", detail="ready")
        fake_image = FakeRunner(state="unavailable",
                                detail="load failed earlier")
        rows = {r["key"]: r for r in slots.list_slots(
            models_dir=self.empty_models, switches_path=self.sw,
            runners={"music": fake_music, "image": fake_image})}
        self.assertEqual(rows["music"]["status"], "loaded")
        self.assertEqual(rows["music"]["model"], "fake/repo")
        # A cached failed load reads as waiting, failure visible.
        self.assertEqual(rows["image"]["status"], "waiting")
        self.assertIn("load failed earlier", rows["image"]["detail"])

    def test_gen_release_failure_is_plain_not_a_crash(self):
        # A GEN runner whose release raises used to take the
        # exception straight out of release_slot — and the
        # success message was returned whatever the call did.
        # Now it is a plain (False, reason) and the owner is
        # told the model may still be loaded.
        class RaisingRunner(FakeRunner):
            def release(self):
                raise RuntimeError("boom")

        ok, detail = slots.release_slot(
            "image", switches_path=self.sw,
            runners={"image": RaisingRunner(state="loaded")})
        self.assertFalse(ok)
        self.assertIn("could not release", detail)
        self.assertIn("still be loaded", detail)

    def test_gen_release_success_says_so(self):
        fake_image = FakeRunner(state="loaded", detail="ready")
        ok, detail = slots.release_slot(
            "image", switches_path=self.sw,
            runners={"image": fake_image})
        self.assertTrue(ok)
        self.assertIn("released", detail)
        self.assertEqual(fake_image.releases, 1)

    def test_format_tree_lists_every_slot(self):
        rows = slots.list_slots(models_dir=self.empty_models,
                                switches_path=self.sw)
        text = slots.format_slots_tree(rows)
        for label in ("Main brain", "Music", "Picture", "Programming",
                      "Signal", "Security", "Vision", "Reasoner"):
            self.assertIn(label, text)
        self.assertIn("1. Main brain", text)
        self.assertIn("8. Reasoner", text)

    def test_format_tree_uses_plain_status_words(self):
        # V30: the owner never sees a raw status token — each
        # situation has one plain wording, the same in every slot.
        rows = [
            {"number": 1, "label": "Main brain", "kind": "gguf",
             "model": "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
             "status": "waiting", "detail": "",
             "estimated_ram_gb": 2.57},
            {"number": 6, "label": "Vision", "kind": "gguf",
             "model": "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf "
                      "(chain of 1, none on disk)",
             "status": "missing_model", "detail": "",
             "estimated_ram_gb": 0.0},
            {"number": 2, "label": "Music", "kind": "gen",
             "model": "MusicGen-small (by Meta) — short "
                      "instrumental tunes",
             "status": "disabled", "detail": "The Music switch is off.",
             "estimated_ram_gb": 0.0},
        ]
        text = slots.format_slots_tree(rows)
        self.assertIn("no model downloaded yet", text)
        self.assertIn("switched off", text)
        for token in ("missing_model", "missing_library",
                      "not_available_hardware", "disabled"):
            self.assertNotIn(token, text)

    def test_summary_with_unmeasured_ram_reads_plainly(self):
        # V30: the doubled word is gone ("measured measured"),
        # and unmeasured RAM is said plainly.
        summary = {"slots": [], "loaded": [], "waiting": [],
                   "loaded_count": 0, "waiting_count": 0,
                   "estimated_loaded_gb": 0.0, "estimated_all_gb": 0.0,
                   "system_ram_gb": None, "hardware_tier": "unknown"}
        text = slots.format_slots_summary(summary)
        self.assertIn("RAM that could not be measured", text)
        self.assertNotIn("measured measured", text)


class FakeServer:
    """Injected llama-server lifecycle for GGUF load/release."""

    def __init__(self):
        self.started = []
        self.stopped = []
        self.active = []

    def active_servers(self):
        return list(self.active)

    def start_server(self, model_path, context, port=None, mmproj=None):
        self.started.append({"model": str(model_path),
                             "context": context, "mmproj": mmproj})
        handle = {"port": 9001, "model": str(model_path)}
        self.active.append({"port": 9001, "model": str(model_path)})
        return {"ok": True, "handle": handle, "port": 9001,
                "server": "fake", "server_mode": "server"}

    def stop_server(self, handle):
        port = handle.get("port") if isinstance(handle, dict) else handle
        self.stopped.append(port)
        self.active = [a for a in self.active if a["port"] != port]


class LoadReleaseTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sw = switches_file(self.tmp.name)
        self.fake = FakeServer()

    def tearDown(self):
        self.tmp.cleanup()

    def _patch_runner(self):
        return mock.patch.object(slots, "runner", self.fake)

    def test_gguf_load_starts_server_and_release_stops_it(self):
        d = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"])
        with self._patch_runner():
            ok, detail = slots.load_slot("brain", models_dir=d,
                                         switches_path=self.sw)
            self.assertTrue(ok, detail)
            self.assertIn("9001", detail)
            self.assertEqual(len(self.fake.started), 1)
            self.assertTrue(
                self.fake.started[0]["model"].endswith(
                    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"))
            # Already loaded: no second server.
            ok, detail = slots.load_slot("1", models_dir=d,
                                         switches_path=self.sw)
            self.assertTrue(ok)
            self.assertEqual(len(self.fake.started), 1)
            ok, detail = slots.release_slot("brain", models_dir=d,
                                            switches_path=self.sw)
            self.assertTrue(ok, detail)
            self.assertEqual(self.fake.stopped, [9001])
            # Releasing again is not an error.
            ok, _d = slots.release_slot("brain", models_dir=d,
                                        switches_path=self.sw)
            self.assertTrue(ok)

    def test_gguf_load_refuses_when_no_model(self):
        empty = Path(self.tmp.name) / "empty-models"
        empty.mkdir()
        with self._patch_runner():
            ok, detail = slots.load_slot("coder", models_dir=empty,
                                         switches_path=self.sw)
        self.assertFalse(ok)
        self.assertIn("NO BRAIN LOADED", detail)
        self.assertEqual(self.fake.started, [])

    def test_vision_load_refuses_without_mmproj(self):
        d = make_models_dir(
            self.tmp.name,
            ["Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf"])
        with self._patch_runner():
            ok, detail = slots.load_slot("vision", models_dir=d,
                                         switches_path=self.sw)
        self.assertFalse(ok)
        self.assertIn("mmproj", detail)
        self.assertEqual(self.fake.started, [])

    def test_vision_load_passes_mmproj_when_present(self):
        d = make_models_dir(
            self.tmp.name,
            ["Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf"])
        (d / "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf"
         ).write_bytes(b"fake projector")
        with self._patch_runner():
            ok, detail = slots.load_slot("vision", models_dir=d,
                                         switches_path=self.sw)
        self.assertTrue(ok, detail)
        self.assertEqual(len(self.fake.started), 1)
        self.assertTrue(
            str(self.fake.started[0]["mmproj"]).endswith(
                "mmproj-f16.gguf"))

    def test_vision_load_uses_mmproj_from_browsed_route(self):
        # A vision model picked from anywhere: the route carries
        # the projector's full path (beside the file), and the
        # slot load passes exactly that path to the server —
        # never re-derived from models/.
        ext = Path(self.tmp.name) / "elsewhere"
        ext.mkdir()
        mmproj = ext / "my-vl.mmproj-f16.gguf"
        mmproj.write_bytes(b"fake projector")
        model = ext / "my-vl.gguf"
        model.write_bytes(b"GGUF" + b"\x00" * 10)
        route = {"model": "my-vl", "file": "my-vl.gguf",
                 "context": 4096, "output_reserve": 512,
                 "on_disk": {"path": str(model)},
                 "mmproj": str(mmproj),
                 "status": "picked my-vl (from elsewhere)"}
        with self._patch_runner():
            with mock.patch.object(slots.brain, "route",
                                   return_value=route):
                ok, detail = slots.load_slot(
                    "vision",
                    models_dir=Path(self.tmp.name) / "models",
                    switches_path=self.sw)
        self.assertTrue(ok, detail)
        self.assertEqual(len(self.fake.started), 1)
        self.assertEqual(str(self.fake.started[0]["mmproj"]),
                         str(mmproj))

    def test_unknown_slot_load_is_plain(self):
        ok, detail = slots.load_slot("nope", switches_path=self.sw)
        self.assertFalse(ok)
        self.assertIn("no slot", detail)

    def test_gen_load_release_through_injected_runners(self):
        fake_music = FakeRunner()
        fake_image = FakeRunner()
        runners = {"music": fake_music, "image": fake_image}
        ok, _d = slots.load_slot("music", switches_path=self.sw,
                                 runners=runners)
        self.assertTrue(ok)
        self.assertEqual(fake_music.loads, 1)
        ok, _d = slots.release_slot("music", switches_path=self.sw,
                                    runners=runners)
        self.assertTrue(ok)
        self.assertEqual(fake_music.releases, 1)


# --- gen runners ------------------------------------------------------

def _image_runner(tmp_path, **kw):
    sw = switches_file(tmp_path, image_gen=True)
    d = complete_gen_dir(tmp_path, "image")
    pipe = FakeImagePipe()
    runner_obj = image_gen.ImageRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda _model_dir: pipe,
        hardware_probe=MODERN_PROBE)
    return runner_obj, pipe


def _music_runner(tmp_path, **kw):
    sw = switches_file(tmp_path, music_gen=True)
    d = complete_gen_dir(tmp_path, "music")
    pipe = FakeMusicPipe()
    runner_obj = music_gen.MusicRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda _model_dir: pipe,
        hardware_probe=MODERN_PROBE)
    return runner_obj, pipe


class ImageRunnerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_model_reports_and_writes_nothing(self):
        sw = switches_file(self.tmp.name, image_gen=True)
        d = Path(self.tmp.name) / "sd-turbo"  # no files in it
        r = image_gen.ImageRunner(model_dir=d, switches_path=sw,
                                  pipeline_factory=FakeImagePipe(),
                                  hardware_probe=MODERN_PROBE)
        self.assertEqual(r.status()["state"], "missing_model")
        out = Path(self.tmp.name) / "out.png"
        result = r.generate("a purple rabbit", out)
        self.assertFalse(result["ok"])
        self.assertFalse(out.exists())

    def test_switch_off_is_disabled(self):
        sw = switches_file(self.tmp.name, image_gen=False)
        d = complete_gen_dir(self.tmp.name, "image")
        r = image_gen.ImageRunner(model_dir=d, switches_path=sw,
                                  pipeline_factory=FakeImagePipe(),
                                  hardware_probe=MODERN_PROBE)
        self.assertEqual(r.status()["state"], "disabled")

    def test_image_runner_ready(self):
        sw = switches_file(self.tmp.name, image_gen=True)
        d = complete_gen_dir(self.tmp.name, "image")
        r = image_gen.ImageRunner(model_dir=d, switches_path=sw,
                                  pipeline_factory=FakeImagePipe(),
                                  hardware_probe=MODERN_PROBE)
        self.assertEqual(r.status()["state"], "not_loaded")

    def test_hardware_gate_refuses_t430_probe(self):
        sw = switches_file(self.tmp.name, image_gen=True)
        d = complete_gen_dir(self.tmp.name, "image")
        r = image_gen.ImageRunner(model_dir=d, switches_path=sw,
                                  pipeline_factory=FakeImagePipe(),
                                  hardware_probe=T430_PROBE)
        st = r.status()
        self.assertEqual(st["state"], "not_available_hardware")
        self.assertIn("T430", st["detail"])

    def test_missing_library_on_real_path(self):
        # No injected factory: the real path must check libraries.
        # torch is absent in this sandbox; skip if it ever appears.
        # V36 (Nov 18): the libraries install themselves now — the
        # first status starts the background install ("installing")
        # instead of refusing, and only a failed install reports
        # "missing_library" with the plain message. The installer
        # is faked here (a real one would download ~200 MB).
        import importlib.util
        import time
        if importlib.util.find_spec("torch") is not None:
            self.skipTest("torch is installed here")
        sw = switches_file(self.tmp.name, image_gen=True)
        d = complete_gen_dir(self.tmp.name, "image")
        status_path = Path(self.tmp.name) / "picture-libs-install.json"
        orig_status = image_gen.PICTURE_INSTALL_STATUS
        orig_install = image_gen.install_picture_libraries
        image_gen.PICTURE_INSTALL_STATUS = status_path
        image_gen._INSTALL_RUNNING = False
        calls = []
        image_gen.install_picture_libraries = (
            lambda py=None, run=None: calls.append(True) or (
                False, "The picture libraries could not be installed "
                       "(fake failure) — pictures stay off."))
        try:
            r = image_gen.ImageRunner(
                model_dir=d, switches_path=sw,
                hardware_probe=MODERN_PROBE)
            # status() only reports — it never starts a download.
            st0 = r.status()
            self.assertEqual(st0["state"], "missing_library")
            self.assertIn("download automatically", st0["detail"])
            self.assertFalse(calls)
            # A real picture request starts the install.
            ok, detail = r.load()
            self.assertFalse(ok)
            self.assertIn("downloading", detail)
            self.assertFalse(r._load_attempted)
            self.assertTrue(calls)
            # The background thread records the failure; the next
            # status reports it plainly instead of retrying. (The
            # status file lands just before the running flag
            # clears, so wait for the flag too.)
            deadline = time.time() + 5
            while (not status_path.is_file()
                   and time.time() < deadline):
                time.sleep(0.05)
            self.assertTrue(status_path.is_file())
            deadline = time.time() + 5
            while (image_gen._INSTALL_RUNNING
                   and time.time() < deadline):
                time.sleep(0.05)
            self.assertFalse(image_gen._INSTALL_RUNNING)
            st = r.status()
            self.assertEqual(st["state"], "missing_library")
            self.assertIn("could not be installed", st["detail"])
        finally:
            image_gen.PICTURE_INSTALL_STATUS = orig_status
            image_gen.install_picture_libraries = orig_install
            image_gen._INSTALL_RUNNING = False

    def test_install_picture_libraries_uses_cpu_index(self):
        # V36 (Nov 18): torch + torchvision come from the PyTorch
        # CPU index (the default index would pull the huge CUDA
        # build), diffusers + transformers from PyPI — and the
        # install is only called done when the imports work.
        calls = []

        class _R:
            def __init__(self, rc=0):
                self.returncode = rc

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return _R(0)

        ok, detail = image_gen.install_picture_libraries(
            py="python3", run=fake_run)
        self.assertTrue(ok)
        self.assertIn("installed", detail)
        torch_call = [c for c in calls if "torch" in c]
        self.assertEqual(len(torch_call), 1)
        self.assertIn("https://download.pytorch.org/whl/cpu",
                      torch_call[0])
        self.assertIn("torchvision", torch_call[0])
        self.assertTrue(any(c.startswith("diffusers")
                            for c in calls[1]))
        self.assertIn("transformers", calls[1])
        self.assertIn("import torch, torchvision, diffusers, "
                      "transformers", calls[2][2])

    def test_install_picture_libraries_failure_names_venv_command(self):
        # A failed install says plainly what to do — with the
        # venv Python command (never bare "pip install": Wren
        # runs from its own .venv, so a bare pip command lands
        # in the system Python and Wren still cannot see it).
        class _R:
            def __init__(self, rc=0):
                self.returncode = rc

        def fake_run(cmd, **kw):
            if "-c" in cmd:
                return _R(1)
            return _R(1)

        ok, detail = image_gen.install_picture_libraries(
            py="/wren/.venv/Scripts/python.exe", run=fake_run)
        self.assertFalse(ok)
        self.assertIn("/wren/.venv/Scripts/python.exe -m pip install",
                      detail)
        self.assertIn("download.pytorch.org/whl/cpu", detail)
        self.assertNotIn("\npip install", detail)

    def test_install_picture_libraries_pins_diffusers(self):
        # V36 (Nov 18): diffusers is PINNED (0.43.0), not
        # "latest" — a tester on an older diffusers hit
        # AttributeError (no from_single_file on the Auto class)
        # and no picture could load at all.
        calls = []

        class _R:
            def __init__(self, rc=0):
                self.returncode = rc

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return _R(0)

        ok, _ = image_gen.install_picture_libraries(
            py="python3", run=fake_run)
        self.assertTrue(ok)
        self.assertIn("diffusers==0.43.0", calls[1])

    def test_single_file_load_uses_family_pipeline_class(self):
        # V36 (Nov 18, corrected): only the SPECIFIC pipeline
        # classes have from_single_file — AutoPipelineForText2Image
        # does NOT (ConfigMixin only) and neither does the base
        # DiffusionPipeline, in real diffusers 0.43.0. A single
        # file must load with StableDiffusionXLPipeline for SDXL
        # models (SDXL Turbo/base, SSD-1B) and
        # StableDiffusionPipeline for SD 1.5 models (SD Turbo,
        # SD 1.5). The earlier DiffusionPipeline fallback was
        # wrong and is superseded here.
        import sys
        import types
        used = {}

        class _FakePipe:
            def to(self, device):
                used["to"] = device
                return self

        def _make(name):
            class _Cls:
                @staticmethod
                def from_single_file(path, **kw):
                    used["single_file"] = (name, path)
                    used["single_file_kw"] = kw
                    return _FakePipe()

                @staticmethod
                def from_pretrained(path, **kw):
                    used["pretrained"] = (name, path)
                    return _FakePipe()
            return _Cls

        fake_diffusers = types.ModuleType("diffusers")
        fake_diffusers.StableDiffusionPipeline = _make("sd15")
        fake_diffusers.StableDiffusionXLPipeline = _make("sdxl")
        fake_torch = types.ModuleType("torch")
        fake_torch.float16 = "float16"
        # F2 (V37): the factory reads torch.float32 on a CPU
        # machine (dtype follows the device), so the stub needs
        # it too — the same string stand-in as float16.
        fake_torch.float32 = "float32"
        ckpt = Path(self.tmp.name) / "SSD-1B.safetensors"
        ckpt.write_bytes(b"fake")
        old_diffusers = sys.modules.get("diffusers")
        old_torch = sys.modules.get("torch")
        sys.modules["diffusers"] = fake_diffusers
        sys.modules["torch"] = fake_torch
        try:
            pipe = image_gen._real_pipeline_factory(
                str(ckpt), "ssd-1b")
            self.assertIsInstance(pipe, _FakePipe)
            self.assertEqual(used.get("single_file"),
                             ("sdxl", str(ckpt)))
            self.assertEqual(used.get("to"), "cpu")
            # V36: the single-file call carries the bundled
            # local config for its class AND low_cpu_mem_usage
            # False — never the meta path (diffusers 0.43.0
            # crashes it with accelerate present, NameErrors
            # without it).
            kw = used.get("single_file_kw") or {}
            self.assertIs(kw.get("low_cpu_mem_usage"), False)
            self.assertTrue(str(kw.get("config", "")).endswith(
                "picture-configs/sdxl"))
            used.clear()
            pipe = image_gen._real_pipeline_factory(
                str(ckpt), "sd-turbo")
            self.assertEqual(used.get("single_file"),
                             ("sd15", str(ckpt)))
            kw = used.get("single_file_kw") or {}
            self.assertIs(kw.get("low_cpu_mem_usage"), False)
            self.assertTrue(str(kw.get("config", "")).endswith(
                "picture-configs/sd15"))
        finally:
            if old_diffusers is None:
                sys.modules.pop("diffusers", None)
            else:
                sys.modules["diffusers"] = old_diffusers
            if old_torch is None:
                sys.modules.pop("torch", None)
            else:
                sys.modules["torch"] = old_torch

    def test_picture_config_dir_resolves_both_families(self):
        # V36: the bundled single-file configs live in the
        # tree (models/picture-configs/<family>/) and resolve
        # per pipeline class; a tree without them yields None
        # (the factory then lets diffusers fetch the config).
        sdxl = image_gen._picture_config_dir(
            "StableDiffusionXLPipeline")
        self.assertIsNotNone(sdxl)
        self.assertTrue((sdxl / "model_index.json").is_file())
        self.assertTrue(
            (sdxl / "tokenizer_2" / "vocab.json").is_file())
        sd15 = image_gen._picture_config_dir(
            "StableDiffusionPipeline")
        self.assertIsNotNone(sd15)
        self.assertTrue((sd15 / "model_index.json").is_file())
        self.assertTrue((sd15 / "tokenizer" / "vocab.json").is_file())
        self.assertIsNone(image_gen._picture_config_dir(
            "AutoPipelineForText2Image"))
        old_base = image_gen.BASE
        try:
            image_gen.BASE = Path(self.tmp.name)
            self.assertIsNone(image_gen._picture_config_dir(
                "StableDiffusionXLPipeline"))
        finally:
            image_gen.BASE = old_base

    def test_single_file_load_falls_back_to_other_family(self):
        # A browsed file whose family the variant gets wrong
        # still loads: the factory tries the other family's
        # class once instead of failing on a wrong guess.
        import sys
        import types
        used = {}

        class _FakePipe:
            def to(self, device):
                return self

        class _Wrong:
            @staticmethod
            def from_single_file(path, **kw):
                used["tried"] = used.get("tried", []) + ["sdxl"]
                raise ValueError("not an SDXL checkpoint")

            @staticmethod
            def from_pretrained(path, **kw):
                raise AssertionError("single-file path expected")

        class _Right:
            @staticmethod
            def from_single_file(path, **kw):
                used["loaded"] = path
                return _FakePipe()

            @staticmethod
            def from_pretrained(path, **kw):
                raise AssertionError("single-file path expected")

        fake_diffusers = types.ModuleType("diffusers")
        fake_diffusers.StableDiffusionXLPipeline = _Wrong
        fake_diffusers.StableDiffusionPipeline = _Right
        fake_torch = types.ModuleType("torch")
        fake_torch.float16 = "float16"
        # F2 (V37): the factory reads torch.float32 on a CPU
        # machine (dtype follows the device), so the stub needs
        # it too — the same string stand-in as float16.
        fake_torch.float32 = "float32"
        ckpt = Path(self.tmp.name) / "model.safetensors"
        ckpt.write_bytes(b"fake")
        old_diffusers = sys.modules.get("diffusers")
        old_torch = sys.modules.get("torch")
        sys.modules["diffusers"] = fake_diffusers
        sys.modules["torch"] = fake_torch
        try:
            pipe = image_gen._real_pipeline_factory(
                str(ckpt), "ssd-1b")
        finally:
            if old_diffusers is None:
                sys.modules.pop("diffusers", None)
            else:
                sys.modules["diffusers"] = old_diffusers
            if old_torch is None:
                sys.modules.pop("torch", None)
            else:
                sys.modules["torch"] = old_torch
        self.assertIsInstance(pipe, _FakePipe)
        self.assertEqual(used.get("tried"), ["sdxl"])
        self.assertEqual(used.get("loaded"), str(ckpt))

    def test_load_installing_is_not_cached(self):
        # V36 (Nov 18): while the background install runs, load()
        # reports it but does NOT cache it as a failure — the next
        # request re-checks and finds the libraries installed once
        # it finishes.
        import time
        sw = switches_file(self.tmp.name, image_gen=True)
        d = complete_gen_dir(self.tmp.name, "image")
        status_path = Path(self.tmp.name) / "picture-libs-install.json"
        orig_status = image_gen.PICTURE_INSTALL_STATUS
        orig_install = image_gen.install_picture_libraries
        image_gen.PICTURE_INSTALL_STATUS = status_path
        image_gen._INSTALL_RUNNING = False
        image_gen.install_picture_libraries = (
            lambda py=None, run=None: (True, "installed"))
        try:
            r = image_gen.ImageRunner(
                model_dir=d, switches_path=sw,
                hardware_probe=MODERN_PROBE)
            ok, detail = r.load()
            self.assertFalse(ok)
            self.assertIn("downloading", detail)
            self.assertFalse(r._load_attempted)
        finally:
            image_gen.PICTURE_INSTALL_STATUS = orig_status
            image_gen.install_picture_libraries = orig_install
            image_gen._INSTALL_RUNNING = False

    def test_generate_writes_a_real_png(self):
        r, pipe = _image_runner(self.tmp.name)
        out = Path(self.tmp.name) / "pic.png"
        result = r.generate("a purple rabbit", out, seed=7)
        self.assertTrue(result["ok"], result)
        self.assertTrue(out.exists())
        with Image.open(out) as img:
            self.assertEqual(img.size, (512, 512))
            self.assertEqual(img.format, "PNG")
        self.assertTrue(r.loaded)
        self.assertEqual(r.status()["state"], "loaded")
        r.release()
        self.assertFalse(r.loaded)

    def test_size_is_clamped(self):
        r, pipe = _image_runner(self.tmp.name)
        out = Path(self.tmp.name) / "big.png"
        result = r.generate("x", out, size=5000)
        self.assertTrue(result["ok"])
        self.assertEqual(result["size"], 1024)
        out2 = Path(self.tmp.name) / "small.png"
        result = r.generate("x", out2, size=10)
        self.assertEqual(result["size"], 256)

    def test_empty_prompt_refuses_without_loading(self):
        r, pipe = _image_runner(self.tmp.name)
        out = Path(self.tmp.name) / "empty.png"
        result = r.generate("   ", out)
        self.assertFalse(result["ok"])
        self.assertFalse(out.exists())
        self.assertEqual(pipe.calls, [])
        self.assertFalse(r.loaded)

    def test_failed_load_cached_and_retried_after_release(self):
        calls = []

        def failing(_model_dir):
            calls.append(1)
            raise RuntimeError("boom")

        sw = switches_file(self.tmp.name, image_gen=True)
        d = complete_gen_dir(self.tmp.name, "image")
        r = image_gen.ImageRunner(model_dir=d, switches_path=sw,
                                  pipeline_factory=failing,
                                  hardware_probe=MODERN_PROBE)
        self.assertFalse(r.load()[0])
        self.assertFalse(r.load()[0])
        self.assertEqual(len(calls), 1)
        r.release()
        self.assertFalse(r.load()[0])
        self.assertEqual(len(calls), 2)

    def test_no_network_in_real_factory_source(self):
        src = Path(image_gen.__file__).read_text()
        self.assertIn("local_files_only=True", src)
        for banned in ("requests", "urllib", "urlopen", "http.client"):
            self.assertNotIn(banned, src)

    def test_sha256_never_guessed(self):
        self.assertIsNone(image_gen.MODEL_SHA256)
        self.assertEqual(image_gen.MODEL_REPO,
                         "runwayml/stable-diffusion-v1-5")

    def test_default_picture_model_is_sd_1_5(self):
        # V37 (Nov 19): the default changed from SD Turbo to the
        # lighter SD 1.5 pruned — SD Turbo stays offered, just
        # not the default.
        self.assertEqual(image_gen.DEFAULT_VARIANT, "sd-1-5")
        self.assertIs(image_gen.variant_for_pick("auto"),
                      image_gen.VARIANTS["sd-1-5"])
        self.assertEqual(image_gen.VARIANTS["sd-1-5"]["steps"], 25)
        self.assertEqual(
            image_gen.VARIANTS["sd-1-5"]["single_file"]["file"],
            "v1-5-pruned-emaonly.safetensors")
        self.assertEqual(
            image_gen.VARIANTS["sd-1-5"]["single_file"]["bytes"],
            4265146304)
        self.assertIn("sd-turbo", image_gen.VARIANTS)
        self.assertEqual(image_gen.VARIANTS["sd-turbo"]["steps"], 1)

    def test_accelerate_is_a_required_picture_library(self):
        # V37 (Nov 19): without accelerate diffusers cannot use
        # its low-memory load path and a folder-form load peaks
        # ~6 GB. It must be required, installed, and verified.
        self.assertIn("accelerate", image_gen.REQUIRED_LIBRARIES)
        self.assertIn("accelerate",
                      image_gen._picture_venv_command("python3"))

    def test_install_picture_libraries_installs_accelerate(self):
        # V37 (Nov 19): accelerate rides the PyPI pip call and
        # the post-install probe imports it.
        calls = []

        class _R:
            def __init__(self, rc=0):
                self.returncode = rc

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return _R(0)

        ok, _ = image_gen.install_picture_libraries(
            py="python3", run=fake_run)
        self.assertTrue(ok)
        self.assertIn("accelerate", calls[1])
        self.assertIn("accelerate", calls[2][2])

    def test_detect_picture_gpu_reports_no_gpu_on_this_machine(self):
        # V37 (Nov 19, GPU fix): the sandbox has no graphics
        # card, so detection says "no GPU" with a plain reason
        # — never an error, never a crash. A probe that raises
        # reads the same way.
        info = image_gen.detect_picture_gpu()
        self.assertFalse(info["has_gpu"])
        self.assertIsNone(info["name"])
        self.assertTrue(info["reason"])

        def _boom(argv, **kw):
            raise RuntimeError("no nvidia-smi here")

        info = image_gen.detect_picture_gpu(run=_boom)
        self.assertFalse(info["has_gpu"])
        self.assertTrue(info["reason"])

    def test_detect_picture_gpu_finds_nvidia_card(self):
        # V37 (Nov 19, GPU fix): nvidia-smi naming a real card
        # reads as a GPU — here a 2 GB GTX 1050 Ti, the card
        # this fix is for — with its VRAM in GB.
        class _R:
            def __init__(self, stdout="", rc=0):
                self.stdout = stdout
                self.returncode = rc

        def fake_run(argv, **kw):
            if argv[0] != "nvidia-smi":
                return _R("", 1)
            if "compute_cap" in argv:
                return _R("6.1\n")
            return _R("NVIDIA GeForce GTX 1050 Ti, 2048 MiB\n")

        info = image_gen.detect_picture_gpu(run=fake_run)
        self.assertTrue(info["has_gpu"])
        self.assertIn("GTX 1050 Ti", info["name"])
        self.assertEqual(info["vram_gb"], 2.0)
        self.assertEqual(info["reason"], "")

    def test_detect_picture_gpu_rejects_non_nvidia_card(self):
        # V37 (Nov 19, GPU fix): torch's CUDA wheels run on
        # NVIDIA cards only — an AMD card the brain runner
        # could use over Vulkan is still "no GPU" for
        # pictures, said plainly.
        import tools.gpu as _gpu_mod
        orig = _gpu_mod.detect_gpu
        try:
            _gpu_mod.detect_gpu = lambda run=None, **kw: {
                "found": True, "usable": True,
                "name": "AMD Radeon RX 580",
                "vendor": "amd", "backend": "vulkan", "vram_mb": 8192,
                "vram_gb": 8.0, "compute_cap": None, "unified": False,
                "how": "lspci", "reason": "", "note": ""}
            info = image_gen.detect_picture_gpu()
            self.assertFalse(info["has_gpu"])
            self.assertIn("not an NVIDIA card", info["reason"])
        finally:
            _gpu_mod.detect_gpu = orig

    def test_install_picture_libraries_uses_cuda_index_when_gpu_found(self):
        # V37 (Nov 19, GPU fix): with a compatible NVIDIA card
        # detected, torch + torchvision come from the CUDA
        # index (cu126), not the CPU index — and the success
        # message says pictures run on the graphics card.
        calls = []

        class _R:
            def __init__(self, rc=0):
                self.returncode = rc

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return _R(0)

        gpu = {"has_gpu": True, "name": "NVIDIA GeForce GTX 1050 Ti",
               "vram_gb": 2.0, "reason": ""}
        ok, detail = image_gen.install_picture_libraries(
            py="python3", run=fake_run, gpu_info=gpu)
        self.assertTrue(ok)
        self.assertIn("graphics card", detail)
        torch_call = [c for c in calls if "torch" in c]
        self.assertEqual(len(torch_call), 1)
        self.assertIn("https://download.pytorch.org/whl/cu126",
                      torch_call[0])
        self.assertNotIn("whl/cpu", " ".join(torch_call[0]))

    def test_install_picture_libraries_falls_back_to_cpu_when_cuda_fails(self):
        # V37 (Nov 19, GPU fix): when the CUDA install cannot
        # be verified, the CPU install runs instead — pictures
        # still work, slower, and the message says the
        # graphics-card install failed and it fell back.
        calls = []
        state = {"cpu_torch_done": False}

        class _R:
            def __init__(self, rc=0):
                self.returncode = rc

        def fake_run(cmd, **kw):
            calls.append(cmd)
            if "-c" in cmd:
                # The import probe passes only once CPU torch
                # has been installed.
                return _R(0 if state["cpu_torch_done"] else 1)
            if "cu126" in " ".join(cmd):
                return _R(1)
            if "whl/cpu" in " ".join(cmd):
                state["cpu_torch_done"] = True
            return _R(0)

        gpu = {"has_gpu": True, "name": "NVIDIA GeForce GTX 1050 Ti",
               "vram_gb": 2.0, "reason": ""}
        ok, detail = image_gen.install_picture_libraries(
            py="python3", run=fake_run, gpu_info=gpu)
        self.assertTrue(ok)
        self.assertIn("fell back to the CPU", detail)
        torch_calls = [c for c in calls
                       if "install" in c and "torch" in c]
        self.assertTrue(any("whl/cu126" in " ".join(c)
                            for c in torch_calls))
        self.assertTrue(any("whl/cpu" in " ".join(c)
                            for c in torch_calls))

    def test_real_pipeline_factory_uses_cuda_and_offload_by_vram(self):
        # V37 (Nov 19, GPU fix): when torch can see a CUDA card
        # the pipeline goes to "cuda", not "cpu" — and on a
        # 2 GB card the CPU offload is switched on so the model
        # fits. On a 16 GB card the offload stays off (it would
        # only slow a big card down).
        import sys
        import types
        used = {}

        class _FakePipe:
            def to(self, device):
                used["to"] = device
                return self

            def enable_attention_slicing(self):
                used["attention_slicing"] = True

            def enable_vae_slicing(self):
                used["vae_slicing"] = True

            def enable_model_cpu_offload(self):
                used["model_offload"] = True

            def enable_sequential_cpu_offload(self):
                used["sequential_offload"] = True

        def _make():
            class _Cls:
                @staticmethod
                def from_single_file(path, **kw):
                    return _FakePipe()

                @staticmethod
                def from_pretrained(path, **kw):
                    return _FakePipe()
            return _Cls

        class _Props:
            def __init__(self, total_memory):
                self.total_memory = total_memory

        class _Cuda:
            def __init__(self, total_memory):
                self._total = total_memory

            def is_available(self):
                return True

            def get_device_properties(self, idx):
                return _Props(self._total)

        def _fake_torch(total_memory):
            mod = types.ModuleType("torch")
            mod.float16 = "float16"
            mod.cuda = _Cuda(total_memory)
            return mod

        fake_diffusers = types.ModuleType("diffusers")
        fake_diffusers.StableDiffusionPipeline = _make()
        fake_diffusers.StableDiffusionXLPipeline = _make()
        old_diffusers = sys.modules.get("diffusers")
        old_torch = sys.modules.get("torch")
        try:
            sys.modules["diffusers"] = fake_diffusers
            # A 2 GB card: cuda + model offload.
            sys.modules["torch"] = _fake_torch(2 * 1024 ** 3)
            pipe = image_gen._real_pipeline_factory(
                str(self.tmp.name), "sd-1-5")
            self.assertIsInstance(pipe, _FakePipe)
            self.assertEqual(used.get("to"), "cuda")
            self.assertTrue(used.get("model_offload"))
            self.assertTrue(used.get("attention_slicing"))
            # A 16 GB card: cuda, no offload.
            used.clear()
            sys.modules["torch"] = _fake_torch(16 * 1024 ** 3)
            pipe = image_gen._real_pipeline_factory(
                str(self.tmp.name), "sd-1-5")
            self.assertEqual(used.get("to"), "cuda")
            self.assertNotIn("model_offload", used)
            self.assertNotIn("sequential_offload", used)
        finally:
            if old_diffusers is None:
                sys.modules.pop("diffusers", None)
            else:
                sys.modules["diffusers"] = old_diffusers
            if old_torch is None:
                sys.modules.pop("torch", None)
            else:
                sys.modules["torch"] = old_torch

    def test_load_mismatch_names_file_and_variant(self):
        # V37 (Nov 19): a checkpoint whose weights do not match
        # the picked variant's architecture gets a plain error
        # naming the file and the variant — never a silent
        # fill with random weights.
        def _bad_factory(*args, **kwargs):
            raise RuntimeError(
                "Error(s) in loading state_dict for UNet2DConditionModel: "
                "size mismatch for conv_in.weight: copying a param "
                "with shape torch.Size([320, 4, 3, 3]) from checkpoint, "
                "the shape in current model is torch.Size([320, 9, 3, 3]).")

        sw = switches_file(self.tmp.name, image_gen=True)
        d = complete_gen_dir(self.tmp.name, "image", "sd-1-5")
        r = image_gen.ImageRunner(
            model_dir=d, switches_path=sw, variant="sd-1-5",
            pipeline_factory=_bad_factory,
            hardware_probe=MODERN_PROBE)
        ok, detail = r.load()
        self.assertFalse(ok)
        self.assertIn("does not match", detail)
        self.assertIn(str(d), detail)
        self.assertIn("SD 1.5", detail)
        self.assertIn("Download the right file", detail)
        src = Path(image_gen.__file__).read_text()
        self.assertNotIn("ignore_mismatched_sizes", src)

    def test_generate_wraps_inference_without_torch(self):
        # V37 (Nov 19): generate() runs under
        # torch.inference_mode() — but torch is not installed
        # in this sandbox, so an injected fake pipe must still
        # generate through the nullcontext fallback.
        r, pipe = _image_runner(self.tmp.name)
        out = Path(self.tmp.name) / "pic.png"
        result = r.generate("a purple rabbit", out)
        self.assertTrue(result["ok"], result)
        self.assertTrue(out.exists())


class MusicRunnerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_model_reports_and_writes_nothing(self):
        sw = switches_file(self.tmp.name, music_gen=True)
        d = Path(self.tmp.name) / "musicgen-small"
        r = music_gen.MusicRunner(model_dir=d, switches_path=sw,
                                  pipeline_factory=FakeMusicPipe(),
                                  hardware_probe=MODERN_PROBE)
        self.assertEqual(r.status()["state"], "missing_model")
        out = Path(self.tmp.name) / "out.wav"
        result = r.generate("a calm tune", out)
        self.assertFalse(result["ok"])
        self.assertFalse(out.exists())

    def test_music_switch_off_is_disabled(self):
        d = complete_gen_dir(self.tmp.name, "music")
        sw_off = switches_file(self.tmp.name, music_gen=False)
        r = music_gen.MusicRunner(model_dir=d, switches_path=sw_off,
                                  pipeline_factory=FakeMusicPipe(),
                                  hardware_probe=MODERN_PROBE)
        self.assertEqual(r.status()["state"], "disabled")

    def test_gate_state_not_cached_as_load_failure(self):
        """Switch off -> load() fails plainly; switch back on ->
        the SAME runner loads. Before the fix the first failure
        was cached as a "failed load" and the stale switch-off
        reason kept answering after the owner fixed the cause."""
        sw = switches_file(self.tmp.name, music_gen=False)
        d = complete_gen_dir(self.tmp.name, "music")
        r = music_gen.MusicRunner(model_dir=d, switches_path=sw,
                                  pipeline_factory=FakeMusicPipe(),
                                  hardware_probe=MODERN_PROBE)
        ok, detail = r.load()
        self.assertFalse(ok)
        self.assertIn("switch", detail.lower())
        self.assertFalse(r._load_attempted)
        switches_file(self.tmp.name, music_gen=True)
        ok, detail = r.load()
        self.assertTrue(ok, detail)
        self.assertTrue(r.loaded)

    def test_low_ram_still_attempts_load(self):
        # V30: RAM never refuses a load — a 4 GiB machine still
        # attempts it (the gate is CPU features only now).
        sw = switches_file(self.tmp.name, music_gen=True)
        d = complete_gen_dir(self.tmp.name, "music")
        r = music_gen.MusicRunner(model_dir=d, switches_path=sw,
                                  pipeline_factory=FakeMusicPipe(),
                                  hardware_probe=LOW_RAM_PROBE)
        self.assertEqual(r.status()["state"], "not_loaded")

    def test_generate_writes_a_real_wav(self):
        r, pipe = _music_runner(self.tmp.name)
        out = Path(self.tmp.name) / "tune.wav"
        result = r.generate("a calm tune", out, duration_s=2)
        self.assertTrue(result["ok"], result)
        self.assertTrue(out.exists())
        with wave.open(str(out), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), 32000)
            self.assertEqual(wf.getnframes(), 64000)
        self.assertEqual(result["duration_s"], 2)
        self.assertTrue(r.loaded)

    def test_duration_is_clamped_to_30s(self):
        r, pipe = _music_runner(self.tmp.name)
        out = Path(self.tmp.name) / "long.wav"
        result = r.generate("a tune", out, duration_s=99)
        self.assertTrue(result["ok"])
        self.assertEqual(result["duration_s"], 30)
        self.assertEqual(pipe.calls[0]["duration_s"], 30)
        out2 = Path(self.tmp.name) / "short.wav"
        result = r.generate("a tune", out2, duration_s=0)
        self.assertEqual(result["duration_s"], 1)

    def test_singing_refuses_without_loading_and_without_a_file(self):
        r, pipe = _music_runner(self.tmp.name)
        out = Path(self.tmp.name) / "song.wav"
        result = r.generate("a song with words", out, vocals=True)
        self.assertFalse(result["ok"])
        self.assertIn("can't sing", result["error"])
        self.assertFalse(out.exists())
        self.assertFalse(r.loaded)
        self.assertFalse(music_gen.CAN_SING)
        self.assertFalse(r.can_sing)

    def test_empty_prompt_refuses_without_loading(self):
        r, pipe = _music_runner(self.tmp.name)
        out = Path(self.tmp.name) / "empty.wav"
        result = r.generate("", out)
        self.assertFalse(result["ok"])
        self.assertFalse(out.exists())
        self.assertEqual(pipe.calls, [])

    def test_prompt_truncated_to_500_chars(self):
        r, pipe = _music_runner(self.tmp.name)
        out = Path(self.tmp.name) / "t.wav"
        result = r.generate("x" * 900, out, duration_s=1)
        self.assertTrue(result["ok"])
        self.assertEqual(len(pipe.calls[0]["prompt"]), 500)

    def test_failed_load_cached_and_retried_after_release(self):
        calls = []

        def failing(_model_dir):
            calls.append(1)
            raise RuntimeError("boom")

        sw = switches_file(self.tmp.name, music_gen=True)
        d = complete_gen_dir(self.tmp.name, "music")
        r = music_gen.MusicRunner(model_dir=d, switches_path=sw,
                                  pipeline_factory=failing,
                                  hardware_probe=MODERN_PROBE)
        self.assertFalse(r.load()[0])
        self.assertFalse(r.load()[0])
        self.assertEqual(len(calls), 1)
        r.release()
        self.assertFalse(r.load()[0])
        self.assertEqual(len(calls), 2)

    def test_no_network_in_real_factory_source(self):
        src = Path(music_gen.__file__).read_text()
        self.assertIn("local_files_only=True", src)
        for banned in ("requests", "urllib", "urlopen", "http.client"):
            self.assertNotIn(banned, src)

    def test_sha256_never_guessed(self):
        self.assertIsNone(music_gen.MODEL_SHA256)
        self.assertEqual(music_gen.MODEL_REPO,
                         "facebook/musicgen-small")


# --- CLI ---------------------------------------------------------------

def _load_main():
    spec = importlib.util.spec_from_file_location("wren_main",
                                                 BASE / "main.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CliTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = _load_main()

    def _ns(self, op, slot=None):
        return argparse.Namespace(op=op, slot=slot)

    def test_slots_list_prints_the_tree(self):
        with mock.patch("sys.stdout") as _out:
            pass
        import io
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = self.main.cmd_slots(self._ns("list"))
        self.assertEqual(rc, 0)
        text = buf.getvalue()
        for label in ("Main brain", "Music", "Picture", "Programming",
                      "Signal", "Security", "Vision", "Reasoner"):
            self.assertIn(label, text)
        self.assertIn("1. Main brain", text)

    def test_slots_status_prints_ram_honesty(self):
        import io
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = self.main.cmd_slots(self._ns("status"))
        self.assertEqual(rc, 0)
        text = buf.getvalue()
        self.assertIn("Loaded now", text)
        self.assertIn("measured RAM", text)
        self.assertIn("swap in and out", text)

    def test_slots_load_release_through_patched_registry(self):
        import io
        with mock.patch.object(slots, "load_slot",
                               return_value=(True, "loaded ok")) as ld:
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = self.main.cmd_slots(self._ns("load", "music"))
            self.assertEqual(rc, 0)
            ld.assert_called_once_with("music")
            self.assertIn("loaded ok", buf.getvalue())
        with mock.patch.object(slots, "release_slot",
                               return_value=(True, "released ok")) as rel:
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = self.main.cmd_slots(self._ns("release", "3"))
            self.assertEqual(rc, 0)
            rel.assert_called_once_with("3")

    def test_slots_load_unknown_slot_fails_plainly(self):
        import io
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = self.main.cmd_slots(self._ns("load", "nope"))
        self.assertEqual(rc, 1)
        self.assertIn("no slot", buf.getvalue())

    def test_slots_load_without_a_slot_is_usage(self):
        import io
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = self.main.cmd_slots(self._ns("load", None))
        self.assertEqual(rc, 2)

    def test_slots_signal_load_really_works(self):
        import io
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = self.main.cmd_slots(self._ns("load", "signal"))
        self.assertEqual(rc, 0)
        self.assertIn("on demand", buf.getvalue())

    def test_slots_blocked_when_master_off(self):
        with mock.patch.object(self.main, "blocked",
                               return_value="Master switch is OFF."):
            import io
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = self.main.cmd_slots(self._ns("list"))
            self.assertEqual(rc, 1)
            self.assertIn("Master switch", buf.getvalue())

    def test_new_switches_default_off(self):
        self.assertIs(self.main._DEFAULT_SWITCHES["music_gen"], False)
        self.assertIs(self.main._DEFAULT_SWITCHES["image_gen"], False)
        self.assertIs(self.main._DEFAULT_SWITCHES["master"], True)


# --- GUI tree (pure helpers + live window under a display) ----------

class GuiTreeTestCase(unittest.TestCase):
    def test_tree_values_are_plain_strings(self):
        from gui.app import format_slots_ram_line, slots_tree_values
        row = {"number": 2, "label": "Music", "model": "fake/repo",
               "status": "waiting", "estimated_ram_gb": 2.7}
        self.assertEqual(slots_tree_values(row),
                         ("2. Music", "fake/repo", "waiting",
                          "2.70 GB est."))
        row0 = dict(row, estimated_ram_gb=0.0)
        self.assertEqual(slots_tree_values(row0)[3], "—")
        summary = {"slots": [], "loaded": ["signal"], "waiting": ["brain"],
                   "loaded_count": 1, "waiting_count": 1,
                   "estimated_loaded_gb": 0.0,
                   "estimated_all_gb": 20.0, "system_ram_gb": 16.0,
                   "hardware_tier": "medium"}
        line = format_slots_ram_line(summary)
        self.assertIn("Loaded now (1): signal", line)
        self.assertIn("16.0 GB", line)
        self.assertIn("swap in and out", line)

    def test_gui_tree_builds_with_eight_rows(self):
        import tkinter as tk
        try:
            root = tk.Tk()
        except tk.TclError as e:
            self.skipTest("no display for the GUI tree test (%s)" % e)
        try:
            root.withdraw()
            from gui.app import WrenGui
            app = WrenGui(root)
            # The Models refresh runs in a thread; pump the loop
            # until the tree fills (or time out plainly).
            import time
            deadline = time.time() + 10
            while time.time() < deadline:
                root.update_idletasks()
                root.update()
                if len(app.slots_tree.get_children()) == 8:
                    break
                time.sleep(0.1)
            children = app.slots_tree.get_children()
            self.assertEqual(len(children), 8, "slots tree did not fill")
            self.assertEqual(
                [app.slots_tree.item(c, "values")[0] for c in children],
                ["1. Main brain", "2. Music", "3. Picture",
                 "4. Programming", "5. Signal", "6. Security",
                 "7. Vision", "8. Reasoner"])
            self.assertIn("Loaded now",
                          app.slots_ram_label.cget("text"))
            # The existing brain + multi-model text is still there.
            self.assertIn("model status",
                          app.models_out.get("1.0", "end").lower())
            # Load with nothing selected says so plainly.
            app._slots_load_release("load")
            root.update_idletasks()
            self.assertIn("Pick a slot", app._status_var.get())
            # Loading the Signal slot works end to end (no model,
            # no server) and refreshes the tree. The load's own
            # status line is transient — the refresh that follows
            # resets it to "Ready." — so the durable check is the
            # tree still holding all eight rows with no error.
            app.slots_tree.selection_set("signal")
            app._slots_load_release("load")
            deadline = time.time() + 10
            while time.time() < deadline:
                root.update_idletasks()
                root.update()
                if (len(app.slots_tree.get_children()) == 8
                        and app._status_var.get() == "Ready."):
                    break
                time.sleep(0.1)
            self.assertEqual(len(app.slots_tree.get_children()), 8)
            self.assertNotIn("could not", app._status_var.get())
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


class DarwinCpuFlagsTestCase(unittest.TestCase):
    """macOS CPU flags (Bunny Nov 16 ~18:28 — installer right
    for any PC): probe_hardware used to read /proc/cpuinfo on
    every non-Windows system, which does not exist on macOS,
    so no Mac ever got a runner recommendation. Intel Macs now
    read sysctl; Apple Silicon has no such oid and stays blank
    (owner picks, same as before — never guessed)."""

    def test_darwin_flags_read_sysctl(self):
        from types import SimpleNamespace

        def fake_run(cmd, **kwargs):
            self.assertEqual(cmd, ["sysctl", "-n",
                                   "machdep.cpu.features"])
            return SimpleNamespace(
                returncode=0,
                stdout="FPU VME DE PSE TSC MSR PAE MCE CX8 APIC SEP "
                       "MTRR PGE MCA CMOV PAT PSE36 CLFSH DS ACPI MMX "
                       "FXSR SSE SSE2 SS HTT TM PBE SSE3 PCLMULQDQ "
                       "DTES64 MON DSCPL VMX EST TM2 SSSE3 FMA CX16 "
                       "TPR PDCM SSE4.1 SSE4.2 x2APIC MOVBE POPCNT "
                       "AES PCID XSAVE OSXSAVE SEGLIM64 TSCTMR AVX1.0 "
                       "RDRAND F16C AVX2")
        flags = gen_slots._cpu_flags_darwin(run=fake_run)
        self.assertIn("avx2", flags)

    def test_darwin_flags_missing_sysctl_is_none(self):
        def raising_run(cmd, **kwargs):
            raise FileNotFoundError("sysctl")
        self.assertIsNone(gen_slots._cpu_flags_darwin(run=raising_run))

    def test_darwin_flags_apple_silicon_is_none(self):
        from types import SimpleNamespace

        def failing_run(cmd, **kwargs):
            return SimpleNamespace(returncode=1, stdout="")
        self.assertIsNone(gen_slots._cpu_flags_darwin(run=failing_run))

    def test_probe_hardware_darwin_uses_sysctl(self):
        from types import SimpleNamespace
        import sys as _sys
        real_platform = _sys.platform
        real_run = gen_slots.subprocess.run
        try:
            _sys.platform = "darwin"

            def fake_run(cmd, **kwargs):
                return SimpleNamespace(returncode=0,
                                       stdout="SSE4.2 AVX2")
            gen_slots.subprocess.run = fake_run
            probe = gen_slots.probe_hardware()
            self.assertTrue(probe["has_avx2"])
        finally:
            _sys.platform = real_platform
            gen_slots.subprocess.run = real_run


if __name__ == "__main__":
    unittest.main()


class SilenceTorchvisionWarningsTest(unittest.TestCase):
    """V36, Nov 18 (corrected live, not the first unit check):
    the transformers warning is emitted by the CHILD logger
    transformers.utils.import_utils with propagation off and
    the root logger's own handler — a filter on the parent
    logger is never consulted, so the first version of the
    silencer changed nothing on a real import. This test
    reproduces that exact shape: a child logger, propagation
    off, its own handler — and the warning must not reach the
    handler while any other warning still does."""

    def test_child_logger_warning_is_silenced_at_the_handler(self):
        import logging
        from tools.gen_slots import silence_torchvision_warnings

        seen = []

        class _Sink(logging.Handler):
            def emit(self, record):
                seen.append(record.getMessage())

        root = logging.getLogger("transformers")
        child = logging.getLogger("transformers.utils.import_utils")
        sink = _Sink()
        old_handlers = list(root.handlers)
        old_propagate = root.propagate
        old_child_propagate = child.propagate
        try:
            root.handlers = [sink]
            root.propagate = False
            child.propagate = True
            silence_torchvision_warnings()
            child.warning(
                "`CLIPImageProcessor` requires torchvision "
                "(not installed); falling back to "
                "`CLIPImageProcessorPil` for backward "
                "compatibility.")
            child.warning("a different warning still shows")
        finally:
            root.handlers = old_handlers
            root.propagate = old_propagate
            child.propagate = old_child_propagate
        self.assertEqual(seen, ["a different warning still shows"])

    def test_silencer_is_rerunnable_after_handlers_appear(self):
        # The module-top call runs before transformers is
        # imported (no handlers yet); the re-call after the
        # import must attach to the handlers that exist then.
        import logging
        from tools.gen_slots import (
            _TorchvisionWarningFilter, silence_torchvision_warnings)

        silence_torchvision_warnings()
        root = logging.getLogger("transformers")
        handler = logging.StreamHandler()
        root.addHandler(handler)
        try:
            silence_torchvision_warnings()
            self.assertTrue(any(
                isinstance(f, _TorchvisionWarningFilter)
                for f in handler.filters))
            # And a second re-call does not stack duplicates.
            silence_torchvision_warnings()
            self.assertEqual(
                sum(1 for f in handler.filters
                    if isinstance(f, _TorchvisionWarningFilter)), 1)
        finally:
            root.removeHandler(handler)


class PictureInstallRetryTest(unittest.TestCase):
    """V36, Nov 18 (installer guarantee): one failed pip call is
    retried once before the picture install is declared failed."""

    def test_install_retries_once_after_a_failed_attempt(self):
        # First attempt's pip calls fail, second attempt's
        # succeed and the import probe passes: ok True, and the
        # torch pip call ran twice (once per attempt).
        calls = []

        class _R:
            def __init__(self, rc=0):
                self.returncode = rc

        attempt = {"n": 0}

        def fake_run(cmd, **kw):
            calls.append(cmd)
            if "-c" in cmd:
                # The import probe passes only once a pip
                # attempt has succeeded (attempt 2).
                return _R(0 if attempt["n"] > 2 else 1)
            attempt["n"] += 1
            # The first two pip calls (attempt 1) fail.
            return _R(1 if attempt["n"] <= 2 else 0)

        ok, detail = image_gen.install_picture_libraries(
            py="python3", run=fake_run)
        self.assertTrue(ok)
        torch_calls = [c for c in calls
                       if "install" in c and "torch" in c]
        self.assertEqual(len(torch_calls), 2)

    def test_install_fails_after_both_attempts(self):
        class _R:
            def __init__(self, rc=0):
                self.returncode = rc

        def fake_run(cmd, **kw):
            return _R(1)

        ok, detail = image_gen.install_picture_libraries(
            py="/wren/.venv/Scripts/python.exe", run=fake_run)
        self.assertFalse(ok)
        self.assertIn("/wren/.venv/Scripts/python.exe -m pip install",
                      detail)
