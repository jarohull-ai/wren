"""V33: single-file picture models — the file form joins the
folder form inside the ONE existing picture slot.

The Picture slot already exists (tools/gen_slots.py gates it,
tools/model_picker.py lists it, main.py wires it). V33 adds
only the single-file FORM: each variant as one .safetensors
file, loading with diffusers from_single_file, plus any
.safetensors/.ckpt file browsed to from anywhere on the PC.

These tests pin the hard rule (Bunny): DO NOT PUT THINGS IN
TWICE. There is still exactly one picture slot, one picture
loader, one Models-tab dropdown, and one variant list after
the change — the file form flows through the same
resolve_variant -> validate -> load -> status path as the
folder form.
"""

import json
import sys
import types
from pathlib import Path

import pytest
from PIL import Image as _PILImage

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import image_gen
from tools import model_picker as pickmod
from tools import gen_slots
from tools import slots as slotmod


# ----------------------------------------------------------------
# The single-file facts (verified against the live Hugging Face
# repo file lists 2026-11-17; filenames, sizes and links are real)
# ----------------------------------------------------------------

EXPECTED_SINGLE_FILES = {
    "sd-turbo": ("sd_turbo.safetensors", 5214561328,
                 "https://huggingface.co/stabilityai/sd-turbo/"
                 "resolve/main/sd_turbo.safetensors"),
    "sd-1-5": ("v1-5-pruned-emaonly.safetensors", 4265146304,
               "https://huggingface.co/runwayml/"
               "stable-diffusion-v1-5/resolve/main/"
               "v1-5-pruned-emaonly.safetensors"),
    "sdxl-turbo": ("sd_xl_turbo_1.0_fp16.safetensors", 6938081905,
                   "https://huggingface.co/stabilityai/sdxl-turbo/"
                   "resolve/main/sd_xl_turbo_1.0_fp16.safetensors"),
    "sdxl-base": ("sd_xl_base_1.0.safetensors", 6938078334,
                  "https://huggingface.co/stabilityai/"
                  "stable-diffusion-xl-base-1.0/resolve/main/"
                  "sd_xl_base_1.0.safetensors"),
    "ssd-1b": ("SSD-1B.safetensors", 4465671506,
               "https://huggingface.co/segmind/SSD-1B/"
               "resolve/main/SSD-1B.safetensors"),
}

# The one pinned SHA-256 (V36): SSD-1B's pin comes from the
# Hugging Face API (the LFS oid, fetched 2026-11-18) — the
# deliberate exception to the candidates-only rule. Every other
# variant's sha256 stays None until a real download proves it.
EXPECTED_PINNED_SHA256 = {
    "ssd-1b": "0bf1ce6b065a6b969ab02dc8e8fa21eb20ee189b10935c49ce68c77a7e432c1c",
}


def test_single_file_facts():
    # Every variant has the one file, the exact verified size,
    # and the direct link — and the SHA-256 stays None until a
    # real download proves it (the LFS oid is a candidate only,
    # never pinned as verified), EXCEPT SSD-1B, whose pin comes
    # from the Hugging Face API (V36, Bunny's order).
    for key, (name, size, url) in EXPECTED_SINGLE_FILES.items():
        sf = image_gen.VARIANTS[key].get("single_file")
        assert sf is not None, key
        assert sf["file"] == name
        assert sf["bytes"] == size
        assert sf["url"] == url
        assert sf["sha256"] == EXPECTED_PINNED_SHA256.get(key)
        assert image_gen.VARIANTS[key].get("form") == "folder"


def test_one_picture_slot_one_loader():
    # The hard rule: no second slot, no second loader, no
    # second dropdown, no second variant list.
    picture_slots = [s for s in slotmod.SLOT_DEFS if s["key"] == "image"]
    assert len(picture_slots) == 1
    picture_rows = [r for r in pickmod.PICKER_ROWS
                    if r["key"] == "picture"]
    assert len(picture_rows) == 1
    src = Path(image_gen.__file__).read_text(encoding="utf-8")
    assert src.count("def _real_pipeline_factory") == 1
    assert src.count("class ImageRunner") == 1
    # One loader handles BOTH forms: from_single_file for a
    # file, from_pretrained for a folder — both in the same
    # file, the same function.
    assert "from_single_file" in src
    assert "from_pretrained" in src
    assert not list(Path(BASE, "tools").glob("*single*"))
    # The dropdown offers both forms from the one list.
    keys = image_gen.picture_choice_keys()
    assert keys == ["sd-turbo", "sd-turbo-single",
                    "sd-1-5", "sd-1-5-single",
                    "sdxl-turbo", "sdxl-turbo-single",
                    "sdxl-base", "sdxl-base-single",
                    "ssd-1b", "ssd-1b-single"]
    choices = pickmod.list_media_choices("picture")
    assert choices[0] == "auto"
    assert choices[1:] == keys
    # Music is untouched: no single-file keys there.
    music = pickmod.list_media_choices("music")
    assert not any(k.endswith("-single") for k in music)


def test_variant_for_pick_single_key():
    info = image_gen.variant_for_pick("sd-turbo-single")
    assert info is not None
    assert info["form"] == "single file"
    assert info["dir"] == "sd_turbo.safetensors"
    assert info["files"] == ["sd_turbo.safetensors"]
    assert info["size_approx_bytes"] == 5214561328
    assert info["steps"] == 1
    assert info["default_size"] == 512
    assert info["repo"] == "stabilityai/sd-turbo"
    assert "(single file)" in info["name"]
    # An unknown key is still refused, not guessed.
    assert image_gen.variant_for_pick("not-a-model") is None
    assert image_gen.variant_for_pick("sd-turbo-single-extra") is None


def test_resolve_variant_single_key(tmp_path):
    key, info, note = image_gen.resolve_variant(
        variant="sdxl-turbo-single")
    assert key == "sdxl-turbo-single"
    assert info["form"] == "single file"
    assert info["dir"] == "sd_xl_turbo_1.0_fp16.safetensors"
    assert info["default_size"] == 1024
    assert note == ""


def test_resolve_variant_browsed_file(tmp_path):
    # A file browsed to from anywhere on the PC: the same
    # resolve path, the file form, safe defaults (never
    # pretends to be a one-step turbo model).
    f = tmp_path / "my-model.safetensors"
    f.write_bytes(b"fake checkpoint")
    key, info, note = image_gen.resolve_variant(variant=str(f))
    assert key == str(f)
    assert info["form"] == "single file"
    assert info["steps"] == 25
    assert info["default_size"] == 512
    assert note == ""
    # A known filename gets that variant's own settings.
    known = tmp_path / "sd_turbo.safetensors"
    known.write_bytes(b"fake checkpoint")
    _key, info, _note = image_gen.resolve_variant(
        variant=str(known))
    assert info["repo"] == "stabilityai/sd-turbo"
    assert info["steps"] == 1


def test_resolve_variant_missing_file_falls_back(tmp_path):
    gone = tmp_path / "gone.safetensors"
    key, info, note = image_gen.resolve_variant(variant=str(gone))
    assert key == image_gen.DEFAULT_VARIANT
    assert "gone.safetensors" in note
    assert "SD 1.5" in note


def test_default_model_dir_single_key(tmp_path):
    d = image_gen.default_model_dir(
        models_dir=tmp_path, variant="sd-turbo-single")
    assert d == tmp_path / "sd_turbo.safetensors"
    # A browsed file path is its own location.
    f = tmp_path / "elsewhere.ckpt"
    assert image_gen.default_model_dir(
        models_dir=tmp_path, variant=str(f)) == f
    # The folder form is unchanged.
    assert image_gen.default_model_dir(
        models_dir=tmp_path, variant="sd-turbo") == tmp_path / "sd-turbo"


def test_model_files_present_file(tmp_path):
    f = tmp_path / "x.safetensors"
    f.write_bytes(b"fake")
    assert image_gen.model_files_present(f) is True
    assert image_gen.model_files_present(
        tmp_path / "nope.safetensors") is False
    # A folder still needs its files.
    folder = tmp_path / "sd-turbo"
    folder.mkdir()
    assert image_gen.model_files_present(folder) is False


def test_validate_browsed_file(tmp_path):
    f = tmp_path / "m.safetensors"
    f.write_bytes(b"fake")
    ok, _err = image_gen.validate_browsed_file(f)
    assert ok is True
    ok, err = image_gen.validate_browsed_file(
        tmp_path / "missing.safetensors")
    assert ok is False and "no file" in err.lower()
    txt = tmp_path / "notes.txt"
    txt.write_text("no")
    ok, err = image_gen.validate_browsed_file(txt)
    assert ok is False and ".safetensors" in err
    ok, err = image_gen.validate_browsed_file(tmp_path)
    assert ok is False and "not a file" in err


def _fake_diffusers(monkeypatch):
    """A stand-in diffusers + torch: records which loader the
    factory chose, and returns a fake pipe."""
    calls = {}

    class FakePipe:
        def to(self, device):
            calls["to"] = device
            return self

    def _make_fake_class(name):
        class FakeClass:
            @staticmethod
            def from_single_file(path, torch_dtype=None,
                                 local_files_only=None,
                                 low_cpu_mem_usage=None,
                                 config=None, **kw):
                calls["class"] = name
                calls["method"] = "from_single_file"
                calls["path"] = path
                calls["torch_dtype"] = torch_dtype
                calls["local_files_only"] = local_files_only
                calls["low_cpu_mem_usage"] = low_cpu_mem_usage
                calls["config"] = config
                return FakePipe()

            @staticmethod
            def from_pretrained(path, torch_dtype=None,
                                local_files_only=None,
                                low_cpu_mem_usage=None, **kw):
                calls["class"] = name
                calls["method"] = "from_pretrained"
                calls["path"] = path
                calls["torch_dtype"] = torch_dtype
                calls["local_files_only"] = local_files_only
                calls["low_cpu_mem_usage"] = low_cpu_mem_usage
                return FakePipe()

        FakeClass.__name__ = name
        return FakeClass

    class FakeAuto:
        @staticmethod
        def from_single_file(path, torch_dtype=None,
                             local_files_only=None):
            calls["method"] = "from_single_file"
            calls["path"] = path
            calls["torch_dtype"] = torch_dtype
            calls["local_files_only"] = local_files_only
            return FakePipe()

        @staticmethod
        def from_pretrained(path, torch_dtype=None,
                            local_files_only=None,
                            low_cpu_mem_usage=None):
            calls["method"] = "from_pretrained"
            calls["path"] = path
            calls["torch_dtype"] = torch_dtype
            calls["local_files_only"] = local_files_only
            calls["low_cpu_mem_usage"] = low_cpu_mem_usage
            return FakePipe()

    fake_torch = types.ModuleType("torch")
    fake_torch.float32 = "float32"
    fake_torch.float16 = "float16"
    fake_diff = types.ModuleType("diffusers")
    fake_diff.AutoPipelineForText2Image = FakeAuto
    # V36 family fix: the factory uses the SPECIFIC pipeline
    # class per model family, never the Auto class (it has no
    # from_single_file in current diffusers).
    fake_diff.StableDiffusionPipeline = _make_fake_class(
        "StableDiffusionPipeline")
    fake_diff.StableDiffusionXLPipeline = _make_fake_class(
        "StableDiffusionXLPipeline")
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "diffusers", fake_diff)
    return calls


def test_factory_routes_file_to_from_single_file(tmp_path, monkeypatch):
    calls = _fake_diffusers(monkeypatch)
    f = tmp_path / "sd_turbo.safetensors"
    f.write_bytes(b"fake checkpoint")
    image_gen._real_pipeline_factory(str(f))
    assert calls["method"] == "from_single_file"
    assert calls["path"] == str(f)
    assert calls["local_files_only"] is True
    assert calls["to"] == "cpu"
    # V36 family fix: the SPECIFIC class for the variant's
    # family (default SD 1.5), never the Auto class — and the
    # non-meta load with the bundled config.
    assert calls["class"] == "StableDiffusionPipeline"
    assert calls["low_cpu_mem_usage"] is False
    assert calls["config"] is not None
    assert str(calls["config"]).endswith("picture-configs/sd15")


def test_factory_routes_folder_to_from_pretrained(tmp_path, monkeypatch):
    calls = _fake_diffusers(monkeypatch)
    folder = tmp_path / "sd-turbo"
    folder.mkdir()
    image_gen._real_pipeline_factory(str(folder))
    assert calls["method"] == "from_pretrained"
    assert calls["class"] == "StableDiffusionPipeline"
    assert calls["path"] == str(folder)
    assert calls["local_files_only"] is True
    # V40.1 (Nov 24, 2026): the folder branch loads with the
    # same low_cpu_mem_usage=False as the single-file branch —
    # without it a folder load detonates with a meta-tensor
    # error on the tester's machine.
    assert calls["low_cpu_mem_usage"] is False
    assert calls["to"] == "cpu"


def _write_safetensors(path, data=b"\x00" * 8, offsets=(0, 8)):
    """A minimal valid .safetensors file: 8-byte header length,
    JSON header declaring one tensor, then its data."""
    header = {"tensor": {"dtype": "F32", "shape": [2],
                         "data_offsets": [offsets[0], offsets[1]]}}
    raw = json.dumps(header).encode("utf-8")
    path.write_bytes(len(raw).to_bytes(8, "little") + raw + data)


def _write_safetensors_sparse(path, size):
    """A valid safetensors file of exactly ``size`` bytes, made
    sparse (truncate) so a multi-GB fixture costs no disk —
    the wholeness gate checks the header and the exact size,
    and a sparse file passes both."""
    _write_safetensors(path)
    with open(path, "r+b") as fh:
        fh.truncate(size)


def test_weight_mismatch_message_meta_tensor(tmp_path):
    # V40.1 (Nov 24, 2026): a weight that never left the meta
    # device reads as "folder incomplete, re-download" — never
    # the torch traceback.
    variant = {"name": "SD Turbo", "repo": "stabilityai/sd-turbo"}
    msg = image_gen._weight_mismatch_message(
        RuntimeError("Cannot copy out of meta tensor"),
        str(tmp_path / "sd-turbo"), variant)
    assert msg is not None
    assert "incomplete" in msg
    assert "https://huggingface.co/stabilityai/sd-turbo" in msg
    assert "meta" not in msg.lower()


def test_weight_mismatch_message_size_mismatch_still_works(tmp_path):
    variant = {"name": "SD Turbo",
               "single_file": {"url": "https://example.invalid/x.safetensors"}}
    msg = image_gen._weight_mismatch_message(
        RuntimeError("size mismatch for model.diffusion_model"),
        str(tmp_path / "sd-turbo"), variant)
    assert msg is not None
    assert "does not match" in msg
    assert "different model" in msg


def test_weight_mismatch_message_unrelated_returns_none(tmp_path):
    assert image_gen._weight_mismatch_message(
        RuntimeError("CUDA out of memory"),
        str(tmp_path / "sd-turbo"), {"name": "SD Turbo"}) is None


def test_model_files_whole_folder(tmp_path):
    folder = tmp_path / "sd-turbo"
    folder.mkdir()
    _write_safetensors(folder / "unet.safetensors")
    _write_safetensors(folder / "text_encoder.safetensors")
    files = ["unet.safetensors", "text_encoder.safetensors"]
    assert image_gen.model_files_whole(folder, files=files) is True
    # A file cut short (header declares data past the end).
    _write_safetensors(folder / "unet.safetensors", data=b"\x00" * 2)
    assert image_gen.model_files_whole(folder, files=files) is False
    # Garbage is not whole.
    (folder / "unet.safetensors").write_bytes(b"not a safetensors file")
    assert image_gen.model_files_whole(folder, files=files) is False


def test_model_files_whole_exact_size(tmp_path):
    folder = tmp_path / "sd-turbo"
    folder.mkdir()
    _write_safetensors(folder / "unet.safetensors")
    size = (folder / "unet.safetensors").stat().st_size
    files = ["unet.safetensors"]
    assert image_gen.model_files_whole(
        folder, files=files,
        sizes={"unet.safetensors": size}) is True
    assert image_gen.model_files_whole(
        folder, files=files,
        sizes={"unet.safetensors": size + 1}) is False


def test_model_files_whole_single_file(tmp_path):
    f = tmp_path / "model.safetensors"
    _write_safetensors(f)
    assert image_gen.model_files_whole(f) is True
    assert image_gen.model_files_whole(
        f, expected_bytes=f.stat().st_size) is True
    assert image_gen.model_files_whole(
        f, expected_bytes=f.stat().st_size + 1) is False
    f.write_bytes(b"garbage")
    assert image_gen.model_files_whole(f) is False


def _switches_on(tmp_path):
    p = tmp_path / "switches.json"
    p.write_text(json.dumps({"master": True, "image_gen": True}),
                 encoding="utf-8")
    return p


class _FakeResult:
    def __init__(self, image):
        self.images = [image]


class _FakePipe:
    """A stand-in pipeline: records the path it was given and
    makes a real 512x512 picture."""

    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeResult(_PILImage.new("RGB", (512, 512)))


def test_runner_single_file_loads_and_names_form(tmp_path):
    f = tmp_path / "sd_turbo.safetensors"
    # A whole file (V40.1): the wholeness gate refuses a
    # garbage checkpoint as damaged, so the fixture is a valid
    # safetensors header, sparse to the variant's recorded
    # bytes — no disk used.
    _write_safetensors_sparse(
        f, image_gen.VARIANTS["sd-turbo"]["single_file"]["bytes"])
    pipe = _FakePipe()
    seen = {}

    def factory(model_dir):
        seen["path"] = str(model_dir)
        return pipe

    runner = image_gen.ImageRunner(
        model_dir=str(f), variant="sd-turbo-single",
        switches_path=_switches_on(tmp_path),
        pipeline_factory=factory,
        hardware_probe=gen_slots.probe_hardware())
    st = runner.status()
    assert st["state"] == "not_loaded"
    assert "single file" in st["detail"]
    result = runner.generate("a red balloon", tmp_path / "out.png")
    assert result["ok"] is True
    assert Path(result["path"]).exists()
    assert seen["path"] == str(f)
    st = runner.status()
    assert st["state"] == "loaded"
    assert "single file" in st["detail"]
    assert "sd_turbo.safetensors" in st["detail"]
    assert "SD Turbo" in st["model_name"]
    assert "(single file)" in st["model_name"]
    runner.release()


def test_runner_folder_form_names_folder(tmp_path):
    # The folder form is unchanged: it still loads, and the
    # status says "folder", not "single file".
    folder = tmp_path / "sd-turbo"
    folder.mkdir()
    # A whole folder (V40.1): the wholeness gate refuses
    # garbage weight files as damaged, so each .safetensors
    # fixture is a valid header, sparse to the repo's
    # recorded bytes — no disk used. Configs stay plain text.
    sizes = image_gen.FOLDER_WEIGHT_SIZES["stabilityai/sd-turbo"]
    for name in image_gen.MODEL_FILES:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name in sizes:
            _write_safetensors_sparse(path, sizes[name])
        else:
            path.write_text("fake", encoding="utf-8")
    pipe = _FakePipe()
    runner = image_gen.ImageRunner(
        model_dir=str(folder), variant="sd-turbo",
        switches_path=_switches_on(tmp_path),
        pipeline_factory=lambda d: pipe,
        hardware_probe=gen_slots.probe_hardware())
    result = runner.generate("a red balloon", tmp_path / "out.png")
    assert result["ok"] is True
    st = runner.status()
    assert st["state"] == "loaded"
    assert "folder" in st["detail"]
    assert "single file" not in st["detail"]
    runner.release()


def test_set_media_pick_single_key(tmp_path):
    out = pickmod._set_media_pick(
        "picture", "sd-turbo-single", base=tmp_path)
    assert out["ok"] is True
    assert out["pick"] == "sd-turbo-single"
    picks = pickmod.read_picks(base=tmp_path)
    assert picks["picture"] == "sd-turbo-single"
    # The folder key still works the same way.
    out = pickmod._set_media_pick("picture", "sd-1-5", base=tmp_path)
    assert out["ok"] is True
    assert out["pick"] == "sd-1-5"


def test_set_media_path_pick_file(tmp_path):
    f = tmp_path / "elsewhere.safetensors"
    f.write_bytes(b"fake checkpoint")
    out = pickmod._set_media_path_pick("picture", str(f), base=tmp_path)
    assert out["ok"] is True
    assert out["pick"] == str(f)
    # A file that is not a checkpoint is refused plainly.
    txt = tmp_path / "notes.txt"
    txt.write_text("no", encoding="utf-8")
    out = pickmod._set_media_path_pick("picture", str(txt), base=tmp_path)
    assert out["ok"] is False
    assert "not a picture model file" in out["error"]
    # The stored file pick reads back as a single-file status.
    st = pickmod._media_pick_status("picture", "Picture", str(f))
    assert "single file" in st["detail"]
    assert "elsewhere.safetensors" in st["detail"]


def test_media_pick_status_single_key():
    st = pickmod._media_pick_status(
        "picture", "Picture", "sd-turbo-single")
    assert "single file" in st["detail"]
    assert "4.9 GB" in st["detail"]
    st = pickmod._media_pick_status(
        "picture", "Picture", "sdxl-base-single")
    assert "single file" in st["detail"]
    assert "6.5 GB" in st["detail"]
    # The folder form is unchanged.
    st = pickmod._media_pick_status("picture", "Picture", "sd-turbo")
    assert "single file" not in st["detail"]
    assert "3.8 GB" in st["detail"]


def test_missing_single_file_status_names_link(tmp_path):
    # A picked single file that is not downloaded yet: the
    # status names the file, the size, and the direct link.
    runner = image_gen.ImageRunner(
        model_dir=str(tmp_path / "sd_turbo.safetensors"),
        variant="sd-turbo-single",
        switches_path=_switches_on(tmp_path),
        pipeline_factory=lambda d: _FakePipe(),
        hardware_probe=gen_slots.probe_hardware())
    st = runner.status()
    assert st["state"] == "missing_model"
    assert "sd_turbo.safetensors" in st["detail"]
    assert "4.9 GB" in st["detail"]
    assert ("https://huggingface.co/stabilityai/sd-turbo/resolve/main/"
            "sd_turbo.safetensors" in st["detail"])
