"""LoRA / QLoRA fine-tuning + DPO for Wren PC (Nov 15, 2026).

Bunny's order, Nov 15 ~02:03 CST: "Now I really want to get
machine learning on wren for PC as soon as possible." This
module is the training side — the switch and the hardware
gate it stands behind are ``tools/ml_tiering.py`` (already
built in Stage 2).

What it does, in order, for every run:
  1. GATE: the ``ml_training`` switch AND the hardware gate
     must both allow it (``ml_tiering.ml_training_enabled``).
     The gate always wins — on a machine that cannot train,
     nothing here runs, and it says so plainly.
  2. DEPENDENCIES: torch + transformers + peft + trl (+
     accelerate, + bitsandbytes for QLoRA) must be installed.
     They are NOT installed by this module and never
     auto-installed — the owner installs them (the plain
     refusal names the packages). The sandbox has none of
     them and no GPU, so no real run can happen here; the
     code is written to run on a capable PC, and the tests
     prove the orchestration with an injected fake runner.
  3. DATA: examples are provenance-checked
     (``tools/ml_trust`` — only the owner's words, never
     other people's), deduplicated, and versioned. Only
     behaviour (style/format/routines) — never facts.
     Fewer than 100 examples is refused ("too few — use
     few-shot instead", per the research); more than 2,000
     is refused ("split it into batches"). NOTE: there used
     to be a secret scrubber here (``tools/ml_scrubber``);
     Bunny ordered the secret-stripping out Nov 15 ~04:02
     CST, so the owner's words go in as given — the
     provenance check is what stays.
  4. REPLAY: the training set mixes 60-70% new domain
     examples with 30-40% general replay, from
     ``self/ml_replay.jsonl`` when it exists. No nightly
     incremental training on a trickle — accumulate, curate,
     retrain the adapter from the base + replay.
  5. BASE FROZEN: the base model is an HF-format directory
     (config.json + safetensors — NOT the tree's GGUF files,
     which the HF training stack cannot read; the HF-format
     base is a separate download, same model, and the
     refusal says so plainly). Its identity (config hash +
     file sizes) is recorded before the run and checked
     after; if the base moved, the adapter is not
     registered. Full fine-tuning is NEVER allowed on any
     tier — the base never changes, only the adapter does.
  6. RUN: the real GPU work runs in a subprocess
     (``tools/ml_train_run.py``) so a training crash cannot
     take Wren down with it. One run at a time — a lock
     file refuses a second run while one is in progress.
  7. EVAL GATE: the finished adapter is evaluated on
     held-out owner examples (10% of the training set,
     never trained on) plus a general smoke check. It must
     not regress against the previous adapter (or the base,
     for the first run). A failed run is NEVER saved as
     live — it is quarantined, and the run is recorded as
     failed.
  8. VERSION + ROLLBACK: adapters are versioned (adapter +
     base hash + data version + eval results), at least the
     last 3 are kept, and rollback is deleting/loading the
     previous adapter — the base snaps back instantly
     because it was never touched. Deleting an adapter is
     the undo.

DPO (``train_dpo_adapter``): only AFTER an SFT adapter
exists — DPO tunes a policy SFT already shaped, never
first. It trains on READY pairs from ``tools/ml_dpo``
(never a single correction, never a quarantined pair),
needs the policy AND a frozen reference in memory (about
2x the model weights), so DPO on a 7B model needs the
16 GB tier. PPO/RLHF is excluded on-device, per the
research.

What is NOT built here (said plainly, not hidden):
  * Loading an adapter into the live brain. BUILT Nov 23,
    2026 (``tools/ml_export.py`` + ``tools/ml_export_run.py``):
    the export merges the adapter into the base, converts
    it to GGUF and quantizes it to Q4_K_M, and the decide
    slot (``tools/brain.py`` route) runs the active
    adapter's exported GGUF ONLY when the owner picked it
    as the Main brain (Models tab, ``tools/model_picker``)
    — there is no set brain; with no pick, or a pick of
    another brain, the stock 1B decides as before. The
    runner also takes a ``--lora`` adapter
    (``tools/runner.py``), for callers that load an adapter
    at runtime. HONEST: the export has never run live yet
    — no trained adapter exists, and it needs torch/peft/
    transformers + a llama.cpp converter and quantizer,
    which this box does not have. Training alone still
    does not change how Wren talks until an adapter is
    trained, exported, and activated.
  * The live chat hook for DPO pairs (see
    ``tools/ml_dpo``) — pairs enter through the API/CLI.
  * CPU training: the gate refuses it (no usable GPU =
    no training). The research says CPU LoRA above ~3B
    is days and the T430 is not a training machine.

Thresholds below marked CHOSEN are judgement calls from
this build, not measured numbers — they are guesses,
labelled where they sit, and tunable in one place.

Stdlib only in this module (the GPU work is the
subprocess). Never raises.
"""

import hashlib
import json
import os
import sys
import time
from pathlib import Path

from tools import gen_slots
from tools import ml_dpo
from tools import ml_trust
from tools import ml_tiering
from tools import venv_pip
from tools import model_manifest
from tools import safe_io

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
REGISTRY_FILE = SELF_DIR / "ml_training.json"
ADAPTERS_DIR = SELF_DIR / "ml_adapters"
DATA_DIR = SELF_DIR / "ml_data"
REPLAY_FILE = SELF_DIR / "ml_replay.jsonl"
LOCK_FILE = SELF_DIR / "ml_training.lock"
RUNNER_SCRIPT = BASE / "tools" / "ml_train_run.py"

# --- data rules (from the research report, section 1.3).
MIN_EXAMPLES = 100       # below this, few-shot, not training.
MAX_EXAMPLES = 2000      # above this, split into batches.
HELDOUT_FRACTION = 0.10  # held out of every training set.

# --- replay mix (research section 2.2: 60-70% domain /
# 30-40% general is the most practical forgetting
# mitigation).
REPLAY_MIN = 0.30
REPLAY_MAX = 0.40

# --- hyperparameters (research section 1.3: starting
# points, not guarantees).
DEFAULT_RANK = 8
MIN_RANK = 8
MAX_RANK = 16
DEFAULT_ALPHA_MULTIPLIER = 2   # alpha = 2r.
DEFAULT_LR = 2e-4
DEFAULT_EPOCHS = 2
MIN_EPOCHS = 1
MAX_EPOCHS = 3

# --- versions kept (research section 8.3: keep >= 3).
KEEP_VERSIONS = 3

# --- DPO floor (CHOSEN, a guess: 20 ready pairs is the
# smallest batch worth a DPO run; real batches should be
# curated and larger).
MIN_DPO_PAIRS = 20

# --- eval-gate margins (CHOSEN, guesses, tunable here).
# Held-out loss may be at most 5% worse than the previous
# adapter's; with no previous adapter, held-out loss must
# be within 1.5x of training loss (overfitting check).
EVAL_MAX_REGRESSION = 1.05
EVAL_MAX_OVERFIT_RATIO = 1.5
# The general smoke check must answer every prompt — a
# crash on one is a real failure, not noise.
EVAL_GENERAL_MIN_OK = 1.0

# --- one run at a time; a run that does not finish in 6
# hours is killed and recorded as failed (CHOSEN, a guess:
# the research's GPU timings are 30-90 minutes for a
# normal run; 6 hours is headroom, not a promise).
RUN_TIMEOUT_SECONDS = 6 * 3600

_TRAIN_DEPS = ("torch", "transformers", "peft", "trl",
               "accelerate")
_QLORA_DEPS = _TRAIN_DEPS + ("bitsandbytes",)


def _path(base=None, name="ml_training.json"):
    if base:
        return Path(base) / "self" / name
    return SELF_DIR / name


def _load_registry(base=None):
    try:
        data = json.loads(_path(base).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError,
            UnicodeDecodeError):
        return {"adapters": [], "active_id": None, "runs": []}
    if not isinstance(data, dict):
        return {"adapters": [], "active_id": None, "runs": []}
    data.setdefault("adapters", [])
    data.setdefault("active_id", None)
    data.setdefault("runs", [])
    return data


def _save_registry(data, base=None):
    try:
        safe_io.atomic_write_json(_path(base), data)
        return True
    except OSError:
        return False


def _today():
    return time.strftime("%Y-%m-%d")


def _now_stamp():
    """Timestamp with milliseconds — two runs in the same
    second must still get different adapter ids."""
    return time.strftime("%Y%m%d-%H%M%S") + "-%03d" % (
        int(time.time() * 1000) % 1000)


def _sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_examples(examples):
    """One canonical line per example, in a fixed order, so
    the data version is stable across runs."""
    lines = []
    for ex in examples:
        row = {"prompt": ex.get("prompt", ""),
               "completion": ex.get("completion", "")}
        lines.append(json.dumps(row, ensure_ascii=False,
                                sort_keys=True))
    return "\n".join(sorted(lines)) + "\n"


def check_dependencies(method="qlora"):
    """Are the training libraries installed? Returns
    {"ok": bool, "missing": [...], "hint": str}. Never
    raises. Nothing here installs anything."""
    wanted = _QLORA_DEPS if method == "qlora" else _TRAIN_DEPS
    missing = gen_slots.missing_libraries(*wanted)
    if not missing:
        return {"ok": True, "missing": [], "hint": ""}
    return {"ok": False, "missing": list(missing),
            "hint": ("Training libraries are not installed: %s. "
                     "Install them first (%s) — "
                     "Wren never installs them itself."
                     % (", ".join(missing),
                        venv_pip.venv_pip_command(*missing)))}


def training_allowed(base=None, gpu=None, probe=None):
    """(allowed, reason, gate): the switch AND the hardware
    gate, both. The gate always wins. Never raises."""
    try:
        switches_path = _path(base, "switches.json")
        allowed = ml_tiering.ml_training_enabled(
            switches_path=str(switches_path), gpu=gpu, probe=probe)
    except Exception:
        return False, ("I could not check whether training is "
                       "allowed — it stays OFF."), {"allowed": False}
    if allowed:
        gate = ml_tiering.training_gate(gpu=gpu, probe=probe)
        return True, "", gate
    reason = ml_tiering.refusal_reason(gpu=gpu, probe=probe)
    if not reason:
        reason = ("The Machine learning switch is OFF — turn it "
                  "on to train.")
    return False, reason, ml_tiering.training_gate(gpu=gpu, probe=probe)


def _method_for_tier(method, model_size, tier):
    """Is this (method, model size) allowed on this tier?
    Returns (ok, reason). Full fine-tuning is NEVER allowed."""
    if method == "full":
        return False, ("Full fine-tuning is never allowed — it "
                       "would change the base model itself, and "
                       "there is no reliable undo. LoRA/QLoRA "
                       "only.")
    if method not in ("qlora", "lora", "dpo"):
        return False, "Unknown training method %r." % method
    sizes = {"1b": 1, "3b": 3, "7b": 7, "8b": 8}
    if model_size not in sizes:
        return False, ("Unknown model size %r — use 1b, 3b, 7b "
                       "or 8b." % model_size)
    size = sizes[model_size]
    if tier == "small":
        if method in ("qlora", "dpo") and size <= 3:
            return True, ""
        return False, ("This PC can only train 1-3B models "
                       "(QLoRA / DPO) — a %s model needs more "
                       "graphics memory." % model_size)
    if tier == "qlora_7b":
        if method == "qlora" and size <= 8:
            return True, ""
        if method == "dpo" and size <= 3:
            return True, ""
        if method == "lora":
            return False, ("LoRA on a 16-bit base needs at "
                           "least 16 GB of graphics memory — "
                           "this PC has less.")
        return False, ("DPO on a %s model needs the 16 GB tier "
                       "(policy + reference in memory)."
                       % model_size)
    if tier == "lora_16bit":
        return True, ""
    return False, "Training is not allowed on this PC."


def base_identity(base_dir):
    """Identity of an HF-format base model directory:
    {path, config_sha256, files: {name: size}}. Refuses
    (returns None + reason) when it is not an HF-format
    directory. Never raises."""
    try:
        path = Path(base_dir)
        config = path / "config.json"
        if not path.is_dir() or not config.is_file():
            return None, ("That is not a model directory I can "
                          "train from — I need an HF-format model "
                          "folder (config.json + model files), "
                          "not a GGUF file. The tree's GGUF "
                          "models run the chat brain; training "
                          "needs the same model in HF format, "
                          "downloaded separately.")
        config_hash = model_manifest.hash_file(config)
        files = {}
        for item in sorted(path.iterdir()):
            if item.is_file():
                files[item.name] = item.stat().st_size
        return {"path": str(path), "config_sha256": config_hash,
                "files": files}, ""
    except Exception:
        return None, ("I could not read that model directory.")


def build_dataset(examples, name, base=None):
    """Scrub, deduplicate, and version a list of examples
    into self/ml_data/<name>.jsonl. Returns (ok, message,
    info_or_None) where info holds path, data_version,
    counts. Never raises."""
    try:
        if not isinstance(examples, list):
            return False, "The training data is not a list.", None
        if len(examples) < MIN_EXAMPLES:
            return False, ("Only %d examples — too few to train "
                           "on. Below 100, few-shot prompting is "
                           "cheaper and safer than training."
                           % len(examples)), None
        if len(examples) > MAX_EXAMPLES:
            return False, ("%d examples is too many for one run "
                           "— split it into batches of %d or "
                           "fewer." % (len(examples), MAX_EXAMPLES)), None
        cleaned = []
        seen = set()
        dropped = 0
        # Provenance (Nov 15, trust model): the owner's words
        # pass, and so do a trusted person's words — a
        # stranger's never do. The list is read here, so a
        # person the owner trusted yesterday counts today.
        try:
            from tools import trust as _trustmod
            _trusted = _trustmod.list_trusted(base)
        except Exception:
            _trusted = []
        for ex in examples:
            ok, reason = ml_trust.check_example(ex, trusted=_trusted)
            if not ok:
                dropped += 1
                continue
            key = _sha256_text(_canonical_examples([ex]))
            if key in seen:
                dropped += 1
                continue
            seen.add(key)
            cleaned.append(ex)
        if len(cleaned) < MIN_EXAMPLES:
            return False, ("Only %d examples survived the "
                           "provenance check and deduplication "
                           "— too few to train on (%d dropped)."
                           % (len(cleaned), dropped)), None
        data_dir = (Path(base) / "self" / "ml_data" if base
                    else DATA_DIR)
        data_dir.mkdir(parents=True, exist_ok=True)
        safe_name = "".join(ch if ch.isalnum() or ch in "-_"
                            else "-" for ch in str(name or "batch"))
        path = data_dir / (safe_name + ".jsonl")
        canonical = _canonical_examples(cleaned)
        safe_io.atomic_write(path, canonical)
        info = {"path": str(path),
                "data_version": _sha256_text(canonical)[:16],
                "examples": len(cleaned), "dropped": dropped}
        return True, ("Dataset ready: %d examples, %d dropped "
                      "in the provenance check / dedup."
                      % (len(cleaned), dropped)), info
    except Exception:
        return False, ("I could not build that dataset."), None


def build_training_set(domain_path, replay_path=None, base=None,
                       seed=""):
    """Mix domain + replay into train/held-out splits.
    Returns (ok, message, info_or_None). The mix is 60-70%
    domain / 30-40% general replay when replay data exists;
    without it the run is recorded with replay_ratio 0 and a
    warning — allowed, not silent. Never raises."""
    try:
        domain = _read_jsonl(domain_path)
        if not domain:
            return False, "The domain dataset is empty.", None
        replay = _read_jsonl(replay_path) if replay_path else []
        if replay:
            target_replay = min(REPLAY_MAX, max(
                REPLAY_MIN,
                len(replay) / float(len(domain) + len(replay))))
            n_replay = int(round(
                len(domain) * target_replay / (1 - target_replay)))
            n_replay = min(n_replay, len(replay))
        else:
            n_replay = 0
        mixed = list(domain) + list(replay[:n_replay])
        mixed.sort(key=lambda row: _sha256_text(
            json.dumps(row, sort_keys=True) + seed))
        n_held = max(1, int(round(len(mixed) * HELDOUT_FRACTION)))
        heldout = mixed[:n_held]
        train = mixed[n_held:]
        ratio = (len(replay[:n_replay]) / float(len(mixed))
                 if mixed else 0.0)
        info = {"train": train, "heldout": heldout,
                "replay_ratio": ratio,
                "domain_examples": len(domain),
                "replay_examples": n_replay,
                "warning": ("" if replay else
                            "No replay data — forgetting risk is "
                            "higher without it.")}
        return True, "", info
    except Exception:
        return False, ("I could not build the training set."), None


def _read_jsonl(path):
    rows = []
    try:
        for line in Path(path).read_text(
                encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return []
    return rows


def _acquire_lock(base=None):
    """One run at a time. Returns (ok, reason). A lock whose
    process is gone is stale and is cleared."""
    path = _path(base, "ml_training.lock")
    try:
        if path.is_file():
            try:
                pid = int(path.read_text(
                    encoding="utf-8").strip())
            except (ValueError, OSError):
                pid = None
            if pid:
                try:
                    os.kill(pid, 0)
                    return False, ("A training run is already "
                                   "in progress (process %d) — "
                                   "one run at a time." % pid)
                except OSError:
                    pass
            try:
                path.unlink()
            except OSError:
                pass
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write(path, str(os.getpid()))
        return True, ""
    except OSError:
        return False, "I could not take the training lock."


def _release_lock(base=None):
    try:
        _path(base, "ml_training.lock").unlink()
    except OSError:
        pass


def _eval_gate(result, baseline_eval):
    """Does this adapter pass the eval gate? Returns
    (passed, reason). ``result`` holds train_loss,
    heldout_loss, general_ok, general_total. ``baseline_eval``
    is the previous adapter's eval (or None for the first
    run). Thresholds are the CHOSEN margins at the top of
    this module. Never raises."""
    try:
        train_loss = float(result.get("train_loss", 0) or 0)
        held_loss = float(result.get("heldout_loss", 0) or 0)
        general_ok = int(result.get("general_ok", 0) or 0)
        general_total = int(result.get("general_total", 0) or 0)
    except (TypeError, ValueError):
        return False, "The training run returned no usable scores."
    if held_loss <= 0 or train_loss <= 0:
        return False, "The training run returned no usable scores."
    if baseline_eval:
        try:
            base_held = float(baseline_eval.get("heldout_loss", 0)
                              or 0)
        except (TypeError, ValueError):
            base_held = 0
        if base_held > 0 and held_loss > base_held * EVAL_MAX_REGRESSION:
            return False, ("Held-out loss %.4f is worse than the "
                           "current adapter's %.4f — the new "
                           "adapter is quarantined, not live."
                           % (held_loss, base_held))
    elif held_loss > train_loss * EVAL_MAX_OVERFIT_RATIO:
        return False, ("Held-out loss %.4f is far worse than "
                       "training loss %.4f — the adapter "
                       "overfitted, so it is quarantined, not "
                       "live." % (held_loss, train_loss))
    if general_total > 0:
        ratio = general_ok / float(general_total)
        if ratio < EVAL_GENERAL_MIN_OK:
            return False, ("The general smoke check failed "
                           "(%d of %d prompts answered) — the "
                           "adapter is quarantined, not live."
                           % (general_ok, general_total))
    return True, ""


def _record_run(registry, kind, method, model_size, data_version,
                examples, replay_ratio, result, adapter_id, reason):
    registry.setdefault("runs", []).append({
        "id": _now_stamp(), "date": _today(), "kind": kind,
        "method": method, "model_size": model_size,
        "data_version": data_version, "examples": examples,
        "replay_ratio": replay_ratio, "result": result,
        "adapter_id": adapter_id, "reason": reason})
    return registry


def _register_adapter(registry, adapter_id, version, base_id,
                      method, rank, alpha, lr, epochs, model_size,
                      data_version, examples, replay_ratio,
                      eval_result, status, path):
    registry.setdefault("adapters", []).append({
        "id": adapter_id, "version": version,
        "created": _today(), "base_model": base_id.get("path", ""),
        "base_sha256": base_id.get("config_sha256", ""),
        "method": method, "rank": rank, "alpha": alpha, "lr": lr,
        "epochs": epochs, "model_size": model_size,
        "data_version": data_version, "examples": examples,
        "replay_ratio": replay_ratio, "eval": eval_result,
        "status": status, "path": path})
    return registry


def _subprocess_runner(spec, base=None):
    """The real GPU runner: a subprocess so a training crash
    cannot take Wren down. Returns the runner's result dict,
    or {"ok": False, "reason": ...}. Never raises."""
    try:
        import subprocess
        spec_path = _path(base, "ml_run_spec.json")
        result_path = _path(base, "ml_run_result.json")
        safe_io.atomic_write_json(spec_path, spec)
        try:
            proc = subprocess.run(
                [sys.executable, str(RUNNER_SCRIPT),
                 "--spec", str(spec_path),
                 "--result", str(result_path)],
                capture_output=True, text=True,
                timeout=RUN_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            return {"ok": False,
                    "reason": ("The training run did not finish "
                               "in 6 hours — it was stopped and "
                               "nothing was saved as live.")}
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "")[-500:]
            return {"ok": False,
                    "reason": ("The training run failed: %s"
                               % (tail.strip() or
                                  "no error message"))}
        try:
            result = json.loads(result_path.read_text(
                encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {"ok": False,
                    "reason": ("The training run finished but "
                               "left no result file.")}
        if not isinstance(result, dict):
            return {"ok": False,
                    "reason": "The training run returned a bad result."}
        return result
    except Exception:
        return {"ok": False,
                "reason": "I could not start the training run."}


def _next_version(registry):
    versions = [int(a.get("version", 0))
                for a in registry.get("adapters", [])]
    return (max(versions) + 1) if versions else 1


def _adapter_dir(base, adapter_id):
    """Where an adapter lives. The runner creates the
    directory when it saves the adapter — this only names
    it, so a failed run leaves no empty directory behind."""
    return (Path(base) / "self" / "ml_adapters" / adapter_id
            if base else ADAPTERS_DIR / adapter_id)


def train_adapter(data_file, base_dir, model_size="3b",
                  method="qlora", rank=DEFAULT_RANK,
                  epochs=DEFAULT_EPOCHS, lr=DEFAULT_LR,
                  base=None, gpu=None, probe=None,
                  runner=None, switches_path=None):
    """Train one LoRA/QLoRA adapter. Returns
    (ok, message, adapter_id_or_None). The full orchestration
    — gate, deps, data, replay, base check, run, eval gate,
    version, register. Never raises. ``runner`` is injected
    by tests; the default is the real subprocess runner."""
    try:
        allowed, reason, gate = training_allowed(
            base=base, gpu=gpu, probe=probe)
        if switches_path is not None:
            try:
                allowed = ml_tiering.ml_training_enabled(
                    switches_path=str(switches_path),
                    gpu=gpu, probe=probe)
                if not allowed:
                    reason = ml_tiering.refusal_reason(
                        gpu=gpu, probe=probe) or (
                        "The Machine learning switch is OFF — turn it on in the Switches tab to train.")
            except Exception:
                allowed = False
                reason = "I could not check the switch."
        if not allowed:
            return False, reason, None
        ok, reason = _method_for_tier(method, model_size,
                                      gate.get("tier", "none"))
        if not ok:
            return False, reason, None
        if rank < MIN_RANK or rank > MAX_RANK:
            return False, ("Rank must be %d-%d."
                           % (MIN_RANK, MAX_RANK)), None
        if epochs < MIN_EPOCHS or epochs > MAX_EPOCHS:
            return False, ("Epochs must be %d-%d."
                           % (MIN_EPOCHS, MAX_EPOCHS)), None
        deps = check_dependencies(method)
        if not deps["ok"]:
            return False, deps["hint"], None
        base_id, reason = base_identity(base_dir)
        if base_id is None:
            return False, reason, None
        ok, reason, mixed = build_training_set(
            data_file, replay_path=(REPLAY_FILE if not base else
                                    Path(base) / "self"
                                    / "ml_replay.jsonl"),
            base=base, seed="")
        if not ok:
            return False, reason, None
        total = len(mixed["train"]) + len(mixed["heldout"])
        if total < MIN_EXAMPLES:
            return False, ("Only %d examples in the training "
                           "set — too few to train on."
                           % total), None
        if total > MAX_EXAMPLES:
            return False, ("%d examples is too many for one run "
                           "— split it into batches of %d or "
                           "fewer." % (total, MAX_EXAMPLES)), None
        locked, reason = _acquire_lock(base)
        if not locked:
            return False, reason, None
        try:
            registry = _load_registry(base)
            data_version = _sha256_text(_canonical_examples(
                mixed["train"] + mixed["heldout"]))[:16]
            adapter_id = "adapter-%s-%s" % (
                _now_stamp(), _sha256_text(
                    base_id["config_sha256"] + data_version
                    + method + str(rank) + str(epochs))[:8])
            out_dir = _adapter_dir(base, adapter_id)
            spec = {"kind": "sft", "method": method,
                    "model_size": model_size, "rank": rank,
                    "alpha": rank * DEFAULT_ALPHA_MULTIPLIER,
                    "lr": lr, "epochs": epochs,
                    "base_dir": base_id["path"],
                    "train": mixed["train"],
                    "heldout": mixed["heldout"],
                    "out_dir": str(out_dir)}
            run = (runner or _subprocess_runner)(spec, base)
            if not isinstance(run, dict) or not run.get("ok"):
                _record_run(registry, "sft", method, model_size,
                            data_version, total,
                            mixed["replay_ratio"], "failed", None,
                            (run or {}).get("reason", "no result")
                            if isinstance(run, dict) else "no result")
                _save_registry(registry, base)
                return False, ((run or {}).get(
                    "reason", "The training run failed.")
                    if isinstance(run, dict)
                    else "The training run failed."), None
            after_id, after_reason = base_identity(base_dir)
            if (after_id is None
                    or after_id.get("config_sha256")
                    != base_id.get("config_sha256")
                    or after_id.get("files") != base_id.get("files")):
                _record_run(registry, "sft", method, model_size,
                            data_version, total,
                            mixed["replay_ratio"], "failed", None,
                            "The base model changed during the "
                            "run — nothing was saved as live.")
                _save_registry(registry, base)
                return False, ("The base model changed during "
                               "the run — nothing was saved as "
                               "live."), None
            active = _active_adapter(registry)
            baseline = active.get("eval") if active else None
            passed, eval_reason = _eval_gate(run, baseline)
            version = _next_version(registry)
            status = "inactive" if passed else "quarantined"
            _register_adapter(registry, adapter_id, version,
                              base_id, method, rank,
                              rank * DEFAULT_ALPHA_MULTIPLIER,
                              lr, epochs, model_size, data_version,
                              total, mixed["replay_ratio"],
                              {"train_loss": run.get("train_loss"),
                               "heldout_loss": run.get("heldout_loss"),
                               "general_ok": run.get("general_ok"),
                               "general_total": run.get("general_total")},
                              status, str(out_dir))
            _record_run(registry, "sft", method, model_size,
                        data_version, total,
                        mixed["replay_ratio"],
                        "ok" if passed else "failed",
                        adapter_id,
                        "" if passed else eval_reason)
            _save_registry(registry, base)
            if not passed:
                return False, eval_reason, adapter_id
            warning = (" " + mixed["warning"]
                       if mixed.get("warning") else "")
            return True, ("Adapter %s trained and eval-gated "
                          "(held-out loss %.4f). It is saved but "
                          "not live yet — activate it to use it.%s"
                          % (adapter_id, run.get("heldout_loss", 0),
                             warning)), adapter_id
        finally:
            _release_lock(base)
    except Exception:
        try:
            _release_lock(base)
        except Exception:
            pass
        return False, "Training failed before it started.", None


def train_dpo_adapter(base_adapter_id, model_size="3b",
                      rank=DEFAULT_RANK, epochs=DEFAULT_EPOCHS,
                      lr=DEFAULT_LR, base=None, gpu=None,
                      probe=None, runner=None,
                      switches_path=None):
    """DPO on top of an SFT adapter. Returns
    (ok, message, adapter_id_or_None). Refuses plainly when
    there is no SFT adapter to start from, when there are
    too few READY pairs, or when the gate/switch/deps say
    no. DPO never runs before SFT. Never raises."""
    try:
        allowed, reason, gate = training_allowed(
            base=base, gpu=gpu, probe=probe)
        if switches_path is not None:
            try:
                allowed = ml_tiering.ml_training_enabled(
                    switches_path=str(switches_path),
                    gpu=gpu, probe=probe)
                if not allowed:
                    reason = ml_tiering.refusal_reason(
                        gpu=gpu, probe=probe) or (
                        "The Machine learning switch is OFF — turn it on in the Switches tab to train.")
            except Exception:
                allowed = False
                reason = "I could not check the switch."
        if not allowed:
            return False, reason, None
        ok, reason = _method_for_tier("dpo", model_size,
                                      gate.get("tier", "none"))
        if not ok:
            return False, reason, None
        registry = _load_registry(base)
        sft = None
        for row in registry.get("adapters", []):
            if row.get("id") == base_adapter_id:
                sft = row
                break
        if sft is None:
            return False, ("DPO needs an SFT adapter to start "
                           "from, and I do not have one with "
                           "that id — train an SFT adapter "
                           "first."), None
        if sft.get("method") not in ("qlora", "lora"):
            return False, ("That adapter is not an SFT adapter — "
                           "DPO starts from SFT, never from "
                           "another DPO run."), None
        if sft.get("status") == "quarantined":
            return False, ("That SFT adapter is quarantined — "
                           "DPO cannot start from it."), None
        pairs = ml_dpo.ready_pairs(base=base)
        if len(pairs) < MIN_DPO_PAIRS:
            return False, ("Only %d ready correction pairs — "
                           "DPO needs at least %d. Single "
                           "corrections never train alone."
                           % (len(pairs), MIN_DPO_PAIRS)), None
        deps = check_dependencies("dpo")
        if not deps["ok"]:
            return False, deps["hint"], None
        base_id, reason = base_identity(sft.get("base_model", ""))
        if base_id is None:
            return False, reason, None
        locked, reason = _acquire_lock(base)
        if not locked:
            return False, reason, None
        try:
            # 90/10 split, deterministic by pair id — the
            # held-out pairs are never trained on, so the
            # eval gate measures something real.
            ordered = sorted(pairs, key=lambda p: p["id"])
            n_held = max(1, int(round(len(ordered) * 0.10)))
            held_pairs = ordered[:n_held]
            train_pairs = ordered[n_held:]
            data_version = _sha256_text("".join(
                sorted(p["id"] for p in pairs)))[:16]
            adapter_id = "adapter-dpo-%s-%s" % (
                _now_stamp(), _sha256_text(
                    sft["id"] + data_version)[:8])
            out_dir = _adapter_dir(base, adapter_id)
            spec = {"kind": "dpo", "method": "dpo",
                    "model_size": model_size, "rank": rank,
                    "alpha": rank * DEFAULT_ALPHA_MULTIPLIER,
                    "lr": lr, "epochs": epochs,
                    "base_dir": base_id["path"],
                    "sft_adapter_dir": sft.get("path", ""),
                    "pairs": train_pairs,
                    "heldout_pairs": held_pairs,
                    "out_dir": str(out_dir)}
            run = (runner or _subprocess_runner)(spec, base)
            if not isinstance(run, dict) or not run.get("ok"):
                _record_run(registry, "dpo", "dpo", model_size,
                            data_version, len(pairs), 0.0,
                            "failed", None,
                            (run or {}).get("reason", "no result")
                            if isinstance(run, dict) else "no result")
                _save_registry(registry, base)
                return False, ((run or {}).get(
                    "reason", "The DPO run failed.")
                    if isinstance(run, dict)
                    else "The DPO run failed."), None
            active = _active_adapter(registry)
            baseline = active.get("eval") if active else None
            passed, eval_reason = _eval_gate(run, baseline)
            version = _next_version(registry)
            status = "inactive" if passed else "quarantined"
            _register_adapter(registry, adapter_id, version,
                              base_id, "dpo", rank,
                              rank * DEFAULT_ALPHA_MULTIPLIER,
                              lr, epochs, model_size, data_version,
                              len(pairs), 0.0,
                              {"train_loss": run.get("train_loss"),
                               "heldout_loss": run.get("heldout_loss"),
                               "general_ok": run.get("general_ok"),
                               "general_total": run.get("general_total")},
                              status, str(out_dir))
            _record_run(registry, "dpo", "dpo", model_size,
                        data_version, len(pairs), 0.0,
                        "ok" if passed else "failed",
                        adapter_id,
                        "" if passed else eval_reason)
            _save_registry(registry, base)
            if not passed:
                return False, eval_reason, adapter_id
            return True, ("DPO adapter %s trained and eval-gated "
                          "(held-out loss %.4f). It is saved but "
                          "not live yet — activate it to use it."
                          % (adapter_id, run.get("heldout_loss", 0))
                          ), adapter_id
        finally:
            _release_lock(base)
    except Exception:
        try:
            _release_lock(base)
        except Exception:
            pass
        return False, "The DPO run failed before it started.", None


def _active_adapter(registry):
    active_id = registry.get("active_id")
    if not active_id:
        return None
    for row in registry.get("adapters", []):
        if row.get("id") == active_id:
            return row
    return None


def activate_adapter(adapter_id, base=None, gpu=None, probe=None,
                     switches_path=None):
    """Make an adapter the live one. Refuses quarantined
    adapters and refused gates. Returns (ok, message).
    The switch + gate are checked here too — an adapter
    does not go live while training is switched off."""
    try:
        allowed, reason, _gate = training_allowed(
            base=base, gpu=gpu, probe=probe)
        if switches_path is not None:
            try:
                allowed = ml_tiering.ml_training_enabled(
                    switches_path=str(switches_path),
                    gpu=gpu, probe=probe)
            except Exception:
                allowed = False
        if not allowed:
            return False, reason or ("The Machine learning "
                                     "switch is OFF.")
        registry = _load_registry(base)
        for row in registry.get("adapters", []):
            if row.get("id") == adapter_id:
                if row.get("status") == "quarantined":
                    return False, ("That adapter is quarantined "
                                   "— it failed its eval gate and "
                                   "can never go live.")
                if row.get("status") == "rolled_back":
                    return False, ("That adapter was rolled back "
                                   "— train a new one instead of "
                                   "re-using it.")
                registry["active_id"] = adapter_id
                row["status"] = "active"
                for other in registry.get("adapters", []):
                    if (other.get("id") != adapter_id
                            and other.get("status") == "active"):
                        other["status"] = "inactive"
                if not _save_registry(registry, base):
                    return False, "I could not save that change."
                return True, "Adapter %s is now live." % adapter_id
        return False, "I do not have an adapter with that id."
    except Exception:
        return False, "I could not activate that adapter."


def rollback_adapter(base=None):
    """Undo: the live adapter goes back to the previous good
    one (or to the base model alone when there is none).
    The rolled-back adapter is kept on disk for inspection,
    never deleted by this. Returns (ok, message)."""
    try:
        registry = _load_registry(base)
        active = _active_adapter(registry)
        if active is None:
            return False, "No adapter is live to roll back from."
        active["status"] = "rolled_back"
        candidates = [row for row in registry.get("adapters", [])
                      if row.get("status") in ("inactive", "active")
                      and row.get("id") != active["id"]]
        candidates.sort(key=lambda r: int(r.get("version", 0)),
                        reverse=True)
        if candidates:
            nxt = candidates[0]
            nxt["status"] = "active"
            registry["active_id"] = nxt["id"]
            msg = ("Rolled back to adapter %s."
                   % nxt["id"])
        else:
            registry["active_id"] = None
            msg = ("Rolled back to the base model alone — no "
                   "adapter is live now.")
        if not _save_registry(registry, base):
            return False, "I could not save that change."
        return True, msg
    except Exception:
        return False, "I could not roll back."


def delete_adapter(adapter_id, base=None):
    """Delete an adapter's files and registry row — the
    undo. Refuses to delete the live adapter (roll back
    first). Returns (ok, message)."""
    try:
        registry = _load_registry(base)
        if registry.get("active_id") == adapter_id:
            return False, ("That adapter is live — roll back "
                           "first, then delete it.")
        for index, row in enumerate(registry.get("adapters", [])):
            if row.get("id") == adapter_id:
                path = row.get("path", "")
                try:
                    import shutil
                    if path and Path(path).is_dir():
                        shutil.rmtree(path)
                except OSError:
                    pass
                del registry["adapters"][index]
                if not _save_registry(registry, base):
                    return False, "I could not save that change."
                return True, "Adapter %s deleted." % adapter_id
        return False, "I do not have an adapter with that id."
    except Exception:
        return False, "I could not delete that adapter."


def prune_adapters(base=None, keep=KEEP_VERSIONS):
    """Keep the newest ``keep`` adapters plus the live one;
    delete older inactive ones. Returns (deleted_count, kept).
    Never raises."""
    try:
        registry = _load_registry(base)
        active_id = registry.get("active_id")
        rows = sorted(registry.get("adapters", []),
                      key=lambda r: int(r.get("version", 0)),
                      reverse=True)
        keep_ids = {row.get("id") for row in rows[:keep]}
        if active_id:
            keep_ids.add(active_id)
        deleted = 0
        for row in list(registry.get("adapters", [])):
            if row.get("id") not in keep_ids:
                ok, _msg = delete_adapter(row.get("id"), base=base)
                if ok:
                    deleted += 1
                    registry = _load_registry(base)
        return deleted, len(registry.get("adapters", []))
    except Exception:
        return 0, 0


def list_adapters(base=None):
    """All adapters, newest first."""
    rows = _load_registry(base).get("adapters", [])
    return sorted(rows, key=lambda r: int(r.get("version", 0)),
                  reverse=True)


def status(base=None, gpu=None, probe=None):
    """Plain status: switch, gate, live adapter, counts.
    Never raises."""
    try:
        allowed, reason, gate = training_allowed(
            base=base, gpu=gpu, probe=probe)
        registry = _load_registry(base)
        active = _active_adapter(registry)
        counts = ml_dpo.pair_counts(base=base)
        return {"allowed": allowed, "reason": reason,
                "tier": gate.get("tier", "none"),
                "methods": gate.get("methods", []),
                "machine": gate.get("machine", ""),
                "active_adapter": (active or {}).get("id"),
                "adapters": len(registry.get("adapters", [])),
                "runs": len(registry.get("runs", [])),
                "dpo_pairs_ready": counts.get("ready", 0),
                "dpo_pairs_waiting": counts.get("quarantined", 0)}
    except Exception:
        return {"allowed": False,
                "reason": "I could not check training status.",
                "tier": "none", "methods": [], "machine": "",
                "active_adapter": None, "adapters": 0, "runs": 0,
                "dpo_pairs_ready": 0, "dpo_pairs_waiting": 0}
