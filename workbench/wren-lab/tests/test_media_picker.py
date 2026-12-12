"""Music + picture model slots (V19) — mocked tests only.

No real downloads, no real model loads: variant folders are fake
dirs with placeholder files (picture weights are minimal valid
safetensors fakes, sparse-sized to the gate's exact bytes),
pipelines are injected fakes (same shape as tests/test_slots.py),
and the hardware probes are injected dicts. The real
MusicGen-medium/large and alternative SD models were NOT
downloaded or run anywhere here; live picking/loading on her
T430 is device-gated.
"""

import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

BASE = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(BASE))

from tools import image_gen, model_picker, music_gen, slots

MODERN_PROBE = {
    "cpu_flags": ["avx2", "avx", "sse4_1"], "has_avx2": True,
    "total_ram_bytes": 16 * 1024 ** 3, "cpu_count": 8,
    "machine": "x86_64", "system": "Linux",
}
STRONG_PROBE = dict(MODERN_PROBE, total_ram_bytes=64 * 1024 ** 3)
MID_PROBE = dict(MODERN_PROBE, total_ram_bytes=8 * 1024 ** 3)
T430_PROBE = {
    "cpu_flags": ["avx", "sse4_1"], "has_avx2": False,
    "total_ram_bytes": 4 * 1024 ** 3, "cpu_count": 2,
    "machine": "x86_64", "system": "Linux",
}
LOW_RAM_PROBE = dict(MODERN_PROBE, total_ram_bytes=4 * 1024 ** 3)


def switches_file(tmp_path, **overrides):
    path = Path(tmp_path) / "switches.json"
    data = {"master": True,
            "music_gen": True, "image_gen": True}
    data.update(overrides)
    path.write_text(json.dumps(data))
    return str(path)


def _write_fake_safetensors(path, exact_bytes=None):
    """A minimal VALID safetensors file: one tiny F32 tensor —
    8-byte header length, a JSON header, 4 bytes of data — then
    (when exact_bytes is given) sparse-truncated to that size,
    so the wholeness gate's exact-size check passes without
    writing gigabytes to disk."""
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


def make_media_dir(root, which, variant_key):
    """A fake model dir for a variant: every file the runner
    checks for. Picture weight files are minimal VALID
    safetensors fakes, sparse-truncated to the exact size the
    wholeness gate expects — the Nov 24 gate refuses a folder
    whose weight files are not whole, so a 30-byte fake no
    longer loads. `which` is "music" or "picture"."""
    table = (music_gen.VARIANTS if which == "music"
             else image_gen.VARIANTS)
    info = table[variant_key]
    d = Path(root) / "models" / info["dir"]
    sizes = (image_gen.FOLDER_WEIGHT_SIZES.get(info["repo"], {})
             if which == "picture" else {})
    for name in info["files"]:
        p = d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if which == "picture" and p.suffix == ".safetensors":
            _write_fake_safetensors(p, sizes.get(name))
        else:
            p.write_bytes(b"fake weights, not a real model")
    return d


def write_picks(root, picks):
    p = Path(root) / "self" / "model_picks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(picks))
    return p


class FakeMusicPipe:
    """Injected music pipeline: records the call, returns 2 s of
    silence at 32 kHz."""

    def __init__(self):
        self.calls = []
        self.dirs = []

    def __call__(self, model_dir=None):
        self.dirs.append(str(model_dir))
        return self

    def generate_audio(self, prompt, duration_s):
        self.calls.append({"prompt": prompt, "duration_s": duration_s})
        return [0.0] * (32000 * 2), 32000


class FakeImagePipe:
    """Injected picture pipeline: records the call, returns a
    small real PIL image. Serves both roles the runner needs:
    called with a model dir (the factory) it returns itself;
    called with generation kwargs (the pipeline) it returns a
    result with one image."""

    def __init__(self):
        self.calls = []
        self.dirs = []

    def __call__(self, model_dir=None, **kwargs):
        if kwargs:
            self.calls.append(kwargs)
            img = Image.new("RGB", (64, 64), "purple")

            class _Result:
                images = [img]

            return _Result()
        self.dirs.append(str(model_dir))
        return self


class MediaPickTest(unittest.TestCase):
    """The picker stores, validates, and refuses media picks."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_music_pick_round_trips(self):
        result = model_picker.set_pick(
            "music", "musicgen-medium", base=self.root,
            hardware_probe=MODERN_PROBE)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], "musicgen-medium")
        self.assertEqual(model_picker.get_pick(
            "music", base=self.root), "musicgen-medium")
        self.assertEqual(model_picker.all_picks(base=self.root),
                         {"music": "musicgen-medium"})
        stored = json.loads(
            (self.root / "self" / "model_picks.json").read_text())
        self.assertEqual(stored["music"], "musicgen-medium")

    def test_picture_pick_round_trips(self):
        result = model_picker.set_pick(
            "picture", "sdxl-turbo", base=self.root,
            hardware_probe=MODERN_PROBE)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], "sdxl-turbo")
        self.assertEqual(model_picker.get_pick(
            "picture", base=self.root), "sdxl-turbo")

    def test_music_and_picture_picks_live_together(self):
        model_picker.set_pick("music", "musicgen-medium",
                              base=self.root, hardware_probe=MODERN_PROBE)
        model_picker.set_pick("picture", "sd-1-5",
                              base=self.root, hardware_probe=MODERN_PROBE)
        self.assertEqual(model_picker.all_picks(base=self.root),
                         {"music": "musicgen-medium",
                          "picture": "sd-1-5"})

    def test_auto_clears_a_media_pick(self):
        model_picker.set_pick("music", "musicgen-medium",
                              base=self.root, hardware_probe=MODERN_PROBE)
        result = model_picker.set_pick(
            "music", "auto", base=self.root, hardware_probe=MODERN_PROBE)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], "")
        self.assertEqual(model_picker.get_pick(
            "music", base=self.root), "")

    def test_unknown_music_pick_refuses(self):
        result = model_picker.set_pick(
            "music", "musicgen-huge", base=self.root,
            hardware_probe=MODERN_PROBE)
        self.assertFalse(result["ok"])
        self.assertIn("not a music model", result["error"])
        self.assertEqual(model_picker.get_pick(
            "music", base=self.root), "")

    def test_gguf_filename_as_music_pick_refuses(self):
        result = model_picker.set_pick(
            "music", "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
            base=self.root, hardware_probe=MODERN_PROBE)
        self.assertFalse(result["ok"])
        self.assertIn("not a music model", result["error"])

    def test_unknown_picture_pick_refuses(self):
        result = model_picker.set_pick(
            "picture", "sd-turbo-2", base=self.root,
            hardware_probe=MODERN_PROBE)
        self.assertFalse(result["ok"])
        self.assertIn("not a picture model", result["error"])
        self.assertEqual(model_picker.get_pick(
            "picture", base=self.root), "")

    def test_gguf_filename_as_picture_pick_refuses(self):
        result = model_picker.set_pick(
            "picture", "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
            base=self.root, hardware_probe=MODERN_PROBE)
        self.assertFalse(result["ok"])
        self.assertIn("not a picture model", result["error"])

    def test_unique_substring_pick_works(self):
        result = model_picker.set_pick(
            "music", "medium", base=self.root,
            hardware_probe=MODERN_PROBE)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], "musicgen-medium")

    def test_ambiguous_substring_pick_refuses(self):
        result = model_picker.set_pick(
            "music", "musicgen", base=self.root,
            hardware_probe=MODERN_PROBE)
        self.assertFalse(result["ok"])
        self.assertIn("not a music model", result["error"])

    def test_t430_gate_refuses_both_slots(self):
        for slot in ("music", "picture"):
            result = model_picker.set_pick(
                slot, "musicgen-small" if slot == "music" else "sd-turbo",
                base=self.root, hardware_probe=T430_PROBE)
            self.assertFalse(result["ok"])
            self.assertIn("cannot run", result["error"])
            self.assertIn("AVX2", result["error"])
            self.assertEqual(model_picker.get_pick(
                slot, base=self.root), "")

    def test_large_music_stores_on_any_ram(self):
        # V30: RAM never refuses a pick — the biggest music
        # model stores on a 16 GB machine, and on a 4 GB one
        # too, with a plain-words warning instead of a refusal.
        stored = model_picker.set_pick(
            "music", "musicgen-large", base=self.root,
            hardware_probe=MODERN_PROBE)
        self.assertTrue(stored["ok"], stored)
        self.assertEqual(stored["pick"], "musicgen-large")
        self.assertNotIn("warning", stored)
        strong = model_picker.set_pick(
            "music", "musicgen-large", base=self.root,
            hardware_probe=STRONG_PROBE)
        self.assertTrue(strong["ok"], strong)
        self.assertEqual(strong["pick"], "musicgen-large")
        low = model_picker.set_pick(
            "music", "musicgen-large", base=self.root,
            hardware_probe=LOW_RAM_PROBE)
        self.assertTrue(low["ok"], low)
        self.assertEqual(low["pick"], "musicgen-large")
        self.assertIn("4.0 GiB", low.get("warning", ""))
        self.assertIn("try it anyway", low.get("warning", ""))

    def test_sdxl_stores_on_mid_machine(self):
        # V30: the 16 GB picture model stores on an 8 GB
        # machine — RAM never refuses a pick.
        stored = model_picker.set_pick(
            "picture", "sdxl-turbo", base=self.root,
            hardware_probe=MID_PROBE)
        self.assertTrue(stored["ok"], stored)
        self.assertEqual(stored["pick"], "sdxl-turbo")
        allowed = model_picker.set_pick(
            "picture", "sd-1-5", base=self.root,
            hardware_probe=MID_PROBE)
        self.assertTrue(allowed["ok"], allowed)

    def test_list_media_choices_strong_machine(self):
        self.assertEqual(
            model_picker.list_media_choices(
                "music", hardware_probe=STRONG_PROBE),
            ["auto", "musicgen-small", "musicgen-medium",
             "musicgen-large"])
        self.assertEqual(
            model_picker.list_media_choices(
                "picture", hardware_probe=STRONG_PROBE),
            # V33: each variant as a folder, then as a single
            # file — one list, one dropdown, one slot.
            ["auto", "sd-turbo", "sd-turbo-single",
             "sd-1-5", "sd-1-5-single",
             "sdxl-turbo", "sdxl-turbo-single",
             "sdxl-base", "sdxl-base-single",
             "ssd-1b", "ssd-1b-single"])

    def test_list_media_choices_mid_machine(self):
        # V30: RAM never filters the list — every variant is
        # offered on an 8 GB machine.
        self.assertEqual(
            model_picker.list_media_choices(
                "music", hardware_probe=MID_PROBE),
            ["auto", "musicgen-small", "musicgen-medium",
             "musicgen-large"])
        self.assertEqual(
            model_picker.list_media_choices(
                "picture", hardware_probe=MID_PROBE),
            # V33: each variant as a folder, then as a single
            # file — one list, one dropdown, one slot.
            ["auto", "sd-turbo", "sd-turbo-single",
             "sd-1-5", "sd-1-5-single",
             "sdxl-turbo", "sdxl-turbo-single",
             "sdxl-base", "sdxl-base-single",
             "ssd-1b", "ssd-1b-single"])

    def test_list_media_choices_low_ram_offers_all(self):
        # V30: even 4 GB offers every variant — the load is
        # attempted, and a genuine failure names the numbers.
        self.assertEqual(
            model_picker.list_media_choices(
                "music", hardware_probe=LOW_RAM_PROBE),
            ["auto", "musicgen-small", "musicgen-medium",
             "musicgen-large"])
        self.assertEqual(
            model_picker.list_media_choices(
                "picture", hardware_probe=LOW_RAM_PROBE),
            # V33: each variant as a folder, then as a single
            # file — one list, one dropdown, one slot.
            ["auto", "sd-turbo", "sd-turbo-single",
             "sd-1-5", "sd-1-5-single",
             "sdxl-turbo", "sdxl-turbo-single",
             "sdxl-base", "sdxl-base-single",
             "ssd-1b", "ssd-1b-single"])

    def test_list_media_choices_t430_is_auto_only(self):
        self.assertEqual(
            model_picker.list_media_choices(
                "music", hardware_probe=T430_PROBE), ["auto"])
        self.assertEqual(
            model_picker.list_media_choices(
                "picture", hardware_probe=T430_PROBE), ["auto"])
        note = model_picker.media_gate_note(
            "music", hardware_probe=T430_PROBE)
        self.assertIn("cannot run", note)
        self.assertIn("AVX2", note)

    def test_media_gate_note_quiet_on_strong_machine(self):
        self.assertEqual(model_picker.media_gate_note(
            "music", hardware_probe=STRONG_PROBE), "")
        self.assertEqual(model_picker.media_gate_note(
            "picture", hardware_probe=STRONG_PROBE), "")

    def test_media_gate_note_low_ram_advises_not_refuses(self):
        # V30: low RAM produces advice ("try it anyway"), never
        # a refusal — and the note never says "not offered".
        note = model_picker.media_gate_note(
            "music", hardware_probe=LOW_RAM_PROBE)
        self.assertIn("4.0 GiB", note)
        self.assertIn("try it anyway", note)
        self.assertNotIn("not offered", note)

    def test_pick_status_music_auto_and_picked(self):
        auto = model_picker.pick_status("music", base=self.root)
        self.assertEqual(auto["pick"], "")
        self.assertIn("MusicGen-small", auto["detail"])
        self.assertIn("default", auto["detail"])
        model_picker.set_pick("music", "musicgen-medium",
                              base=self.root, hardware_probe=MODERN_PROBE)
        picked = model_picker.pick_status("music", base=self.root)
        self.assertEqual(picked["pick"], "musicgen-medium")
        self.assertIn("your pick", picked["detail"])
        # V30: plain name, never the repo ID, and no RAM floor.
        self.assertIn("MusicGen-medium (by Meta)", picked["detail"])
        self.assertNotIn("facebook/", picked["detail"])
        self.assertNotIn("16 GB", picked["detail"])

    def test_pick_status_picture_auto_and_picked(self):
        auto = model_picker.pick_status("picture", base=self.root)
        self.assertEqual(auto["pick"], "")
        self.assertIn("SD 1.5", auto["detail"])
        self.assertIn("default", auto["detail"])
        model_picker.set_pick("picture", "sdxl-base",
                              base=self.root, hardware_probe=MODERN_PROBE)
        picked = model_picker.pick_status("picture", base=self.root)
        self.assertEqual(picked["pick"], "sdxl-base")
        self.assertIn("your pick", picked["detail"])
        # V30: plain name, never the repo ID, and no RAM floor.
        self.assertIn("SDXL base (by Stability AI)", picked["detail"])
        self.assertNotIn("stabilityai/", picked["detail"])
        self.assertNotIn("16 GB", picked["detail"])

    def test_pick_status_stale_media_pick_says_so(self):
        write_picks(self.root, {"music": "musicgen-huge"})
        st = model_picker.pick_status("music", base=self.root)
        self.assertEqual(st["pick"], "musicgen-huge")
        self.assertIn("not a music model", st["detail"])
        self.assertIn("default is used", st["detail"])


class MusicEngineVariantTest(unittest.TestCase):
    """The music engine honours a stored pick, and falls back
    plainly on a stale one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sw = switches_file(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _runner(self, variant_key, **kw):
        d = make_media_dir(self.root, "music", variant_key)
        kw.setdefault("model_dir", d)
        kw.setdefault("switches_path", self.sw)
        kw.setdefault("hardware_probe", MODERN_PROBE)
        return music_gen.MusicRunner(**kw)

    def test_auto_is_small(self):
        r = self._runner("musicgen-small",
                         pipeline_factory=FakeMusicPipe())
        self.assertEqual(r.variant_key, "musicgen-small")
        self.assertEqual(r.variant["repo"], "facebook/musicgen-small")
        self.assertEqual(r.status()["model_repo"],
                         "facebook/musicgen-small")
        self.assertEqual(r.status()["variant"], "musicgen-small")

    def test_runner_honours_stored_pick(self):
        write_picks(self.root, {"music": "musicgen-medium"})
        with mock.patch.object(music_gen, "BASE", self.root):
            d = make_media_dir(self.root, "music", "musicgen-medium")
            r = music_gen.MusicRunner(
                switches_path=self.sw, hardware_probe=MODERN_PROBE,
                pipeline_factory=FakeMusicPipe())
            self.assertEqual(r.variant_key, "musicgen-medium")
            self.assertEqual(r.model_dir, d)
            self.assertEqual(r.status()["model_repo"],
                             "facebook/musicgen-medium")

    def test_runner_falls_back_on_stale_pick_and_says_so(self):
        write_picks(self.root, {"music": "musicgen-huge"})
        with mock.patch.object(music_gen, "BASE", self.root):
            r = music_gen.MusicRunner(
                switches_path=self.sw, hardware_probe=MODERN_PROBE,
                pipeline_factory=FakeMusicPipe())
            self.assertEqual(r.variant_key, "musicgen-small")
            self.assertEqual(r.model_dir,
                             self.root / "models" / "musicgen-small")
            self.assertIn("not a music model",
                          r.status()["detail"])
            self.assertIn("MusicGen-small", r.status()["detail"])

    def test_runner_honours_explicit_variant(self):
        r = music_gen.MusicRunner(
            switches_path=self.sw, hardware_probe=STRONG_PROBE,
            pipeline_factory=FakeMusicPipe(), variant="musicgen-large")
        self.assertEqual(r.variant_key, "musicgen-large")
        self.assertEqual(r.model_dir.name, "musicgen-large")

    def test_generate_uses_picked_model(self):
        pipe = FakeMusicPipe()
        r = self._runner("musicgen-medium", pipeline_factory=pipe)
        out = self.root / "tune.wav"
        result = r.generate("a calm tune", str(out), duration_s=2)
        self.assertTrue(result["ok"], result)
        self.assertTrue(out.exists())
        self.assertEqual(result["model_repo"],
                         "facebook/musicgen-medium")
        self.assertEqual(pipe.dirs, [str(r.model_dir)])
        self.assertIn("musicgen-medium", pipe.dirs[0])

    def test_missing_variant_files_reports_plainly(self):
        d = self.root / "models" / "musicgen-medium"
        d.mkdir(parents=True)
        r = music_gen.MusicRunner(
            model_dir=d, switches_path=self.sw,
            hardware_probe=MODERN_PROBE,
            pipeline_factory=FakeMusicPipe())
        st = r.status()
        self.assertEqual(st["state"], "missing_model")
        self.assertIn("MusicGen-medium", st["detail"])
        self.assertIn("7.5 GB", st["detail"])


class PictureEngineVariantTest(unittest.TestCase):
    """The picture engine honours a stored pick, uses the
    variant's steps/guidance/size, and falls back plainly on a
    stale one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sw = switches_file(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _runner(self, variant_key, **kw):
        d = make_media_dir(self.root, "picture", variant_key)
        kw.setdefault("model_dir", d)
        kw.setdefault("switches_path", self.sw)
        kw.setdefault("hardware_probe", MODERN_PROBE)
        return image_gen.ImageRunner(**kw)

    def test_explicit_sd_turbo_pick(self):
        # V37: SD Turbo is still offered — it is just no longer
        # the default. (Was test_auto_is_sd_turbo; the body only
        # ever exercised an explicit "sd-turbo" pick.)
        r = self._runner("sd-turbo",
                         pipeline_factory=FakeImagePipe())
        self.assertEqual(r.variant_key, "sd-turbo")
        self.assertEqual(r.variant["repo"], "stabilityai/sd-turbo")
        self.assertEqual((r.steps, r.guidance, r.default_size),
                         (1, 0.0, 512))
        self.assertEqual(r.status()["variant"], "sd-turbo")

    def test_runner_honours_stored_pick(self):
        write_picks(self.root, {"picture": "sdxl-base"})
        with mock.patch.object(image_gen, "BASE", self.root):
            d = make_media_dir(self.root, "picture", "sdxl-base")
            r = image_gen.ImageRunner(
                switches_path=self.sw, hardware_probe=MODERN_PROBE,
                pipeline_factory=FakeImagePipe())
            self.assertEqual(r.variant_key, "sdxl-base")
            self.assertEqual(r.model_dir, d)
            self.assertEqual((r.steps, r.guidance, r.default_size),
                             (30, 7.5, 1024))
            self.assertEqual(r.status()["model_repo"],
                             "stabilityai/stable-diffusion-xl-base-1.0")

    def test_runner_falls_back_on_stale_pick_and_says_so(self):
        write_picks(self.root, {"picture": "not-a-model"})
        with mock.patch.object(image_gen, "BASE", self.root):
            r = image_gen.ImageRunner(
                switches_path=self.sw, hardware_probe=MODERN_PROBE,
                pipeline_factory=FakeImagePipe())
            self.assertEqual(r.variant_key, "sd-1-5")
            self.assertEqual(r.model_dir,
                             self.root / "models" / "stable-diffusion-v1-5")
            self.assertIn("not a picture model",
                          r.status()["detail"])
            self.assertIn("SD 1.5", r.status()["detail"])

    def test_generate_uses_picked_steps_and_size(self):
        pipe = FakeImagePipe()
        r = self._runner("sd-1-5", pipeline_factory=pipe)
        out = self.root / "pic.png"
        result = r.generate("a purple cat", str(out))
        self.assertTrue(result["ok"], result)
        self.assertTrue(out.exists())
        self.assertEqual(result["model_repo"],
                         "runwayml/stable-diffusion-v1-5")
        self.assertEqual(result["steps"], 25)
        self.assertEqual(result["size"], 512)
        self.assertEqual(pipe.calls[0]["num_inference_steps"], 25)
        self.assertEqual(pipe.calls[0]["guidance_scale"], 7.5)

    def test_generate_sdxl_defaults_to_1024(self):
        pipe = FakeImagePipe()
        r = self._runner("sdxl-turbo", pipeline_factory=pipe)
        out = self.root / "big.png"
        result = r.generate("a mountain", str(out))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["size"], 1024)
        self.assertEqual(result["steps"], 1)
        self.assertEqual(pipe.calls[0]["num_inference_steps"], 1)

    def test_missing_variant_files_reports_plainly(self):
        d = self.root / "models" / "sdxl-turbo"
        d.mkdir(parents=True)
        (d / "model_index.json").write_bytes(b"{}")
        r = image_gen.ImageRunner(
            model_dir=d, switches_path=self.sw,
            hardware_probe=MODERN_PROBE,
            pipeline_factory=FakeImagePipe())
        st = r.status()
        self.assertEqual(st["state"], "missing_model")
        self.assertIn("SDXL Turbo", st["detail"])
        self.assertIn("12.1 GB", st["detail"])


class RegistryFollowsPickTest(unittest.TestCase):
    """The slots registry shows the picked variant's files and
    RAM estimate, not the default's."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sw = switches_file(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_music_row_follows_medium_pick(self):
        d = make_media_dir(self.root, "music", "musicgen-medium")
        r = music_gen.MusicRunner(
            model_dir=d, switches_path=self.sw,
            hardware_probe=MODERN_PROBE,
            pipeline_factory=FakeMusicPipe())
        rows = slots.list_slots(switches_path=self.sw,
                                runners={"music": r})
        row = next(x for x in rows if x["key"] == "music")
        # V30: the row shows the plain name, never the repo ID.
        self.assertEqual(
            row["model"],
            "MusicGen-medium (by Meta) — richer instrumental tunes")
        self.assertEqual(row["model_files"],
                         music_gen.VARIANTS["musicgen-medium"]["files"])
        self.assertEqual(row["estimated_ram_gb"],
                         r.estimated_resident_gb)
        self.assertGreater(row["estimated_ram_gb"], 7.0)


def make_browsed_music_dir(root, name="my-music", sharded=False,
                           weight_bytes=1024):
    """A fake browsed music folder: the config files plus a
    weights file (one .bin, or the sharded pair named by the
    weights index)."""
    d = Path(root) / name
    for fname in music_gen.MUSIC_BROWSED_REQUIRED:
        p = d / fname
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"fake config")
    if sharded:
        index = {"metadata": {}, "weight_map": {
            "a": "pytorch_model-00001-of-00002.bin",
            "b": "pytorch_model-00002-of-00002.bin"}}
        (d / "pytorch_model.bin.index.json").write_text(
            json.dumps(index))
        for shard in ("pytorch_model-00001-of-00002.bin",
                      "pytorch_model-00002-of-00002.bin"):
            (d / shard).write_bytes(b"x" * weight_bytes)
    else:
        (d / "pytorch_model.bin").write_bytes(b"x" * weight_bytes)
    return d


def make_browsed_picture_dir(root, name="my-pictures", xl=False):
    """A fake browsed picture folder: model_index.json plus
    the unet, text encoder, and VAE weights (plus the second
    text encoder when xl)."""
    d = Path(root) / name
    for fname in image_gen.PICTURE_BROWSED_REQUIRED:
        p = d / fname
        p.parent.mkdir(parents=True, exist_ok=True)
        if fname == "model_index.json":
            p.write_text(json.dumps({
                "_class_name": ("StableDiffusionXLPipeline" if xl
                                else "StableDiffusionPipeline")}))
        else:
            p.write_bytes(b"fake weights")
    if xl:
        for fname in image_gen.PICTURE_BROWSED_XL_REQUIRED:
            p = d / fname
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"fake weights")
    return d


class BrowsedFolderTest(unittest.TestCase):
    """Browse… folders (V19): validation, path picks,
    moved-folder fallback, and the slots view.

    No real models, no real loads: the folders are fake dirs
    with empty files, and the stored picks live in a tmp
    tree's self/model_picks.json (BASE is patched to it where
    the engine reads the pick). Live picking/loading on her
    T430 is device-gated.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sw = switches_file(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_music_browsed_dir_validates(self):
        d = make_browsed_music_dir(self.root)
        ok, files, err = music_gen.validate_browsed_dir(d)
        self.assertTrue(ok, err)
        self.assertEqual(files, music_gen.MUSIC_BROWSED_REQUIRED
                         + ["pytorch_model.bin"])
        self.assertEqual(err, "")
        self.assertEqual(music_gen.dir_size_bytes(d),
                         3 * len(b"fake config") + 1024)

    def test_music_browsed_dir_sharded_validates(self):
        d = make_browsed_music_dir(self.root, sharded=True)
        ok, files, err = music_gen.validate_browsed_dir(d)
        self.assertTrue(ok, err)
        self.assertIn("pytorch_model.bin.index.json", files)
        self.assertIn("pytorch_model-00001-of-00002.bin", files)
        self.assertIn("pytorch_model-00002-of-00002.bin", files)

    def test_music_browsed_dir_missing_weights_refuses(self):
        d = Path(self.root) / "my-music"
        for fname in music_gen.MUSIC_BROWSED_REQUIRED:
            p = d / fname
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"fake config")
        ok, _files, err = music_gen.validate_browsed_dir(d)
        self.assertFalse(ok)
        self.assertIn("no MusicGen weights file", err)

    def test_music_browsed_dir_missing_shard_refuses(self):
        d = make_browsed_music_dir(self.root, sharded=True)
        (d / "pytorch_model-00002-of-00002.bin").unlink()
        ok, _files, err = music_gen.validate_browsed_dir(d)
        self.assertFalse(ok)
        self.assertIn("pytorch_model-00002-of-00002.bin", err)

    def test_music_browsed_dir_not_a_folder_refuses(self):
        f = Path(self.root) / "not-a-folder"
        f.write_bytes(b"nope")
        ok, _files, err = music_gen.validate_browsed_dir(f)
        self.assertFalse(ok)
        self.assertIn("not a folder", err)

    def test_picture_browsed_dir_validates(self):
        d = make_browsed_picture_dir(self.root)
        ok, files, err = image_gen.validate_browsed_dir(d)
        self.assertTrue(ok, err)
        self.assertEqual(files, image_gen.PICTURE_BROWSED_REQUIRED)
        info = image_gen._browsed_info(d)
        self.assertEqual(info["default_size"], 512)
        self.assertEqual(info["steps"], 25)
        self.assertEqual(info["guidance"], 7.5)
        self.assertGreaterEqual(info["min_ram_gb"], 8)

    def test_picture_browsed_dir_xl_validates(self):
        d = make_browsed_picture_dir(self.root, xl=True)
        ok, _files, err = image_gen.validate_browsed_dir(d)
        self.assertTrue(ok, err)
        self.assertEqual(image_gen._browsed_info(d)["default_size"],
                         1024)

    def test_picture_browsed_dir_missing_xl_encoder_refuses(self):
        d = make_browsed_picture_dir(self.root, xl=True)
        (d / "text_encoder_2" / "model.safetensors").unlink()
        ok, _files, err = image_gen.validate_browsed_dir(d)
        self.assertFalse(ok)
        self.assertIn("text_encoder_2/model.safetensors", err)

    def test_music_path_pick_round_trips(self):
        d = make_browsed_music_dir(self.root)
        result = model_picker.set_pick(
            "music", str(d), base=self.root,
            hardware_probe=STRONG_PROBE)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], str(d))
        # Re-read fresh from the file, not from any cached state.
        stored = json.loads((self.root / "self"
                             / "model_picks.json").read_text())
        self.assertEqual(stored, {"music": str(d)})
        self.assertEqual(model_picker.get_pick(
            "music", base=self.root), str(d))
        self.assertEqual(model_picker.display_pick(str(d)), "my-music")

    def test_music_path_pick_resolves_to_browsed_info(self):
        d = make_browsed_music_dir(self.root)
        write_picks(self.root, {"music": str(d)})
        with mock.patch.object(music_gen, "BASE", self.root):
            key, info, note = music_gen.resolve_variant()
        self.assertEqual(key, str(d))
        self.assertEqual(note, "")
        self.assertEqual(info["repo"], "browsed folder")
        self.assertEqual(info["files"],
                         music_gen.MUSIC_BROWSED_REQUIRED
                         + ["pytorch_model.bin"])
        self.assertGreaterEqual(info["min_ram_gb"], 8)
        with mock.patch.object(music_gen, "BASE", self.root):
            self.assertEqual(music_gen.default_model_dir(), d)

    def test_music_path_pick_moved_falls_back_plainly(self):
        d = make_browsed_music_dir(self.root)
        write_picks(self.root, {"music": str(d)})
        import shutil
        shutil.rmtree(d)
        with mock.patch.object(music_gen, "BASE", self.root):
            key, info, note = music_gen.resolve_variant()
        self.assertEqual(key, "musicgen-small")
        self.assertIn(str(d), note)
        self.assertIn("is not there any more", note)

    def test_picture_path_pick_round_trips_and_resolves(self):
        d = make_browsed_picture_dir(self.root)
        result = model_picker.set_pick(
            "picture", str(d), base=self.root,
            hardware_probe=STRONG_PROBE)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], str(d))
        write_picks(self.root, {"picture": str(d)})
        with mock.patch.object(image_gen, "BASE", self.root):
            key, info, note = image_gen.resolve_variant()
        self.assertEqual(key, str(d))
        self.assertEqual(note, "")
        self.assertEqual(info["repo"], "browsed folder")
        self.assertEqual(info["default_size"], 512)
        with mock.patch.object(image_gen, "BASE", self.root):
            self.assertEqual(image_gen.default_model_dir(), d)

    def test_slots_view_uses_browsed_runner_info(self):
        d = make_browsed_music_dir(self.root)
        info = music_gen._browsed_info(d)

        class FakeBrowsedRunner:
            variant = info
            estimated_resident_gb = round(
                info["size_approx_bytes"] / 1024 ** 3 + 0.5, 2)

            def status(self):
                return {"model_repo": "browsed folder",
                        "variant": str(d), "state": "not_loaded",
                        "detail": "browsed folder, not loaded yet."}

        rows = slots.list_slots(switches_path=self.sw,
                                runners={"music": FakeBrowsedRunner()})
        row = next(x for x in rows if x["key"] == "music")
        self.assertEqual(row["model"], "browsed folder")
        self.assertEqual(row["model_files"], info["files"])
        self.assertEqual(row["estimated_ram_gb"],
                         FakeBrowsedRunner.estimated_resident_gb)


if __name__ == "__main__":
    unittest.main()
