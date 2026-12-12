"""Tests for tools/ml_tiering.py — the hardware gate for the
training parts of ML (Stage 2, Tasks A+B).

Weak and strong machines are INJECTED values, never the sandbox
pretending to be a GPU machine. The one live-probe test asserts
shape only ("never raises, returns a plain reason") — the sandbox
is a weak machine (no GPU), but its exact hardware is not
asserted here.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools import ml_tiering

GIB = 1024 ** 3

# Her T430: no GPU, no AVX2, ~8 GB RAM.
T430_GPU = {"found": False, "usable": False, "name": None,
            "vendor": None, "backend": None, "vram_mb": None,
            "vram_gb": None, "reason": "No graphics card was found."}
T430_PROBE = {"cpu_flags": [], "has_avx2": False,
              "total_ram_bytes": 8 * GIB, "cpu_count": 2,
              "machine": "x86_64", "system": "Windows"}

# Intel HD found but not usable for training (the T430's real chip).
INTEL_HD_GPU = {"found": True, "usable": False,
                "name": "Intel HD Graphics 4000", "vendor": "intel",
                "backend": "wmic", "vram_mb": 0, "vram_gb": 0.0,
                "reason": "Only an Intel HD Graphics 4000 was found."}

# A capable PC: RTX 4070, 12 GB VRAM, 32 GB RAM, AVX2.
STRONG_GPU = {"found": True, "usable": True,
              "name": "NVIDIA GeForce RTX 4070", "vendor": "nvidia",
              "backend": "nvidia-smi", "vram_mb": 12288,
              "vram_gb": 12.0, "reason": ""}
STRONG_PROBE = {"cpu_flags": ["avx2"], "has_avx2": True,
                "total_ram_bytes": 32 * GIB, "cpu_count": 8,
                "machine": "x86_64", "system": "Windows"}

# A high-end PC: RTX 4090, 24 GB VRAM, 32 GB RAM.
TOP_GPU = {"found": True, "usable": True,
           "name": "NVIDIA GeForce RTX 4090", "vendor": "nvidia",
           "backend": "nvidia-smi", "vram_mb": 24576,
           "vram_gb": 24.0, "reason": ""}

# A small-GPU PC: GTX 1650, 4 GB VRAM, 16 GB RAM.
SMALL_GPU = {"found": True, "usable": True,
             "name": "NVIDIA GeForce GTX 1650", "vendor": "nvidia",
             "backend": "nvidia-smi", "vram_mb": 4096,
             "vram_gb": 4.0, "reason": ""}
SMALL_PROBE = {"cpu_flags": ["avx2"], "has_avx2": True,
               "total_ram_bytes": 16 * GIB, "cpu_count": 4,
               "machine": "x86_64", "system": "Windows"}


def test_t430_no_gpu_not_allowed_with_plain_reason():
    gate = ml_tiering.training_gate(gpu=T430_GPU, probe=T430_PROBE)
    assert gate["allowed"] is False
    assert gate["tier"] == "none"
    assert gate["methods"] == []
    assert gate["reasons"]
    assert "graphics card" in " ".join(gate["reasons"]).lower()
    assert ml_tiering.ml_training_allowed(
        gpu=T430_GPU, probe=T430_PROBE) is False
    reason = ml_tiering.refusal_reason(gpu=T430_GPU, probe=T430_PROBE)
    assert "graphics card" in reason.lower()
    assert "crash" not in reason.lower()  # a reason, not a threat


def test_intel_hd_found_but_not_usable():
    gate = ml_tiering.training_gate(gpu=INTEL_HD_GPU, probe=T430_PROBE)
    assert gate["allowed"] is False
    assert gate["tier"] == "none"
    assert "Intel HD Graphics 4000" in " ".join(gate["reasons"])


def test_strong_pc_qlora_7b_tier():
    gate = ml_tiering.training_gate(gpu=STRONG_GPU, probe=STRONG_PROBE)
    assert gate["allowed"] is True
    assert gate["tier"] == "qlora_7b"
    assert any("7-8B" in m for m in gate["methods"])
    assert not any("16-bit" in m for m in gate["methods"])
    assert gate["reasons"] == []
    assert ml_tiering.ml_training_allowed(
        gpu=STRONG_GPU, probe=STRONG_PROBE) is True
    assert ml_tiering.refusal_reason(
        gpu=STRONG_GPU, probe=STRONG_PROBE) == ""


def test_top_pc_lora_16bit_tier():
    gate = ml_tiering.training_gate(gpu=TOP_GPU, probe=STRONG_PROBE)
    assert gate["allowed"] is True
    assert gate["tier"] == "lora_16bit"
    assert any("16-bit" in m for m in gate["methods"])
    assert any("DPO on 1-3B and 7B" in m for m in gate["methods"])


def test_small_gpu_only_small_models():
    gate = ml_tiering.training_gate(gpu=SMALL_GPU, probe=SMALL_PROBE)
    assert gate["allowed"] is True
    assert gate["tier"] == "small"
    assert gate["methods"] == ["QLoRA on 1-3B models",
                               "DPO on 1-3B models"]


def test_unknown_vram_fails_plainly():
    gpu = dict(STRONG_GPU)
    gpu["vram_gb"] = None
    gpu["vram_mb"] = None
    gate = ml_tiering.training_gate(gpu=gpu, probe=STRONG_PROBE)
    assert gate["allowed"] is False
    assert "could not measure" in " ".join(gate["reasons"]).lower()


def test_unknown_ram_advises_not_refuses_training():
    # V30: unmeasured RAM never refuses training — the job is
    # attempted, and the advisory says the RAM could not be
    # measured.
    probe = dict(STRONG_PROBE)
    probe["total_ram_bytes"] = None
    gate = ml_tiering.training_gate(gpu=STRONG_GPU, probe=probe)
    assert gate["allowed"] is True
    assert "could not measure" in gate["ram_note"].lower()


def test_low_ram_advises_not_refuses_training():
    # V30: 4 GB never refuses training — the job is attempted,
    # and the advisory names the RAM.
    probe = dict(STRONG_PROBE)
    probe["total_ram_bytes"] = 4 * GIB
    gate = ml_tiering.training_gate(gpu=STRONG_GPU, probe=probe)
    assert gate["allowed"] is True
    assert "4.0 GB" in gate["ram_note"]


def test_vram_below_small_floor_fails():
    gpu = dict(SMALL_GPU)
    gpu["vram_gb"] = 2.0
    gpu["vram_mb"] = 2048
    gate = ml_tiering.training_gate(gpu=gpu, probe=SMALL_PROBE)
    assert gate["allowed"] is False
    assert "2.0 GB" in " ".join(gate["reasons"])


def test_spec_line_weak_machine_says_plainly():
    line = ml_tiering.spec_line(gpu=T430_GPU, probe=T430_PROBE)
    assert "8 GB" in line  # what it needs
    assert "This PC:" in line
    assert "cannot run" in line
    assert "no usable graphics card" in line.lower()
    assert "no AVX2" in line  # detected, shown


def test_spec_line_strong_machine_names_methods():
    line = ml_tiering.spec_line(gpu=STRONG_GPU, probe=STRONG_PROBE)
    assert "This PC:" in line
    assert "can run here" in line
    assert "RTX 4070" in line
    assert "12 GB of graphics memory" in line
    assert "32.0 GB of system memory" in line
    assert "has AVX2" in line


def _write_switches(tmp, data):
    path = os.path.join(tmp, "switches.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return path


def test_enabled_gate_wins_over_stored_true_on_weak_machine():
    # A switches file carried over from a stronger PC must not
    # turn training on here.
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_switches(tmp, {"ml_training": True})
        assert ml_tiering.ml_training_enabled(
            switches_path=path, gpu=T430_GPU, probe=T430_PROBE) is False


def test_enabled_stored_false_stays_false_on_strong_machine():
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_switches(tmp, {"ml_training": False})
        assert ml_tiering.ml_training_enabled(
            switches_path=path, gpu=STRONG_GPU,
            probe=STRONG_PROBE) is False


def test_enabled_default_on_where_capable_off_where_not():
    with tempfile.TemporaryDirectory() as tmp:
        path = _write_switches(tmp, {})
        assert ml_tiering.ml_training_enabled(
            switches_path=path, gpu=STRONG_GPU,
            probe=STRONG_PROBE) is True
        assert ml_tiering.ml_training_enabled(
            switches_path=path, gpu=T430_GPU, probe=T430_PROBE) is False


def test_enabled_missing_file_uses_hardware_default():
    assert ml_tiering.ml_training_enabled(
        switches_path="/nonexistent/switches.json",
        gpu=STRONG_GPU, probe=STRONG_PROBE) is True
    assert ml_tiering.ml_training_enabled(
        switches_path="/nonexistent/switches.json",
        gpu=T430_GPU, probe=T430_PROBE) is False


def test_live_probe_never_raises_and_returns_plain_text():
    # Shape only: the sandbox is a weak machine (no GPU), but its
    # exact hardware is not asserted — only that the live path
    # never raises, never hangs, and speaks plainly.
    ml_tiering.clear_cache()
    gate = ml_tiering.training_gate()
    assert isinstance(gate["allowed"], bool)
    assert isinstance(gate["reasons"], list)
    assert isinstance(gate["machine"], str) and gate["machine"]
    line = ml_tiering.spec_line()
    assert isinstance(line, str) and "This PC:" in line
    assert isinstance(ml_tiering.ml_training_allowed(), bool)
    assert isinstance(ml_tiering.refusal_reason(), str)
    ml_tiering.clear_cache()
