"""Tests for tools/ml_export.py — adapter -> GGUF export.

No test here exports anything real: the sandbox has no GPU,
no torch/peft/transformers, and no llama.cpp converter or
quantizer. Every export goes through an injected fake
exporter that writes a valid fake GGUF, so these tests prove
the ORCHESTRATION — gate, switch, deps + tools, adapter
state, eval-gate refusal, registry recording, decide-slot
routing — not the merge/convert/quantize steps. The real
worker (tools/ml_export_run.py) is unrun here by design,
except for its plain-refusal paths, which need no
libraries; it runs on a capable GPU PC.
"""
import json
import os
import subprocess
import sys
import tempfile
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tests.fake_gguf import make_fake_gguf
from tools import brain
from tools import ml_export as mle
from tools import ml_training as mlt
from tools import runner

GIB = 1024 ** 3

STRONG_GPU = {"found": True, "usable": True,
              "name": "NVIDIA GeForce RTX 4070", "vendor": "nvidia",
              "backend": "nvidia-smi", "vram_mb": 12288,
              "vram_gb": 12.0, "reason": ""}
STRONG_PROBE = {"cpu_flags": ["avx2"], "has_avx2": True,
                "total_ram_bytes": 32 * GIB, "cpu_count": 8,
                "machine": "x86_64", "system": "Windows"}


@pytest.fixture(autouse=True)
def _unpin_model_hashes():
    """The fakes are not the official files: the fingerprint pin
    is off for these logic tests (the hash itself is covered in
    tests/test_v32_fixes.py with the real files)."""
    with mock.patch.dict(runner.KNOWN_MODEL_SHA256, {}, clear=True):
        yield


def _setup(tmp, switch=True):
    """A tmp base dir: switches file + a fake HF base dir."""
    self_dir = os.path.join(tmp, "self")
    os.makedirs(self_dir, exist_ok=True)
    with open(os.path.join(self_dir, "switches.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"ml_training": switch}, fh)
    base_dir = os.path.join(tmp, "hf-base")
    os.makedirs(base_dir, exist_ok=True)
    with open(os.path.join(base_dir, "config.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"model_type": "llama",
                   "architectures": ["LlamaForCausalLM"]}, fh)
    with open(os.path.join(base_dir, "model.safetensors"),
              "wb") as fh:
        fh.write(b"\x00" * 1024)
    return base_dir


def _adapter(tmp, adapter_id, status="inactive", active=False,
             with_files=True):
    """A registry row + adapter dir for one adapter."""
    adapter_dir = os.path.join(tmp, "self", "ml_adapters",
                               adapter_id)
    if with_files:
        os.makedirs(adapter_dir, exist_ok=True)
        with open(os.path.join(adapter_dir,
                              "adapter_config.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"r": 8}, fh)
        with open(os.path.join(
                adapter_dir, "adapter_model.safetensors"),
                "wb") as fh:
            fh.write(b"\x00" * 64)
    registry = mlt._load_registry(base=tmp)
    registry["adapters"].append({
        "id": adapter_id, "version": 1,
        "created": "2026-11-23", "base_model": "",
        "base_sha256": "", "method": "qlora", "rank": 8,
        "alpha": 16, "lr": 0.0002, "epochs": 2,
        "model_size": "1b", "data_version": "deadbeef",
        "examples": 120, "replay_ratio": 0.35,
        "eval": {"train_loss": 0.5, "heldout_loss": 0.4,
                 "general_ok": 10, "general_total": 10},
        "status": "active" if active else status,
        "path": adapter_dir})
    if active:
        registry["active_id"] = adapter_id
    mlt._save_registry(registry, base=tmp)
    return adapter_dir


def _deps_ok(monkeypatch):
    """The deps + tools boundaries, faked the way
    test_ml_training fakes check_dependencies: the
    orchestration is real, the heavy libraries are not."""
    monkeypatch.setattr(
        mle, "check_export_dependencies",
        lambda: {"ok": True, "missing": [], "hint": ""})
    monkeypatch.setattr(
        mle, "find_export_tools",
        lambda base=None: {
            "converter": "/fake/convert_hf_to_gguf.py",
            "quantizer": "/fake/llama-quantize", "hint": ""})


def _fake_exporter(result=None):
    """A fake exporter: writes a valid fake GGUF at the
    spec's out_path and returns scores, like the real
    worker's result shape. The fake is written at the real
    1B size (sparse, so no disk cost): the picker's path
    check refuses files under 0.25 GB, and a 1 MB stand-in
    would fail a pick the real 0.8 GB export passes."""
    def run(spec, base=None):
        out = spec.get("out_path", "")
        if out:
            make_fake_gguf(out, size_bytes=807697440)
        res = {"ok": True, "exported_path": out,
               "sha256": "x" * 64, "size": 1024,
               "quant": spec.get("quant", "Q4_K_M")}
        if result:
            res.update(result)
        return res
    return run


def _export_kwargs(tmp, base_dir):
    return {"base_dir": base_dir, "base": tmp,
            "gpu": STRONG_GPU, "probe": STRONG_PROBE}


def test_missing_libs_refused_live():
    """No fakes: on this box torch is absent, so the real
    dependency check refuses and names what is missing."""
    deps = mle.check_export_dependencies()
    assert not deps["ok"]
    assert "torch" in deps["hint"]
    assert "convert_hf_to_gguf.py" in deps["hint"]
    assert "llama-quantize" in deps["hint"]


def test_missing_tools_refused_when_libs_present(monkeypatch):
    """Libs present (boundary fake), tools absent (real
    search on this box): the refusal names the tools and
    says how to get them."""
    monkeypatch.setattr(
        "tools.gen_slots.missing_libraries",
        lambda *names: [])
    deps = mle.check_export_dependencies()
    assert not deps["ok"]
    assert "convert_hf_to_gguf.py" in deps["hint"]
    assert "llama-quantize" in deps["hint"]
    assert "HELPER_LLAMA_CPP_DIR" in deps["hint"]


def test_find_export_tools_windows_skips_linux_elf(tmp_path, monkeypatch):
    """V40.1 (Nov 24, 2026): on Windows the Linux ELF
    llama-quantize is not a quantizer — os.access(X_OK) says
    yes for any existing file on Windows. The .exe wins when
    both are there, and the ELF alone finds nothing."""
    cpp = tmp_path / "llama.cpp" / "build" / "bin"
    cpp.mkdir(parents=True)
    (cpp / "llama-quantize").write_bytes(b"\x7fELF fake linux")
    (cpp / "llama-quantize.exe").write_bytes(b"MZ fake windows")
    monkeypatch.setenv("HELPER_LLAMA_CPP_DIR",
                       str(tmp_path / "llama.cpp"))
    monkeypatch.setattr(mle.shutil, "which", lambda name: None)
    tools = mle.find_export_tools(is_windows=True)
    assert tools["quantizer"] == str(cpp / "llama-quantize.exe")
    (cpp / "llama-quantize.exe").unlink()
    tools = mle.find_export_tools(is_windows=True)
    assert tools["quantizer"] is None


def test_unknown_adapter_refused(monkeypatch):
    _deps_ok(monkeypatch)
    called = []
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    ok, msg, info = mle.export_adapter(
        "adapter-nope", runner=lambda s, b=None: (
            called.append(s) or {"ok": True}),
        **_export_kwargs(tmp, base_dir))
    assert not ok and info is None
    assert "do not have an adapter" in msg
    assert called == []


def test_quarantined_adapter_refused(monkeypatch):
    _deps_ok(monkeypatch)
    called = []
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    _adapter(tmp, "adapter-q", status="quarantined")
    ok, msg, info = mle.export_adapter(
        "adapter-q", runner=lambda s, b=None: (
            called.append(s) or {"ok": True}),
        **_export_kwargs(tmp, base_dir))
    assert not ok and info is None
    assert "quarantined" in msg
    assert called == []


def test_rolled_back_adapter_refused(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    _adapter(tmp, "adapter-rb", status="rolled_back")
    ok, msg, info = mle.export_adapter(
        "adapter-rb", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert not ok and info is None
    assert "rolled back" in msg


def test_gguf_base_refused(monkeypatch):
    """The base must be HF-format — a GGUF file is refused
    by the real base_identity, no fakes involved."""
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    _adapter(tmp, "adapter-1")
    gguf = os.path.join(tmp, "brain.gguf")
    with open(gguf, "wb") as fh:
        fh.write(b"GGUF" + b"\x00" * 100)
    ok, msg, info = mle.export_adapter(
        "adapter-1", runner=_fake_exporter(),
        base_dir=gguf, base=tmp, gpu=STRONG_GPU,
        probe=STRONG_PROBE)
    assert not ok and info is None
    assert "HF-format" in msg


def test_adapter_files_missing_refused(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    _adapter(tmp, "adapter-2", with_files=False)
    ok, msg, info = mle.export_adapter(
        "adapter-2", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert not ok and info is None
    assert "files are missing" in msg


def test_export_records_in_registry(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    _adapter(tmp, "adapter-3")
    ok, msg, info = mle.export_adapter(
        "adapter-3", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert ok, msg
    assert info is not None
    assert info["quant"] == "Q4_K_M"
    assert info["adapter_id"] == "adapter-3"
    assert os.path.isfile(info["path"])
    assert info["path"].endswith(".gguf")
    assert "exported" in info["path"]
    # The recorded hash is the file's real hash, not the
    # fake runner's placeholder. (Naming wart, pre-existing:
    # model_manifest.hash_file returns an md5 hex even
    # though the registry field is called sha256 — the base
    # identity in tools/ml_training.py does the same thing.
    # The export stays consistent with the tree instead of
    # inventing a second hash.)
    from tools import model_manifest
    assert info["sha256"] == model_manifest.hash_file(
        info["path"])
    assert info["size"] == os.path.getsize(info["path"])
    registry = mlt._load_registry(base=tmp)
    row = [a for a in registry["adapters"]
           if a["id"] == "adapter-3"][0]
    assert row["export"]["path"] == info["path"]
    assert row["export"]["sha256"] == model_manifest.hash_file(
        info["path"])
    assert row["export"]["quant"] == "Q4_K_M"
    assert row["export"]["date"]
    assert [r["kind"] for r in registry["runs"]] == ["export"]
    assert registry["runs"][0]["result"] == "ok"
    # The live brain file and the base were never touched:
    # no GGUF was written next to the base, and the base
    # config is unchanged.
    assert not os.path.exists(os.path.join(
        tmp, "hf-base", "model.gguf"))
    assert json.load(open(os.path.join(
        base_dir, "config.json")))["model_type"] == "llama"


def test_exporter_failure_recorded(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    _adapter(tmp, "adapter-4")
    ok, msg, info = mle.export_adapter(
        "adapter-4",
        runner=_fake_exporter({"ok": False,
                               "reason": "The merge failed."}),
        **_export_kwargs(tmp, base_dir))
    assert not ok and info is None
    assert "merge failed" in msg
    registry = mlt._load_registry(base=tmp)
    row = [a for a in registry["adapters"]
           if a["id"] == "adapter-4"][0]
    assert "export" not in row
    assert registry["runs"][0]["result"] == "failed"


def test_bad_quant_refused(monkeypatch):
    _deps_ok(monkeypatch)
    called = []
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    _adapter(tmp, "adapter-5")
    ok, msg, info = mle.export_adapter(
        "adapter-5", quant="Q2_K",
        runner=lambda s, b=None: (
            called.append(s) or {"ok": True}),
        **_export_kwargs(tmp, base_dir))
    assert not ok and info is None
    assert "Q2_K" in msg
    assert called == []


def test_active_exported_brain(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    assert mle.active_exported_brain(base=tmp) is None
    _adapter(tmp, "adapter-6", active=True)
    assert mle.active_exported_brain(base=tmp) is None
    ok, _msg, info = mle.export_adapter(
        "adapter-6", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert ok, _msg
    got = mle.active_exported_brain(base=tmp)
    assert got is not None
    assert got["path"] == info["path"]
    assert got["adapter_id"] == "adapter-6"
    assert got["quant"] == "Q4_K_M"
    # A deleted export file means no trained brain — the
    # caller falls back to the stock brain.
    os.unlink(info["path"])
    assert mle.active_exported_brain(base=tmp) is None


def _server():
    return {"path": "/fake/bin/llama-server", "mode": "server",
            "kind": "cpu"}


def test_build_server_command_byte_identical_without_lora():
    from tools.runner import build_server_command
    a = build_server_command(_server(), "/m/1b.gguf", 4096, 8080)
    b = build_server_command(_server(), "/m/1b.gguf", 4096, 8080,
                             lora=None)
    assert a == b


def test_build_server_command_lora_flag():
    from tools.runner import build_server_command
    cmd = build_server_command(
        _server(), "/m/1b.gguf", 4096, 8080,
        mmproj="/m/mmproj.gguf", lora="/a/adapter.gguf")
    assert "--lora" in cmd
    assert cmd[cmd.index("--lora") + 1] == "/a/adapter.gguf"
    assert "--mmproj" in cmd
    assert cmd.index("--mmproj") < cmd.index("--lora")
    assert "-m" in cmd and cmd[cmd.index("-m") + 1] == "/m/1b.gguf"


def _route_tree(tmp):
    """A tmp tree with a fake stock 1B in models/."""
    models_dir = os.path.join(tmp, "models")
    os.makedirs(models_dir, exist_ok=True)
    make_fake_gguf(os.path.join(
        models_dir, "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"))
    return models_dir


def test_route_uses_trained_brain_when_picked(monkeypatch):
    """The trained brain runs decide ONLY when the owner
    picked it (Nov 23 — no set brain)."""
    from tools import model_picker
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    models_dir = _route_tree(tmp)
    _adapter(tmp, "adapter-7", active=True)
    ok, _msg, info = mle.export_adapter(
        "adapter-7", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert ok, _msg
    picked = model_picker.set_pick(
        "brain", info["path"], models_dir=models_dir)
    assert picked["ok"], picked
    assert picked["pick"] == info["path"]
    routed = brain.route("decide", models_dir=models_dir)
    assert routed["model"] == "dolphin-1b-trained"
    assert routed["file"] == os.path.basename(info["path"])
    assert routed["on_disk"]["path"] == info["path"]
    assert routed["tier"] == "phone"
    assert "adapter-7" in routed["status"]
    assert "trained decide brain" in routed["status"]


def test_route_falls_back_to_stock_without_export():
    tmp = tempfile.mkdtemp()
    _setup(tmp)
    models_dir = _route_tree(tmp)
    _adapter(tmp, "adapter-8", active=True)
    routed = brain.route("decide", models_dir=models_dir)
    assert routed["model"] == "dolphin-1b"
    assert routed["file"] == "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"


def test_route_falls_back_when_export_file_missing(monkeypatch):
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    models_dir = _route_tree(tmp)
    _adapter(tmp, "adapter-9", active=True)
    ok, _msg, info = mle.export_adapter(
        "adapter-9", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert ok, _msg
    os.unlink(info["path"])
    routed = brain.route("decide", models_dir=models_dir)
    assert routed["model"] == "dolphin-1b"


def test_route_ignores_live_export_without_pick(monkeypatch):
    """A live export with no pick changes nothing: the
    stock 1B still decides. This is the Nov 23 correction
    — the trained brain is a pickable choice, never an
    automatic switch."""
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    models_dir = _route_tree(tmp)
    _adapter(tmp, "adapter-10", active=True)
    ok, _msg, _info = mle.export_adapter(
        "adapter-10", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert ok, _msg
    routed = brain.route("decide", models_dir=models_dir)
    assert routed["model"] == "dolphin-1b"
    assert routed["file"] == "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"


def test_route_ignores_other_brain_pick(monkeypatch):
    """Picking another brain as Main brain does not move
    decide: the 3B is the owner's talk brain, the stock 1B
    still decides."""
    from tools import model_picker
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    models_dir = _route_tree(tmp)
    make_fake_gguf(os.path.join(
        models_dir, "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf"))
    _adapter(tmp, "adapter-11", active=True)
    ok, _msg, _info = mle.export_adapter(
        "adapter-11", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert ok, _msg
    picked = model_picker.set_pick(
        "brain", "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
        models_dir=models_dir)
    assert picked["ok"], picked
    routed = brain.route("decide", models_dir=models_dir)
    assert routed["model"] == "dolphin-1b"
    assert routed["file"] == "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"


def test_route_falls_back_when_pick_goes_stale(monkeypatch):
    """The pick names the export, then the export file is
    deleted: decide falls back to the stock 1B."""
    from tools import model_picker
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    models_dir = _route_tree(tmp)
    _adapter(tmp, "adapter-12", active=True)
    ok, _msg, info = mle.export_adapter(
        "adapter-12", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert ok, _msg
    picked = model_picker.set_pick(
        "brain", info["path"], models_dir=models_dir)
    assert picked["ok"], picked
    os.unlink(info["path"])
    routed = brain.route("decide", models_dir=models_dir)
    assert routed["model"] == "dolphin-1b"


def test_picker_lists_trained_brain(monkeypatch):
    """The Models dropdowns offer the live export by name,
    like any other brain — and offer nothing extra when
    there is no live export."""
    from tools import model_picker
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    models_dir = _route_tree(tmp)
    assert "trained-1b-adapter-13-Q4_K_M.gguf" not in \
        model_picker.list_choices(models_dir)
    _adapter(tmp, "adapter-13", active=True)
    ok, _msg, info = mle.export_adapter(
        "adapter-13", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert ok, _msg
    choices = model_picker.list_choices(models_dir)
    assert os.path.basename(info["path"]) in choices
    assert choices[0] == "auto"


def test_picker_stores_trained_brain_by_name(monkeypatch):
    """Picking the listed name stores the full path, and
    the stored pick routes (a real GGUF, measurable like
    any 1B)."""
    from tools import model_picker
    _deps_ok(monkeypatch)
    tmp = tempfile.mkdtemp()
    base_dir = _setup(tmp)
    models_dir = _route_tree(tmp)
    _adapter(tmp, "adapter-14", active=True)
    ok, _msg, info = mle.export_adapter(
        "adapter-14", runner=_fake_exporter(),
        **_export_kwargs(tmp, base_dir))
    assert ok, _msg
    name = os.path.basename(info["path"])
    picked = model_picker.set_pick(
        "brain", name, models_dir=models_dir)
    assert picked["ok"], picked
    assert picked["pick"] == info["path"]
    assert model_picker.get_pick(
        "brain", models_dir=models_dir) == info["path"]
    route = model_picker.picked_route("brain", models_dir)
    assert route is not None
    assert route["on_disk"]["path"] == info["path"]
    assert route["tier"] == "phone"


def test_picker_refuses_unknown_name_still(monkeypatch):
    """The new name-resolution path does not loosen the
    refusal: a name that is neither in models/ nor the live
    export is still refused plainly."""
    from tools import model_picker
    tmp = tempfile.mkdtemp()
    models_dir = _route_tree(tmp)
    result = model_picker.set_pick(
        "brain", "NoSuchBrain-Q4_K_M.gguf",
        models_dir=models_dir)
    assert not result["ok"]
    assert "no model file called" in result["error"]


def test_export_worker_refuses_unreadable_spec():
    """The real worker script, run as a subprocess: no
    libraries needed for its plain refusals."""
    tmp = tempfile.mkdtemp()
    result = os.path.join(tmp, "result.json")
    proc = subprocess.run(
        [sys.executable,
         os.path.join(os.path.dirname(__file__), "..", "tools",
                      "ml_export_run.py"),
         "--spec", os.path.join(tmp, "nope.json"),
         "--result", result],
        capture_output=True, text=True, timeout=60)
    assert proc.returncode == 2
    payload = json.load(open(result))
    assert not payload["ok"]
    assert "unreadable" in payload["reason"]


def test_export_worker_refuses_missing_converter():
    tmp = tempfile.mkdtemp()
    spec = {"adapter_dir": os.path.join(tmp, "ad"),
            "base_dir": os.path.join(tmp, "base"),
            "out_path": os.path.join(tmp, "out.gguf"),
            "quant": "Q4_K_M",
            "converter": os.path.join(tmp, "no-convert.py"),
            "quantizer": os.path.join(tmp, "no-quantize")}
    os.makedirs(spec["adapter_dir"])
    with open(os.path.join(spec["adapter_dir"],
                           "adapter_config.json"), "w") as fh:
        json.dump({"r": 8}, fh)
    with open(os.path.join(spec["adapter_dir"],
                           "adapter_model.safetensors"), "wb") as fh:
        fh.write(b"\x00" * 64)
    os.makedirs(spec["base_dir"])
    with open(os.path.join(spec["base_dir"], "config.json"),
              "w") as fh:
        json.dump({"model_type": "llama"}, fh)
    spec_path = os.path.join(tmp, "spec.json")
    result = os.path.join(tmp, "result.json")
    with open(spec_path, "w") as fh:
        json.dump(spec, fh)
    proc = subprocess.run(
        [sys.executable,
         os.path.join(os.path.dirname(__file__), "..", "tools",
                      "ml_export_run.py"),
         "--spec", spec_path, "--result", result],
        capture_output=True, text=True, timeout=60)
    assert proc.returncode == 2
    payload = json.load(open(result))
    assert not payload["ok"]
    assert "converter is missing" in payload["reason"]
