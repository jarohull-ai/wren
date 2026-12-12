"""Hardware fingerprint + remembered runner choice (Wren PC).

Bunny's order (Nov 21 ~01:50 CST, reaffirmed ~22:38 CST): Wren must
be able to use its memory anywhere — on this VM the pinned
llama-server died with Illegal instruction on every BERT-encoder
load (embedder + reranker) on the AMD EPYC 9D64, while the decoder
worked, and the same binary + same models work on the AMD EPYC
9D25 the VM moved to since. The chip can change under the machine
at any restart, so Wren fingerprints the machine at every startup
and remembers which runner works on it:

1. Fast-first fallback: the fast chip-specific runner is tried
   first; if it crashes because the chip cannot run it, Wren drops
   to the plain runner that runs on any CPU — slower, but it works.
   Only a chip-crash triggers the fallback (tools/runner.py
   decides that, from the exit code and the server's own words).
2. Never stuck slow: the choice is remembered in self/hardware.json
   beside the fingerprint it was made on. Same chip + same runner
   binary -> the remembered runner, fast start, no probe. Chip
   changed or runner updated -> try the fast one again first.
3. Hardware-swap recognition: every startup takes a quick
   fingerprint (chip model + features, graphics card + VRAM +
   driver, RAM). A different chip or card is noticed and the
   owner is told plainly; the heavy re-setup only runs when
   something actually changed (for pictures there is nothing to
   install — tools/image_gen.py already re-detects the card at
   every load — so the fingerprint's job there is to notice and
   tell, not to move anything).
4. Safety: the old setup is never thrown away until the new one
   is proven. The fast binary is never deleted; on Windows the
   chip-specific ggml-cpu DLLs are moved aside to bin/cpu-backup/
   and can be moved back. A corrupt hardware.json is quarantined
   (tools/safe_io) and treated as no record — never a crash.

No new switch: the choice is remembered automatically, not a
setting. Stdlib only, no network. Every public function here
never raises: a fingerprint that cannot be read is an empty
one, and a check that fails says so instead of crashing the
start it was meant to protect.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
HARDWARE_FILE = "hardware.json"
# The flags that decide which runner can run on this chip. The
# full /proc/cpuinfo list is noise for this purpose (cache sizes,
# bug workarounds); only the instruction sets matter.
_RELEVANT_FLAGS = frozenset((
    # Normalised spellings (underscores dropped — see
    # _cpu_flags): "avx512_vnni" and "avx512vnni" are the same
    # feature, and "sse4_2" is "sse42".
    "avx", "avx2", "avxvnni", "avx512f", "avx512cd", "avx512bw",
    "avx512dq", "avx512vl", "avx512vbmi", "avx512vbmi2",
    "avx512vnni", "avx512bitalg", "avx512vpopcntdq",
    "avx512ifma", "avx512bf16", "avx512vp2intersect",
    "avx512fp16", "fma", "f16c", "bmi1", "bmi2", "sse42",
    "ssse3",
))
# The plain generic backend on Windows. Every other ggml-cpu
# DLL is a chip-specific one.
_GENERIC_DLL = "ggml-cpu-x64.dll"
_CPU_BACKUP_DIR = "cpu-backup"


def _hardware_path(base=None):
    root = Path(base) if base is not None else BASE
    return root / "self" / HARDWARE_FILE


def _cpu_model():
    """The chip's model name, or "" when it cannot be read.
    Never raises."""
    try:
        if os.name != "nt":
            with open("/proc/cpuinfo", "r", encoding="utf-8",
                      errors="replace") as fh:
                for line in fh:
                    if line.startswith("model name"):
                        name = line.split(":", 1)[1].strip()
                        if name:
                            return " ".join(name.split())
    except Exception:
        pass
    try:
        name = (platform.processor() or "").strip()
        if name:
            return " ".join(name.split())
    except Exception:
        pass
    try:
        return (platform.machine() or "").strip()
    except Exception:
        return ""


def _cpu_flags():
    """The AVX-relevant instruction flags, sorted, or [] when
    they cannot be read (ARM has none — that is not an error).
    Never raises."""
    try:
        from tools import gen_slots as _gs
        probe = _gs.probe_hardware()
        flags = probe.get("cpu_flags") if isinstance(probe, dict) \
            else None
    except Exception:
        flags = None
    if not flags:
        return []
    try:
        # Normalised: the kernel spells some AVX512 sub-features
        # with an underscore (avx512_vnni) and some without
        # (avx512vbmi) — the same feature must read the same on
        # every machine, so underscores are dropped before the
        # membership test and the stored form is the normalised
        # one. Without this the sub-features that matter most
        # for a chip-crash (vnni, bf16, vbmi2) would silently
        # drop out of the fingerprint.
        out = set()
        for flag in flags:
            norm = str(flag).lower().replace("_", "")
            if norm in _RELEVANT_FLAGS:
                out.add(norm)
        return sorted(out)
    except Exception:
        return []


def _gpu_fingerprint():
    """The graphics card, or None when there is none Wren can
    use. Name + VRAM come from tools/gpu.detect_gpu() (which
    never imports torch); the driver version is a best-effort
    nvidia-smi query on Linux. Never raises, never slow on a
    machine with no card (nvidia-smi simply is not there)."""
    info = None
    try:
        from tools import gpu as _gpu
        det = _gpu.detect_gpu()
        if isinstance(det, dict) and det.get("found"):
            info = {"name": det.get("name"),
                    "vram_mb": det.get("vram_mb"),
                    "backend": det.get("backend"),
                    "driver": None}
    except Exception:
        info = None
    if info is None:
        return None
    # Driver version, NVIDIA on Linux only, best effort: the
    # name + VRAM already identify the card; the driver is
    # the extra bit that tells a driver update apart from a
    # card swap.
    try:
        if shutil.which("nvidia-smi"):
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=driver_version",
                 "--format=csv,noheader"],
                capture_output=True, text=True, timeout=10)
            if getattr(out, "returncode", 1) == 0:
                driver = (getattr(out, "stdout", "") or "").strip()
                driver = driver.splitlines()[0].strip() \
                    if driver.splitlines() else ""
                info["driver"] = driver or None
    except Exception:
        pass
    return info


def _fast_runner_identity(base=None):
    """(path, size, mtime) of the fast runner binary, or
    (path, None, None) when it is not there. The size + mtime
    are the "tool got updated" check — a binary swapped by hand
    or reinstalled reads as an update and the fast one is tried
    again first. Never raises."""
    root = Path(base) if base is not None else BASE
    name = "llama-server.exe" if os.name == "nt" else "llama-server"
    path = root / "bin" / name
    try:
        st = path.stat()
        return str(path), st.st_size, int(st.st_mtime)
    except Exception:
        return str(path), None, None


def fingerprint(base=None):
    """This machine, right now: chip model + features, RAM,
    graphics card, and the fast runner's identity. Quick (file
    reads and one nvidia-smi at most), no network. Never raises
    — a field that cannot be read is empty or None, never an
    exception."""
    try:
        from tools import gen_slots as _gs
        probe = _gs.probe_hardware()
        cpu_count = probe.get("cpu_count") \
            if isinstance(probe, dict) else None
        ram_bytes = probe.get("total_ram_bytes") \
            if isinstance(probe, dict) else None
    except Exception:
        cpu_count = None
        ram_bytes = None
    fast_path, fast_size, fast_mtime = _fast_runner_identity(base)
    return {
        "cpu_model": _cpu_model(),
        "cpu_flags": _cpu_flags(),
        "cpu_count": cpu_count,
        "ram_bytes": ram_bytes,
        "gpu": _gpu_fingerprint(),
        "fast_runner": {"path": fast_path, "size": fast_size,
                        "mtime": fast_mtime},
    }


def read_record(base=None):
    """The remembered hardware record, or None when there is
    none / it is unreadable. A corrupt file is quarantined
    (tools/safe_io) and reads as no record — a broken record
    must never stop a start. Never raises."""
    path = _hardware_path(base)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception:
        try:
            from tools import safe_io
            safe_io.quarantine_corrupt(path)
        except Exception:
            pass
        return None
    if not isinstance(data, dict):
        return None
    if data.get("runner") not in ("fast", "generic"):
        return None
    return data


def write_record(base, fingerprint_data, runner, reason):
    """Write the record, atomically. Returns True when it
    landed, False otherwise (a failed write is a failed write,
    never a crash — the next start simply re-decides). Never
    raises."""
    try:
        from tools import safe_io
        record = {
            "version": 1,
            "cpu_model": fingerprint_data.get("cpu_model", ""),
            "cpu_flags": fingerprint_data.get("cpu_flags", []),
            "cpu_count": fingerprint_data.get("cpu_count"),
            "ram_bytes": fingerprint_data.get("ram_bytes"),
            "gpu": fingerprint_data.get("gpu"),
            "fast_runner": fingerprint_data.get("fast_runner", {}),
            "runner": runner,
            "runner_reason": reason,
            "date": date.today().isoformat(),
        }
        path = _hardware_path(base)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        safe_io.atomic_write_json(path, record)
        return True
    except Exception:
        return False


def decide(fingerprint_data, record):
    """Which runner to try first: ("fast"|"generic", reason).
    No record -> fast ("first run"). Same chip (model + flags)
    and same fast binary (size + mtime) -> the remembered
    runner, fast start, no probe. Chip changed or runner
    updated -> fast again first. Never raises."""
    try:
        if not isinstance(record, dict):
            return "fast", "first run"
        fp = fingerprint_data or {}
        if (fp.get("cpu_model", "") != record.get("cpu_model", "")
                or list(fp.get("cpu_flags", []))
                != list(record.get("cpu_flags", []))):
            return "fast", "chip changed"
        old_fast = record.get("fast_runner") or {}
        new_fast = fp.get("fast_runner") or {}
        if (old_fast.get("size") != new_fast.get("size")
                or old_fast.get("mtime") != new_fast.get("mtime")):
            return "fast", "runner updated"
        runner = record.get("runner")
        if runner in ("fast", "generic"):
            return runner, "remembered"
        return "fast", "first run"
    except Exception:
        return "fast", "first run"


def preferred_runner(base=None):
    """The runner this chip should start on: "fast" or
    "generic", from the remembered record. No record, a
    changed chip, or an updated runner binary -> "fast" (try
    the fast one first). A record that says this chip needs
    the plain runner -> "generic" (start there straight away,
    no probe, no crash). Read-only: it never writes the
    record (check_startup does that, once per start). Never
    raises — any doubt reads as "fast"."""
    try:
        record = read_record(base)
        if not isinstance(record, dict):
            return "fast"
        fp = fingerprint(base)
        runner, _reason = decide(fp, record)
        return runner if runner in ("fast", "generic") else "fast"
    except Exception:
        return "fast"


def note_runner_choice(base, fingerprint_data, runner, reason):
    """Remember that this chip runs on this runner (called
    after a fallback, and after a successful fast start on a
    new chip). Returns True when the record landed. Never
    raises."""
    try:
        return write_record(base, fingerprint_data or {},
                            runner, reason)
    except Exception:
        return False


def _gpu_changed_message(old_gpu, new_gpu):
    """Plain words for a graphics-card change, or "" when the
    card is the same (or both absent). Never raises."""
    try:
        old_name = (old_gpu or {}).get("name") \
            if isinstance(old_gpu, dict) else None
        new_name = (new_gpu or {}).get("name") \
            if isinstance(new_gpu, dict) else None
        if old_name == new_name:
            return ""
        if old_name and not new_name:
            return ("I noticed the graphics card (%s) is gone — "
                    "pictures run on the processor again."
                    % old_name)
        if new_name and not old_name:
            return ("I noticed you added a graphics card (%s) — "
                    "I'm setting myself up to use it for pictures."
                    % new_name)
        return ("I noticed you changed the graphics card (%s to "
                "%s) — I'm setting myself up for the new one."
                % (old_name, new_name))
    except Exception:
        return ""


def swap_message(old_record, fingerprint_data):
    """Plain words for what changed since the last start, or ""
    when nothing changed (or this is the first start — there
    is nothing to compare with, so nothing is said). Chip
    change and card change are both named when both happened.
    Never raises."""
    try:
        if not isinstance(old_record, dict):
            return ""
        fp = fingerprint_data or {}
        parts = []
        old_model = old_record.get("cpu_model", "")
        new_model = fp.get("cpu_model", "")
        if old_model != new_model and new_model:
            parts.append(
                "I noticed the processor changed (%s to %s) — "
                "I'm setting myself up for the new one."
                % (old_model or "unknown", new_model))
        parts.append(_gpu_changed_message(old_record.get("gpu"),
                                         fp.get("gpu")))
        return " ".join(p for p in parts if p)
    except Exception:
        return ""


def check_startup(base=None):
    """The once-per-start check: fingerprint this machine,
    compare with the remembered record, remember the new
    state when it changed. Returns {"changed", "message",
    "runner", "reason", "fingerprint"}. "message" is plain
    words for the owner when the hardware changed, "" otherwise
    — the caller shows it (GUI chat / CLI) or not, as it
    pleases. Never raises; a check that fails returns the
    fast runner and no message, so the start it protects is
    never the thing that breaks."""
    try:
        fp = fingerprint(base)
        record = read_record(base)
        runner, reason = decide(fp, record)
        changed = (record is None
                   or fp.get("cpu_model", "")
                   != record.get("cpu_model", "")
                   or list(fp.get("cpu_flags", []))
                   != list(record.get("cpu_flags", []))
                   or (fp.get("gpu") or {}).get("name")
                   != (record.get("gpu") or {}).get("name")
                   or runner != record.get("runner"))
        message = swap_message(record, fp)
        if changed:
            write_record(base, fp, runner,
                         reason if record is None else
                         ("hardware changed" if message else reason))
        return {"changed": bool(changed), "message": message,
                "runner": runner, "reason": reason,
                "fingerprint": fp}
    except Exception:
        return {"changed": False, "message": "", "runner": "fast",
                "reason": "check failed", "fingerprint": {}}


# -- Windows: the generic backend is a DLL, not a binary -------

def _chip_dlls(bin_dir):
    """The chip-specific ggml-cpu DLLs on disk (everything
    except the plain x64 one). Never raises."""
    try:
        root = Path(bin_dir)
        found = []
        for path in sorted(root.glob("ggml-cpu-*.dll")):
            if path.name.lower() != _GENERIC_DLL:
                found.append(path)
        return found
    except Exception:
        return []


def apply_generic_dlls(bin_dir):
    """Hide the chip-specific ggml-cpu DLLs (move them to
    bin/cpu-backup/) so the loader falls to the plain
    ggml-cpu-x64.dll — the Windows half of the fallback.
    The DLLs are MOVED, never deleted: the old setup stays
    on disk until the new one is proven, and restore brings
    it back. Returns (moved_names, error_or_None). Never
    raises."""
    moved = []
    try:
        root = Path(bin_dir)
        backup = root / _CPU_BACKUP_DIR
        try:
            backup.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            return moved, ("could not make the backup folder "
                           "for the chip-specific graphics "
                           "libraries (%s)" % exc)
        for path in _chip_dlls(root):
            try:
                dest = backup / path.name
                if dest.exists():
                    # Already hidden once (a previous fallback
                    # that was never restored): the copy in
                    # backup/ IS the old setup, so drop the
                    # duplicate from bin/ by moving it over.
                    # (os.replace keeps exactly one copy.)
                    os.replace(str(path), str(dest))
                else:
                    shutil.move(str(path), str(dest))
                moved.append(path.name)
            except Exception as exc:
                return moved, ("could not move %s aside (%s)"
                               % (path.name, exc))
        return moved, None
    except Exception as exc:
        return moved, str(exc)


def restore_chip_dlls(bin_dir):
    """Bring the chip-specific ggml-cpu DLLs back from
    bin/cpu-backup/ (the fast runner again). Returns
    (restored_names, error_or_None). Never raises."""
    restored = []
    try:
        root = Path(bin_dir)
        backup = root / _CPU_BACKUP_DIR
        if not backup.is_dir():
            return restored, None
        for path in sorted(backup.glob("ggml-cpu-*.dll")):
            try:
                dest = root / path.name
                if dest.exists():
                    os.replace(str(path), str(dest))
                else:
                    shutil.move(str(path), str(dest))
                restored.append(path.name)
            except Exception as exc:
                return restored, ("could not restore %s (%s)"
                                 % (path.name, exc))
        return restored, None
    except Exception as exc:
        return restored, str(exc)


def sync_cpu_dlls(base, runner):
    """Make the DLL set on disk match the runner choice
    (Windows only; a no-op elsewhere). "generic" hides the
    chip DLLs, "fast" brings them back. Idempotent: calling
    it twice changes nothing the second time. Returns
    (changed_names, error_or_None). Never raises."""
    try:
        if os.name != "nt":
            return [], None
        root = Path(base) if base is not None else BASE
        bin_dir = root / "bin"
        if runner == "generic":
            return apply_generic_dlls(bin_dir)
        return restore_chip_dlls(bin_dir)
    except Exception as exc:
        return [], str(exc)
