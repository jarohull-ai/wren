"""Shared hardware gate for the music + picture model slots (V5).

Both slots need PyTorch, which is the honest problem: the published
CPU numbers are all measured on modern AVX2 machines, and the weak
end of this app's hardware is a 2012 Lenovo T430 (Ivy Bridge, AVX
but NO AVX2, dual-core, unknown RAM, probably 4-8 GB). A slot does
not make a model run on hardware that cannot fit it, so both
runners ask this gate first and refuse plainly when it says no.

The gate is three checks, all inspectable without importing torch
(importing torch is heavy and, on a machine without the
instructions a wheel was built for, can die with an illegal-
instruction fault before any Python code runs — so the check is
``find_spec``, never an import):
  1. AVX2 present — PyTorch's CPU kernels assume it. No AVX2 =
     the runner cannot honestly be attempted here.
  2. Total RAM is INFORMATION ONLY (V30): it is measured and
     reported, never a pass/fail gate. A machine with less
     than 8 GiB still tries the model — the load is attempted
     and, if it genuinely cannot fit, the failure names the
     numbers and offers the smaller model. See ram_advice().
  3. At least 2 CPU cores — both runners are multi-threaded CPU
     work; a single core would take far longer than the output.

``probe_hardware()`` is injectable (cpu_flags / total_ram_bytes /
cpu_count) so tests can prove every gate outcome without owning
the machine they run on. On Windows AVX2 is read with
IsProcessorFeaturePresent(40) (PF_AVX2_INSTRUCTIONS_AVAILABLE);
on Linux from /proc/cpuinfo; RAM from /proc/meminfo on Linux,
GlobalMemoryStatusEx on Windows, psutil if it happens to be
installed. A value that cannot be determined is reported as
unknown and never blocks anything — "unknown" is information,
not a refusal (V30: RAM is informational only, on every
platform).
"""
import ctypes
import os
import platform
import subprocess
import sys
from pathlib import Path

MIN_RAM_BYTES = 8 * 1024 ** 3  # 8 GiB total system RAM. ADVISORY
# ONLY (V30, Bunny's order): the RAM figure is information — it
# never refuses a model, a slot, or a load. Below this, the
# runners try anyway and say so plainly; a genuine failure
# names the numbers. See ram_advice() and hardware_gate().
MIN_CPU_CORES = 2

# PF_AVX2_INSTRUCTIONS_AVAILABLE for IsProcessorFeaturePresent.

# PF_AVX2_INSTRUCTIONS_AVAILABLE for IsProcessorFeaturePresent.
_WIN_PF_AVX2 = 40
# PF_SSSE3_INSTRUCTIONS_AVAILABLE / PF_SSE4_2_INSTRUCTIONS_AVAILABLE.
_WIN_PF_SSSE3 = 36
_WIN_PF_SSE42 = 38
# The SSSE3/SSE4.2/AVX2 feature codes only exist on Windows 10
# build 19041 (May 2020) or later (Microsoft Learn,
# IsProcessorFeaturePresent). On older Windows the query answers
# False for a code it does not know, even when the CPU has the
# feature — so a build below that makes the answer unknown,
# never False. A wrong False here would refuse a runner to a
# machine that can run it.
_WIN_PF_MIN_BUILD = 19041

# Machine strings that mean a 32-bit computer (or 32-bit Python
# on it). The runners Wren installs are 64-bit only, so none of
# them can be installed on one of these.
_MACHINE_32BIT = ("x86", "i386", "i686", "armv7l", "armv6l", "arm")


def _windows_build():
    """This Windows' build number, or None when it cannot be
    read (not Windows). Never raises."""
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return None


def _has_feature_windows(pf_code, build=None):
    """True/False when the Windows feature query can answer,
    None when it cannot (not Windows, or a Windows older than
    the build that knows this feature code). ``build`` is a
    test hook (a Windows build number). Never raises."""
    try:
        if build is None:
            build = _windows_build()
        if build is not None and build < _WIN_PF_MIN_BUILD:
            return None
        return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(
            pf_code))
    except Exception:
        return None


def _has_ssse3_windows(build=None):
    return _has_feature_windows(_WIN_PF_SSSE3, build=build)


def _has_sse42_windows(build=None):
    return _has_feature_windows(_WIN_PF_SSE42, build=build)


def is_32bit_machine(machine=None):
    """True when the machine is 32-bit — a 32-bit CPU, or
    32-bit Python on it (on Windows a 32-bit Python on a 64-bit
    computer reports a 32-bit machine, and on Linux a 32-bit
    Python reports a 32-bit address space). The runners Wren
    installs are 64-bit only, so none of them can be installed
    here; the remedy is 64-bit Python on a 64-bit computer.
    ``machine`` is a test hook (a platform.machine() string).
    Never raises."""
    try:
        if machine is None:
            machine = platform.machine()
        if (machine or "").lower() in _MACHINE_32BIT:
            return True
        return sys.maxsize <= 2 ** 31 - 1
    except Exception:
        return False


def _is_x86_machine(machine):
    """True when the machine string names an x86 CPU (or is
    unknown — the flags are then read as they come). ARM and
    other machines have no x86 flags, so their x86 answers
    are unknown, never False. Never raises."""
    try:
        low = (machine or "").lower()
        if not low:
            return True
        return low in ("amd64", "x86_64", "x86", "i386", "i686")
    except Exception:
        return True


def _cpu_flags_linux():
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8",
                  errors="replace") as fh:
            for line in fh:
                if line.startswith("flags"):
                    return line.split(":", 1)[1].split()
    except Exception:
        pass
    return None


def _cpu_flags_darwin(run=None):
    """Intel Mac CPU flags via sysctl. Apple Silicon has no
    machdep.cpu.features, so this returns None there — and the
    runner recommendation stays blank, the owner picks (same as
    before; the installer never guesses). Never raises."""
    run = run or subprocess.run
    try:
        r = run(["sysctl", "-n", "machdep.cpu.features"],
                capture_output=True, text=True, timeout=10)
    except Exception:
        return None
    if getattr(r, "returncode", 1) != 0:
        return None
    out = (getattr(r, "stdout", "") or "").split()
    # sysctl spells the flags uppercase (AVX2); the rest of the
    # tree reads them lowercase, like /proc/cpuinfo does.
    return [flag.lower() for flag in out] or None


def _has_avx2_windows(build=None):
    return _has_feature_windows(_WIN_PF_AVX2, build=build)


def _total_ram_linux():
    try:
        with open("/proc/meminfo", "r", encoding="utf-8",
                  errors="replace") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    return int(parts[1]) * 1024  # kB -> bytes
    except Exception:
        pass
    return None


def _total_ram_windows():
    try:
        class _MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_uint32),
                        ("dwMemoryLoad", ctypes.c_uint32),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = _MemStatus()
        st.dwLength = ctypes.sizeof(_MemStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return int(st.ullTotalPhys)
    except Exception:
        pass
    return None


def _total_ram_darwin(run=None):
    """Total RAM on macOS: sysctl hw.memsize, in bytes. ``run``
    is a test hook (a subprocess.run stand-in). Never raises."""
    run = run or subprocess.run
    try:
        r = run(["sysctl", "-n", "hw.memsize"],
                capture_output=True, text=True, timeout=10)
    except Exception:
        return None
    if getattr(r, "returncode", 1) != 0:
        return None
    try:
        return int((getattr(r, "stdout", "") or "").strip())
    except Exception:
        return None


def _total_ram_psutil():
    try:
        import psutil
        return int(psutil.virtual_memory().total)
    except Exception:
        return None


def probe_hardware(cpu_flags=None, total_ram_bytes=None, cpu_count=None,
                   machine=None):
    """Return a plain dict describing this machine for the gate.

    cpu_flags: iterable of flag strings (e.g. from /proc/cpuinfo),
    or None to detect. total_ram_bytes / cpu_count: same, None to
    detect. ``machine`` is a test hook (a platform.machine()
    string). Detection never raises and never touches the
    network. The x86 flags (avx2/ssse3/sse4_2) are only read on
    x86 machines — on ARM they are unknown, never False, because
    an ARM CPU has no x86 flags at all.
    """
    if machine is None:
        machine = platform.machine()
    if cpu_flags is None:
        if os.name == "nt":
            avx2 = _has_avx2_windows()
            ssse3 = _has_ssse3_windows()
            sse42 = _has_sse42_windows()
            if avx2 is None or ssse3 is None or sse42 is None:
                flags = None
            else:
                flags = ((["avx2"] if avx2 else [])
                         + (["ssse3"] if ssse3 else [])
                         + (["sse4_2"] if sse42 else []))
        elif sys.platform == "darwin":
            flags = _cpu_flags_darwin()
        else:
            flags = _cpu_flags_linux()
    else:
        flags = list(cpu_flags)
    if not _is_x86_machine(machine):
        # ARM and other non-x86 machines: x86 flags do not apply.
        flags = None
    if total_ram_bytes is None:
        if os.name == "nt":
            total_ram_bytes = _total_ram_windows()
        elif sys.platform == "darwin":
            total_ram_bytes = _total_ram_darwin()
        else:
            total_ram_bytes = _total_ram_linux()
        if total_ram_bytes is None:
            total_ram_bytes = _total_ram_psutil()
    if cpu_count is None:
        try:
            cpu_count = os.cpu_count() or 0
        except Exception:
            cpu_count = 0
    return {
        "cpu_flags": flags,
        "has_avx2": (("avx2" in flags) if flags is not None else None),
        "has_ssse3": (("ssse3" in flags) if flags is not None else None),
        "has_sse42": (("sse4_2" in flags) if flags is not None else None),
        "total_ram_bytes": total_ram_bytes,
        "cpu_count": cpu_count,
        "machine": machine,
        "system": platform.system(),
        "bits": 64 if sys.maxsize > 2 ** 31 - 1 else 32,
        "is_32bit": is_32bit_machine(machine),
    }


def ram_advice(probe=None):
    """Plain-words RAM advice, or "" when RAM is fine. This is
    the ONLY thing RAM ever produces now (V30): information.
    It never refuses anything — the caller shows it and tries
    the model anyway. Never raises."""
    probe = probe or probe_hardware()
    ram = probe.get("total_ram_bytes")
    if ram is None:
        return ("I could not measure this PC's total RAM, so I "
                "cannot say whether the model will fit — I will "
                "try it anyway, and if it fails for memory the "
                "error will say how much it needed.")
    if ram < MIN_RAM_BYTES:
        gib = ram / 1024 ** 3
        return (f"This PC has only {gib:.1f} GiB of RAM — less "
                "than the 8 GiB these models are built for — so I "
                "will try it anyway. If it fails for memory, the "
                "error will say how much it needed.")
    return ""


def hardware_gate(probe=None):
    """The pass/fail gate both runners use. Returns (ok, reasons).

    ok is True only when AVX2 is confirmed present and at least
    2 CPU cores are visible. RAM NEVER fails this gate (V30):
    an unmeasured or small RAM figure is advice (see
    ram_advice()), not a refusal — the model is always
    attempted. Every failure lists its reasons in plain
    language, naming the T430 explicitly when the AVX2 check
    is what failed — that is the machine this gate exists for.
    """
    probe = probe or probe_hardware()
    reasons = []
    if probe.get("has_ssse3") is False:
        reasons.append("This PC's CPU has no SSSE3 (computers from "
                       "before about 2006 do not have it) — neither "
                       "brain runner can run on it. Wren itself still "
                       "works (it remembers, does its rule jobs, "
                       "answers from rules); to run a brain, or a "
                       "picture or music model, it needs a newer "
                       "computer.")
    if probe.get("has_avx2") is None:
        reasons.append("I could not confirm whether this PC has AVX2 "
                       "(the CPU feature PyTorch needs), so I will not "
                       "try to run a model here. The installer can "
                       "still offer the runner choice — pick the one "
                       "that fits your computer.")
    elif not probe.get("has_avx2"):
        reasons.append("This PC has no AVX2 (its CPU is too old — a "
                       "2012 Lenovo T430 / Ivy Bridge has AVX but no "
                       "AVX2, and PyTorch's CPU wheels need AVX2). "
                       "Picture and music models cannot run here — "
                       "they need a newer computer. Wren still works "
                       "for chat and memory.")
    cores = probe.get("cpu_count") or 0
    if cores and cores < MIN_CPU_CORES:
        reasons.append(f"This PC has only {cores} CPU core(s); picture "
                       "and music models need at least 2 — they need "
                       "a newer computer.")
    return (not reasons), reasons


def library_available(module_name):
    """True only if the module can be found WITHOUT importing it."""
    try:
        import importlib.util
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


class _TorchvisionWarningFilter:
    """A logging filter that drops only the 'requires torchvision'
    records — nothing else. Used by silence_torchvision_warnings
    below; kept importable so tests can check the match."""

    def filter(self, record):
        try:
            return "requires torchvision" not in record.getMessage()
        except Exception:
            return True


def _attach_torchvision_filter(target):
    """Attach the message filter to one logger or handler, once.
    Never raises."""
    try:
        filters = getattr(target, "filters", None)
        if filters is None:
            return
        if any(isinstance(f, _TorchvisionWarningFilter)
               for f in filters):
            return
        target.addFilter(_TorchvisionWarningFilter())
    except Exception:
        pass


def silence_torchvision_warnings():
    """Silence ONLY the 'requires torchvision' warnings
    transformers prints when torchvision is not installed (V36,
    Nov 18: the tester saw three of them on the console —
    CLIPImageProcessor, SiglipImageProcessor,
    Siglip2ImageProcessor — and they look like something is
    broken, when the PIL fallback works fine and pictures still
    work). Matched on that message only, so every other warning
    still shows.

    CORRECTION, Nov 18 (live test, not the unit test): a filter
    on the "transformers" logger does NOT work. The warning is
    emitted by the CHILD logger transformers.utils.import_utils
    (logger.warning_once), and the transformers root logger has
    propagation off with its own handler — a parent logger's
    filter is never consulted for a child logger's records, so
    the first version of this function changed nothing on a
    real import. The filter must sit on the HANDLERS the record
    reaches: the transformers root logger's handlers (created
    when transformers is imported), the root logger's handlers,
    and every transformers logger that exists. That is why this
    function is RE-RUNNABLE and must be called AGAIN right after
    each lazy transformers/diffusers import — at module top the
    handlers do not exist yet, so the first call can only set
    the warnings filter and the logger filter. Never raises."""
    try:
        import warnings
        warnings.filterwarnings(
            "ignore", message=".*requires torchvision.*")
    except Exception:
        pass
    try:
        import logging
        _attach_torchvision_filter(logging.getLogger("transformers"))
        for _name, _lg in list(
                logging.root.manager.loggerDict.items()):
            if _name == "transformers" or _name.startswith(
                    "transformers."):
                _attach_torchvision_filter(_lg)
                for _h in list(getattr(_lg, "handlers", [])):
                    _attach_torchvision_filter(_h)
        for _h in list(logging.getLogger("transformers").handlers):
            _attach_torchvision_filter(_h)
        for _h in list(logging.getLogger().handlers):
            _attach_torchvision_filter(_h)
    except Exception:
        pass


def missing_libraries(*module_names):
    return [name for name in module_names if not library_available(name)]
