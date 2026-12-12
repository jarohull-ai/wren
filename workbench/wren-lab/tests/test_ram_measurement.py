"""Per-platform RAM measurement (V30) + RAM-never-refuses probes.

Bunny, Nov 16 ~21:39-21:40: the measurement must work the SAME on
Linux, Mac, and Windows — one verified path per platform, each
asserting the same result shape — and it is INFORMATIONAL ONLY
from now on: nothing refuses, blocks, or breaks when the
measurement differs or fails. Any feature that cannot work
without it degrades to the smallest sensible default and says
so plainly.

The Windows/macOS paths are faked here (this sandbox is Linux):
a fake ctypes.windll for GlobalMemoryStatusEx, a fake run for
sysctl/vm_stat, and os.name / sys.platform switched per test.
"""
import ctypes
import io
import json
import os
import struct
import sys
from pathlib import Path

import pytest
from unittest import mock

from fake_gguf import FAKE_SIZES, make_fake_gguf

from tools import brain, gen_slots, image_gen, music_gen, runner

GIB = 1024 ** 3
MODELS_DIR = Path(__file__).resolve().parent.parent / "models"


@pytest.fixture(autouse=True)
def _unpin_model_hashes():
    """The routing test below uses a fake GGUF (near-zero goal,
    Nov 21): the fake is not the official file, so the fingerprint
    pin is off for these logic tests. The hash itself is covered
    in tests/test_v32_fixes.py with the real files."""
    with mock.patch.dict(runner.KNOWN_MODEL_SHA256, {}, clear=True):
        yield


# --- fakes -----------------------------------------------------------

class _FakeKernel32:
    """Stand-in for ctypes.windll.kernel32: GlobalMemoryStatusEx
    fills the MEMORYSTATUSEX struct (ullTotalPhys is ulonglong
    index 1, ullAvailPhys index 2) and IsProcessorFeaturePresent
    answers True."""

    def __init__(self, total_bytes, avail_bytes):
        self._total = total_bytes
        self._avail = avail_bytes

    def GlobalMemoryStatusEx(self, byref_st):
        arr = ctypes.cast(byref_st, ctypes.POINTER(ctypes.c_ulonglong))
        arr[1] = self._total
        arr[2] = self._avail
        return 1

    def IsProcessorFeaturePresent(self, _code):
        return 1


class _FakeWindll:
    def __init__(self, total_bytes, avail_bytes):
        self.kernel32 = _FakeKernel32(total_bytes, avail_bytes)


class _FakeRunResult:
    def __init__(self, stdout, returncode=0):
        self.stdout = stdout
        self.returncode = returncode


def _meminfo_text(total_kb, avail_kb=None):
    lines = ["MemTotal:       %d kB" % total_kb]
    if avail_kb is not None:
        lines.append("MemAvailable:   %d kB" % avail_kb)
    return "\n".join(lines) + "\n"


def _fake_open_meminfo(monkeypatch, text):
    """builtins.open answers with `text` for /proc/meminfo and
    raises for anything else (so the Linux branch is the only
    one that can answer)."""
    real_open = open

    def _open(path, *args, **kwargs):
        if str(path) == "/proc/meminfo":
            return io.StringIO(text)
        raise FileNotFoundError(str(path))

    monkeypatch.setattr("builtins.open", _open)
    return real_open


def _switches_file(tmp_path, **overrides):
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


def _complete_model_dir(root, which, variant_key):
    """A fake model dir with every file the runner checks for.
    Picture weight files are minimal VALID safetensors fakes,
    sparse-truncated to the exact size the wholeness gate
    expects — the Nov 24 gate refuses a folder whose weight
    files are not whole, so a 30-byte fake no longer loads.
    `which` is "music" or "picture"."""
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


TINY_RAM_PROBE = {
    "cpu_flags": ["avx2", "avx", "sse4_1"], "has_avx2": True,
    "has_ssse3": True, "has_sse42": True,
    "total_ram_bytes": 4 * GIB, "cpu_count": 8,
    "machine": "x86_64", "system": "Linux",
}
UNKNOWN_RAM_PROBE = dict(TINY_RAM_PROBE, total_ram_bytes=None)


# --- one verified path per platform: total RAM ----------------------

def test_total_ram_linux_reads_meminfo(monkeypatch):
    _fake_open_meminfo(monkeypatch, _meminfo_text(16 * 1024 * 1024))
    assert gen_slots._total_ram_linux() == 16 * GIB


def test_total_ram_windows_reads_global_memory_status(monkeypatch):
    monkeypatch.setattr(ctypes, "windll",
                        _FakeWindll(16 * GIB, 11 * GIB), raising=False)
    assert gen_slots._total_ram_windows() == 16 * GIB


def test_total_ram_macos_reads_sysctl_hw_memsize():
    run = lambda argv, **kw: _FakeRunResult("17179869184\n")
    assert gen_slots._total_ram_darwin(run=run) == 17179869184


def test_total_ram_macos_bad_sysctl_is_none():
    run = lambda argv, **kw: _FakeRunResult("", returncode=1)
    assert gen_slots._total_ram_darwin(run=run) is None
    run2 = lambda argv, **kw: _FakeRunResult("not a number\n")
    assert gen_slots._total_ram_darwin(run=run2) is None


def test_probe_hardware_same_shape_every_platform(monkeypatch):
    """The three platforms answer the same shape: the same keys,
    total_ram_bytes an int. (Linux/macOS/Windows routing faked.)"""
    probes = {}

    # Linux: the reader faked to 16 GiB.
    monkeypatch.setattr(gen_slots, "_total_ram_linux",
                        lambda: 16 * GIB)
    probes["linux"] = gen_slots.probe_hardware()

    # Windows: os.name switched + the windll faked to 16 GiB.
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(ctypes, "windll",
                        _FakeWindll(16 * GIB, 11 * GIB), raising=False)
    probes["windows"] = gen_slots.probe_hardware()

    # macOS: sys.platform switched + the reader faked to 16 GiB.
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(gen_slots, "_total_ram_darwin",
                        lambda run=None: 16 * GIB)
    probes["macos"] = gen_slots.probe_hardware()

    keys = None
    for name, probe in probes.items():
        assert probe["total_ram_bytes"] == 16 * GIB, name
        assert isinstance(probe["total_ram_bytes"], int), name
        if keys is None:
            keys = set(probe)
        else:
            assert set(probe) == keys, name


def test_probe_hardware_all_unknown_still_reports(monkeypatch):
    """Every reader failing still reports a probe — total RAM
    None, never a crash — and the gate still passes (V30)."""
    monkeypatch.setattr(gen_slots, "_total_ram_linux", lambda: None)
    monkeypatch.setattr(gen_slots, "_total_ram_windows", lambda: None)
    monkeypatch.setattr(gen_slots, "_total_ram_darwin",
                        lambda run=None: None)
    monkeypatch.setattr(gen_slots, "_total_ram_psutil", lambda: None)
    probe = gen_slots.probe_hardware()
    assert probe["total_ram_bytes"] is None
    ok, reasons = gen_slots.hardware_gate(probe)
    assert ok is True
    assert reasons == []
    advice = gen_slots.ram_advice(probe)
    assert "could not measure" in advice
    assert "try it anyway" in advice


# --- brain.system_ram_gb delegates to the one measurement -----------

def test_system_ram_gb_delegates_to_gen_slots(monkeypatch):
    monkeypatch.setattr(gen_slots, "probe_hardware",
                        lambda: {"total_ram_bytes": 16 * GIB})
    assert brain.system_ram_gb() == 16.0


def test_system_ram_gb_falls_back_to_meminfo(monkeypatch):
    def _boom():
        raise RuntimeError("no probe")
    monkeypatch.setattr(gen_slots, "probe_hardware", _boom)
    # The real /proc/meminfo is the fallback; it measures.
    assert brain.system_ram_gb() is not None
    assert brain.system_ram_gb() > 0


def test_hardware_tier_uses_the_shared_measurement(monkeypatch):
    monkeypatch.setattr(gen_slots, "probe_hardware",
                        lambda: {"total_ram_bytes": 16 * GIB})
    tier, ram = brain.hardware_tier()
    assert tier == "medium"
    assert ram == 16.0


# --- free RAM: one verified path per platform ------------------------

def test_free_ram_linux_reads_mem_available(monkeypatch):
    _fake_open_meminfo(monkeypatch,
                       _meminfo_text(16 * 1024 * 1024, 11 * 1024 * 1024))
    assert runner._free_ram_gb() == pytest.approx(11.0)


def test_free_ram_windows_reads_avail_phys(monkeypatch):
    _fake_open_meminfo(monkeypatch, "")
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(ctypes, "windll",
                        _FakeWindll(16 * GIB, 11 * GIB), raising=False)
    assert runner._free_ram_gb() == pytest.approx(11.0)


def test_free_ram_macos_reads_vm_stat(monkeypatch):
    _fake_open_meminfo(monkeypatch, "")
    monkeypatch.setattr(sys, "platform", "darwin")
    vm_stat = ("Mach Virtual Memory Statistics: "
               "(page size of 4096 bytes)\n"
               "Pages free: 1000000.\n"
               "Pages active: 2000000.\n"
               "Pages inactive: 500000.\n")
    fake_subprocess = type("S", (), {})()
    fake_subprocess.run = lambda argv, **kw: _FakeRunResult(vm_stat)
    monkeypatch.setattr(runner, "subprocess", fake_subprocess)
    # (1,000,000 + 500,000) free+inactive pages x 4096 bytes.
    assert runner._free_ram_gb() == pytest.approx(
        1500000 * 4096 / 1024 ** 3)


def test_free_ram_all_unknown_is_none(monkeypatch):
    _fake_open_meminfo(monkeypatch, "")
    assert runner._free_ram_gb() is None


# --- RAM never refuses: tiny RAM still attempts the load -------------

def test_music_load_attempted_on_tiny_ram(tmp_path):
    sw = _switches_file(tmp_path)
    d = _complete_model_dir(tmp_path, "music", "musicgen-small")
    calls = []
    r = music_gen.MusicRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda model_dir: calls.append(model_dir),
        hardware_probe=TINY_RAM_PROBE)
    assert r.status()["state"] == "not_loaded"
    ok, _detail = r.load()
    assert ok is True
    assert calls == [d]


def test_picture_load_attempted_on_tiny_ram(tmp_path):
    sw = _switches_file(tmp_path)
    d = _complete_model_dir(tmp_path, "picture", "sd-turbo")
    calls = []
    r = image_gen.ImageRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda model_dir: calls.append(model_dir),
        hardware_probe=TINY_RAM_PROBE)
    assert r.status()["state"] == "not_loaded"
    ok, _detail = r.load()
    assert ok is True
    assert calls == [d]


def test_media_load_attempted_when_ram_unmeasured(tmp_path):
    sw = _switches_file(tmp_path)
    d = _complete_model_dir(tmp_path, "music", "musicgen-small")
    calls = []
    r = music_gen.MusicRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda model_dir: calls.append(model_dir),
        hardware_probe=UNKNOWN_RAM_PROBE)
    assert r.status()["state"] == "not_loaded"
    ok, _detail = r.load()
    assert ok is True
    assert calls == [d]


# --- the main brain still routes with unknown RAM --------------------

def test_brain_still_routes_with_unknown_ram(tmp_path, monkeypatch):
    # A fake 3B on disk (not the real brain, symlinked): the
    # routing is what is under test, and the shipped tree has no
    # brain files (near-zero goal, Nov 21).
    models = Path(tmp_path) / "models"
    models.mkdir()
    make_fake_gguf(models / "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
                   FAKE_SIZES["Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf"])
    monkeypatch.setattr(brain, "system_ram_gb", lambda: None)
    route = brain.route("chat", models)
    assert route["model"] == "dolphin-3b"
    assert route["tier"] == "small"


# --- a pair that does not fit goes sequential, with numbers ---------

def _pair_routes():
    primary = {"model": "dolphin-3b", "file": "3B.gguf",
               "on_disk": {"gb": 2.02}, "context": 4096}
    critic = {"model": "dolphin-8b", "file": "8B.gguf",
              "on_disk": {"gb": 4.92}, "context": 4096}
    return primary, critic


def test_pair_that_does_not_fit_is_sequential_with_numbers():
    primary, critic = _pair_routes()
    d = brain.decide_multimodel_mode(primary, critic, ram_gb=1.0)
    assert d["mode"] == "sequential"
    assert "does not fit" in d["reason"]
    assert "1.0 GB measured RAM" in d["reason"]


def test_pair_with_unmeasured_ram_is_sequential_with_numbers(monkeypatch):
    monkeypatch.setattr(brain, "system_ram_gb", lambda: None)
    primary, critic = _pair_routes()
    d = brain.decide_multimodel_mode(primary, critic, ram_gb=None)
    assert d["mode"] == "sequential"
    assert "could not be measured" in d["reason"]


# --- plain names, never repo IDs --------------------------------------

def test_media_variants_carry_plain_names():
    assert music_gen.VARIANTS["musicgen-small"]["plain_name"] == (
        "MusicGen-small (by Meta) — short instrumental tunes")
    assert "facebook/" not in music_gen.VARIANTS["musicgen-small"][
        "plain_name"]
    assert image_gen.VARIANTS["sd-turbo"]["plain_name"] == (
        "SD Turbo (by Stability AI) — pictures from words")
    assert "stabilityai/" not in image_gen.VARIANTS["sd-turbo"][
        "plain_name"]


def test_runner_status_shows_the_plain_name(tmp_path):
    sw = _switches_file(tmp_path)
    d = _complete_model_dir(tmp_path, "music", "musicgen-small")
    r = music_gen.MusicRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda model_dir: object(),
        hardware_probe=TINY_RAM_PROBE)
    st = r.status()
    assert st["model_name"] == (
        "MusicGen-small (by Meta) — short instrumental tunes")
    # The repo ID stays in the dict for code, never for display.
    assert st["model_repo"] == "facebook/musicgen-small"
