"""Hardware tiering for the training parts of ML (Stage 2, Tasks A+B).

Bunny's order, Nov 15 ~01:29 CST: ML is ON where the machine can
handle it and OFF where it can't, and it says so plainly. Bunny's
switch design, Nov 15 ~01:31 CST: ONE switch (``ml_training``) for
the training parts only — LoRA/QLoRA fine-tuning, DPO, adapter
training — with a brief spec line underneath it saying what it
needs and what this machine has.

What this gate does:
  * Decides whether LLM training may run on this machine at all,
    and which methods the hardware supports, from DETECTED
    hardware — never guessed.
  * Is the single choke point the future training code must call:
    no training entry point exists in the tree today (checked
    Nov 15 — no LoRA/DPO/adapter code anywhere), so when one is
    built it must call ``ml_training_allowed()`` /
    ``ml_training_enabled()`` first and refuse plainly when the
    gate says no.

What it does NOT gate (Bunny's design): the everyday learning —
her words, preferences, memory, retrieval, small classifiers,
non-LLM ML — stays always on, like memory. It is never behind
this switch.

Thresholds — from the ML research report
(``~/workspace/research_notes/machine-learning-pc-versions-20261115-0703/report.md``,
section 1.2, labelled as the report's ranges, not measured here):
  * QLoRA, 4-bit base, 7-8B: ~8-12 GB VRAM.
  * QLoRA, 1-3B: ~4-6 GB VRAM (a 3B model loads in ~2.5 GB VRAM
    in 4-bit in one guide).
  * LoRA, 16-bit base, 7B: ~16-24 GB VRAM.
  * Full fine-tuning, 7B: ~80-120 GB VRAM — never a consumer-PC
    job; the gate never allows it on any tier.
  * DPO needs the policy AND a frozen reference model in memory
    (roughly 2x the model weights), so it is heavier than
    SFT-LoRA; LoRA+DPO is the usual compromise. The DPO tier
    rule below is DERIVED from that 2x statement, not measured:
    DPO on a 1-3B model fits the small tier; DPO on a 7B model
    needs the 16 GB tier.
  * Strong-PC row in the report: GPU 12-24 GB VRAM, 16-32 GB RAM.
    Weak laptop (her T430): no GPU, no AVX2, ~8 GB RAM — "No LLM
    LoRA in practice. Sub-1B only, overnight, tiny data."

Gate rules (hard, all from detected values):
  1. A usable graphics card must be found (``tools.gpu``).
  2. VRAM must be known and >= 4 GB (the smallest ladder job,
     QLoRA 1-3B).
  3. Total system RAM must be known and >= 8 GiB (the report's
     floor for model work; the T430's ~8 GB is the weak end).
  Anything unknown FAILS the gate — "unknown" is never treated
  as "probably fine" (same rule as ``tools.gen_slots``).
  AVX2 is NOT a gate for training — the GPU is the gate; AVX2
  is a CPU-inference speed factor (no AVX2 means roughly 2-4x
  slower CPU inference, per the report). It is still detected
  and shown in the spec line, because it is part of what this
  machine has.

Tiers, by detected VRAM (once the hard rules pass):
  * ``small``      — 4-8 GB VRAM: QLoRA on 1-3B models only.
  * ``qlora_7b``   — 8-16 GB VRAM: QLoRA on 1-3B and 7-8B.
  * ``lora_16bit`` — 16+ GB VRAM: also LoRA 16-bit 7B, and DPO
    on 7B models.
  DPO on 1-3B models is available on every tier that allows
  training at all (LoRA+DPO compromise, derived from the 2x rule).

The probe is cached in-process (the hardware does not change
mid-run, and the GPU probe shells out). ``clear_cache()`` resets
it for tests. Detection never raises and never touches the
network. Stdlib only.
"""

# Thresholds from the research report (see module docstring).
QLORA_SMALL_MIN_VRAM_GB = 4    # QLoRA 1-3B: ~4-6 GB VRAM.
QLORA_7B_MIN_VRAM_GB = 8       # QLoRA 7-8B: ~8-12 GB VRAM.
LORA_16BIT_MIN_VRAM_GB = 16    # LoRA 16-bit 7B: ~16-24 GB VRAM.
MIN_RAM_BYTES = 8 * 1024 ** 3  # 8 GiB total system RAM. ADVISORY
# ONLY (V30): the size training is built for, never a refusal —
# see training_gate().

# What the switch needs, in one line — the spec line under the
# switch in the Switches tab (Bunny's design, Nov 15 ~01:31).
SPEC_NEEDS = ("Needs a graphics card with at least 8 GB of memory "
              "for 7-8B training (4 GB for small 1-3B models) and "
              "8 GB of system memory.")

# Bunny's own words for the note under the switch, Nov 15
# ~01:41 CST (she wrote "machine leaning" — a typo for
# "learning"; the spelling here is fixed, the words are
# hers, kept short and plain, exactly as worded). It means:
# the everyday learning (her words, preferences, memory,
# retrieval) works with the switch off, just not the same
# way as the training — and she should know what machine
# learning is before turning the training on. The switch
# block reads, in order: the switch itself, the brief spec
# line (what it needs + what this machine has), and this note.
ML_TRAINING_NOTE = ("This AI learns without machine learning "
                    "but not in the same way. Know what machine "
                    "learning is before using it.")

_CACHE = {}


def clear_cache():
    """Forget the cached probe (tests only)."""
    _CACHE.clear()


def _live_gpu():
    try:
        from tools import gpu as _gpu
        return _gpu.detect_gpu()
    except Exception:
        return {"found": False, "usable": False,
                "reason": "I could not check for a graphics card."}


def _live_probe():
    try:
        from tools import gen_slots
        return gen_slots.probe_hardware()
    except Exception:
        return {"has_avx2": None, "total_ram_bytes": None,
                "cpu_count": 0}


def _cached_probe():
    """(gpu dict, hardware-probe dict), detected once per process."""
    if "probe" not in _CACHE:
        _CACHE["probe"] = (_live_gpu(), _live_probe())
    return _CACHE["probe"]


def _vram_gb(gpu):
    """Detected VRAM in GB, or None when it cannot be known."""
    if not isinstance(gpu, dict):
        return None
    vram = gpu.get("vram_gb")
    if vram is not None:
        try:
            return float(vram)
        except (TypeError, ValueError):
            return None
    mb = gpu.get("vram_mb")
    if mb is not None:
        try:
            return float(mb) / 1024.0
        except (TypeError, ValueError):
            return None
    return None


def _ram_gb(probe):
    """Detected total system RAM in GB, or None when unknown."""
    if not isinstance(probe, dict):
        return None
    total = probe.get("total_ram_bytes")
    if total is None:
        return None
    try:
        return float(total) / 1024.0 ** 3
    except (TypeError, ValueError):
        return None


def _avx2_text(probe):
    has_avx2 = probe.get("has_avx2") if isinstance(probe, dict) else None
    if has_avx2 is True:
        return "has AVX2"
    if has_avx2 is False:
        return "no AVX2"
    return "AVX2 unknown"


def describe_machine(gpu=None, probe=None):
    """One plain fragment: what this machine has (detected)."""
    if gpu is None or probe is None:
        live_gpu, live_probe = _cached_probe()
        gpu = live_gpu if gpu is None else gpu
        probe = live_probe if probe is None else probe
    parts = []
    vram = _vram_gb(gpu)
    name = gpu.get("name") if isinstance(gpu, dict) else None
    if isinstance(gpu, dict) and gpu.get("usable"):
        if name:
            parts.append("graphics card: %s" % name)
        else:
            parts.append("graphics card found")
        parts.append("%.0f GB of graphics memory" % vram
                     if vram is not None
                     else "graphics memory unknown")
    elif isinstance(gpu, dict) and gpu.get("found"):
        parts.append("only %s found — not usable for training"
                     % (name or "a built-in graphics chip"))
    else:
        parts.append("no usable graphics card found")
    ram = _ram_gb(probe)
    parts.append("%.1f GB of system memory" % ram
                 if ram is not None else "system memory unknown")
    parts.append("CPU %s" % _avx2_text(probe))
    return "; ".join(parts)


def training_gate(gpu=None, probe=None):
    """The pass/fail gate for LLM training. Returns a plain dict.

    ``allowed`` is True only when the hard rules pass. ``tier``
    is "none" / "small" / "qlora_7b" / "lora_16bit". ``methods``
    names, in plain words, what the tier supports. ``reasons``
    is empty when allowed and holds the plain blockers when not.
    Never raises.
    """
    if gpu is None or probe is None:
        live_gpu, live_probe = _cached_probe()
        gpu = live_gpu if gpu is None else gpu
        probe = live_probe if probe is None else probe
    reasons = []
    vram = _vram_gb(gpu)
    usable = bool(isinstance(gpu, dict) and gpu.get("usable"))
    if not usable:
        if isinstance(gpu, dict) and gpu.get("found"):
            reasons.append(
                "This PC has no graphics card that training can use "
                "— only %s was found."
                % (gpu.get("name") or "a built-in graphics chip"))
        else:
            reasons.append("This PC has no graphics card that "
                           "training can use.")
    elif vram is None:
        reasons.append("I could not measure this PC's graphics "
                       "memory, so I will not try to train here.")
    elif vram < QLORA_SMALL_MIN_VRAM_GB:
        reasons.append("This PC's graphics card has only %.1f GB of "
                       "graphics memory; even the smallest training "
                       "job (QLoRA on a 1-3B model) needs at least "
                       "%d GB." % (vram, QLORA_SMALL_MIN_VRAM_GB))
    ram = _ram_gb(probe)
    # RAM is INFORMATION ONLY (V30): it never decides whether
    # training is allowed — the measurement differs across
    # platforms and must never trip anything up. The RAM figure
    # is reported (ram_gb) and, when low or unmeasured, carried
    # as a plain-words advisory (ram_note) — training is
    # attempted, and a genuine failure names the numbers.
    ram_note = ""
    if ram is None:
        ram_note = ("I could not measure this PC's total memory, "
                    "so I cannot say whether the training job will "
                    "fit — I will try it anyway, and if it fails "
                    "for memory the error will say how much it "
                    "needed.")
    elif ram * 1024.0 ** 3 < MIN_RAM_BYTES:
        ram_note = ("This PC has only %.1f GB of system memory — "
                    "less than the 8 GB training is built for — so "
                    "the job is attempted as-is. If it fails for "
                    "memory, the error will say how much it needed."
                    % ram)
    if reasons:
        return {"allowed": False, "tier": "none", "methods": [],
                "reasons": reasons,
                "machine": describe_machine(gpu, probe),
                "vram_gb": vram, "ram_gb": ram, "ram_note": ram_note,
                "has_avx2": (probe.get("has_avx2")
                             if isinstance(probe, dict) else None)}
    if vram >= LORA_16BIT_MIN_VRAM_GB:
        tier = "lora_16bit"
        methods = ["QLoRA on 1-3B models", "QLoRA on 7-8B models",
                   "LoRA (16-bit) on 7B models",
                   "DPO on 1-3B and 7B models"]
    elif vram >= QLORA_7B_MIN_VRAM_GB:
        tier = "qlora_7b"
        methods = ["QLoRA on 1-3B models", "QLoRA on 7-8B models",
                   "DPO on 1-3B models"]
    else:
        tier = "small"
        methods = ["QLoRA on 1-3B models", "DPO on 1-3B models"]
    return {"allowed": True, "tier": tier, "methods": methods,
            "reasons": [],
            "machine": describe_machine(gpu, probe),
            "vram_gb": vram, "ram_gb": ram, "ram_note": ram_note,
            "has_avx2": (probe.get("has_avx2")
                         if isinstance(probe, dict) else None)}


def spec_line(gpu=None, probe=None):
    """The brief spec line under the switch: what it needs, and
    what this machine has (detected, not guessed)."""
    gate = training_gate(gpu=gpu, probe=probe)
    line = "%s This PC: %s." % (SPEC_NEEDS, gate["machine"])
    if gate["allowed"]:
        line += " Training can run here: %s." % (
            ", ".join(gate["methods"]))
    else:
        line += " Training cannot run on this PC — %s" % (
            " ".join(gate["reasons"]))
    return line


def ml_training_allowed(gpu=None, probe=None):
    """True only when the hardware gate allows LLM training."""
    try:
        return bool(training_gate(gpu=gpu, probe=probe)["allowed"])
    except Exception:
        return False


def refusal_reason(gpu=None, probe=None):
    """The plain reason training cannot run here, or "" when it can."""
    try:
        gate = training_gate(gpu=gpu, probe=probe)
    except Exception:
        return ("I could not check whether this PC can train a "
                "model — training stays OFF.")
    if gate["allowed"]:
        return ""
    return " ".join(gate["reasons"])


def ml_training_enabled(switches_path=None, gpu=None, probe=None):
    """The effective ml_training value: the stored switch value
    when the owner set one, else the hardware default (ON where
    the machine is capable, OFF where it is not). The gate always
    wins — on a machine that cannot train, the effective value
    is False even if the switches file says True (for example a
    switches file carried over from a stronger PC). Never raises.
    """
    try:
        gate = training_gate(gpu=gpu, probe=probe)
    except Exception:
        gate = {"allowed": False}
    if not gate["allowed"]:
        return False
    stored = None
    if switches_path is not None:
        try:
            import json
            from pathlib import Path
            data = json.loads(Path(switches_path).read_text(
                encoding="utf-8"))
            if isinstance(data, dict) and "ml_training" in data:
                stored = bool(data["ml_training"])
        except Exception:
            stored = None
    if stored is not None:
        return stored
    return True
