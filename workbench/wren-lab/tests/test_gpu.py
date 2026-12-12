"""GPU support — the graphics card as a second place to run brains
(Bunny, Nov 14 ~01:19 CST).

What is proven here, with fakes and mocks only:
- detection: no card at all, an Intel HD built into the CPU (her
  T430), an NVIDIA card via nvidia-smi and via lspci, an AMD card,
  two controllers (integrated + discrete), Apple Silicon, and a
  failing probe — never raising, never guessing;
- old cards (Nov 16): server cards (A100, H100, L4, L40, T4, V100,
  A10, A30, Tesla M40/P100) are CUDA; Kepler/Fermi and older
  NVIDIA downgrade to Vulkan where a Vulkan driver exists and
  are CPU with a plain reason where it does not; pre-GCN AMD
  has no Vulkan driver ever; the compute-capability probe beats
  the name table; the brain path (place_models) applies the
  same decision as the installer path;
- the release-package picker against the REAL llama.cpp asset
  names from build b12376 (verified 2026-11-14): Windows CUDA
  (cudart-, 12.4 preferred), Windows Vulkan, Linux CUDA/Vulkan
  tarballs;
- the owner's card choice record (self/gpu.json) round-trips;
- the VRAM gate (tools/gpu.place_models): no card / not picked /
  no binary / unmeasured VRAM all mean CPU; a unified-memory
  card skips the VRAM check; otherwise models fill the card in
  input order with 1 GB headroom, the rest stay on the CPU with
  the numbers;
- the runner: the CPU command line is byte-identical (no -ngl),
  the card command adds NO -ngl flag at all (V33: llama.cpp
  auto-fits the layers to the card — forcing -ngl 999 failed a
  model on a small card that would have run split), a card
  binary told to run on the CPU gets -ngl 0; a GPU start with
  no card binary falls back to the CPU and says so; placement
  hints round-trip;
- the scheduler: the plan places models on the card when the
  VRAM fits and splits them when it does not, the plan text
  says which is which, run() hands the placement to the
  runner, and the no-card plan is unchanged;
- the installer: the CUDA ZIP and the Vulkan tarball install
  into bin/gpu/ with only the server binary written, the
  choice is recorded, a missing package fails plainly, and
  macOS needs no download (Metal is already in the build);
- startup load places the three stored picks by the same VRAM
  gate; `gpu status` reports the card state in plain words.

No real graphics card is ever used here: the sandbox has none,
so the no-card path is the live one and the card paths run on
mocked hardware. Live proof of a real model generating on a
real card is device-gated. Tests never write state into the
tree's real self/.
"""

import hashlib
import io
import json
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock
import sys

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from test_model_picker import (BRAIN_1B, BRAIN_3B, BRAIN_8B,
                               make_models_dir)
from tools import auto_install, gpu, model_picker, runner, scheduler

SWITCHES_ON = {"master": True, "two_model": True,
               "parallel_all": True, "music_gen": True,
               "image_gen": True}

# The real llama.cpp release assets from build b12376,
# published 2026-11-14 (verified from the releases list).
# The cudart- packages hold ONLY the CUDA runtime DLLs/.so
# files (proven live on b12448: 3 DLLs, no binary) — they are
# the server package's companion, never the server package.
RELEASES_B12376 = [{"tag_name": "b12376", "assets": [
    {"name": "llama-b12376-bin-win-cpu-x64.zip",
     "browser_download_url": "https://example.invalid/cpu.zip",
     "size": 25116197},
    {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip",
     "browser_download_url": "https://example.invalid/cuda124.zip",
     "size": 391443627,
     "digest": "sha256:" + "a1" * 32},
    {"name": "llama-b12376-bin-win-cuda-12.4-x64.zip",
     "browser_download_url": "https://example.invalid/cuda124b.zip",
     "size": 380000000,
     "digest": "sha256:" + "b2" * 32},
    {"name": "llama-b12376-bin-win-cuda-13.5-x64.zip",
     "browser_download_url": "https://example.invalid/cuda135.zip",
     "size": 426314199},
    {"name": "llama-b12376-bin-win-vulkan-x64.zip",
     "browser_download_url": "https://example.invalid/vulkan.zip",
     "size": 38113921},
    {"name": "llama-b12376-bin-ubuntu-cuda-12.8-x64.tar.gz",
     "browser_download_url": "https://example.invalid/cuda-ubuntu.tgz",
     "size": 600000000,
     "digest": "sha256:" + "c3" * 32},
    {"name": "cudart-llama-b12376-bin-ubuntu-cuda-12.8-x64.tar.gz",
     "browser_download_url": "https://example.invalid/cuda-ubuntu-cudart.tgz",
     "size": 594376850,
     "digest": "sha256:" + "d4" * 32},
    {"name": "llama-b12376-bin-ubuntu-vulkan-x64.tar.gz",
     "browser_download_url": "https://example.invalid/vulkan-ubuntu.tgz",
     "size": 36182975},
]}]

RTX_16GB = {"found": True, "usable": True, "name": "GeForce RTX 4060",
            "vendor": "nvidia", "backend": "cuda", "vram_mb": 16384,
            "vram_gb": 16.0, "unified": False, "how": "test",
            "reason": ""}


class _FakeResult:
    def __init__(self, returncode=0, stdout=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def _fake_run(mapping):
    """A run() fake: argv[0] -> _FakeResult (or a raise)."""
    def run(argv, timeout=10):
        key = argv[0]
        if key in mapping:
            value = mapping[key]
            if isinstance(value, Exception):
                raise value
            return value
        return _FakeResult(returncode=1, stdout="")
    return run


# --- detection -----------------------------------------------------

class DetectTest(unittest.TestCase):
    def test_no_gpu_at_all(self):
        info = gpu.detect_gpu(run=_fake_run({}), platform_name="linux")
        self.assertFalse(info["found"])
        self.assertIsNone(info["name"])
        self.assertIn("No graphics card", info["reason"])

    def test_probe_failure_is_no_gpu_not_a_crash(self):
        info = gpu.detect_gpu(
            run=_fake_run({"nvidia-smi": RuntimeError("boom"),
                           "lspci": RuntimeError("boom")}),
            platform_name="linux")
        self.assertFalse(info["found"])

    def test_intel_hd_4000_is_not_a_usable_card(self):
        # Her T430: only graphics built into the CPU.
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=Intel(R) HD Graphics 4000\r\n"
               "AdapterRAM=1073741824\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32")
        self.assertFalse(info["found"])
        self.assertIn("built into the CPU", info["reason"])

    def test_nvidia_via_nvidia_smi(self):
        run = _fake_run({"nvidia-smi": _FakeResult(
            0, "GeForce RTX 4060, 8188 MiB\n")})
        info = gpu.detect_gpu(run=run, platform_name="linux")
        self.assertTrue(info["found"])
        self.assertEqual(info["vendor"], "nvidia")
        self.assertEqual(info["backend"], "cuda")
        self.assertEqual(info["name"], "GeForce RTX 4060")
        self.assertEqual(info["vram_mb"], 8188)
        self.assertAlmostEqual(info["vram_gb"], 8.0, places=1)

    def test_nvidia_via_lspci_when_no_nvidia_smi(self):
        lspci = ("00:02.0 VGA compatible controller [0300]: Intel "
                 "Corporation HD Graphics 630 [8086:5912]\n"
                 "01:00.0 VGA compatible controller [0300]: NVIDIA "
                 "Corporation GA106 [GeForce RTX 3060] [10de:2503]\n")
        run = _fake_run({"lspci": _FakeResult(0, lspci)})
        info = gpu.detect_gpu(run=run, platform_name="linux")
        self.assertTrue(info["found"])
        self.assertEqual(info["vendor"], "nvidia")
        self.assertEqual(info["backend"], "cuda")
        self.assertIn("RTX 3060", info["name"])

    def test_two_controllers_discrete_wins(self):
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=Intel(R) HD Graphics 630\r\n"
               "AdapterRAM=1073741824\r\n\r\n"
               "Name=NVIDIA GeForce RTX 4060\r\n"
               "AdapterRAM=8589934592\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32")
        self.assertTrue(info["found"])
        self.assertEqual(info["vendor"], "nvidia")
        self.assertEqual(info["vram_gb"], 8.0)

    def test_amd_radeon_is_vulkan(self):
        lspci = ("03:00.0 VGA compatible controller [0300]: Advanced "
                 "Micro Devices, Inc. [AMD/ATI] Navi 22 "
                 "[Radeon RX 6700 XT] [1002:73df]\n")
        run = _fake_run({"lspci": _FakeResult(0, lspci)})
        # The fake models a machine with a Vulkan driver (the
        # probe is a test override; the sandbox has none).
        info = gpu.detect_gpu(run=run, platform_name="linux",
                              vulkan_available=True)
        self.assertTrue(info["found"])
        self.assertEqual(info["vendor"], "amd")
        self.assertEqual(info["backend"], "vulkan")

    def test_apple_silicon_is_metal_unified(self):
        profiler = ("Graphics/Displays:\n\n"
                    "    Chipset Model: Apple M1 Pro\n"
                    "    VRAM (Total): 16 GB\n")
        run = _fake_run({"system_profiler": _FakeResult(0, profiler)})
        info = gpu.detect_gpu(run=run, platform_name="darwin")
        self.assertTrue(info["found"])
        self.assertEqual(info["vendor"], "apple")
        self.assertEqual(info["backend"], "metal")
        self.assertTrue(info["unified"])
        self.assertIsNone(info["vram_gb"])

    def test_wmic_capped_vram_reads_as_unknown(self):
        # AdapterRAM is 32-bit: a card over 4 GB reports
        # 0xFFFFFFFF, which is "unknown", never a real size.
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=NVIDIA GeForce RTX 4060\r\n"
               "AdapterRAM=4294967295\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32")
        self.assertTrue(info["found"])
        self.assertIsNone(info["vram_gb"])


# --- old cards: server, old, and unworkable (Nov 16) -------------

def _smi_run(name_vram, cc=None):
    """A fake run() that answers nvidia-smi's two queries:
    name+VRAM, then compute capability. Anything else fails."""
    def run(argv, timeout=10):
        if argv[0] != "nvidia-smi":
            return _FakeResult(returncode=1, stdout="")
        if any("compute_cap" in a for a in argv):
            if cc is None:
                return _FakeResult(returncode=1, stdout="")
            return _FakeResult(0, cc + "\n")
        return _FakeResult(0, name_vram + "\n")
    return run


class ClassifyAuditTest(unittest.TestCase):
    """The audit list (Bunny, Nov 16 ~17:47): every real
    name below must classify to the right backend — server
    cards CUDA, old cards Vulkan-or-CPU, never a silent
    CUDA. _decide_card with the driver present, so the
    backend is about the card, not the machine."""

    SERVER_CUDA = (
        "NVIDIA A100 80GB PCIe", "NVIDIA H100 80GB HBM3",
        "NVIDIA L4", "NVIDIA L40", "NVIDIA T4", "NVIDIA V100",
        "NVIDIA A10", "NVIDIA A30", "Tesla M40", "Tesla P100",
    )
    OLD_VULKAN = (
        "NVIDIA GeForce GTX 680", "NVIDIA GeForce GTX 780",
        "NVIDIA GeForce GTX 580", "NVIDIA Quadro K2000",
        "Tesla K80", "Tesla C2050", "Tesla M2050",
        "NVIDIA GRID K2", "NVIDIA GeForce GT 710",
    )
    MAXWELL_CUDA = (
        "NVIDIA GeForce GTX 750 Ti", "NVIDIA GeForce GTX 970",
        "NVIDIA GeForce GTX 1060", "NVIDIA Quadro M4000",
        "Tesla M60", "NVIDIA GRID M60",
    )
    PRE_GCN_CPU = (
        "AMD Radeon HD 6450", "AMD Radeon HD 5770",
        "AMD FirePro V4900", "AMD FirePro 2270",
    )
    GCN_VULKAN = (
        "AMD Radeon HD 7700 Series", "AMD Radeon R9 290",
        "AMD Radeon RX 480", "AMD FirePro W7100",
    )

    def test_server_cards_are_cuda(self):
        for name in self.SERVER_CUDA:
            vendor, backend, usable, _why, note = gpu._decide_card(
                name, vulkan_available=True)
            self.assertTrue(usable, name)
            self.assertEqual(backend, "cuda", name)
            self.assertEqual(note, "", name)

    def test_old_nvidia_downgrades_to_vulkan(self):
        for name in self.OLD_VULKAN:
            vendor, backend, usable, _why, note = gpu._decide_card(
                name, vulkan_available=True)
            self.assertTrue(usable, name)
            self.assertEqual(backend, "vulkan", name)
            self.assertIn("too old", note, name)
            self.assertIn("Vulkan", note, name)

    def test_old_nvidia_without_driver_is_cpu(self):
        for name in self.OLD_VULKAN:
            vendor, backend, usable, why, _note = gpu._decide_card(
                name, vulkan_available=False)
            self.assertFalse(usable, name)
            self.assertIsNone(backend, name)
            self.assertIn("too old", why, name)
            self.assertIn("CPU", why, name)

    def test_maxwell_and_newer_stay_cuda(self):
        for name in self.MAXWELL_CUDA:
            _v, backend, usable, _w, _n = gpu._decide_card(
                name, vulkan_available=True)
            self.assertTrue(usable, name)
            self.assertEqual(backend, "cuda", name)

    def test_pre_gcn_amd_has_no_vulkan_driver_ever(self):
        # Even with a driver present on the machine, these
        # cards cannot use it — no Vulkan driver was ever
        # made for TeraScale.
        for name in self.PRE_GCN_CPU:
            _v, backend, usable, why, _n = gpu._decide_card(
                name, vulkan_available=True)
            self.assertFalse(usable, name)
            self.assertIsNone(backend, name)
            self.assertIn("no Vulkan driver was ever made", why, name)

    def test_gcn_amd_is_vulkan(self):
        for name in self.GCN_VULKAN:
            _v, backend, usable, _w, _n = gpu._decide_card(
                name, vulkan_available=True)
            self.assertTrue(usable, name)
            self.assertEqual(backend, "vulkan", name)

    def test_gcn_amd_without_driver_is_cpu(self):
        _v, backend, usable, why, _n = gpu._decide_card(
            "AMD Radeon RX 480", vulkan_available=False)
        self.assertFalse(usable)
        self.assertIsNone(backend)
        self.assertIn("Vulkan driver", why)

    def test_compute_cap_beats_the_name_table(self):
        # The probe is ground truth: a new-looking name with
        # an old CC downgrades, and an old-looking name with
        # a new CC stays CUDA.
        _v, backend, usable, _w, _n = gpu._decide_card(
            "NVIDIA GeForce RTX 4060", compute_cap=(3, 5),
            vulkan_available=True)
        self.assertTrue(usable)
        self.assertEqual(backend, "vulkan")
        _v, backend, usable, _w, _n = gpu._decide_card(
            "NVIDIA GeForce GTX 680", compute_cap=(5, 2),
            vulkan_available=True)
        self.assertTrue(usable)
        self.assertEqual(backend, "cuda")


class OldCardsTest(unittest.TestCase):
    """The same decisions through detect_gpu (the public
    path the installer and the brain both use), with mocked
    hardware — server, old, and unworkable cards."""

    def test_server_card_via_nvidia_smi(self):
        run = _smi_run("NVIDIA A100 80GB PCIe, 81920 MiB", "8.0")
        info = gpu.detect_gpu(run=run, platform_name="linux")
        self.assertTrue(info["found"])
        self.assertEqual(info["vendor"], "nvidia")
        self.assertEqual(info["backend"], "cuda")
        self.assertAlmostEqual(info["vram_gb"], 80.0, places=1)
        self.assertEqual(info["compute_cap"], [8, 0])

    def test_old_nvidia_via_nvidia_smi_downgrades(self):
        run = _smi_run("NVIDIA GeForce GTX 680, 2048 MiB", "3.0")
        info = gpu.detect_gpu(run=run, platform_name="linux",
                              vulkan_available=True)
        self.assertTrue(info["found"])
        self.assertEqual(info["backend"], "vulkan")
        self.assertIn("too old", info["note"])

    def test_old_nvidia_via_nvidia_smi_without_driver_is_cpu(self):
        run = _smi_run("NVIDIA GeForce GTX 680, 2048 MiB", "3.0")
        info = gpu.detect_gpu(run=run, platform_name="linux",
                              vulkan_available=False)
        self.assertFalse(info["found"])
        self.assertIn("too old", info["reason"])
        self.assertIn("CPU", info["reason"])

    def test_old_nvidia_by_name_only_via_wmic(self):
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=NVIDIA GeForce GTX 780\r\n"
               "AdapterRAM=3221225472\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32",
                              vulkan_available=True)
        self.assertTrue(info["found"])
        self.assertEqual(info["backend"], "vulkan")
        info = gpu.detect_gpu(run=run, platform_name="win32",
                              vulkan_available=False)
        self.assertFalse(info["found"])
        self.assertIn("too old", info["reason"])

    def test_old_amd_via_wmic(self):
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=AMD Radeon HD 7700 Series\r\n"
               "AdapterRAM=1073741824\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32",
                              vulkan_available=True)
        self.assertTrue(info["found"])
        self.assertEqual(info["backend"], "vulkan")
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=AMD Radeon HD 6450\r\n"
               "AdapterRAM=1073741824\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32",
                              vulkan_available=True)
        self.assertFalse(info["found"])
        self.assertIn("no Vulkan driver was ever made",
                      info["reason"])
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=AMD FirePro V4900\r\n"
               "AdapterRAM=1073741824\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32",
                              vulkan_available=True)
        self.assertFalse(info["found"])

    def test_unworkable_card_is_cpu_not_a_crash(self):
        # Fermi: too old for CUDA, no Vulkan driver here.
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=NVIDIA GeForce GTX 580\r\n"
               "AdapterRAM=1610612736\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32",
                              vulkan_available=False)
        self.assertFalse(info["found"])
        self.assertFalse(info["usable"])
        self.assertIn("too old", info["reason"])
        self.assertIn("CPU", info["reason"])
        # No driver installed at all: a plain no-card, not a
        # crash and not a fake "supported".
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=Microsoft Basic Display Adapter\r\n"
               "AdapterRAM=0\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32")
        self.assertFalse(info["found"])

    def test_brain_path_uses_the_same_decision(self):
        # place_models gets the RAW cuda dict a stale caller
        # might hand it — the age decision is applied there
        # too, so the brain and the installer cannot disagree.
        costs = [{"identity": "a", "cost_gb": 1.0}]
        raw = {"found": True, "usable": True,
               "name": "NVIDIA GeForce GTX 680", "vendor": "nvidia",
               "backend": "cuda", "vram_mb": 2048, "vram_gb": 2.0,
               "unified": False, "how": "test", "reason": "",
               "vulkan_available": True}
        placed = gpu.place_models(
            costs, gpu_info=raw,
            binary_present=True, enabled=True)
        self.assertEqual(placed["devices"], {"a": "gpu"})
        self.assertEqual(placed["gpu"]["backend"], "vulkan")
        raw["vulkan_available"] = False
        placed = gpu.place_models(
            costs, gpu_info=raw,
            binary_present=True, enabled=True)
        self.assertEqual(placed["devices"], {"a": "cpu"})
        self.assertIn("too old", placed["reasons"]["a"])


class DualGpuTest(unittest.TestCase):
    """Laptops with two graphics chips (Bunny, Nov 16): the
    installer and the brain must pick the REAL discrete card,
    never the integrated one by mistake — whichever order the
    machine lists them in."""

    def test_lspci_intel_first_discrete_second_picks_discrete(self):
        lspci = ("00:02.0 VGA compatible controller [0300]: Intel "
                 "Corporation HD Graphics 630 [8086:5912]\n"
                 "01:00.0 VGA compatible controller [0300]: NVIDIA "
                 "Corporation GA106 [GeForce RTX 3060] [10de:2503]\n")
        run = _fake_run({"lspci": _FakeResult(0, lspci)})
        info = gpu.detect_gpu(run=run, platform_name="linux")
        self.assertTrue(info["found"])
        self.assertEqual(info["vendor"], "nvidia")
        self.assertIn("RTX 3060", info["name"])

    def test_two_discrete_cards_first_usable_wins(self):
        run = _fake_run({"wmic": _FakeResult(
            0, "Name=NVIDIA GeForce RTX 4060\r\n"
               "AdapterRAM=8589934592\r\n\r\n"
               "Name=AMD Radeon RX 6700 XT\r\n"
               "AdapterRAM=12884901888\r\n")})
        info = gpu.detect_gpu(run=run, platform_name="win32",
                              vulkan_available=True)
        self.assertTrue(info["found"])
        self.assertEqual(info["vendor"], "nvidia")
        self.assertIn("RTX 4060", info["name"])

    def test_intel_only_laptop_is_cpu(self):
        lspci = ("00:02.0 VGA compatible controller [0300]: Intel "
                 "Corporation HD Graphics 630 [8086:5912]\n")
        run = _fake_run({"lspci": _FakeResult(0, lspci)})
        info = gpu.detect_gpu(run=run, platform_name="linux")
        self.assertFalse(info["found"])
        self.assertIn("built into the CPU", info["reason"])


class PowerStatusTest(unittest.TestCase):
    """Battery vs plugged in (Bunny, Nov 16): the discrete
    card may be off or throttled on battery — detect it and
    say so plainly. Fake power-supply directories, so the
    tests hold on any machine."""

    def _sysfs(self, root, ac_online, capacity=None, status=None):
        ac = Path(root) / "AC0"
        ac.mkdir(parents=True)
        (ac / "online").write_text("1" if ac_online else "0")
        if capacity is not None:
            bat = Path(root) / "BAT0"
            bat.mkdir(parents=True)
            (bat / "capacity").write_text(str(capacity))
            (bat / "status").write_text(status or "Discharging")

    def test_linux_plugged_in(self):
        with tempfile.TemporaryDirectory() as d:
            self._sysfs(d, True, 87, "Charging")
            st = gpu.power_status(sysfs_base=d,
                                  platform_name="linux")
        self.assertFalse(st["on_battery"])
        self.assertEqual(st["battery_percent"], 87)

    def test_linux_on_battery(self):
        with tempfile.TemporaryDirectory() as d:
            self._sysfs(d, False, 42, "Discharging")
            st = gpu.power_status(sysfs_base=d,
                                  platform_name="linux")
        self.assertTrue(st["on_battery"])
        self.assertEqual(st["battery_percent"], 42)

    def test_linux_no_power_supply_is_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            st = gpu.power_status(sysfs_base=d,
                                  platform_name="linux")
        self.assertIsNone(st["on_battery"])

    def test_macos_pmset_battery(self):
        run = _fake_run({"pmset": _FakeResult(
            0, "Now drawing from 'Battery Power'\n"
               " -InternalBattery-0 (id=123)  42%; discharging;\n")})
        st = gpu.power_status(run=run, platform_name="darwin")
        self.assertTrue(st["on_battery"])
        self.assertEqual(st["battery_percent"], 42)

    def test_macos_pmset_ac(self):
        run = _fake_run({"pmset": _FakeResult(
            0, "Now drawing from 'AC Power'\n"
               " -InternalBattery-0 (id=123)  98%; charged;\n")})
        st = gpu.power_status(run=run, platform_name="darwin")
        self.assertFalse(st["on_battery"])


# --- the release-package picker ------------------------------------

class AssetPickTest(unittest.TestCase):
    def test_windows_cuda_picks_plain_server_plus_cudart(self):
        # The server package is the PLAIN 12.4 zip (the binary);
        # the cudart zip (DLLs only, no binary) is the companion,
        # never the server package. CUDA 12.4 is preferred over
        # 13.5 (older drivers).
        url, size, name, digest, cudart = gpu.gpu_release_asset(
            RELEASES_B12376, "cuda", True)
        self.assertEqual(name, "llama-b12376-bin-win-cuda-12.4-x64.zip")
        self.assertEqual(size, 380000000)
        self.assertEqual(digest, "b2" * 32)
        self.assertIsNotNone(cudart)
        _url, _size, cname, cdigest = cudart
        self.assertEqual(cname, "cudart-llama-bin-win-cuda-12.4-x64.zip")
        self.assertEqual(cdigest, "a1" * 32)

    def test_windows_vulkan_has_no_companion(self):
        url, size, name, digest, cudart = gpu.gpu_release_asset(
            RELEASES_B12376, "vulkan", True)
        self.assertEqual(name, "llama-b12376-bin-win-vulkan-x64.zip")
        self.assertIsNone(cudart)

    def test_linux_cuda_tarball(self):
        url, size, name, digest, cudart = gpu.gpu_release_asset(
            RELEASES_B12376, "cuda", False)
        self.assertEqual(
            name, "llama-b12376-bin-ubuntu-cuda-12.8-x64.tar.gz")
        self.assertEqual(digest, "c3" * 32)
        self.assertIsNotNone(cudart)
        self.assertEqual(
            cudart[2],
            "cudart-llama-b12376-bin-ubuntu-cuda-12.8-x64.tar.gz")
        self.assertEqual(cudart[3], "d4" * 32)

    def test_linux_vulkan_tarball(self):
        url, size, name, digest, cudart = gpu.gpu_release_asset(
            RELEASES_B12376, "vulkan", False)
        self.assertEqual(
            name, "llama-b12376-bin-ubuntu-vulkan-x64.tar.gz")
        self.assertIsNone(cudart)

    def test_cudart_is_never_the_server_package(self):
        # A release with ONLY the DLLs-only cudart package has no
        # server package at all — picking it would install
        # nothing that can run.
        releases = [{"tag_name": "b9999", "assets": [
            {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip",
             "browser_download_url": "https://example.invalid/c.zip",
             "size": 391443627}]}]
        self.assertIsNone(gpu.gpu_release_asset(
            releases, "cuda", True))

    def test_cuda_version_mismatch_means_no_companion(self):
        # Server 12.4 with only a 13.5 companion: the server is
        # still picked, but with no companion — a 12.4 binary
        # with 13.5 runtime DLLs will not start.
        releases = [{"tag_name": "b9999", "assets": [
            {"name": "llama-b9999-bin-win-cuda-12.4-x64.zip",
             "browser_download_url": "https://example.invalid/s.zip",
             "size": 100},
            {"name": "cudart-llama-bin-win-cuda-13.5-x64.zip",
             "browser_download_url": "https://example.invalid/c.zip",
             "size": 200}]}]
        url, size, name, digest, cudart = gpu.gpu_release_asset(
            releases, "cuda", True)
        self.assertEqual(name, "llama-b9999-bin-win-cuda-12.4-x64.zip")
        self.assertIsNone(cudart)

    def test_no_match_is_none(self):
        self.assertIsNone(gpu.gpu_release_asset(
            [{"assets": [{"name": "llama-b1-bin-win-cpu-x64.zip",
                          "browser_download_url": "x", "size": 1}]}],
            "cuda", True))
        self.assertIsNone(gpu.gpu_release_asset(
            RELEASES_B12376, "metal", True))

    def test_macos_needs_no_package(self):
        self.assertFalse(gpu.needs_gpu_package("metal", is_mac=True))
        self.assertTrue(gpu.needs_gpu_package("cuda", is_mac=False))


# --- the owner's choice record -------------------------------------

class ChoiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_record_is_not_enabled(self):
        self.assertIsNone(gpu.read_choice(self.root))
        self.assertFalse(gpu.choice_enabled(self.root))

    def test_write_read_round_trip(self):
        ok, err = gpu.write_choice(self.root, True, "cuda",
                                   how="installed by the installer")
        self.assertTrue(ok, err)
        rec = gpu.read_choice(self.root)
        self.assertTrue(rec["enabled"])
        self.assertEqual(rec["backend"], "cuda")
        self.assertTrue(gpu.choice_enabled(self.root))
        ok, err = gpu.write_choice(self.root, False, "cuda",
                                   how="owner declined")
        self.assertTrue(ok, err)
        self.assertFalse(gpu.choice_enabled(self.root))

    def test_corrupt_record_reads_as_none(self):
        (self.root / "self").mkdir(parents=True)
        (self.root / "self" / "gpu.json").write_text(
            "{not json", encoding="utf-8")
        self.assertIsNone(gpu.read_choice(self.root))
        self.assertFalse(gpu.choice_enabled(self.root))


# --- the VRAM gate ---------------------------------------------------

class PlaceModelsTest(unittest.TestCase):
    COSTS = [{"identity": "a", "cost_gb": 5.0},
             {"identity": "b", "cost_gb": 3.0},
             {"identity": "c", "cost_gb": 1.0}]

    def test_no_card_means_all_cpu(self):
        placed = gpu.place_models(
            self.COSTS,
            gpu_info={"found": False, "reason": "No graphics card."},
            binary_present=True, enabled=True)
        self.assertEqual(placed["devices"],
                         {"a": "cpu", "b": "cpu", "c": "cpu"})
        self.assertIn("No graphics card", placed["reasons"]["a"])

    def test_not_picked_means_all_cpu(self):
        placed = gpu.place_models(
            self.COSTS, gpu_info=RTX_16GB,
            binary_present=True, enabled=False)
        self.assertEqual(set(placed["devices"].values()), {"cpu"})
        self.assertIn("never picked", placed["reasons"]["a"])

    def test_no_binary_means_all_cpu(self):
        placed = gpu.place_models(
            self.COSTS, gpu_info=RTX_16GB,
            binary_present=False, enabled=True)
        self.assertEqual(set(placed["devices"].values()), {"cpu"})
        self.assertIn("not installed", placed["reasons"]["a"])

    def test_everything_fits_goes_on_the_card(self):
        placed = gpu.place_models(
            self.COSTS, gpu_info=RTX_16GB,
            binary_present=True, enabled=True)
        self.assertEqual(placed["devices"],
                         {"a": "gpu", "b": "gpu", "c": "gpu"})

    def test_vram_fills_in_order_the_rest_stay_cpu(self):
        # 5 GB + 1 GB headroom fits in 8 GB; 3 GB more does
        # not (5+3+1=9 > 8); 1 GB more does (5+1+1=7 <= 8).
        info = dict(RTX_16GB, vram_mb=8192, vram_gb=8.0)
        placed = gpu.place_models(
            self.COSTS, gpu_info=info,
            binary_present=True, enabled=True)
        self.assertEqual(placed["devices"],
                         {"a": "gpu", "b": "cpu", "c": "gpu"})
        self.assertIn("8.00 GB", placed["reasons"]["b"])

    def test_unified_memory_skips_the_vram_check(self):
        info = {"found": True, "usable": True, "name": "Apple M1 Pro",
                "vendor": "apple", "backend": "metal", "vram_mb": None,
                "vram_gb": None, "unified": True, "how": "test",
                "reason": ""}
        placed = gpu.place_models(
            self.COSTS, gpu_info=info,
            binary_present=True, enabled=True)
        self.assertEqual(placed["devices"],
                         {"a": "gpu", "b": "gpu", "c": "gpu"})
        self.assertIn("RAM check", placed["reasons"]["a"])

    def test_unmeasured_vram_means_all_cpu(self):
        info = dict(RTX_16GB, vram_mb=None, vram_gb=None)
        placed = gpu.place_models(
            self.COSTS, gpu_info=info,
            binary_present=True, enabled=True)
        self.assertEqual(set(placed["devices"].values()), {"cpu"})
        self.assertIn("could not be measured",
                      placed["reasons"]["a"])

    def test_unknown_cost_stays_cpu(self):
        placed = gpu.place_models(
            [{"identity": "x", "cost_gb": None}], gpu_info=RTX_16GB,
            binary_present=True, enabled=True)
        self.assertEqual(placed["devices"], {"x": "cpu"})


# --- the runner ------------------------------------------------------

class RunnerDeviceTest(unittest.TestCase):
    def tearDown(self):
        runner.clear_model_devices()
        runner._ACTIVE_SERVERS.clear()

    def test_cpu_command_has_no_ngl(self):
        server = {"path": "/fake/bin/llama-server", "mode": "server",
                  "kind": "cpu"}
        cmd = runner.build_server_command(
            server, "/m/model.gguf", 4096, 8080)
        self.assertNotIn("-ngl", cmd)

    def test_gpu_command_offloads_all_layers(self):
        # V33: no -ngl on the card path — llama.cpp auto-fits
        # the layers to the card. Forcing -ngl 999 failed a
        # model on a small card (the tester's 4 GB RX550 with
        # the 8B) that would have run split across card and CPU.
        server = {"path": "/fake/bin/gpu/llama-server",
                  "mode": "server", "kind": "gpu"}
        cmd = runner.build_server_command(
            server, "/m/model.gguf", 4096, 8080, device="gpu")
        self.assertNotIn("-ngl", cmd)

    def test_gpu_binary_on_cpu_gets_ngl_zero(self):
        server = {"path": "/fake/bin/gpu/llama-server",
                  "mode": "server", "kind": "gpu"}
        cmd = runner.build_server_command(
            server, "/m/model.gguf", 4096, 8080, device="cpu")
        self.assertIn("-ngl", cmd)
        self.assertEqual(cmd[cmd.index("-ngl") + 1], "0")

    def test_placement_hints_round_trip(self):
        self.assertEqual(runner.model_device("/m/a.gguf"), "cpu")
        runner.set_model_device("/m/a.gguf", "gpu")
        self.assertEqual(runner.model_device("/m/a.gguf"), "gpu")
        runner.set_model_device("/m/a.gguf", "nonsense")
        self.assertEqual(runner.model_device("/m/a.gguf"), "cpu")
        runner.clear_model_devices()
        self.assertEqual(runner.model_device("/m/a.gguf"), "cpu")

    def test_find_gpu_server_in_a_tmp_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bin" / "gpu").mkdir(parents=True)
            exe = root / "bin" / "gpu" / "llama-server"
            exe.write_bytes(b"#!/bin/sh\n")
            exe.chmod(0o755)
            found = gpu.find_gpu_server(root)
            self.assertIsNotNone(found)
            self.assertEqual(found["kind"], "gpu")
            self.assertEqual(found["path"], str(exe))
            self.assertIsNone(gpu.find_gpu_server(root / "empty"))

    def test_find_gpu_server_windows_skips_linux_elf(self):
        # V40.1 (Nov 24, 2026): on Windows the Linux ELF in
        # bin/gpu/ is not a runner — os.access(X_OK) says yes
        # for any existing file on Windows, so the ELF passed
        # and failed only at spawn. The .exe wins when both
        # are there, and the ELF alone is not a runner at all.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bin" / "gpu").mkdir(parents=True)
            elf = root / "bin" / "gpu" / "llama-server"
            elf.write_bytes(b"\x7fELF fake linux")
            exe = root / "bin" / "gpu" / "llama-server.exe"
            exe.write_bytes(b"MZ fake windows")
            with mock.patch("shutil.which", return_value=None):
                found = gpu.find_gpu_server(root, is_windows=True)
            self.assertIsNotNone(found)
            self.assertEqual(found["path"], str(exe))
            exe.unlink()
            with mock.patch("shutil.which", return_value=None):
                self.assertIsNone(
                    gpu.find_gpu_server(root, is_windows=True))

    def test_start_server_falls_back_to_cpu_without_card_binary(self):
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        cpu_server = {"path": "/fake/bin/llama-server",
                      "mode": "server", "kind": "cpu"}

        def fake_find(kind="cpu"):
            return None if kind == "gpu" else cpu_server

        with mock.patch.object(runner, "find_server",
                               side_effect=fake_find), \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc) as popen, \
             mock.patch.object(runner, "_wait_until_healthy",
                               return_value=None), \
             mock.patch.object(runner, "check_model_file",
                               return_value=None):
            result = runner.start_server("/m/model.gguf", 4096,
                                         device="gpu")
        self.assertTrue(result["ok"])
        self.assertEqual(result["device"], "cpu")
        self.assertIn("not installed", result["device_note"])
        cmd = popen.call_args[0][0]
        self.assertNotIn("-ngl", cmd)

    def test_start_server_on_gpu_uses_no_ngl(self):
        # V33: no -ngl on the card path — llama.cpp auto-fits
        # the layers to the card (was -ngl 999, which failed a
        # model on a small card that would have run split).
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        gpu_server = {"path": "/fake/bin/gpu/llama-server",
                      "mode": "server", "kind": "gpu"}

        def fake_find(kind="cpu"):
            return gpu_server if kind == "gpu" else None

        with mock.patch.object(runner, "find_server",
                               side_effect=fake_find), \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc) as popen, \
             mock.patch.object(runner, "_wait_until_healthy",
                               return_value=None), \
             mock.patch.object(runner, "check_model_file",
                               return_value=None):
            result = runner.start_server("/m/model.gguf", 4096,
                                         device="gpu")
        self.assertTrue(result["ok"])
        self.assertEqual(result["device"], "gpu")
        cmd = popen.call_args[0][0]
        self.assertNotIn("-ngl", cmd)
        self.assertEqual(
            runner.active_servers()[0]["device"], "gpu")

    def test_hint_drives_start_server_without_an_explicit_device(self):
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        gpu_server = {"path": "/fake/bin/gpu/llama-server",
                      "mode": "server", "kind": "gpu"}
        runner.set_model_device("/m/model.gguf", "gpu")
        with mock.patch.object(
                runner, "find_server",
                side_effect=lambda kind="cpu": (
                    gpu_server if kind == "gpu" else None)), \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc), \
             mock.patch.object(runner, "_wait_until_healthy",
                               return_value=None), \
             mock.patch.object(runner, "check_model_file",
                               return_value=None):
            result = runner.start_server("/m/model.gguf", 4096)
        self.assertTrue(result["ok"])
        self.assertEqual(result["device"], "gpu")


# --- the scheduler ---------------------------------------------------

class SchedulerGpuTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # The fake brains are zeros under the official file
        # names, so the V32 fingerprint pin refuses them at
        # routing time ("Brain 1 has no model") — the same
        # stub test_parallel_brains.py uses: a file on disk
        # looks whole, a missing file still goes through the
        # real check. File validation itself stays proven by
        # test_runner with real files — never stubbed there.
        self._real_check = runner.check_model_file
        self._check_patcher = mock.patch.object(
            runner, "check_model_file",
            side_effect=self._fake_check_model_file)
        self._check_patcher.start()
        self.models = make_models_dir(
            self.root, [BRAIN_8B, BRAIN_3B, BRAIN_1B])
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        # The estimated sizes, from a no-GPU plan — the VRAM
        # numbers below are chosen against these, not guessed.
        made = scheduler.plan(
            [{"kind": "brain", "prompt": "x"},
             {"kind": "brain", "prompt": "y"},
             {"kind": "brain", "prompt": "z"}],
            SWITCHES_ON, self.models, base=self.root,
            ram_gb=64.0, cores=8)
        self.costs = [j["cost_gb"]
                      for w in made["waves"] for j in w["jobs"]]

    def tearDown(self):
        self._check_patcher.stop()
        runner.clear_model_devices()
        runner.clear_stop()
        self.tmp.cleanup()

    def _fake_check_model_file(self, path):
        try:
            if Path(path).is_file():
                return None
        except Exception:
            pass
        return self._real_check(path)

    def _jobs(self):
        return [{"kind": "brain", "prompt": "job %d" % i}
                for i in range(3)]

    def test_no_card_plan_is_unchanged(self):
        made = scheduler.plan(
            self._jobs(), SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8)
        self.assertEqual(made["mode"], "together")
        self.assertFalse(made["gpu"]["found"])
        for wave in made["waves"]:
            for job in wave["jobs"]:
                self.assertEqual(job["device"], "cpu")
        text = scheduler.format_plan(made)
        self.assertNotIn("graphics card", text)

    def test_everything_fits_goes_on_the_card(self):
        made = scheduler.plan(
            self._jobs(), SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8,
            gpu_info=RTX_16GB, gpu_binary=True, gpu_enabled=True)
        self.assertEqual(made["mode"], "together")
        self.assertTrue(made["gpu"]["found"])
        devices = [j["device"] for w in made["waves"]
                   for j in w["jobs"]]
        self.assertEqual(devices, ["gpu", "gpu", "gpu"])
        text = scheduler.format_plan(made)
        self.assertIn("on the graphics card", text)
        self.assertIn("Graphics card: GeForce RTX 4060", text)

    def test_vram_split_keeps_the_rest_on_cpu(self):
        # VRAM fits the first model plus headroom, but not
        # the first two together — the second stays CPU.
        vram = round(self.costs[0] + 1.0 + 0.5, 2)
        info = dict(RTX_16GB, vram_mb=int(vram * 1024),
                    vram_gb=vram)
        made = scheduler.plan(
            self._jobs(), SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8,
            gpu_info=info, gpu_binary=True, gpu_enabled=True)
        devices = [j["device"] for w in made["waves"]
                   for j in w["jobs"]]
        self.assertEqual(devices[0], "gpu")
        self.assertEqual(devices[1], "cpu")
        text = scheduler.format_plan(made)
        self.assertIn("on the CPU", text)

    def test_no_binary_or_no_pick_means_all_cpu(self):
        for kwargs in ({"gpu_binary": False, "gpu_enabled": True},
                       {"gpu_binary": True, "gpu_enabled": False}):
            made = scheduler.plan(
                self._jobs(), SWITCHES_ON, self.models,
                base=self.root, ram_gb=64.0, cores=8,
                gpu_info=RTX_16GB, **kwargs)
            devices = [j["device"] for w in made["waves"]
                       for j in w["jobs"]]
            self.assertEqual(devices, ["cpu", "cpu", "cpu"])

    def test_run_hands_the_placement_to_the_runner(self):
        def generate_fn(route, prompt, max_tokens, temperature=0.7):
            return {"ok": True, "text": "answer"}

        def loader(route, models_dir=None, base=None):
            return {"ok": True, "already": False,
                    "detail": "loaded (test hook)"}

        out = scheduler.run(
            self._jobs(), SWITCHES_ON, self.models,
            base=self.root, ram_gb=64.0, cores=8,
            generate_fn=generate_fn, loader=loader,
            gpu_info=RTX_16GB, gpu_binary=True, gpu_enabled=True)
        self.assertTrue(out["ok"])
        for part in out["parts"]:
            self.assertEqual(part["device"], "gpu")
        # The hints the runner was given match the plan.
        for wave in out["plan"]["waves"]:
            for job in wave["jobs"]:
                path = ((job["route"].get("on_disk") or {})
                        .get("path"))
                self.assertEqual(runner.model_device(path), "gpu")

    def test_status_reports_the_card(self):
        text = scheduler.status(
            SWITCHES_ON, self.models, base=self.root,
            ram_gb=64.0, cores=8)["text"]
        self.assertIn("Graphics card: none found.", text)


# --- the installer ---------------------------------------------------

def _fake_zip_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("llama-b12376-bin-win-cuda-12.4-x64/"
                    "llama-server.exe", b"FAKE-EXE")
        zf.writestr("llama-b12376-bin-win-cuda-12.4-x64/readme.txt",
                    b"ignore me")
    return buf.getvalue()


def _fake_tarball_bytes():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"FAKE-BINARY"
        info = tarfile.TarInfo(
            "llama-b12376-bin-ubuntu-vulkan-x64/llama-server")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _fake_cudart_zip_bytes():
    """The cudart companion as it really ships: 3 DLLs, no binary."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for dll in ("cublas64_12.dll", "cublasLt64_12.dll",
                    "cudart64_12.dll"):
            zf.writestr(dll, b"FAKE-DLL")
    return buf.getvalue()


def _releases_with_size(name, size):
    """A copy of the b12376 fixture with one asset's size set
    to the fake payload's length — the installer checks the
    download's size against the release listing, so the two
    must agree."""
    import copy
    releases = copy.deepcopy(RELEASES_B12376)
    for asset in releases[0]["assets"]:
        if asset["name"] == name:
            asset["size"] = size
    return releases


def _releases_with_sizes(mapping):
    """Like _releases_with_size, for several assets at once
    ({name: size}); the digest fields are dropped, so the
    download is size-checked only, like the hand-built
    fallback URLs. NOTE: a size-only download does NOT
    count as installed when there is no model to test it
    with (the V32 verified rule — verified means size AND
    digest); use _releases_with_digests for the installs
    that must count."""
    import copy
    releases = copy.deepcopy(RELEASES_B12376)
    for asset in releases[0]["assets"]:
        if asset["name"] in mapping:
            asset["size"] = mapping[asset["name"]]
            asset.pop("digest", None)
    return releases


def _releases_with_digests(mapping):
    """Like _releases_with_sizes, but each value is
    (size, sha256_hex) for the fake payload — the digest
    is set to the payload's REAL hash, so the download's
    hash check passes and the install counts as verified
    (the V32 rule). The fixture's own digest strings are
    fake ("b2"*32) and would fail the hash check, so they
    are never kept."""
    import copy
    releases = copy.deepcopy(RELEASES_B12376)
    for asset in releases[0]["assets"]:
        if asset["name"] in mapping:
            size, digest = mapping[asset["name"]]
            asset["size"] = size
            asset["digest"] = "sha256:" + digest
    return releases


def _ok_run(cmd, **kwargs):
    """A smoke-test run fake: the binary answers --version."""
    return mock.Mock(returncode=0, stderr=b"")


def _dead_run(cmd, **kwargs):
    """A smoke-test run fake: the binary cannot start."""
    return mock.Mock(returncode=1, stderr=b"error: cannot load")


class InstallGpuTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _opener(self, payloads):
        def opener(req_or_url):
            url = (req_or_url.full_url
                   if hasattr(req_or_url, "full_url")
                   else str(req_or_url))
            for needle, payload in payloads:
                if needle in url:
                    return io.BytesIO(payload)
            raise AssertionError("unexpected URL: %s" % url)
        return opener

    def test_windows_cuda_zip_installs_into_bin_gpu(self):
        payload = _fake_zip_bytes()
        cudart_payload = _fake_cudart_zip_bytes()
        releases = _releases_with_digests({
            "llama-b12376-bin-win-cuda-12.4-x64.zip": (
                len(payload),
                hashlib.sha256(payload).hexdigest()),
            "cudart-llama-bin-win-cuda-12.4-x64.zip": (
                len(cudart_payload),
                hashlib.sha256(cudart_payload).hexdigest()),
        })
        opener = self._opener([
            ("api.github.com", json.dumps(releases).encode("utf-8")),
            ("cuda124b.zip", payload),
            ("cuda124.zip", cudart_payload),
        ])
        ok, msg = auto_install.install_gpu_runner(
            self.root, backend="cuda", is_windows=True,
            opener=opener, run=_ok_run)
        self.assertTrue(ok, msg)
        exe = self.root / "bin" / "gpu" / "llama-server.exe"
        self.assertTrue(exe.is_file())
        self.assertEqual(exe.read_bytes(), b"FAKE-EXE")
        # The server binary AND the three runtime DLLs land;
        # nothing else from either package, and the CPU bin/
        # is untouched.
        self.assertEqual(
            sorted(p.name for p in (self.root / "bin" / "gpu").iterdir()),
            ["cublas64_12.dll", "cublasLt64_12.dll",
             "cudart64_12.dll", "llama-server.exe"])
        self.assertFalse((self.root / "bin" / "llama-server").exists())
        self.assertTrue(gpu.choice_enabled(self.root))
        self.assertEqual(auto_install.find_gpu_runner(self.root),
                         str(exe))

    def test_windows_cuda_without_companion_still_installs(self):
        # A release with the server package but no cudart
        # companion: the install proceeds (the binary may still
        # run where the CUDA Toolkit is installed); the smoke
        # test is what decides.
        payload = _fake_zip_bytes()
        import copy
        releases = copy.deepcopy(RELEASES_B12376)
        releases[0]["assets"] = [
            a for a in releases[0]["assets"]
            if a["name"] == "llama-b12376-bin-win-cuda-12.4-x64.zip"]
        releases[0]["assets"][0]["size"] = len(payload)
        releases[0]["assets"][0]["digest"] = (
            "sha256:" + hashlib.sha256(payload).hexdigest())
        opener = self._opener([
            ("api.github.com", json.dumps(releases).encode("utf-8")),
            ("cuda124b.zip", payload),
        ])
        ok, msg = auto_install.install_gpu_runner(
            self.root, backend="cuda", is_windows=True,
            opener=opener, run=_ok_run)
        self.assertTrue(ok, msg)
        self.assertTrue(
            (self.root / "bin" / "gpu" / "llama-server.exe").is_file())

    def test_windows_cuda_smoke_failure_is_not_installed(self):
        # The binary downloads and extracts, but it cannot start
        # (missing DLLs, old libraries): the install does NOT
        # count, and the choice is NOT recorded — the brain must
        # never try a binary that cannot start.
        payload = _fake_zip_bytes()
        cudart_payload = _fake_cudart_zip_bytes()
        releases = _releases_with_digests({
            "llama-b12376-bin-win-cuda-12.4-x64.zip": (
                len(payload),
                hashlib.sha256(payload).hexdigest()),
            "cudart-llama-bin-win-cuda-12.4-x64.zip": (
                len(cudart_payload),
                hashlib.sha256(cudart_payload).hexdigest()),
        })
        opener = self._opener([
            ("api.github.com", json.dumps(releases).encode("utf-8")),
            ("cuda124b.zip", payload),
            ("cuda124.zip", cudart_payload),
        ])
        ok, msg = auto_install.install_gpu_runner(
            self.root, backend="cuda", is_windows=True,
            opener=opener, run=_dead_run)
        self.assertFalse(ok)
        self.assertIn("will not run on this computer", msg)
        self.assertIn("runs on the CPU", msg)
        self.assertFalse(gpu.choice_enabled(self.root))

    def test_linux_vulkan_tarball_installs_into_bin_gpu(self):
        payload = _fake_tarball_bytes()
        releases = _releases_with_digests({
            "llama-b12376-bin-ubuntu-vulkan-x64.tar.gz": (
                len(payload),
                hashlib.sha256(payload).hexdigest()),
        })
        opener = self._opener([
            ("api.github.com", json.dumps(releases).encode("utf-8")),
            ("vulkan-ubuntu.tgz", payload),
        ])
        ok, msg = auto_install.install_gpu_runner(
            self.root, backend="vulkan", is_windows=False,
            opener=opener, run=_ok_run)
        self.assertTrue(ok, msg)
        exe = self.root / "bin" / "gpu" / "llama-server"
        self.assertTrue(exe.is_file())
        self.assertTrue(bool(exe.stat().st_mode & 0o111))
        self.assertTrue(gpu.choice_enabled(self.root))

    def test_size_only_download_without_a_model_does_not_count(self):
        # The V32 verified rule: a download checked by size
        # only (no digest from the release) does NOT count as
        # installed when there is no model to test it with —
        # the plain message says the download was never
        # verified and to get the starter model first.
        payload = _fake_tarball_bytes()
        releases = _releases_with_sizes({
            "llama-b12376-bin-ubuntu-vulkan-x64.tar.gz": len(payload),
        })
        opener = self._opener([
            ("api.github.com", json.dumps(releases).encode("utf-8")),
            ("vulkan-ubuntu.tgz", payload),
        ])
        ok, msg = auto_install.install_gpu_runner(
            self.root, backend="vulkan", is_windows=False,
            opener=opener, run=_ok_run)
        self.assertFalse(ok)
        self.assertIn("never verified", msg)
        self.assertFalse(gpu.choice_enabled(self.root))

    def test_no_matching_package_fails_plainly(self):
        opener = self._opener([
            ("api.github.com", json.dumps([{"assets": []}]).encode()),
        ])
        ok, msg = auto_install.install_gpu_runner(
            self.root, backend="cuda", is_windows=True,
            opener=opener)
        self.assertFalse(ok)
        self.assertIn("No llama.cpp release", msg)
        self.assertFalse((self.root / "bin" / "gpu").exists())
        self.assertFalse(gpu.choice_enabled(self.root))

    def test_metal_needs_no_download(self):
        calls = []

        def opener(req_or_url):
            calls.append(str(req_or_url))
            raise AssertionError("must not download")

        ok, msg = auto_install.install_gpu_runner(
            self.root, backend="metal", is_windows=False,
            opener=opener)
        self.assertTrue(ok, msg)
        self.assertEqual(calls, [])
        self.assertTrue(gpu.choice_enabled(self.root))

    def test_no_card_means_no_install(self):
        ok, msg = auto_install.install_gpu_runner(
            self.root, backend=None, is_windows=False)
        # The sandbox has no card: detect_gpu says none, so
        # there is nothing to install — a plain refusal, not
        # a crash and not a download.
        self.assertFalse(ok)
        self.assertIn("No usable graphics card", msg)


# --- startup load ----------------------------------------------------

class StartupGpuTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # Same fake-brains stub as SchedulerGpuTest: the V32
        # fingerprint pin refuses the zero brains at routing
        # time, so startup would load nothing.
        self._real_check = runner.check_model_file
        self._check_patcher = mock.patch.object(
            runner, "check_model_file",
            side_effect=self._fake_check_model_file)
        self._check_patcher.start()
        self.models = make_models_dir(
            self.root, [BRAIN_8B, BRAIN_3B, BRAIN_1B])
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        (self.root / "self").mkdir(parents=True, exist_ok=True)
        (self.root / "self" / "switches.json").write_text(
            json.dumps({"master": True}), encoding="utf-8")

    def tearDown(self):
        self._check_patcher.stop()
        runner.clear_model_devices()
        self.tmp.cleanup()

    def _fake_check_model_file(self, path):
        try:
            if Path(path).is_file():
                return None
        except Exception:
            pass
        return self._real_check(path)

    def test_startup_places_models_on_the_card_when_it_fits(self):
        gpu.write_choice(self.root, True, "cuda",
                         how="test")
        seen = {}

        def loader(route):
            seen[route["file"]] = runner.model_device(
                (route.get("on_disk") or {}).get("path"))
            return {"ok": True, "detail": "loaded (test hook)"}

        with mock.patch.object(
                gpu, "detect_gpu", return_value=dict(RTX_16GB)), \
             mock.patch.object(
                gpu, "find_gpu_server",
                return_value={"path": "/fake/bin/gpu/llama-server",
                              "mode": "server", "kind": "gpu"}):
            out = model_picker.startup_load(
                self.models, base=self.root, ram_gb=64.0,
                loader=loader)
        self.assertEqual(len(out["loaded"]), 3)
        self.assertEqual(set(seen.values()), {"gpu"})

    def test_startup_without_a_card_is_cpu_as_before(self):
        loaded = []

        def loader(route):
            loaded.append(runner.model_device(
                (route.get("on_disk") or {}).get("path")))
            return {"ok": True, "detail": "loaded (test hook)"}

        out = model_picker.startup_load(
            self.models, base=self.root, ram_gb=64.0, loader=loader)
        self.assertEqual(len(out["loaded"]), 3)
        self.assertEqual(loaded, ["cpu", "cpu", "cpu"])


# --- status text + CLI -------------------------------------------------

class GpuStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_card_status(self):
        text = gpu.gpu_status_text(
            self.root, detect={"found": False, "usable": False,
                               "name": None, "vendor": None,
                               "backend": None, "vram_mb": None,
                               "vram_gb": None, "unified": False,
                               "how": "none",
                               "reason": "No graphics card."})
        self.assertIn("Graphics card: none found.", text)
        self.assertIn("runs its brains on the CPU", text)

    def test_card_not_picked_yet(self):
        text = gpu.gpu_status_text(self.root, detect=RTX_16GB)
        self.assertIn("GeForce RTX 4060", text)
        self.assertIn("VRAM: 16.00 GB", text)
        self.assertIn("not picked yet", text)
        self.assertIn("not installed", text)

    def test_card_picked_and_installed(self):
        gpu.write_choice(self.root, True, "cuda", how="test")
        (self.root / "bin" / "gpu").mkdir(parents=True)
        exe = self.root / "bin" / "gpu" / "llama-server"
        exe.write_bytes(b"x")
        exe.chmod(0o755)
        text = gpu.gpu_status_text(self.root, detect=RTX_16GB)
        self.assertIn("picked (cuda)", text)
        self.assertIn("installed", text)
        self.assertIn("run on the card", text)

    def test_status_says_so_on_battery(self):
        # A laptop on battery: the card may throttle or power
        # off — said plainly, not silently assumed fine.
        with mock.patch.object(
                gpu, "power_status",
                return_value={"on_battery": True,
                              "battery_percent": 42,
                              "how": "sysfs"}):
            text = gpu.gpu_status_text(self.root, detect=RTX_16GB)
        self.assertIn("On battery power", text)
        self.assertIn("falls back to the CPU", text)


class CliGpuTest(unittest.TestCase):
    def test_status_prints_the_card_state(self):
        import main as mainmod
        import contextlib
        buf = io.StringIO()
        args = mock.Mock()
        args.op = "status"
        with contextlib.redirect_stdout(buf):
            code = mainmod.cmd_gpu(args)
        self.assertEqual(code, 0)
        self.assertIn("Graphics card:", buf.getvalue())

    def test_install_with_no_card_is_a_plain_no(self):
        import main as mainmod
        import contextlib
        buf = io.StringIO()
        args = mock.Mock()
        args.op = "install"
        with contextlib.redirect_stdout(buf):
            code = mainmod.cmd_gpu(args)
        self.assertEqual(code, 0)
        self.assertIn("No graphics card", buf.getvalue())

    def test_chat_answers_a_graphics_card_question(self):
        import main as mainmod
        reply = mainmod._handle_command_turn(
            "what graphics card do I have", {}, {}, {}, "2026-11-14",
            {"master": True})
        self.assertIsNotNone(reply)
        self.assertIn("Graphics card:", reply)

    def test_chat_does_not_swallow_ordinary_talk(self):
        import main as mainmod
        reply = mainmod._handle_command_turn(
            "tell me about graphics in games", {}, {}, {},
            "2026-11-14", {"master": True})
        # "graphics card" is not in the turn, so the GPU branch
        # does not answer — the turn falls through to the brain.
        self.assertIsNone(reply)


if __name__ == "__main__":
    unittest.main()


class FutureCardsTest(unittest.TestCase):
    """Future cards (Bunny, Nov 16 ~19:41): new cards that
    haven't been made yet must work too. The match is on
    brand words, not model numbers, so made-up future names
    classify with the right backend — and a card from a
    brand-new line falls back to the CPU with a plain
    message, never a crash or a fake "supported"."""

    FUTURE_CUDA = (
        "NVIDIA GeForce RTX 6090", "NVIDIA GeForce RTX 7090",
        "NVIDIA H200", "NVIDIA GeForce RTX 5090 Laptop GPU",
    )
    FUTURE_VULKAN_AMD = (
        "AMD Radeon RX 9900 XTX", "AMD Radeon RX 10900",
    )
    FUTURE_VULKAN_ARC = (
        "Intel Arc C770", "Intel Arc D580",
        "Arc C770", "Arc D580", "Arc E980",
    )
    FUTURE_METAL = (
        "Apple M5 Pro", "Apple M6", "M5", "M6",
    )
    UNKNOWN_BRAND = (
        "Zeta Graphics X1000", "Quantum GPU 9000",
    )

    def test_future_nvidia_is_cuda(self):
        for name in self.FUTURE_CUDA:
            vendor, backend, usable, _why, note = gpu._decide_card(
                name, vulkan_available=True)
            self.assertTrue(usable, name)
            self.assertEqual(backend, "cuda", name)
            self.assertEqual(note, "", name)

    def test_future_amd_is_vulkan(self):
        for name in self.FUTURE_VULKAN_AMD:
            vendor, backend, usable, _why, note = gpu._decide_card(
                name, vulkan_available=True)
            self.assertTrue(usable, name)
            self.assertEqual(backend, "vulkan", name)

    def test_future_arc_is_vulkan(self):
        # Any single-letter Arc series: C (Celestial), D
        # (Druid), and whatever letter comes next — with or
        # without the "Intel" in front of the name.
        for name in self.FUTURE_VULKAN_ARC:
            vendor, backend, usable, _why, note = gpu._decide_card(
                name, vulkan_available=True)
            self.assertTrue(usable, name)
            self.assertEqual(backend, "vulkan", name)

    def test_future_apple_is_metal(self):
        for name in self.FUTURE_METAL:
            vendor, backend, usable, _why, note = gpu._decide_card(
                name, vulkan_available=True)
            self.assertTrue(usable, name)
            self.assertEqual(backend, "metal", name)

    def test_quadro_m_series_is_still_nvidia_not_apple(self):
        # The trap in the Apple M-number match: Quadro M2000 /
        # M4000 / M5000 / M6000 are four-digit NVIDIA cards and
        # must never read as Apple M-series.
        for name in ("Quadro M5000", "NVIDIA Quadro M4000",
                     "NVIDIA Quadro M2000"):
            vendor, backend, usable, _why, note = gpu._decide_card(
                name, vulkan_available=True)
            self.assertTrue(usable, name)
            self.assertEqual(vendor, "nvidia", name)
            self.assertEqual(backend, "cuda", name)

    def test_brand_new_line_is_cpu_with_a_plain_message(self):
        # Gap (1): a company renames its line entirely — a
        # brand word Wren has never seen. CPU, plain message,
        # never a crash, never a fake "supported". The message
        # records the fix: adding the new brand word is what
        # teaches Wren the card.
        for name in self.UNKNOWN_BRAND:
            vendor, backend, usable, why, note = gpu._decide_card(
                name, vulkan_available=True)
            self.assertFalse(usable, name)
            self.assertIsNone(backend, name)
            self.assertIn("not one Wren knows yet", why, name)
            self.assertIn("runs on the CPU", why, name)
            self.assertIn("adding its brand word", why, name)
            self.assertEqual(note, "", name)

    def test_spare_lookup_finds_only_the_spare_dir(self, tmp_path=None):
        # find_gpu_server(backend="vulkan") looks in
        # bin/gpu-vulkan/ only; the plain lookup never finds
        # a spare, and the spare lookup never finds the
        # primary — the two can never be mistaken for each
        # other.
        import tempfile
        from pathlib import Path
        base = Path(tmp_path) if tmp_path else Path(
            tempfile.mkdtemp())
        spare = base / "bin" / "gpu-vulkan" / "llama-server"
        spare.parent.mkdir(parents=True, exist_ok=True)
        spare.write_bytes(b"fake vulkan server")
        spare.chmod(0o755)
        found = gpu.find_gpu_server(base, backend="vulkan")
        self.assertIsNotNone(found)
        self.assertEqual(found["path"], str(spare))
        self.assertIsNone(gpu.find_gpu_server(base))
        primary = base / "bin" / "gpu" / "llama-server"
        primary.parent.mkdir(parents=True, exist_ok=True)
        primary.write_bytes(b"fake cuda server")
        primary.chmod(0o755)
        self.assertEqual(
            gpu.find_gpu_server(base)["path"], str(primary))
        self.assertEqual(
            gpu.find_gpu_server(base, backend="vulkan")["path"],
            str(spare))
