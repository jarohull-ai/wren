"""Graphics-card (GPU) support for Wren PC (Bunny, Nov 14 ~01:19 CST).

What it does, in plain words: find out whether this machine has a
graphics card Wren can run its brains on, and decide per model
whether it runs on the card or on the CPU.

The shape, and the honest limits:
- Detection never raises and never guesses. A machine with no
  graphics card — her T430 has only an Intel HD Graphics 4000
  built into the CPU — behaves exactly as today: CPU + RAM, and
  the report says so plainly. An Intel HD/UHD/Iris built into
  the CPU is NOT a usable graphics card for this: it has no
  separate memory and no CUDA/Vulkan support llama.cpp can use.
- The card is only used when THREE things are all true: a usable
  card was detected, the owner said yes to the graphics-card
  runner (the installer asks first — nothing downloads without
  the pick), and the graphics-card runner binary is actually
  installed (bin/gpu/). Any one of them missing means CPU, with
  the plain reason why.
- Old cards (Nov 16): the CUDA runner Wren downloads is the
  llama.cpp CUDA 12 build, which needs compute capability 5.0
  or newer (Maxwell is the floor; CUDA 13 drops Maxwell, which
  is why the picker prefers CUDA 12). A card older than that
  (Kepler, Fermi, anything older — GTX 600/700 except the 750,
  Quadro K, Tesla K, and friends) cannot load the CUDA runner
  at all, so it is never offered CUDA: it runs Vulkan where
  the card has a Vulkan driver, and the CPU with a plain
  reason where it does not. A pre-GCN AMD card (Radeon HD
  6000 and older) has no Vulkan driver at all, ever, so it is
  CPU with a plain reason. A Vulkan card (AMD, Intel Arc, or
  a downgraded old NVIDIA) with no Vulkan driver on this
  machine is CPU with a plain reason too. The decision lives
  in one place (_decide_card, via apply_card_age), so the
  installer and the brain cannot disagree — and the runner
  never gets a binary it cannot load. Which cards genuinely
  cannot work at all: any card too old for CUDA 12 with no
  Vulkan driver on the machine, and any pre-GCN AMD card.
  That is said plainly, never faked.
- VRAM is a gate, like RAM: a model only goes on the card when
  its estimated size fits the measured VRAM with 1 GB headroom
  kept free for the display and the system. When the VRAM cannot
  be measured (an AMD card on Windows reports it through a
  32-bit counter that caps out), the model stays on the CPU and
  the reason says so — unknown is never treated as "probably
  fits", the same rule the RAM gate already uses.
- Unified-memory cards (Apple Silicon) have no separate VRAM
  figure: the card shares the machine's RAM, so the RAM gate
  already governs, and the VRAM gate is skipped — said plainly
  when it happens.
- The graphics-card runner is a separate llama-server binary
  (bin/gpu/), built with GPU support. The CPU binary stays in
  bin/ and stays the default: on a machine with no card, or
  when the owner never picked the card, nothing changes at all.
  The runner starts the card binary with no -ngl flag at all
  (V33: llama.cpp auto-fits the layers to the card — forcing
  -ngl 999 failed a model on a small card that would have run
  split), and the CPU binary likewise, so the CPU command
  line is byte-for-byte what it always was.
- The release packages are the real llama.cpp ones, verified
  against the release list on 2026-11-14 (build b12376) and
  re-verified live on the b12448 nightly: Windows CUDA is TWO
  files, not one — the server ZIP (~320 MB, the binary, no
  runtime DLLs) plus the `cudart-` companion ZIP (~391 MB,
  the three CUDA runtime DLLs only) — a machine with only
  the NVIDIA driver has no cudart runtime, so the server
  binary cannot start without its companion. CUDA 12.4 is
  preferred (it works with older drivers). Windows Vulkan is
  a ~40 MB ZIP, Linux CUDA/Vulkan are tarballs (CUDA again
  two files). macOS needs no separate package: the macOS
  build already uses Metal.
- This module never raises, never touches the network itself
  (the download lives in tools/auto_install.py), and writes
  only one file: self/gpu.json, the owner's graphics-card
  choice — install state, NOT a switch. There is no new
  switch: the card is used when the owner picked it and the
  machine can run it, otherwise the CPU runs, decided by the
  scheduler per model.

Live proof is device-gated: the sandbox has no graphics card,
so what is proven here is the no-card path (detection says
none, everything runs on the CPU exactly as before) and the
card paths with mocked hardware. A real card running a real
model needs a machine with a real graphics card.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# VRAM kept free on the card for the display and the system,
# on top of the models placed there. A model only goes on the
# card when its estimated size plus this headroom fits.
VRAM_HEADROOM_GB = 1.0

GPU_FILE = "gpu.json"
GPU_DIR_NAME = "gpu"
# The Vulkan backup runner lives apart from the primary
# graphics-card runner, so the two never overwrite each
# other: bin/gpu/ holds the picked backend, bin/gpu-vulkan/
# holds the Vulkan spare (a CUDA card's fallback when the
# CUDA build cannot load a future card — tools/runner.py
# tries it before falling back to the CPU).
GPU_SPARE_DIR_NAME = "gpu-vulkan"

# The graphics-card runner binary names, same as the CPU ones.
GPU_BINARIES = ("llama-server", "llama-server.exe", "llama", "llama.exe")

# Backends llama.cpp ships, and what they need.
BACKENDS = ("cuda", "vulkan", "metal")

# Names that are built into the CPU, not a separate graphics
# card. llama.cpp cannot run brains on these.
_INTEGRATED_PATTERNS = (
    "hd graphics", "uhd graphics", "iris", "iris xe", "iris plus",
    "intel(r) hd", "intel hd",
)

# Discrete-card name words, per vendor.
_NVIDIA_WORDS = ("geforce", "quadro", "rtx", "gtx", "tesla", "nvidia")
_AMD_WORDS = ("radeon", "rx ", "rx-", "vega", "navi", "amd radeon",
               "firepro")
_ARC_WORDS = ("arc a", "arc b", "intel arc")

# The CUDA runner Wren downloads is the llama.cpp CUDA 12
# release build. llama.cpp ships PTX for compute capability
# 5.0 and newer in those builds (Maxwell is the floor;
# CUDA 13 drops Maxwell, which is why the release picker
# prefers CUDA 12). A card older than that cannot load the
# CUDA runner at all — it is not a slower CUDA card, it is
# a card the runner refuses. Those cards fall back to
# Vulkan where the card has a Vulkan driver, and to the CPU
# otherwise. (Verified against llama.cpp's own build list
# and the CUDA 12 floor, Nov 16.)
CUDA_MIN_CC = (5, 0)

# NVIDIA names too old for the CUDA 12 runner (compute
# capability below 5.0): Fermi (GTX/GT 400/500, Quadro
# without a letter, Tesla C/M2000, NVS 300/400, GeForce
# 200/300) and Kepler (GTX/GT 600/700 except the GTX 750 /
# 750 Ti, Quadro K, Tesla K, NVS 510/810, GRID K, the
# original Titan). Maxwell (GTX 750/750 Ti, GTX 900, Quadro
# M, Tesla M40/M60, GRID M) and everything newer run CUDA.
# Unknown names keep CUDA — the compute-capability probe
# (nvidia-smi) is the primary source, and this table is
# only the fallback for when it cannot be read.
_CUDA_TOO_OLD_RES = (
    re.compile(r"\bgtx [45]\d\d\b"),
    re.compile(r"\bgt [234567]\d\d\b"),
    re.compile(r"\bgeforce [234]\d\d\b"),
    re.compile(r"\bgeforce gtx 2\d\d\b"),
    re.compile(r"\bgtx [67]\d\d\b"),
    re.compile(r"\bgtx 8[6-9]0m\b"),
    re.compile(r"\bgtx 920m\b"),  # 920M is Kepler (CC 3.5); the 930M is
    # Maxwell GM108S (CC 5.0) and CAN run the CUDA 12 runner, so it is
    # NOT in this list (verified: TechPowerUp, notebookcheck, Nov 2026).
    re.compile(r"\bquadro fx\b"),
    re.compile(r"\bquadro (2000|4000|5000|6000|600)(?![0-9])"),
    re.compile(r"\bquadro k"),
    re.compile(r"\btesla k"),
    re.compile(r"\btesla c"),
    re.compile(r"\btesla m2"),
    re.compile(r"\btesla s"),
    re.compile(r"\bnvs\b"),
    re.compile(r"\bgrid k"),
    re.compile(r"\bgtx titan( black| z)?\b"),
)

# NVIDIA names that look old to the table above but are
# Maxwell or newer (compute capability 5.0+): the GTX 750
# / 750 Ti, and the Maxwell-and-newer Titans. Checked
# before the too-old table.
_CUDA_OK_RES = (
    re.compile(r"\bgtx 750(\s|ti|$)"),
    re.compile(r"\btitan (x|xp|v|rtx)\b"),
)

# AMD names too old for any Vulkan driver: before GCN there
# was TeraScale, and no Vulkan driver was ever made for it.
# Radeon HD 6000 and older, Radeon X/9000, FirePro V-series
# and early numbered FirePro. GCN and newer (HD 7000, R9,
# RX, FirePro W, Radeon Pro) run Vulkan. A rebadged OEM
# card (HD 7450 and friends are TeraScale under a 7000
# name) is caught by the Vulkan-driver probe instead — no
# driver exists for it, so it lands on the CPU too.
_AMD_TOO_OLD_RES = (
    re.compile(r"\bradeon hd [23456]"),
    re.compile(r"\bradeon x\d"),
    re.compile(r"\bradeon 9\d\d\d\b"),
    re.compile(r"\bfirepro v"),
    re.compile(r"\bfirepro [12]\d\d\d\b"),
)


def _default_run(argv, timeout=10):
    """Run one probe command, capturing text. Never raises —
    a failure reads as an empty result, never a crash."""
    try:
        return subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout)
    except Exception:
        class _Empty:
            returncode = 1
            stdout = ""
            stderr = ""
        return _Empty()


def _classify_name(name):
    """What a graphics-controller name means: (vendor, backend,
    usable, why). Never raises. Names are matched case-insensitively.

    - NVIDIA GeForce/Quadro/RTX/GTX/Tesla -> CUDA, usable.
    - AMD Radeon/RX/Vega/Navi/FirePro -> Vulkan, usable.
    - Intel Arc (a real separate card) -> Vulkan, usable.
    - Intel HD/UHD/Iris (built into the CPU) -> NOT usable.
    - Apple M-series -> Metal, usable, unified memory.
    - Anything else -> not usable, said plainly. A card from a
      brand-new line is fixed by adding its brand word to the
      lists below (_NVIDIA_WORDS / _AMD_WORDS / _ARC_WORDS, or
      the Apple M-number below) — that, and nothing else, is
      the fix when a new line appears; the plain message says
      the card is not known yet, never that it is broken."""
    try:
        low = (name or "").lower()
        if not low.strip():
            return None, None, False, "no graphics-card name was found."
        # Single digit only: Quadro M2000/M4000/M5000/M6000 are
        # four-digit and must NOT match here — they are NVIDIA
        # cards, caught below. Real Apple names carry "Apple"
        # anyway; the number is the fallback for a bare "M5".
        if "apple" in low or re.search(r"\bm[1-9]\b", low):
            return "apple", "metal", True, ""
        if any(w in low for w in _NVIDIA_WORDS):
            return "nvidia", "cuda", True, ""
        if any(w in low for w in _AMD_WORDS):
            return "amd", "vulkan", True, ""
        # Any single-letter Arc series: A (Alchemist), B
        # (Battlemage), C (Celestial), D (Druid), and whatever
        # letter comes next — the series letter is the only part
        # that changes, so no list update is needed per card.
        # No trailing boundary: the letter is followed by the
        # model digits ("Arc C770"), and a boundary there
        # would never match.
        if (any(w in low for w in _ARC_WORDS)
                or re.search(r"\barc [a-z]", low)):
            return "intel", "vulkan", True, ""
        if any(w in low for w in _INTEGRATED_PATTERNS):
            return ("intel", None, False,
                    "that is built into the CPU, not a separate "
                    "graphics card, so Wren runs on the CPU here, "
                    "exactly as before.")
        return None, None, False, ("that graphics card (%s) is not "
                                   "one Wren knows yet — Wren runs "
                                   "on the CPU here. A brand-new "
                                   "line of cards is fixed by "
                                   "adding its brand word to "
                                   "Wren's graphics-card list."
                                   % name)
    except Exception:
        return None, None, False, "the graphics card could not be read."


def _cuda_too_old_by_name(name):
    """True when an NVIDIA card's name says it is older
    than the CUDA 12 runner can load (compute capability
    below 5.0): Fermi, Kepler, and anything older. The
    known-OK exceptions (GTX 750/750 Ti, Maxwell-and-newer
    Titans) are checked first. Never raises."""
    try:
        low = (name or "").lower()
        if any(rx.search(low) for rx in _CUDA_OK_RES):
            return False
        return any(rx.search(low) for rx in _CUDA_TOO_OLD_RES)
    except Exception:
        return False


def _amd_too_old_by_name(name):
    """True when an AMD card's name says it is pre-GCN
    (TeraScale): no Vulkan driver was ever made for it.
    Never raises."""
    try:
        low = (name or "").lower()
        return any(rx.search(low) for rx in _AMD_TOO_OLD_RES)
    except Exception:
        return False


def _parse_compute_cap(text):
    """'8.6' -> (8, 6). None when it cannot be read. Never
    raises."""
    try:
        first = (text or "").strip().splitlines()
        if not first:
            return None
        val = float(first[0].strip())
        return (int(val), round((val - int(val)) * 10))
    except Exception:
        return None


def _nvidia_smi_compute_cap(run):
    """The card's compute capability from nvidia-smi, as
    (major, minor) — '8.6' -> (8, 6). None when nvidia-smi
    is not there, or the driver is too old for the query
    (it arrived after the Fermi-era drivers). A separate
    call from the name/VRAM query, so a driver without the
    query still gives a name and VRAM. Never raises."""
    try:
        out = run(["nvidia-smi", "--query-gpu=compute_cap",
                   "--format=csv,noheader"], timeout=10)
        if getattr(out, "returncode", 1) != 0:
            return None
        return _parse_compute_cap(getattr(out, "stdout", ""))
    except Exception:
        return None


def has_vulkan_driver(platform_name=None):
    """True when a Vulkan driver (the loader the Vulkan
    runner needs to start) is present on this machine.
    Windows: vulkan-1.dll findable, or vulkaninfo on PATH.
    Linux: the Vulkan loader library, an ICD manifest, or
    vulkaninfo on PATH. macOS: False — this project ships
    no Vulkan runner package for macOS (Metal is the path
    there). Never raises."""
    try:
        plat = (platform_name if platform_name is not None
                else sys.platform)
        if plat == "darwin":
            return False
        import ctypes.util
        import shutil
        if plat == "win32" or os.name == "nt":
            if ctypes.util.find_library("vulkan-1"):
                return True
            if shutil.which("vulkaninfo"):
                return True
            sys32 = (Path(os.environ.get(
                "SystemRoot", r"C:\Windows"))
                / "System32" / "vulkan-1.dll")
            return sys32.is_file()
        if ctypes.util.find_library("vulkan"):
            return True
        if shutil.which("vulkaninfo"):
            return True
        for d in ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d",
                  "/usr/local/share/vulkan/icd.d"):
            try:
                if list(Path(d).glob("*.json")):
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return False


def _decide_card(name, compute_cap=None, vulkan_available=None,
                 platform_name=None):
    """The backend decision for one card name: (vendor,
    backend, usable, why, note). _classify_name first, then
    the age rules — this is the ONE place the decision
    lives, so the installer and the brain cannot disagree:
    - An NVIDIA card too old for the CUDA 12 runner
      (compute capability below 5.0 — probed, or the name
      table when it cannot be probed) runs Vulkan where a
      Vulkan driver exists, and the CPU with a plain reason
      where it does not.
    - A pre-GCN AMD card has no Vulkan driver at all, ever.
    - A Vulkan card (AMD, Intel Arc, or a downgraded old
      NVIDIA) with no Vulkan driver on this machine is CPU
      with a plain reason.
    ``vulkan_available`` overrides the machine probe (a
    test hook); None probes the machine. Never raises."""
    try:
        vendor, backend, usable, why = _classify_name(name)
        if not usable:
            return vendor, backend, False, why, ""
        if vendor == "apple":
            return vendor, backend, True, "", ""
        if vendor == "nvidia" and backend == "cuda":
            too_old = False
            if compute_cap is not None:
                try:
                    too_old = tuple(compute_cap) < CUDA_MIN_CC
                except Exception:
                    too_old = _cuda_too_old_by_name(name)
            else:
                too_old = _cuda_too_old_by_name(name)
            if not too_old:
                return vendor, "cuda", True, "", ""
            if vulkan_available is None:
                vulkan_available = has_vulkan_driver(platform_name)
            if vulkan_available:
                return (vendor, "vulkan", True, "",
                        "This card (%s) is too old for the modern "
                        "CUDA runner — it needs compute capability "
                        "5.0 or newer — so Wren runs it on Vulkan "
                        "instead, which this card can do." % name)
            return (vendor, None, False,
                    "This card (%s) is too old for the modern "
                    "CUDA runner — it needs compute capability "
                    "5.0 or newer — and no Vulkan driver was "
                    "found on this machine, so Wren runs on the "
                    "CPU." % name, "")
        if backend == "vulkan":
            if vendor == "amd" and _amd_too_old_by_name(name):
                return (vendor, None, False,
                        "This card (%s) is too old for a graphics "
                        "driver Wren can use — no Vulkan driver "
                        "was ever made for it — so Wren runs on "
                        "the CPU." % name, "")
            if vulkan_available is None:
                vulkan_available = has_vulkan_driver(platform_name)
            if vulkan_available:
                return vendor, "vulkan", True, "", ""
            return (vendor, None, False,
                    "This card (%s) needs a Vulkan driver to run "
                    "brains on it, and none was found on this "
                    "machine — install the card's driver (or the "
                    "Vulkan runtime) and try again. Until then "
                    "Wren runs on the CPU." % name, "")
        return vendor, backend, usable, why, ""
    except Exception:
        return None, None, False, \
            "the graphics card could not be read.", ""


def apply_card_age(info, vulkan_available=None, platform_name=None):
    """The same card-age decision, applied to a detection
    dict — for callers that already have one (the installer
    step's probe, place_models' gpu_info). Idempotent: a
    dict detect_gpu already decided comes back unchanged.
    A dict with found False comes back as-is. The
    ``vulkan_available`` override is read from the dict
    itself first ("vulkan_available"), then the argument.
    Never raises."""
    try:
        if not isinstance(info, dict) or not info.get("found"):
            return info
        name = info.get("name")
        cc = info.get("compute_cap")
        if cc is not None:
            try:
                cc = tuple(cc)
            except Exception:
                cc = None
        va = vulkan_available
        if va is None:
            va = info.get("vulkan_available")
        vendor, backend, usable, why, note = _decide_card(
            name, compute_cap=cc, vulkan_available=va,
            platform_name=platform_name)
        if not usable:
            return _no_gpu(why)
        out = dict(info)
        out["vendor"] = vendor
        out["backend"] = backend
        out["note"] = note
        return out
    except Exception:
        return info


def _no_gpu(reason):
    """The no-card result shape. Never raises."""
    return {"found": False, "usable": False, "name": None,
            "vendor": None, "backend": None, "vram_mb": None,
            "vram_gb": None, "compute_cap": None,
            "unified": False,
            "how": "no graphics card found", "reason": reason,
            "note": ""}


def _parse_nvidia_smi(text):
    """One nvidia-smi CSV line: 'GeForce RTX 4060, 8188 MiB'.
    Returns (name, vram_mb) or (None, None). Never raises."""
    try:
        line = (text or "").strip().splitlines()
        if not line:
            return None, None
        first = line[0].strip()
        if "," not in first:
            return None, None
        name, mem = first.rsplit(",", 1)
        name = name.strip()
        mem = mem.strip().lower().replace("mib", "").strip()
        return name, int(float(mem))
    except Exception:
        return None, None


def _nvidia_smi(run, vulkan_available=None, platform_name=None):
    """The NVIDIA probe: nvidia-smi, exact name + VRAM +
    compute capability. Returns a detection dict, or None
    when nvidia-smi is not there. The card-age decision
    (_decide_card) is applied here, so an old card comes
    back as Vulkan (or not usable) rather than CUDA.
    Never raises."""
    try:
        out = run(["nvidia-smi", "--query-gpu=name,memory.total",
                   "--format=csv,noheader"], timeout=10)
        if getattr(out, "returncode", 1) != 0:
            return None
        name, vram_mb = _parse_nvidia_smi(getattr(out, "stdout", ""))
        if not name:
            return None
        cc = _nvidia_smi_compute_cap(run)
        vendor, backend, usable, why, note = _decide_card(
            name, compute_cap=cc, vulkan_available=vulkan_available,
            platform_name=platform_name)
        if not usable:
            return _no_gpu(why)
        return {"found": True, "usable": True, "name": name,
                "vendor": vendor, "backend": backend,
                "vram_mb": vram_mb,
                "vram_gb": (round(vram_mb / 1024.0, 2)
                            if vram_mb is not None else None),
                "compute_cap": (list(cc) if cc is not None else None),
                "unified": False, "how": "nvidia-smi",
                "reason": "", "note": note}
    except Exception:
        return None


def _wmic_controllers(run):
    """Windows display controllers via wmic: [(name, vram_mb)].
    AdapterRAM is a 32-bit counter on older drivers — on cards
    with more than 4 GB it caps out at 4294967295, so that
    exact value (or zero) reads as VRAM unknown, never as a
    real number; a larger value is a real 64-bit report.
    Returns [] when wmic is not there. Never raises."""
    try:
        out = run(["wmic", "path", "win32_VideoController",
                   "get", "Name,AdapterRAM", "/value"], timeout=10)
        if getattr(out, "returncode", 1) != 0:
            return []
        found = []
        name = None
        for line in (getattr(out, "stdout", "") or "").splitlines():
            line = line.strip()
            if not line:
                continue
            if line.lower().startswith("name="):
                name = line.split("=", 1)[1].strip()
            elif line.lower().startswith("adapterram="):
                raw = line.split("=", 1)[1].strip()
                vram_mb = None
                try:
                    val = int(raw)
                    # Exactly 0xFFFFFFFF is the 32-bit cap (a card
                    # with more than 4 GB) and 0 means "unknown",
                    # not a real size. A value above the cap is a
                    # real 64-bit report (e.g. 8589934592 = 8 GB)
                    # — a wrapped 32-bit counter could never be
                    # that large.
                    if 0 < val and val != 0xFFFFFFFF:
                        vram_mb = val // (1024 * 1024)
                except Exception:
                    vram_mb = None
                if name:
                    found.append((name, vram_mb))
                name = None
        return found
    except Exception:
        return []


def _powershell_controllers(run):
    """Windows fallback when wmic is gone (newer Windows
    removed it): controller names only, no VRAM, via
    PowerShell. Returns [name, ...]. Never raises."""
    try:
        out = run(["powershell", "-NoProfile", "-Command",
                   "Get-CimInstance Win32_VideoController | "
                   "Select-Object -ExpandProperty Name"],
                  timeout=15)
        if getattr(out, "returncode", 1) != 0:
            return []
        return [ln.strip() for ln in
                (getattr(out, "stdout", "") or "").splitlines()
                if ln.strip()]
    except Exception:
        return []


def _lspci_controllers(run):
    """Linux display controllers via lspci: [name, ...].
    Returns [] when lspci is not there. Never raises."""
    try:
        out = run(["lspci", "-nn"], timeout=10)
        if getattr(out, "returncode", 1) != 0:
            return []
        names = []
        for line in (getattr(out, "stdout", "") or "").splitlines():
            low = line.lower()
            if "vga" not in low and "display" not in low \
                    and "3d controller" not in low:
                continue
            # "01:00.0 VGA compatible controller [0300]: NVIDIA
            # Corporation GA106 [GeForce RTX 3060] [10de:2503]"
            # — the bracketed model name is the card.
            brackets = re.findall(r"\[([^\]]+)\]", line)
            model = None
            for b in brackets:
                if re.match(r"^[0-9a-f]{4}:[0-9a-f]{4}$", b):
                    continue
                if b in ("0300", "0302"):
                    continue
                model = b
            if not model:
                # Fall back to the text after the second colon.
                parts = line.split(":", 2)
                model = parts[2].strip() if len(parts) > 2 else line
            names.append(model.strip())
        return names
    except Exception:
        return []


def _linux_vram_mb(run):
    """VRAM from the Linux DRM sysfs files (AMD cards):
    /sys/class/drm/card*/device/mem_info_vram_total, in bytes.
    Returns MB, or None. Never raises."""
    try:
        base = Path("/sys/class/drm")
        if not base.is_dir():
            return None
        for card in sorted(base.glob("card*")):
            f = card / "device" / "mem_info_vram_total"
            try:
                val = int(f.read_text(encoding="utf-8").strip())
                if val > 0:
                    return val // (1024 * 1024)
            except Exception:
                continue
        return None
    except Exception:
        return None


def _linux_has_nvidia_device():
    """True when /dev/nvidia* exists (an NVIDIA card is
    present, even without nvidia-smi). Never raises."""
    try:
        return any(Path("/dev").glob("nvidia*"))
    except Exception:
        return False


def _system_profiler_cards(run):
    """macOS display cards via system_profiler: [(name, vram_mb)].
    VRAM is reported as e.g. 'VRAM (Total): 8 GB' for a
    separate card; Apple Silicon reports 'VRAM (Total): 16 GB'
    too, but it is unified memory, not separate VRAM — the
    caller marks Apple cards unified. Returns [] when the
    profiler is not there. Never raises."""
    try:
        out = run(["system_profiler", "SPDisplaysDataType"],
                  timeout=15)
        if getattr(out, "returncode", 1) != 0:
            return []
        cards = []
        name = None
        vram_mb = None
        for line in (getattr(out, "stdout", "") or "").splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("chipset model:"):
                if name:
                    cards.append((name, vram_mb))
                name = stripped.split(":", 1)[1].strip()
                vram_mb = None
            elif stripped.lower().startswith("vram (total):"):
                raw = stripped.split(":", 1)[1].strip().lower()
                try:
                    num = float(re.sub(r"[^0-9.]", "", raw))
                    if "gb" in raw:
                        vram_mb = int(num * 1024)
                    elif "mb" in raw:
                        vram_mb = int(num)
                except Exception:
                    vram_mb = None
        if name:
            cards.append((name, vram_mb))
        return cards
    except Exception:
        return []


def _read_sysfs_power(sysfs_base):
    """Linux battery state from /sys/class/power_supply:
    (on_battery, battery_percent), either None when unknown.
    AC*/ADP* online == "1" means plugged in; BAT* status ==
    "Discharging" means on battery; BAT* capacity is the
    percent. Never raises."""
    try:
        base = Path(sysfs_base)
        if not base.is_dir():
            return None, None
        ac_online = None
        for ac in sorted(base.glob("AC*")) + sorted(base.glob("ADP*")):
            try:
                val = (ac / "online").read_text(
                    encoding="utf-8").strip()
                ac_online = (val == "1")
                break
            except Exception:
                continue
        pct = None
        discharging = None
        for bat in sorted(base.glob("BAT*")):
            try:
                pct = int((bat / "capacity").read_text(
                    encoding="utf-8").strip())
            except Exception:
                pct = None
            try:
                discharging = ((bat / "status").read_text(
                    encoding="utf-8").strip().lower()
                    == "discharging")
            except Exception:
                discharging = None
            break
        if ac_online is False or discharging is True:
            return True, pct
        if ac_online is True or discharging is False:
            return False, pct
        return None, pct
    except Exception:
        return None, None


def _win_power_status():
    """Windows battery state via GetSystemPowerStatus:
    (on_battery, battery_percent), either None when unknown.
    Never raises."""
    try:
        import ctypes

        class _PS(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_byte),
                        ("BatteryFlag", ctypes.c_byte),
                        ("BatteryLifePercent", ctypes.c_byte),
                        ("Reserved1", ctypes.c_byte),
                        ("BatteryLifeTime", ctypes.c_uint32),
                        ("BatteryFullLifeTime", ctypes.c_uint32)]
        ps = _PS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(
                ctypes.byref(ps)):
            return None, None
        if ps.ACLineStatus == 255:
            return None, None
        pct = (None if ps.BatteryLifePercent == 255
               else int(ps.BatteryLifePercent))
        return (ps.ACLineStatus == 0), pct
    except Exception:
        return None, None


def power_status(run=None, sysfs_base=None, platform_name=None):
    """Whether this machine is on battery power, in plain
    terms: {"on_battery": True|False|None, "battery_percent":
    int|None, "how": str}. Linux reads /sys/class/power_supply
    (AC online + battery status/capacity); Windows reads
    GetSystemPowerStatus; macOS reads `pmset -g batt`. None
    means unknown — a desktop, or the state could not be
    read — never a guess. ``run`` is a test hook for the
    macOS call; ``sysfs_base`` overrides the Linux power
    directory for tests. Never raises."""
    try:
        plat = (platform_name if platform_name is not None
                else sys.platform)
        if plat == "win32" or os.name == "nt":
            on_batt, pct = _win_power_status()
            return {"on_battery": on_batt, "battery_percent": pct,
                    "how": "windows"}
        if plat == "darwin":
            run = run or _default_run
            out = run(["pmset", "-g", "batt"], timeout=10)
            text = getattr(out, "stdout", "") or ""
            if getattr(out, "returncode", 1) != 0 or not text.strip():
                return {"on_battery": None, "battery_percent": None,
                        "how": "pmset (unreadable)"}
            low = text.lower()
            if "battery power" in low:
                on_batt = True
            elif "ac power" in low:
                on_batt = False
            else:
                on_batt = None
            m = re.search(r"(\d+)%", text)
            pct = int(m.group(1)) if m else None
            return {"on_battery": on_batt, "battery_percent": pct,
                    "how": "pmset"}
        on_batt, pct = _read_sysfs_power(
            sysfs_base or "/sys/class/power_supply")
        return {"on_battery": on_batt, "battery_percent": pct,
                "how": "sysfs"}
    except Exception:
        return {"on_battery": None, "battery_percent": None,
                "how": "unknown"}


def detect_gpu(run=None, platform_name=None, vulkan_available=None):
    """Detect a usable graphics card on this machine.

    Returns {"found", "usable", "name", "vendor", "backend",
    "vram_mb", "vram_gb", "unified", "how", "reason", "note",
    "compute_cap"}. "found" is True only for a card Wren can
    actually run brains on (NVIDIA -> CUDA, AMD/Intel Arc ->
    Vulkan, Apple Silicon -> Metal). Anything else — no card
    at all, only an Intel HD/UHD built into the CPU, a card
    too old for the CUDA 12 runner with no Vulkan driver, a
    pre-GCN AMD card, or a Vulkan card with no Vulkan driver
    on this machine — is found False, with the reason in
    plain words. VRAM is None when it could not be measured;
    unified is True for Apple Silicon (shared memory, no
    separate VRAM figure). "note" carries the plain
    explanation when an old NVIDIA card was downgraded to
    Vulkan ("" otherwise); "compute_cap" is the probed
    compute capability as [major, minor], or None.
    ``run`` is a test hook (a subprocess.run-like callable);
    ``platform_name`` overrides sys.platform for tests;
    ``vulkan_available`` overrides the Vulkan-driver probe
    for tests (None probes the machine). Never raises."""
    try:
        run = run or _default_run
        plat = (platform_name if platform_name is not None
                else sys.platform)
        # NVIDIA first, on every system: nvidia-smi gives the
        # exact name and VRAM, no guessing. A usable card comes
        # back at once — but an UNUSABLE NVIDIA card must not
        # shadow a second discrete card (B2): its reason is kept
        # as the fallback and the other probes still run.
        smi = _nvidia_smi(run, vulkan_available=vulkan_available,
                           platform_name=plat)
        if smi and smi.get("found"):
            return smi
        nvidia_dead = smi.get("reason") if smi else None
        if plat == "win32" or os.name == "nt":
            dead_reason = nvidia_dead
            dead_is_intel = False
            for name, vram_mb in _wmic_controllers(run):
                vendor, backend, usable, why, note = _decide_card(
                    name, vulkan_available=vulkan_available,
                    platform_name=plat)
                if usable:
                    return {"found": True, "usable": True,
                            "name": name, "vendor": vendor,
                            "backend": backend, "vram_mb": vram_mb,
                            "vram_gb": (round(vram_mb / 1024.0, 2)
                                        if vram_mb is not None
                                        else None),
                            "compute_cap": None,
                            "unified": False, "how": "wmic",
                            "reason": "", "note": note}
                # A discrete card's reason is preferred over an
                # integrated card's (B3): the message should name
                # the card that could have worked, not the Intel
                # chip that never could.
                if vendor == "intel":
                    if dead_reason is None:
                        dead_reason = ("Only an %s was found — %s"
                                       % (name, why))
                        dead_is_intel = True
                elif dead_reason is None or dead_is_intel:
                    dead_reason = why
                    dead_is_intel = False
            for name in _powershell_controllers(run):
                vendor, backend, usable, why, note = _decide_card(
                    name, vulkan_available=vulkan_available,
                    platform_name=plat)
                if usable:
                    return {"found": True, "usable": True,
                            "name": name, "vendor": vendor,
                            "backend": backend, "vram_mb": None,
                            "vram_gb": None, "compute_cap": None,
                            "unified": False,
                            "how": "powershell",
                            "reason": "", "note": note}
                if vendor == "intel":
                    if dead_reason is None:
                        dead_reason = ("Only an %s was found — %s"
                                       % (name, why))
                        dead_is_intel = True
                elif dead_reason is None or dead_is_intel:
                    dead_reason = why
                    dead_is_intel = False
            if dead_reason:
                return _no_gpu(dead_reason)
            return _no_gpu("No graphics card was found on this "
                           "machine — Wren runs on the CPU, "
                           "exactly as before.")
        if plat == "darwin":
            dead_reason = nvidia_dead
            dead_is_intel = False
            for name, vram_mb in _system_profiler_cards(run):
                vendor, backend, usable, why, note = _decide_card(
                    name, vulkan_available=vulkan_available,
                    platform_name=plat)
                if usable:
                    unified = (vendor == "apple")
                    return {"found": True, "usable": True,
                            "name": name, "vendor": vendor,
                            "backend": backend,
                            "vram_mb": None if unified else vram_mb,
                            "vram_gb": (None if unified else
                                        (round(vram_mb / 1024.0, 2)
                                         if vram_mb is not None
                                         else None)),
                            "compute_cap": None,
                            "unified": unified,
                            "how": "system_profiler",
                            "reason": "", "note": note}
                if vendor == "intel":
                    if dead_reason is None:
                        dead_reason = ("Only an %s was found — %s"
                                       % (name, why))
                        dead_is_intel = True
                elif dead_reason is None or dead_is_intel:
                    dead_reason = why
                    dead_is_intel = False
            if dead_reason:
                return _no_gpu(dead_reason)
            return _no_gpu("No graphics card was found on this "
                           "machine — Wren runs on the CPU, "
                           "exactly as before.")
        # Linux (and anything else): lspci names, sysfs VRAM.
        names = _lspci_controllers(run)
        vram_mb = _linux_vram_mb(run)
        dead_reason = nvidia_dead
        dead_is_intel = False
        saw_nvidia_name = False
        for name in names:
            vendor, backend, usable, why, note = _decide_card(
                name, vulkan_available=vulkan_available,
                platform_name=plat)
            if vendor == "nvidia":
                saw_nvidia_name = True
            if usable:
                return {"found": True, "usable": True,
                        "name": name, "vendor": vendor,
                        "backend": backend, "vram_mb": vram_mb,
                        "vram_gb": (round(vram_mb / 1024.0, 2)
                                    if vram_mb is not None
                                    else None),
                        "compute_cap": None,
                        "unified": False, "how": "lspci",
                        "reason": "", "note": note}
            if vendor == "intel":
                if dead_reason is None:
                    dead_reason = ("Only an %s was found — %s"
                                   % (name, why))
                    dead_is_intel = True
            elif dead_reason is None or dead_is_intel:
                dead_reason = why
                dead_is_intel = False
        # The /dev/nvidia* fallback only fires when no NVIDIA
        # card was named at all (B2b): when lspci (or
        # nvidia-smi) already named one and the age decision
        # refused it, that refusal stands — the fallback must
        # never resurrect a card the decision already ruled out.
        # The card is unnamed here, so its age could not be
        # checked; the note says so, and the VRAM gate still
        # keeps models on the CPU until VRAM is measurable.
        if not saw_nvidia_name and nvidia_dead is None \
                and _linux_has_nvidia_device():
            return {"found": True, "usable": True,
                    "name": "NVIDIA graphics card",
                    "vendor": "nvidia", "backend": "cuda",
                    "vram_mb": None, "vram_gb": None,
                    "compute_cap": None,
                    "unified": False, "how": "/dev/nvidia*",
                    "reason": "",
                    "note": "The card could not be named on this "
                            "machine, so its age could not be "
                            "checked — if the CUDA runner will not "
                            "load it, Wren falls back to the CPU."}
        if dead_reason:
            return _no_gpu(dead_reason)
        return _no_gpu("No graphics card was found on this "
                       "machine — Wren runs on the CPU, exactly "
                       "as before.")
    except Exception:
        return _no_gpu("The graphics card could not be checked — "
                       "Wren runs on the CPU, exactly as before.")


def gpu_server_candidates(base=None, backend=None, is_windows=None):
    """Where the graphics-card runner binary lives, in order:
    env var, then bin/gpu/. Mirrors tools/runner.py
    find_server, for the GPU build. backend="vulkan" looks
    in bin/gpu-vulkan/ instead — the Vulkan spare, never the
    env var (the env var names the primary runner, and
    mistaking it for the spare would retry the same binary
    that just failed). ``is_windows`` is injectable for tests
    (defaults to os.name == "nt"); do not monkeypatch os.name
    instead — pathlib dispatches on it and breaks. Never raises."""
    try:
        out = []
        # Same order rule as the CPU lookup (tools/runner.py
        # find_server, tools/auto_install.py runner_candidates):
        # on Windows the .exe names come first, so a Linux
        # binary in a Windows tree is never picked ahead of
        # the real Windows one.
        if is_windows is None:
            is_windows = os.name == "nt"
        if is_windows:
            names = ("llama-server.exe", "llama.exe",
                     "llama-server", "llama")
        else:
            names = GPU_BINARIES
        if backend == "vulkan":
            bin_dir = (Path(base) if base is not None else BASE) \
                / "bin" / GPU_SPARE_DIR_NAME
            for name in names:
                out.append(str(bin_dir / name))
            return out
        env = os.environ.get("HELPER_LLAMA_SERVER_GPU")
        if env:
            out.append(env)
        bin_dir = (Path(base) if base is not None else BASE) \
            / "bin" / GPU_DIR_NAME
        for name in names:
            out.append(str(bin_dir / name))
        return out
    except Exception:
        return []


def find_gpu_server(base=None, backend=None, is_windows=None):
    """The graphics-card runner binary, or None. Same order
    as gpu_server_candidates. backend="vulkan" finds the
    Vulkan spare in bin/gpu-vulkan/; anything else finds the
    primary in bin/gpu/. ``is_windows`` is injectable for
    tests (see gpu_server_candidates). Never downloads
    anything. Never raises."""
    try:
        import shutil
        from tools import runner as _runner
        for c in gpu_server_candidates(base, backend=backend,
                                       is_windows=is_windows):
            if "/" in c or "\\" in c:
                if _runner.is_runnable_file(c,
                                            is_windows=is_windows):
                    return {"path": c, "mode": "server"
                            if "llama-server" in Path(c).name
                            else "serve", "kind": "gpu"}
            else:
                found = shutil.which(c)
                if found:
                    return {"path": found, "mode": "server",
                            "kind": "gpu"}
        return None
    except Exception:
        return None


def _choice_path(base=None):
    root = Path(base) if base is not None else BASE
    return root / "self" / GPU_FILE


def read_choice(base=None):
    """The owner's graphics-card choice, or None when there
    is none / it is unreadable. {"enabled", "backend", "how",
    "date"}. Never raises."""
    try:
        data = json.loads(_choice_path(base).read_text(
            encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("backend") not in (None,) + BACKENDS:
        return None
    return data


def write_choice(base, enabled, backend=None, how=None):
    """Write the graphics-card choice, atomically. ``enabled``
    is whether the owner said yes to the graphics-card
    runner; ``backend`` is "cuda"/"vulkan"/"metal" or None;
    ``how`` says how it got there in plain words. Returns
    (ok, error). Never raises."""
    try:
        from datetime import date
        from tools import safe_io
        record = {
            "enabled": bool(enabled),
            "backend": backend,
            "how": how or "",
            "date": date.today().isoformat(),
        }
        safe_io.atomic_write_json(_choice_path(base), record)
        return True, ""
    except Exception as e:
        return False, ("Could not write the graphics-card choice "
                       "(%s) — the choice was not saved. Run the "
                       "installer again; if it keeps happening, "
                       "check the disk is not full and the folder "
                       "is writable."
                       % e.__class__.__name__)


def choice_enabled(base=None):
    """True when the owner said yes to the graphics-card
    runner. Never raises."""
    try:
        rec = read_choice(base)
        return bool(rec and rec.get("enabled"))
    except Exception:
        return False


def place_models(costs, gpu_info=None, binary_present=None,
                 enabled=None, base=None):
    """Decide, per model, whether it runs on the graphics
    card or on the CPU.

    ``costs`` is [{"identity": str, "cost_gb": float}] in the
    order the models would load. Returns {"devices":
    {identity: "gpu"|"cpu"}, "reasons": {identity: str},
    "gpu": <the detection dict, with "binary" and "enabled"
    added>}. Rules, in order:
    - No usable card -> every model CPU, reason names the card
      situation. No choice made / choice off -> CPU, reason
      says the owner never picked the card. No card binary
      installed -> CPU, reason says to install it.
    - Unified-memory card (Apple Silicon): every model GPU —
      the RAM gate already governs, there is no separate VRAM
      figure to check.
    - VRAM unknown -> every model CPU: unknown is never
      treated as "probably fits".
    - Otherwise the card fills in input order: a model goes on
      the card when its estimated size plus the models already
      placed there plus 1 GB headroom fits in the measured
      VRAM; the rest stay on the CPU with the numbers in the
      reason. Never raises."""
    try:
        info = dict(gpu_info) if isinstance(gpu_info, dict) \
            else detect_gpu()
        # The card-age decision, applied here too: the brain
        # path and the installer path cannot disagree — a
        # hand-built gpu_info (or a stale one) gets the same
        # old-card downgrade detect_gpu applies. Idempotent.
        info = apply_card_age(info)
        if enabled is None:
            enabled = choice_enabled(base)
        if binary_present is None:
            binary_present = find_gpu_server(base) is not None
        info["binary"] = bool(binary_present)
        info["enabled"] = bool(enabled)
        devices = {}
        reasons = {}
        costs = list(costs or [])
        if not info.get("found"):
            for c in costs:
                devices[c["identity"]] = "cpu"
                reasons[c["identity"]] = (
                    info.get("reason") or
                    "No graphics card was found on this machine.")
            return {"devices": devices, "reasons": reasons,
                    "gpu": info}
        if not enabled:
            for c in costs:
                devices[c["identity"]] = "cpu"
                reasons[c["identity"]] = (
                    "the graphics-card runner was never picked — "
                    "run the installer step (or 'gpu install') to "
                    "use the card.")
            return {"devices": devices, "reasons": reasons,
                    "gpu": info}
        if not binary_present:
            for c in costs:
                devices[c["identity"]] = "cpu"
                reasons[c["identity"]] = (
                    "the graphics-card runner is not installed — "
                    "run the installer step (or 'gpu install') to "
                    "fetch it.")
            return {"devices": devices, "reasons": reasons,
                    "gpu": info}
        if info.get("unified"):
            for c in costs:
                devices[c["identity"]] = "gpu"
                reasons[c["identity"]] = (
                    "the card shares this machine's memory, so "
                    "the RAM check already governs — no separate "
                    "VRAM figure to check.")
            return {"devices": devices, "reasons": reasons,
                    "gpu": info}
        vram_gb = info.get("vram_gb")
        if vram_gb is None:
            for c in costs:
                devices[c["identity"]] = "cpu"
                reasons[c["identity"]] = (
                    "the card's memory could not be measured, so "
                    "nothing is placed on it — unknown is never "
                    "treated as 'probably fits'.")
            return {"devices": devices, "reasons": reasons,
                    "gpu": info}
        used = 0.0
        for c in costs:
            cost = c.get("cost_gb")
            if cost is None:
                devices[c["identity"]] = "cpu"
                reasons[c["identity"]] = (
                    "that model's size could not be read, so it "
                    "stays on the CPU.")
                continue
            need = round(used + float(cost) + VRAM_HEADROOM_GB, 2)
            if need <= vram_gb:
                devices[c["identity"]] = "gpu"
                reasons[c["identity"]] = (
                    "about %.2f GB on the card, %.2f GB of %.2f "
                    "GB measured VRAM with the headroom."
                    % (float(cost), need, vram_gb))
                used += float(cost)
            else:
                devices[c["identity"]] = "cpu"
                reasons[c["identity"]] = (
                    "about %.2f GB would need %.2f GB of %.2f GB "
                    "measured VRAM with the models already on "
                    "the card and the headroom — it stays on "
                    "the CPU."
                    % (float(cost), need, vram_gb))
        return {"devices": devices, "reasons": reasons, "gpu": info}
    except Exception:
        out = {}
        for c in (costs or []):
            out[c.get("identity")] = "cpu"
        return {"devices": out, "reasons": {}, "gpu": _no_gpu(
            "The graphics card could not be checked — Wren runs "
            "on the CPU, exactly as before.")}


def gpu_status_text(base=None, detect=None):
    """The graphics-card state in plain words, for the CLI,
    chat, and diagnostics: what card was found (or that there
    is none), whether the owner picked the card runner,
    whether the card binary is installed, and what that means
    for where models run. Never raises."""
    try:
        info = dict(detect) if isinstance(detect, dict) \
            else detect_gpu()
        choice = read_choice(base)
        binary = find_gpu_server(base)
        lines = []
        if not info.get("found"):
            lines.append("Graphics card: none found.")
            lines.append(info.get("reason") or
                         "No graphics card was found on this "
                         "machine.")
            lines.append("Wren runs its brains on the CPU, exactly "
                         "as before — nothing to install, nothing "
                         "to change.")
            return "\n".join(lines)
        vram = info.get("vram_gb")
        lines.append("Graphics card: %s (%s, %s)."
                     % (info.get("name") or "unknown",
                        info.get("vendor") or "unknown",
                        info.get("backend") or "unknown"))
        if info.get("note"):
            lines.append(info["note"])
        if info.get("unified"):
            lines.append("It shares this machine's memory (Apple "
                         "Silicon) — there is no separate VRAM "
                         "figure; the RAM check governs where "
                         "models run.")
        elif vram is not None:
            lines.append("VRAM: %.2f GB measured."
                         % vram)
        else:
            lines.append("VRAM: could not be measured on this card.")
        if choice and choice.get("enabled"):
            lines.append("Graphics-card runner: picked (%s)."
                         % (choice.get("backend") or "unknown"))
        else:
            lines.append("Graphics-card runner: not picked yet — "
                         "the installer asks first, and nothing "
                         "downloads without the pick.")
        if binary:
            lines.append("Graphics-card runner binary: installed "
                         "(%s)." % binary.get("path"))
            lines.append("Models that fit in the measured VRAM run "
                         "on the card; the rest run on the CPU, and "
                         "Wren says which is which.")
        else:
            lines.append("Graphics-card runner binary: not "
                         "installed — run the installer step (or "
                         "'gpu install') to fetch it.")
            lines.append("Until then every model runs on the CPU.")
        power = power_status()
        if power.get("on_battery"):
            lines.append("On battery power right now — the graphics "
                         "card may run slower, throttle, or power "
                         "off; if it does, Wren falls back to the "
                         "CPU and says so.")
        return "\n".join(lines)
    except Exception:
        return ("The graphics card could not be checked — Wren "
                "runs on the CPU, exactly as before.")


def _asset_matches(name, backend, is_windows, arch="x64"):
    """Whether one release asset name is the graphics-card
    SERVER package for this machine. The real names, verified
    against the llama.cpp release list on 2026-11-14
    (build b12376) and re-verified live on the b12448 nightly:
    - Windows CUDA: llama-bNNNNN-bin-win-cuda-12.4-x64.zip,
      ~320 MB (the server binary, no CUDA runtime DLLs).
    - Windows Vulkan: llama-bNNNNN-bin-win-vulkan-x64.zip,
      ~40 MB.
    - Linux CUDA: llama-bNNNNN-bin-ubuntu-cuda-12.8-
      x64.tar.gz, ~600 MB.
    - Linux Vulkan: llama-bNNNNN-bin-ubuntu-vulkan-x64.tar.gz,
      ~40 MB.
    Matching is by the words in the name, not the build
    number or the CUDA version, so a newer release still
    matches. A `cudart-` asset NEVER matches here: that zip
    holds only the CUDA runtime DLLs (cublas, cudart — 3
    files, no binary, proven live Nov 2026), so picking it
    as the server package installs nothing that can run.
    The cudart companion is matched separately, by
    _cudart_asset_matches. Never raises."""
    try:
        low = (name or "").lower()
        if low.startswith("cudart-"):
            return False
        if arch not in low:
            return False
        if backend == "cuda":
            if "cuda" not in low:
                return False
        elif backend == "vulkan":
            if "vulkan" not in low:
                return False
        else:
            return False
        if is_windows:
            return low.endswith(".zip") and "win" in low
        return (low.endswith(".tar.gz")
                and ("ubuntu" in low or "linux" in low))
    except Exception:
        return False


def _cudart_asset_matches(name, backend, is_windows, arch="x64"):
    """Whether one release asset name is the CUDA runtime
    companion for this machine: the `cudart-` package that
    carries the DLLs/.so files the CUDA server binary needs
    to start (a machine with only the NVIDIA driver has no
    cudart runtime — the Toolkit is what ships it). Only
    CUDA has a companion; Vulkan never does. Never raises."""
    try:
        if backend != "cuda":
            return False
        low = (name or "").lower()
        if not low.startswith("cudart-"):
            return False
        if "cuda" not in low or arch not in low:
            return False
        if is_windows:
            return low.endswith(".zip") and "win" in low
        return (low.endswith(".tar.gz")
                and ("ubuntu" in low or "linux" in low))
    except Exception:
        return False


def _cuda_version(name):
    """The CUDA version token in an asset name ("12.4"),
    or None. The server package and its cudart companion
    must carry the same one — a 12.4 binary with 13.5
    runtime DLLs will not start. Never raises."""
    try:
        m = re.search(r"cuda-(\d+\.\d+)", (name or "").lower())
        return m.group(1) if m else None
    except Exception:
        return None


def _asset_digest(asset):
    """The asset's sha256 from the GitHub API `digest` field
    ("sha256:<hex>"), or None when the API did not carry one.
    Never raises."""
    try:
        digest = (asset or {}).get("digest") or ""
        if isinstance(digest, str) and digest.startswith("sha256:"):
            return digest.split(":", 1)[1].strip() or None
        return None
    except Exception:
        return None


def _asset_rank(name, backend):
    """Preference among matching server assets: the older
    CUDA 12.x over 13.x (it works with older drivers).
    Never raises."""
    try:
        low = (name or "").lower()
        rank = 0
        if backend == "cuda":
            if "cuda-12" in low:
                rank += 1
        return rank
    except Exception:
        return 0


def gpu_release_asset(releases, backend, is_windows, arch="x64"):
    """The graphics-card release package for this machine, from
    a llama.cpp releases list (the GitHub API shape: each
    release has "assets", each asset a "name",
    "browser_download_url", "size" and "digest"). Returns
    (url, size, name, digest, cudart) or None when no release
    carries the package, where ``cudart`` is the CUDA runtime
    companion (url, size, name, digest) or None. For CUDA the
    server package and its companion come from the SAME
    release and carry the SAME CUDA version — a 12.4 binary
    with 13.5 runtime DLLs will not start — and a release
    with both is preferred over one with the server alone.
    The release marked latest does not always carry the
    packages, so the list is walked in order. Never raises."""
    try:
        if backend not in ("cuda", "vulkan"):
            return None
        server_only = None
        for rel in releases or []:
            assets = rel.get("assets", []) or []
            best = None
            best_rank = -1
            for asset in assets:
                name = asset.get("name", "")
                if not _asset_matches(name, backend, is_windows,
                                      arch):
                    continue
                rank = _asset_rank(name, backend)
                if rank > best_rank:
                    best_rank = rank
                    best = asset
            if best is None:
                continue
            server = (best.get("browser_download_url"),
                      best.get("size"), best.get("name"),
                      _asset_digest(best))
            if backend != "cuda":
                return server + (None,)
            want_ver = _cuda_version(best.get("name", ""))
            companion = None
            for asset in assets:
                name = asset.get("name", "")
                if not _cudart_asset_matches(name, backend,
                                             is_windows, arch):
                    continue
                if (want_ver is not None
                        and _cuda_version(name) != want_ver):
                    continue
                companion = (asset.get("browser_download_url"),
                             asset.get("size"), asset.get("name"),
                             _asset_digest(asset))
                break
            if companion is not None:
                return server + (companion,)
            if server_only is None:
                server_only = server + (None,)
        return server_only
    except Exception:
        return None


def needs_gpu_package(backend, is_mac=False):
    """True when the graphics-card runner needs a separate
    download. macOS needs none: the macOS build already uses
    Metal. Never raises."""
    try:
        if is_mac:
            return False
        return backend in ("cuda", "vulkan")
    except Exception:
        return False


__all__ = [
    "VRAM_HEADROOM_GB", "GPU_FILE", "BACKENDS", "CUDA_MIN_CC",
    "detect_gpu", "gpu_server_candidates", "find_gpu_server",
    "has_vulkan_driver", "apply_card_age", "power_status",
    "read_choice", "write_choice", "choice_enabled",
    "place_models", "gpu_status_text", "gpu_release_asset",
    "needs_gpu_package",
]
