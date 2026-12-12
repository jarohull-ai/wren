"""Adapter -> GGUF export for Wren PC (Nov 23, 2026).

This is the separate build the training module names as
not built (``tools/ml_training.py``, "What is NOT built
here"): it takes an eval-gated PEFT adapter from
``self/ml_adapters/`` and the HF-format base it was trained
from, and produces a runnable Q4_K_M GGUF decide brain.

SHAPE — one shape only, the merged GGUF. The adapter is
merged into the base, the merged model is converted to
GGUF, and the result is quantized to Q4_K_M — one
self-contained file that loads through the existing server
path (``tools/runner.py`` check + start), the same path
every other brain already takes, including the plain-runner
hardware-swap fallback. The ``--lora`` flag exists in the
runner (plumbing for callers that need adapter-at-runtime),
but the decide slot activates through the merged file, not
through it: a LoRA adapter at runtime needs a second
GGUF-format conversion and keeps the stock base and the
adapter in lockstep, while the merged file is one file with
nothing to keep in sync.

The live brain file and the base are NEVER overwritten:
the export writes a NEW file under the adapter's own
``exported/`` directory. Activation is the existing
registry pointer (``activate_adapter`` in
``tools/ml_training``) + a server restart — the decide
slot (``tools/brain.py`` route) runs the active adapter's
export ONLY when the owner picked it as the Main brain
(Models tab, ``tools/model_picker``); with no pick, or a
pick of another brain, the stock 1B decides as before.
There is no set brain: the trained brain is a pickable
choice in the Models dropdowns, never an automatic
switch. Rollback is pointing back
(``rollback_adapter``) and deleting the export is the
undo; the base never changes.

HONEST LIMIT — READ THIS: this code has NEVER RUN in
this sandbox (no torch/peft/transformers, no llama.cpp
converter or quantizer here) and cannot run on her T430.
It is written from the HF/PEFT and llama.cpp APIs as
documented and must be run once on a capable GPU PC
(the training box) before anyone claims it works. The
orchestrator refuses plainly when the libraries or the
converter/quantizer are missing, the eval gate refuses
quarantined adapters, and the decide slot falls back to
the stock brain unless the owner picked the trained
brain — so a broken export fails LOUD, never silent, and
never leaves Wren without a decide brain.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from tools import gen_slots
from tools import ml_tiering
from tools import ml_training as _ml
from tools import model_manifest
from tools import safe_io
from tools import venv_pip

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
RUNNER_SCRIPT = BASE / "tools" / "ml_export_run.py"

# Same headroom as a training run: merge + convert +
# quantize of a 1B is well under an hour on the training
# box; 6 hours is headroom, not a promise.
EXPORT_TIMEOUT_SECONDS = _ml.RUN_TIMEOUT_SECONDS

# The decide brains Wren ships are Q4_K_M; the export
# matches them by default.
EXPORT_QUANT = "Q4_K_M"
ALLOWED_QUANTS = ("Q4_K_M", "Q4_0", "Q5_K_M", "Q8_0", "F16")

_EXPORT_DEPS = ("torch", "transformers", "peft")


def _export_dir(base, adapter_id):
    """Where this adapter's exports live: a NEW directory
    under the adapter's own folder, never the live brain
    file and never the base."""
    return _ml._adapter_dir(base, adapter_id) / "exported"


def _export_filename(adapter_id, model_size, quant):
    return "trained-%s-%s-%s.gguf" % (model_size, adapter_id,
                                      quant)


def find_export_tools(base=None, is_windows=None):
    """Locate the llama.cpp converter + quantizer.

    Search order: HELPER_LLAMA_CPP_DIR, a llama.cpp
    checkout beside the tree, /tmp/llama.cpp (ephemeral —
    a restart wipes it, so it is only ever a hint), and
    next to the installed runner binary (a llama.cpp build
    keeps llama-quantize beside llama-server). Returns
    {"converter": str|None, "quantizer": str|None,
    "hint": str}. ``is_windows`` is injectable for tests
    (defaults to os.name == "nt"); do not monkeypatch os.name
    instead — pathlib dispatches on it and breaks. Never
    raises, never downloads anything.

    NOTE: tools/install_runner.sh builds only the
    llama-server target — it does NOT build llama-quantize
    and does not fetch the converter script. On the
    training box the notebook (or the owner) provides a
    llama.cpp checkout with the llama-quantize target
    built, or sets HELPER_LLAMA_CPP_DIR to it.
    """
    try:
        roots = []
        env_dir = os.environ.get("HELPER_LLAMA_CPP_DIR", "")
        if env_dir:
            roots.append(Path(env_dir))
        roots.append(BASE / "llama.cpp")
        roots.append(BASE.parent / "llama.cpp")
        roots.append(Path("/tmp/llama.cpp"))
        converter = None
        for root in roots:
            cand = root / "convert_hf_to_gguf.py"
            try:
                if cand.is_file():
                    converter = str(cand)
                    break
            except OSError:
                continue
        quantizer = None
        qnames = ["llama-quantize", "llama-quantize.exe"]
        qdirs = []
        for root in roots:
            qdirs.append(root / "build" / "bin")
            qdirs.append(root / "build-generic" / "bin")
            qdirs.append(root)
        try:
            from tools import runner as _runner
            for kind in ("cpu", "gpu"):
                try:
                    srv = _runner.find_server(kind=kind)
                except Exception:
                    srv = None
                if srv and srv.get("path"):
                    qdirs.append(Path(srv["path"]).parent)
        except Exception:
            pass
        try:
            from tools import runner as _runner
        except Exception:
            _runner = None
        for qdir in qdirs:
            for name in qnames:
                try:
                    cand = qdir / name
                    if _runner is not None:
                        runnable = _runner.is_runnable_file(
                            cand, is_windows=is_windows)
                    else:
                        # The runner module could not be imported
                        # (essentially impossible in the app): fall
                        # back to the old exec-bit check rather
                        # than finding nothing.
                        runnable = (cand.is_file()
                                    and os.access(cand, os.X_OK))
                    if runnable:
                        quantizer = str(cand)
                        break
                except OSError:
                    continue
            if quantizer:
                break
        if quantizer is None:
            which = shutil.which("llama-quantize")
            if which:
                quantizer = which
        missing = []
        if converter is None:
            missing.append("convert_hf_to_gguf.py")
        if quantizer is None:
            missing.append("llama-quantize")
        if not missing:
            return {"converter": converter,
                    "quantizer": quantizer, "hint": ""}
        return {"converter": converter, "quantizer": quantizer,
                "hint": ("The export tools are missing: %s. "
                         "The export needs a llama.cpp checkout "
                         "with the llama-quantize target built — "
                         "clone llama.cpp, build llama-quantize, "
                         "and set HELPER_LLAMA_CPP_DIR to the "
                         "checkout, then try again."
                         % ", ".join(missing))}
    except Exception:
        return {"converter": None, "quantizer": None,
                "hint": ("I could not look for the export tools "
                         "— a llama.cpp checkout with "
                         "convert_hf_to_gguf.py and a built "
                         "llama-quantize is needed first.")}


def check_export_dependencies():
    """Are the export libraries AND tools present? Returns
    {"ok": bool, "missing": [...], "hint": str}. Never
    raises. Nothing here installs anything."""
    missing = list(gen_slots.missing_libraries(*_EXPORT_DEPS))
    tools = find_export_tools()
    if tools["converter"] is None:
        missing.append("convert_hf_to_gguf.py")
    if tools["quantizer"] is None:
        missing.append("llama-quantize")
    if not missing:
        return {"ok": True, "missing": [], "hint": ""}
    parts = []
    libs = [m for m in missing
            if m in _EXPORT_DEPS]
    if libs:
        parts.append("Export libraries are not installed: %s. "
                     "Install them first (%s) — Wren never "
                     "installs them itself."
                     % (", ".join(libs),
                        venv_pip.venv_pip_command(*libs)))
    if tools["hint"]:
        parts.append(tools["hint"])
    return {"ok": False, "missing": missing,
            "hint": " ".join(parts)}


def _verify_export(path):
    """Is this file a whole GGUF? Returns (ok, info_or_
    reason): info holds path, sha256, size. Light on
    purpose — magic + size + hash; the server's own
    check runs again at load time, and the decide slot
    re-checks before routing. Never raises."""
    try:
        p = Path(path)
        if not p.is_file():
            return False, ("The exported brain is not there: %s."
                           % path)
        size = p.stat().st_size
        if size <= 0:
            return False, ("The exported brain is empty: %s."
                           % path)
        with open(p, "rb") as fh:
            if fh.read(4) != b"GGUF":
                return False, ("The exported file is not a GGUF "
                               "brain — its first bytes are wrong.")
        return True, {"path": str(p),
                      "sha256": model_manifest.hash_file(p),
                      "size": size}
    except Exception:
        return False, ("I could not read the exported brain.")


def _subprocess_exporter(spec, base=None):
    """The real GPU-box exporter: a subprocess so a merge /
    convert / quantize crash cannot take Wren down.
    Returns the exporter's result dict, or
    {"ok": False, "reason": ...}. Never raises."""
    try:
        spec_path = _ml._path(base, "ml_export_spec.json")
        result_path = _ml._path(base, "ml_export_result.json")
        safe_io.atomic_write_json(spec_path, spec)
        try:
            proc = subprocess.run(
                [sys.executable, str(RUNNER_SCRIPT),
                 "--spec", str(spec_path),
                 "--result", str(result_path)],
                capture_output=True, text=True,
                timeout=EXPORT_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            return {"ok": False,
                    "reason": ("The export did not finish in 6 "
                               "hours — it was stopped and nothing "
                               "was saved as live.")}
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "")[-500:]
            return {"ok": False,
                    "reason": ("The export failed: %s"
                               % (tail.strip() or
                                  "no error message"))}
        try:
            result = json.loads(result_path.read_text(
                encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {"ok": False,
                    "reason": ("The export finished but left no "
                               "result file.")}
        if not isinstance(result, dict):
            return {"ok": False,
                    "reason": "The export returned a bad result."}
        return result
    except Exception:
        return {"ok": False,
                "reason": "I could not start the export."}


def export_adapter(adapter_id, base_dir, base=None, gpu=None,
                   probe=None, switches_path=None, runner=None,
                   quant=EXPORT_QUANT):
    """Export one eval-gated adapter to a runnable Q4_K_M
    GGUF decide brain. Returns (ok, message, info_or_None)
    where info holds path, sha256, size, quant. Never
    raises. ``runner`` is injected by tests; the default is
    the real subprocess exporter."""
    try:
        if quant not in ALLOWED_QUANTS:
            return False, ("Quant %r is not one I export — use "
                           "one of %s."
                           % (quant, ", ".join(ALLOWED_QUANTS))), None
        allowed, reason, _gate = _ml.training_allowed(
            base=base, gpu=gpu, probe=probe)
        if switches_path is not None:
            try:
                allowed = ml_tiering.ml_training_enabled(
                    switches_path=str(switches_path),
                    gpu=gpu, probe=probe)
                if not allowed:
                    reason = ml_tiering.refusal_reason(
                        gpu=gpu, probe=probe) or (
                        "The Machine learning switch is OFF — turn "
                        "it on in the Switches tab to export.")
            except Exception:
                allowed = False
                reason = "I could not check the switch."
        if not allowed:
            return False, reason, None
        registry = _ml._load_registry(base)
        row = None
        for item in registry.get("adapters", []):
            if item.get("id") == adapter_id:
                row = item
                break
        if row is None:
            return False, ("I do not have an adapter with that "
                           "id — train one first."), None
        if row.get("status") == "quarantined":
            return False, ("That adapter is quarantined — it "
                           "failed its eval gate and can never go "
                           "live, so it is never exported."), None
        if row.get("status") == "rolled_back":
            return False, ("That adapter was rolled back — train "
                           "a new one instead of exporting it."
                           ), None
        adapter_dir = _ml._adapter_dir(base, adapter_id)
        try:
            has_config = (adapter_dir / "adapter_config.json"
                          ).is_file()
            has_weights = (
                (adapter_dir / "adapter_model.safetensors"
                 ).is_file()
                or (adapter_dir / "adapter_model.bin").is_file())
        except OSError:
            has_config = has_weights = False
        if not (has_config and has_weights):
            return False, ("That adapter's files are missing "
                           "(adapter_config.json + weights) — it "
                           "cannot be exported."), None
        base_id, reason = _ml.base_identity(base_dir)
        if base_id is None:
            return False, reason, None
        deps = check_export_dependencies()
        if not deps["ok"]:
            return False, deps["hint"], None
        locked, reason = _ml._acquire_lock(base)
        if not locked:
            return False, reason, None
        try:
            tools = find_export_tools()
            out_dir = _export_dir(base, adapter_id)
            out_path = out_dir / _export_filename(
                adapter_id, row.get("model_size", "1b"), quant)
            spec = {"adapter_dir": str(adapter_dir),
                    "base_dir": base_id["path"],
                    "out_path": str(out_path),
                    "quant": quant,
                    "converter": tools["converter"],
                    "quantizer": tools["quantizer"]}
            run = (runner or _subprocess_exporter)(spec, base)
            if not isinstance(run, dict) or not run.get("ok"):
                _ml._record_run(registry, "export",
                                row.get("method", ""),
                                row.get("model_size", ""),
                                row.get("data_version", ""), 0, 0.0,
                                "failed", adapter_id,
                                (run or {}).get("reason", "no result")
                                if isinstance(run, dict)
                                else "no result")
                _ml._save_registry(registry, base)
                return False, ((run or {}).get(
                    "reason", "The export failed.")
                    if isinstance(run, dict)
                    else "The export failed."), None
            after_id, _after_reason = _ml.base_identity(base_dir)
            if (after_id is None
                    or after_id.get("config_sha256")
                    != base_id.get("config_sha256")
                    or after_id.get("files") != base_id.get("files")):
                _ml._record_run(registry, "export",
                                row.get("method", ""),
                                row.get("model_size", ""),
                                row.get("data_version", ""), 0, 0.0,
                                "failed", adapter_id,
                                "The base model changed during the "
                                "export — nothing was saved as "
                                "live.")
                _ml._save_registry(registry, base)
                return False, ("The base model changed during "
                               "the export — nothing was saved as "
                               "live."), None
            ok, verified = _verify_export(out_path)
            if not ok:
                _ml._record_run(registry, "export",
                                row.get("method", ""),
                                row.get("model_size", ""),
                                row.get("data_version", ""), 0, 0.0,
                                "failed", adapter_id, verified)
                _ml._save_registry(registry, base)
                return False, verified, None
            row["export"] = {
                "path": verified["path"],
                "sha256": verified["sha256"],
                "size": verified["size"],
                "quant": quant,
                "date": _ml._today(),
                "base_sha256": base_id.get("config_sha256", "")}
            _ml._record_run(registry, "export",
                            row.get("method", ""),
                            row.get("model_size", ""),
                            row.get("data_version", ""), 0, 0.0,
                            "ok", adapter_id, "")
            _ml._save_registry(registry, base)
            info = dict(row["export"])
            info["adapter_id"] = adapter_id
            return True, ("Adapter %s exported to %s (%s, %d "
                          "bytes). It is saved but not live yet — "
                          "activate the adapter to use it."
                          % (adapter_id, verified["path"], quant,
                             verified["size"])), info
        finally:
            _ml._release_lock(base)
    except Exception:
        try:
            _ml._release_lock(base)
        except Exception:
            pass
        return False, "The export failed before it started.", None


def active_exported_brain(base=None):
    """The live adapter's exported brain, when one is live
    AND the exported file is still there and whole.
    Returns {"path", "adapter_id", "sha256", "quant",
    "date"} or None. Never raises — anything missing or
    unreadable means 'no trained brain', and the caller
    falls back to the stock brain."""
    try:
        registry = _ml._load_registry(base)
        active = _ml._active_adapter(registry)
        if active is None:
            return None
        export = active.get("export") or {}
        path = export.get("path", "")
        if not path:
            return None
        ok, verified = _verify_export(path)
        if not ok:
            return None
        return {"path": verified["path"],
                "adapter_id": active.get("id", ""),
                "sha256": verified["sha256"],
                "quant": export.get("quant", EXPORT_QUANT),
                "date": export.get("date", "")}
    except Exception:
        return None
