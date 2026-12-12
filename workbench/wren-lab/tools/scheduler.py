"""All-slots scheduler (Bunny, Nov 13 ~18:58 CST) — the decider
that plans a job across the three brains PLUS the specialist
slots on purpose, instead of overlap only happening by
accident.

What it does, in plain words: the owner (or Wren itself) hands
it a list of jobs — talk to a brain, ask the coder, ask the
security slot, ask the vision slot, ask the reasoner, make a
tune, draw a picture — and the scheduler measures the machine
(RAM, CPU cores) and decides, per job, what runs together and
what waits a moment. Jobs that can run together go in a wave
(at most three language models generating at once, always);
jobs that cannot fit wait for the next wave; a tune or a
picture runs on its own step, never as a permanent parallel
generator; on a weak machine everything runs one at a time,
with the plain reason why.

The rules, all inherited, none re-invented:
- SIMULTANEITY IS REQUIRED (Bunny's own words): the
  scheduler decides HOW parallel the machine can be — it
  NEVER serializes what the machine can run together. On a
  strong machine the three brains genuinely generate at the
  same time, plus a specialist in the same wave when its job
  comes up.
- Cap: at most THREE language models generating at once (the
  Nov 10 parallel-multitasking research, section 2.1). The
  three brains are the three; a specialist job fits into the
  plan — it waits for a slot or runs as one of the three,
  never a fourth or fifth simultaneous generator. Four or
  five at once is not a plan — it is a way to run out of RAM
  and CPU at the same time.
- RAM-gated, per job: the plan adds up the resident cost of
  the models the jobs in the plan actually use (duplicates
  count once), plus the system headroom, and compares it
  with measured RAM. A job that does not fit waits or fails
  plainly with the numbers, and the rest still run.
- VRAM-gated, per model (GPU support, Nov 14): when the
  machine has a usable graphics card AND the owner picked
  the graphics-card runner AND its binary is installed, each
  language model is placed on the card or on the CPU by
  tools/gpu.place_models — a model goes on the card only when
  its estimated size fits the measured VRAM with 1 GB
  headroom kept free, filling in input order; the rest stay
  on the CPU with the numbers in the reason. No card, no
  pick, no binary, or unmeasurable VRAM means every model
  CPU, exactly as before. The placement is recorded per job
  ("device", "device_reason") and the runner starts the card
  binary with -ngl 999 for card models; a model that is
  already loaded stays on the server it started on. The
  waves themselves do not change: a wave may mix card and
  CPU models, since each is its own server process.
- Cores gate (research section 4.1, step 3): fewer than four
  physical cores means sequential generation, even if the
  RAM fits — two cores cannot generate from two models and
  listen at the same time without everything crawling. Her
  T430 stays sequential by design, with a plain reason
  naming the cores. Nothing to set.
- NO new switch: the five parallel switches (tools/two_model.
  py: parallel_all master + parallel_listen/watch/respond/
  act, all default OFF) stay the controls. The scheduler
  runs together only when those switches allow it; anything
  less runs sequentially, and the reason says so.
- Same walls: master OFF = nothing runs,
  not even one job at a time. One brain failing never stops the rest: a failed brain's
  tasks hand to Brain 1, then any loaded brain; a failed
  specialist job fails plainly (no other model pretends to
  be that specialist) and the rest still run. All-fail is a
  plain error, never a crash.
- Music and picture are on-demand generation models (their
  own engines, not the brain runner): a tune or a picture
  runs when asked, on its own step, then unloads. They never
  sit generating alongside the brains.
- Chemistry, physics and engineering have NO slots — this
  module invents none for them. (Their tasks route to the
  reasoner/brain chains in tools/brain.py, as today.)
- Results merge in plain words, each part labelled with the
  brain or slot that ACTUALLY ran it (tools/parallel_brains.
  merge_results).

How the work is split with tools/parallel_brains.py: that
module owns the three-brain run (shape, loading, concurrent
generation, merging). This module owns the PLAN: measuring
the machine, deciding together vs sequential, grouping jobs
into waves of at most three, and running the waves — brain
jobs through parallel_brains' own generation path (one
generation function for every language model, so the
per-server lock behaviour is identical), specialist jobs
through their slots, GEN jobs through their runners.

Stdlib only (concurrent.futures for the threads, subprocess
only for the Windows core count). Never raises: every public
function returns a dict, and a failure is a plain reason
inside it.
"""

import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools import brain
from tools import gpt4all_backend
from tools import gpu
from tools import image_gen
from tools import model_picker
from tools import music_gen
from tools import parallel_brains
from tools import runner
from tools import slots
from tools import two_model

BASE = Path(__file__).resolve().parent.parent

# The hard cap: never more than three language models
# generating at the same instant (research section 2.1).
MAX_LLM_AT_ONCE = 3

# Fewer physical cores than this means sequential generation,
# even when the RAM fits (research section 4.1, step 3).
MIN_PHYSICAL_CORES_FOR_TOGETHER = 4

# Specialist slots the scheduler can plan jobs for. These are
# the GGUF slots in tools/slots.py, minus the main brain (the
# brain jobs cover that) and minus Signal (plain tools, no
# model — the brain calls those directly, as today).
SPECIALIST_SLOTS = ("coder", "security", "vision", "reasoner")

# Specialist slot -> the brain task that routes to it
# (tools/brain.py TASK_SLOTS, via tools/slots.py _GGUF_TASK).
_SPECIALIST_TASK = {
    "coder": "code",
    "security": "security",
    "vision": "vision",
    "reasoner": "reason",
}

# Generation-model jobs: their own engines, on demand only.
GEN_KINDS = ("music", "picture")
_GEN_SWITCH = {"music": "music_gen", "picture": "image_gen"}

# CLI prefixes: "coder:fix this" / "music:calm tune" /
# "picture:a cat" / "brain2:hello". Anything else is a plain
# brain job.
_CLI_KINDS = {"brain": "brain", "brain2": "brain",
              "brain3": "brain", "coder": "specialist",
              "security": "specialist", "vision": "specialist",
              "reasoner": "specialist", "music": "music",
              "picture": "picture"}


def _route_identity(route):
    """What identifies a resolved route's file: the on-disk
    path when there is one, else the file name. The same
    helper parallel_brains uses, inlined here so this module
    does not reach into its privates. Never raises."""
    try:
        on_disk = (route or {}).get("on_disk") or {}
        return on_disk.get("path") or (route or {}).get("file")
    except Exception:
        return None


def cpu_cores():
    """How many CPU cores this machine has, measured, not
    guessed. Returns {"cores", "physical", "how"}: "cores" is
    the count, or None when it could not be measured;
    "physical" is True when the count is physical cores,
    False when it is only logical CPUs; "how" says where the
    number came from, in plain words. Never raises.

    Linux reads /proc/cpuinfo (distinct physical-id + core-id
    pairs — the real cores, not the hyperthreads). Windows
    asks wmic for NumberOfCores. Anything else falls back to
    os.cpu_count(), which counts logical CPUs and says so."""
    try:
        pairs = set()
        try:
            phys = core = None
            with open("/proc/cpuinfo", encoding="utf-8",
                      errors="ignore") as f:
                for line in f:
                    if line.startswith("physical id"):
                        phys = line.split(":", 1)[1].strip()
                    elif line.startswith("core id"):
                        core = line.split(":", 1)[1].strip()
                    elif not line.strip():
                        if phys is not None and core is not None:
                            pairs.add((phys, core))
                        phys = core = None
                if phys is not None and core is not None:
                    pairs.add((phys, core))
        except Exception:
            pairs = set()
        if pairs:
            return {"cores": len(pairs), "physical": True,
                    "how": "physical cores from /proc/cpuinfo"}
        try:
            out = subprocess.run(
                ["wmic", "cpu", "get", "NumberOfCores", "/value"],
                capture_output=True, text=True, timeout=10)
            total = 0
            for line in (out.stdout or "").splitlines():
                line = line.strip()
                if line.lower().startswith("numberofcores="):
                    try:
                        total += int(line.split("=", 1)[1].strip())
                    except Exception:
                        pass
            if total > 0:
                return {"cores": total, "physical": True,
                        "how": "physical cores from wmic"}
        except Exception:
            pass
        count = os.cpu_count()
        if count:
            return {"cores": count, "physical": False,
                    "how": ("logical CPUs from os.cpu_count() — "
                            "physical cores could not be measured")}
        return {"cores": None, "physical": False,
                "how": "CPU cores could not be measured"}
    except Exception:
        return {"cores": None, "physical": False,
                "how": "CPU cores could not be measured"}


def _specialist_label(slot):
    """The plain label for a specialist slot ("Programming",
    "Security", "Vision", "Reasoner"). Never raises."""
    try:
        found = slots.find_slot(slot)
        if found:
            return found.get("label") or slot
    except Exception:
        pass
    return slot


def _gen_estimate_gb(kind, gen_estimates=None):
    """The estimated resident RAM for a generation job, in GB.
    A caller-supplied estimate wins (tests); otherwise the
    runner's own estimate for the picked variant, else the
    module's default estimate. Never raises."""
    try:
        if isinstance(gen_estimates, dict) and \
                gen_estimates.get(kind) is not None:
            return float(gen_estimates[kind])
        runner_obj = (music_gen.get_music_runner()
                      if kind == "music"
                      else image_gen.get_image_runner())
        est = getattr(runner_obj, "estimated_resident_gb", None)
        if est is None:
            est = (music_gen.ESTIMATED_RESIDENT_GB
                   if kind == "music"
                   else image_gen.ESTIMATED_RESIDENT_GB)
        return float(est)
    except Exception:
        return None


def parse_cli_job(text):
    """One CLI job string into a job dict: "coder:fix this"
    is a specialist job, "music:calm tune" a music job,
    "picture:a cat" a picture job, "brain2:hello" a Brain 2
    job, and anything else (including a colon that is not a
    known kind, like "note: hello") a plain brain job. Never
    raises."""
    try:
        raw = str(text or "").strip()
        if ":" in raw:
            prefix, rest = raw.split(":", 1)
            prefix = prefix.strip().lower()
            if prefix in _CLI_KINDS and rest.strip():
                kind = _CLI_KINDS[prefix]
                job = {"kind": kind, "prompt": rest.strip()}
                if kind == "brain":
                    job["slot"] = prefix
                elif kind == "specialist":
                    job["slot"] = prefix
                return job
        return {"kind": "brain", "prompt": raw}
    except Exception:
        return {"kind": "brain", "prompt": str(text or "")}


def _normalise_jobs(jobs):
    """Jobs into shape: a list of dicts with "kind", "prompt",
    "slot", "capability", "max_tokens", "temperature". A brain
    job with no slot gets the next brain in order (Brain 1, 2,
    3, then round again) — the same assignment
    parallel_brains uses. A job that is not a dict, or names
    an unknown kind or slot, is kept with a "bad" reason and
    becomes a failed part later — never silently dropped.
    Never raises."""
    out = []
    try:
        items = list(jobs or [])
    except Exception:
        items = []
    slot_turn = 0
    for raw in items:
        if not isinstance(raw, dict):
            out.append({"kind": "brain", "prompt": "",
                        "slot": "brain", "capability": None,
                        "max_tokens": None, "temperature": 0.7,
                        "bad": "that piece was not a job — "
                               "nothing ran for it."})
            continue
        kind = str(raw.get("kind") or "brain").strip().lower()
        prompt = raw.get("prompt") or ""
        if kind not in ("brain", "specialist") + GEN_KINDS:
            out.append({"kind": kind, "prompt": prompt,
                        "slot": raw.get("slot"),
                        "capability": None, "max_tokens": None,
                        "temperature": 0.7,
                        "bad": ("there is no job kind called %r — "
                                "brain, coder, security, vision, "
                                "reasoner, music and picture are "
                                "the kinds." % kind)})
            continue
        if kind == "brain":
            slot = (raw.get("slot") or "").strip()
            if slot not in parallel_brains.BRAIN_SLOT_KEYS:
                if slot:
                    out.append({"kind": "brain", "prompt": prompt,
                                "slot": "brain", "capability": None,
                                "max_tokens": None,
                                "temperature": 0.7,
                                "bad": ("there is no brain slot "
                                        "called %r — the brains are "
                                        "Brain 1, Brain 2 and Brain "
                                        "3." % slot)})
                    continue
                slot = parallel_brains.BRAIN_SLOT_KEYS[
                    slot_turn % len(parallel_brains.BRAIN_SLOT_KEYS)]
                slot_turn += 1
            capability = raw.get("capability") or None
            if capability is not None:
                capability = str(capability).strip() or None
            if capability is not None and capability not in \
                    two_model.PARALLEL_CAPABILITIES:
                out.append({"kind": "brain", "prompt": prompt,
                            "slot": slot, "capability": capability,
                            "max_tokens": raw.get("max_tokens"),
                            "temperature": raw.get("temperature", 0.7),
                            "bad": ("there is no parallel capability "
                                    "called %r — listen, watch, "
                                    "respond and act are the four."
                                    % capability)})
                continue
            out.append({"kind": "brain", "prompt": prompt,
                        "slot": slot, "capability": capability,
                        "max_tokens": raw.get("max_tokens"),
                        "temperature": raw.get("temperature", 0.7)})
            continue
        if kind == "specialist":
            slot = (raw.get("slot") or "").strip().lower()
            if slot not in SPECIALIST_SLOTS:
                out.append({"kind": "specialist", "prompt": prompt,
                            "slot": slot or None,
                            "capability": None, "max_tokens": None,
                            "temperature": 0.7,
                            "bad": ("there is no specialist slot "
                                    "called %r — coder, security, "
                                    "vision and reasoner are the "
                                    "four." % slot)})
                continue
            out.append({"kind": "specialist", "prompt": prompt,
                        "slot": slot, "capability": None,
                        "max_tokens": raw.get("max_tokens"),
                        "temperature": raw.get("temperature", 0.7)})
            continue
        # GEN jobs: music / picture.
        extra = {}
        if kind == "music":
            extra["duration_s"] = raw.get("duration_s")
            extra["label"] = "Music"
        if kind == "picture":
            extra["seed"] = raw.get("seed")
            extra["size"] = raw.get("size")
            extra["label"] = "Picture"
        job = {"kind": kind, "prompt": prompt, "slot": kind,
               "capability": None, "max_tokens": None,
               "temperature": 0.7}
        job.update(extra)
        out.append(job)
    return out


def _route_cost_gb(route):
    """The estimated resident RAM for a resolved route, in
    GB, or None when it cannot be worked out. Never raises."""
    try:
        on_disk = (route or {}).get("on_disk") or {}
        if on_disk.get("gb") is None or route.get("context") is None:
            return None
        return brain.resident_cost_gb(on_disk["gb"],
                                      route["context"])
    except Exception:
        return None


def plan(jobs, switches, models_dir=None, base=None, ram_gb=None,
         cores=None, gen_estimates=None, gpu_info=None,
         gpu_binary=None, gpu_enabled=None):
    """Plan a job list: measure the machine, decide together
    vs sequential, and group the jobs into waves.

    Returns {"blocked", "blocked_reason", "mode", "reason",
    "waves", "failed", "ram_gb", "total_gb", "cores",
    "cores_physical", "brains", "gpu"}:
    - "mode" is "together" only when every gate passes: the
      parallel switches allow it, the jobs in the plan fit in
      measured RAM (distinct models counted once, plus the
      system headroom), and the machine has at least four
      physical cores. Anything else is "sequential" with the
      plain reason naming the blocker — except master OFF,
      which BLOCKS the plan entirely
      (blocked=True: nothing runs, not even one job at a
      time).
    - "waves" is the run order: each wave is {"kind": "llm"
      or "gen", "jobs": [...], "reason": str}. An LLM wave
      holds at most three language-model jobs; a GEN wave
      holds exactly one tune/picture job, on its own step.
      In sequential mode every wave holds exactly one job.
      Every language-model job also carries "device"
      ("gpu" or "cpu") and "device_reason": where that model
      runs, and why — decided by the VRAM gate
      (tools/gpu.place_models).
    - "gpu" is the graphics-card summary: what card was
      found (or that there is none), its measured VRAM,
      whether the owner picked the card runner, and whether
      the card binary is installed.
    - "failed" is the jobs that cannot run at all in this
      plan (unknown kind/slot, no model on disk, a GEN switch
      off, a GEN job that does not fit in the RAM left) — each
      with its plain reason. They never enter a wave, and the
      rest of the plan still runs.
    ``gpu_info`` / ``gpu_binary`` / ``gpu_enabled`` are test
    hooks (a detection dict, a binary-present bool, a choice
    bool); with none, the machine is detected live.
    Never raises."""
    try:
        s = switches or {}
        out = {"blocked": False, "blocked_reason": "",
               "mode": "sequential", "reason": "", "waves": [],
               "failed": [], "ram_gb": None, "total_gb": None,
               "cores": None, "cores_physical": False,
               "brains": [], "gpu": {}}
        if s.get("master") is False:
            out["blocked"] = True
            out["blocked_reason"] = (
                "Master switch is OFF — nothing runs, not even " "one job at a time, until it is back on. Turn the Master switch on in the Switches tab.")
            out["reason"] = out["blocked_reason"]
            return out
        items = _normalise_jobs(jobs)
        if not items:
            out["reason"] = "There were no jobs to plan."
            return out
        # Structural problems fail at plan time, with the
        # reason attached — the rest of the plan still runs.
        usable = []
        for item in items:
            if item.get("bad"):
                out["failed"].append(dict(item, error=item["bad"]))
            else:
                usable.append(item)
        if not usable:
            out["reason"] = ("None of the jobs could be planned — "
                             "every one failed for its own reason.")
            return out
        # Measure the machine: the three-brain RAM shape (the
        # routes and the measured RAM come from brains_status;
        # the together/sequential call for the PLAN is made
        # here, per job, not copied from it) and the cores.
        ram_shape = model_picker.brains_status(
            models_dir, base, ram_gb=ram_gb)
        out["brains"] = ram_shape.get("brains") or []
        measured_ram = ram_shape.get("ram_gb")
        if ram_gb is not None:
            measured_ram = ram_gb
        out["ram_gb"] = measured_ram
        if cores is None:
            measured_cores = cpu_cores()
            cores = measured_cores.get("cores")
            cores_physical = bool(measured_cores.get("physical"))
        else:
            cores_physical = True
        out["cores"] = cores
        out["cores_physical"] = cores_physical
        # Resolve the language-model jobs to routes. A brain
        # job runs on its own brain's route when that brain
        # has a model; a brain whose model is missing hands
        # its jobs to Brain 1, then to any brain with a model
        # — one brain failing never stops the rest. A
        # specialist job runs on its own slot's route, and
        # only on that slot: no other model pretends to be
        # the specialist, so a missing specialist model fails
        # that job plainly. (A slot's own chain may fall back
        # to a brain file when its own model is missing —
        # that is the slot's chain, not a silent
        # substitution; the part carries the model that
        # actually ran.)
        brain_entries = {e.get("slot"): e
                         for e in (out["brains"] or [])
                         if e.get("slot")}
        brain1_route = None
        entry = brain_entries.get("brain") or {}
        if (entry.get("route") or {}).get("model"):
            brain1_route = entry["route"]
        any_brain_route = None
        for slot in parallel_brains.BRAIN_SLOT_KEYS:
            route = (brain_entries.get(slot) or {}).get("route")
            if (route or {}).get("model"):
                any_brain_route = route
                break
        llm_jobs = []
        for item in usable:
            if item["kind"] == "brain":
                entry = brain_entries.get(item["slot"]) or {}
                route = entry.get("route")
                if not (route or {}).get("model"):
                    route = brain1_route or any_brain_route
                if not (route or {}).get("model"):
                    out["failed"].append(dict(
                        item, error=("Brain 1 has no model to run "
                                     "on — nothing ran for this "
                                     "job.")))
                    continue
                label = parallel_brains._slot_label(item["slot"])
                # A job handed to another brain is labelled
                # with the brain that actually runs it.
                if _route_identity(route) != _route_identity(
                        (brain_entries.get(item["slot"]) or {})
                        .get("route")):
                    for slot in parallel_brains.BRAIN_SLOT_KEYS:
                        r = (brain_entries.get(slot) or {}) \
                            .get("route")
                        if _route_identity(r) == \
                                _route_identity(route):
                            label = parallel_brains._slot_label(slot)
                            break
                # The resolved route, label and cost are kept
                # on the job itself, in place — the wave
                # builder below matches jobs by identity, so
                # the planned jobs must stay the same objects.
                item["route"] = route
                item["label"] = label
                item["cost_gb"] = _route_cost_gb(route)
                if item["cost_gb"] is None:
                    out["failed"].append(dict(
                        item, error=("that brain's size could not "
                                     "be read — nothing ran for "
                                     "this job.")))
                    continue
                llm_jobs.append(item)
            elif item["kind"] == "specialist":
                task = _SPECIALIST_TASK[item["slot"]]
                try:
                    route = brain.route(task, models_dir)
                except Exception:
                    route = {"model": None}
                if not (route or {}).get("model"):
                    out["failed"].append(dict(
                        item, error=(
                            "the %s slot has no model on disk — "
                            "nothing ran for this job.%s"
                            % (_specialist_label(item["slot"]),
                               (" " + str(
                                   (route or {}).get("status") or "")
                                .strip())
                               if (route or {}).get("status")
                               else ""))))
                    continue
                item["route"] = route
                item["label"] = _specialist_label(item["slot"])
                item["cost_gb"] = _route_cost_gb(route)
                if item["cost_gb"] is None:
                    out["failed"].append(dict(
                        item, error=("that slot's size could not "
                                     "be read — nothing ran for "
                                     "this job.")))
                    continue
                llm_jobs.append(item)
        gen_jobs = [item for item in usable
                    if item["kind"] in GEN_KINDS]
        # The RAM the language-model jobs need: each distinct
        # model counted once, plus the system headroom — the
        # same formula brains_status uses, applied to the jobs
        # in this plan instead of to all three brains.
        seen = set()
        total_llm = 0.0
        for item in llm_jobs:
            identity = _route_identity(item.get("route"))
            if identity in seen:
                continue
            seen.add(identity)
            total_llm += item["cost_gb"]
        if llm_jobs:
            total_llm = round(total_llm
                              + brain.SYSTEM_HEADROOM_GB, 2)
        out["total_gb"] = total_llm if llm_jobs else None
        # The graphics-card placement (VRAM gate): each distinct
        # model in the plan is placed on the card or on the CPU
        # by tools/gpu.place_models — measured VRAM, the owner's
        # card choice, and the card binary all have to be there,
        # or every model is CPU, exactly as before. The device
        # rides on each job, so run() can tell the runner which
        # binary to start per model.
        _costs = []
        _seen_cost = set()
        for _item in llm_jobs:
            _identity = _route_identity(_item.get("route"))
            if _identity in _seen_cost:
                continue
            _seen_cost.add(_identity)
            _costs.append({"identity": _identity,
                           "cost_gb": _item.get("cost_gb")})
        _placed = gpu.place_models(
            _costs, gpu_info=gpu_info, binary_present=gpu_binary,
            enabled=gpu_enabled, base=base)
        out["gpu"] = _placed.get("gpu") or {}
        for _item in llm_jobs:
            _identity = _route_identity(_item.get("route"))
            _item["device"] = _placed["devices"].get(_identity,
                                                     "cpu")
            _item["device_reason"] = _placed["reasons"].get(
                _identity, "")
        # The GEN jobs: each is checked against the RAM left
        # while the language models are held. A GEN switch
        # that is off fails the job plainly, and a GEN job
        # that does not fit fails plainly with the numbers
        # — the language-model jobs still run. (The held
        # cost for the fit check is fixed once the mode is
        # decided, below — in sequential mode only Brain 1
        # is held during a GEN step.)
        held_for_gen = total_llm
        if not llm_jobs:
            held_for_gen = brain.SYSTEM_HEADROOM_GB
        gen_waves = []
        for item in gen_jobs:
            switch_key = _GEN_SWITCH[item["kind"]]
            if not s.get(switch_key):
                out["failed"].append(dict(
                    item, error=(
                        "the %s switch is OFF — turn it on "
                        "first." % switch_key)))
                continue
            est = _gen_estimate_gb(item["kind"], gen_estimates)
            if est is None:
                out["failed"].append(dict(
                    item, error=("that model's size could not be "
                                 "read — nothing ran for this "
                                 "job.")))
                continue
            item["estimate_gb"] = est
            gen_waves.append(item)
        # The mode, in the research's order: switches, then
        # RAM, then cores, then the job itself.
        enabled = [cap for cap in two_model.PARALLEL_CAPABILITIES
                   if two_model.parallel_enabled(s, cap)]
        if not llm_jobs:
            out["mode"] = "sequential"
            out["reason"] = (
                "No language-model jobs in this plan — the "
                "tune or picture runs on its own step.")
        elif not s.get("two_model") or not enabled:
            out["mode"] = "sequential"
            out["reason"] = (
                "parallel mode is off — %severything runs one "
                "job at a time."
                % ("the two-model switch is OFF, so "
                   if not s.get("two_model") else
                   "no parallel capability switch is on (turn "
                   "on parallel_all, or one capability at a "
                   "time), so "))
        elif len(llm_jobs) == 1:
            out["mode"] = "sequential"
            out["reason"] = (
                "Only one language-model job — nothing to run "
                "together."
                + (" The tune or picture runs on its own step."
                   if gen_waves else ""))
        elif measured_ram is None:
            out["mode"] = "sequential"
            out["reason"] = (
                "RAM could not be measured — sequential is the "
                "safe choice, so nothing is loaded that might "
                "not fit. The jobs run one at a time.")
        elif total_llm > measured_ram:
            out["mode"] = "sequential"
            out["reason"] = (
                "estimated %.2f GB for the models in this plan "
                "plus %.1f GB headroom does not fit in %.2f GB "
                "measured RAM — the jobs run one at a time "
                "instead."
                % (total_llm - brain.SYSTEM_HEADROOM_GB,
                   brain.SYSTEM_HEADROOM_GB, measured_ram))
        elif cores is not None and cores < \
                MIN_PHYSICAL_CORES_FOR_TOGETHER:
            out["mode"] = "sequential"
            core_word = ("physical cores"
                         if cores_physical else "CPUs")
            out["reason"] = (
                "only %d %s on this machine — fewer than %d, so "
                "the jobs run one at a time instead of "
                "generating together. Two cores cannot generate "
                "from two models and listen at the same time "
                "without everything crawling."
                % (cores, core_word,
                   MIN_PHYSICAL_CORES_FOR_TOGETHER))
        else:
            out["mode"] = "together"
            core_text = ("; %d %s"
                         % (cores, "physical cores"
                            if cores_physical else "CPUs")
                         if cores is not None
                         else "; cores could not be measured")
            out["reason"] = (
                "estimated %.2f GB for the models in this plan "
                "plus %.1f GB headroom fits in %.2f GB measured "
                "RAM%s — the jobs run together, at most three "
                "language models at once."
                % (total_llm - brain.SYSTEM_HEADROOM_GB,
                   brain.SYSTEM_HEADROOM_GB, measured_ram,
                   core_text))
        # GEN jobs that do not fit in the RAM left while the
        # language models are held fail now, with the numbers
        # — in sequential mode only Brain 1 is held during a
        # GEN step, so the check uses that smaller held cost.
        if out["mode"] == "sequential" and llm_jobs:
            brain1_cost = _route_cost_gb(brain1_route) \
                if brain1_route else None
            held_for_gen = round(
                (brain1_cost or 0.0) + brain.SYSTEM_HEADROOM_GB, 2)
        kept_gen = []
        for item in gen_waves:
            need = round(item["estimate_gb"] + held_for_gen, 2)
            if measured_ram is not None and need > measured_ram:
                # V30: a GEN job is NEVER failed for RAM — the
                # estimate is rough and the measurement differs
                # across machines. It is kept, runs on its own
                # step, and the plan says plainly that it may
                # not fit; a genuine failure names the numbers.
                # The note is set in place: waves are matched
                # by object identity, so a copy would vanish.
                item["ram_note"] = (
                    "that %s needs about %.2f GB and only "
                    "%.2f GB is measured with the brains "
                    "held — it runs on its own step, and if "
                    "the machine runs out of memory the "
                    "error will say so."
                    % (item["kind"], need, measured_ram))
            kept_gen.append(item)
        gen_waves = kept_gen
        # Build the waves, in input order: consecutive
        # language-model jobs fill a wave of at most three
        # (one, when sequential); a GEN job flushes the
        # current wave and runs on its own step. A GEN job
        # never shares a wave — its engine is its own, and
        # its RAM never stacks with a language-model wave.
        limit = MAX_LLM_AT_ONCE if out["mode"] == "together" else 1
        waves = []
        chunk = []
        # Jobs are matched by identity: the planned jobs are
        # the same objects as the usable list (resolved in
        # place above), so a job is in a wave only when it is
        # that exact job — never a look-alike.
        llm_ids = {id(job) for job in llm_jobs}
        gen_ids = {id(job) for job in gen_waves}

        def _flush():
            if chunk:
                waves.append({"kind": "llm", "jobs": list(chunk),
                              "reason": out["reason"]})
                chunk.clear()

        for item in usable:
            if id(item) in llm_ids:
                chunk.append(item)
                if len(chunk) >= limit:
                    _flush()
            elif id(item) in gen_ids:
                _flush()
                waves.append({"kind": "gen", "jobs": [item],
                              "reason": ("the %s runs on its own "
                                         "step — its own engine, "
                                         "never alongside the "
                                         "brains." % item["kind"])})
        _flush()
        out["waves"] = waves
        if not waves and not out["failed"]:
            out["reason"] = "There were no jobs to plan."
        elif not waves:
            out["reason"] = ("None of the jobs could be planned — "
                             "every one failed for its own reason.")
        return out
    except Exception as e:
        return {"blocked": False, "blocked_reason": "",
                "mode": "sequential",
                "reason": ("The plan could not be made (%s) — "
                           "one job at a time."
                           % e.__class__.__name__),
                "waves": [], "failed": [], "ram_gb": None,
                "total_gb": None, "cores": None,
                "cores_physical": False, "brains": [], "gpu": {}}


def _default_loader(route, models_dir=None, base=None):
    """The real loader for one planned route: the picker's
    own start-up loader for a brain route (an already-loaded
    model is a no-op that says so), or the slot loader for a
    specialist route (which refuses plainly when the slot
    cannot run here — vision on a GPT4All install, a missing
    mmproj). Returns {"ok", "detail"/"error", "already"}.
    Never raises."""
    try:
        slot = (route or {}).get("slot") or "brain"
        if slot == "brain":
            return model_picker._load_route_at_startup(
                route, models_dir, base)
        ok, detail = slots.load_slot(slot, models_dir)
        return {"ok": bool(ok),
                "detail" if ok else "error": detail}
    except Exception as e:
        return {"ok": False,
                "error": ("that model could not be loaded (%s)."
                          % e.__class__.__name__)}


def _test_loader(route, models_dir=None, base=None):
    """A loader that loads nothing: used when a generate_fn
    test hook is given and no real loader was passed, so
    tests prove the scheduling without starting servers.
    Never raises."""
    try:
        name = (route or {}).get("model") or "that model"
    except Exception:
        name = "that model"
    return {"ok": True, "already": False,
            "detail": "%s loaded (test hook — no server started)."
                      % name}


def _is_loaded(model_path):
    """Is this model file held right now — by a running
    llama-server, or by a loaded GPT4All instance? The same
    check the slot view uses, written here from the runners'
    public lists. Never raises."""
    try:
        wanted = str(model_path)
        for entry in runner.active_servers():
            if entry.get("model") == wanted:
                return True
        for entry in gpt4all_backend.active_models():
            if entry.get("model") == wanted:
                return True
    except Exception:
        pass
    return False


def _load_routes(routes, loader=None, models_dir=None, base=None):
    """Load the plan's distinct routes, at the same time.
    ``routes`` is a list of resolved route dicts (duplicates
    already counted once by the plan). A route that fails to
    load is recorded and the others still load — one failure
    never stops the rest. ``loader`` is a test hook: a
    callable taking a route dict and returning {"ok",
    "detail"/"error", "already"}. With no loader the real
    loaders run. Returns {"loaded": {identity: route},
    "failed": [{"route", "error"}]}. Never raises."""
    loaded, failed = {}, []
    try:
        load = (loader if loader is not None
                else (lambda r: _default_loader(r, models_dir, base)))
        wanted = []
        seen = set()
        for route in (routes or []):
            identity = _route_identity(route)
            if identity is None or identity in seen:
                continue
            seen.add(identity)
            wanted.append(route)
        if not wanted:
            return {"loaded": loaded, "failed": failed}

        def _load_one(route):
            try:
                result = load(route)
            except Exception as e:
                result = {"ok": False,
                          "error": ("that model could not be "
                                    "loaded (%s)."
                                    % e.__class__.__name__)}
            return route, result

        if len(wanted) == 1:
            results = [_load_one(wanted[0])]
        else:
            with ThreadPoolExecutor(max_workers=len(wanted)) as pool:
                results = list(pool.map(_load_one, wanted))
        for route, result in results:
            identity = _route_identity(route)
            if isinstance(result, dict) and result.get("ok"):
                loaded[identity] = route
            else:
                err = ((result or {}).get("error")
                       if isinstance(result, dict)
                       else "could not be loaded")
                failed.append({"route": route, "error": err})
        return {"loaded": loaded, "failed": failed}
    except Exception as e:
        return {"loaded": loaded, "failed": failed + [
            {"route": None,
             "error": ("the models could not be loaded (%s)."
                       % e.__class__.__name__)}]}


def _run_llm_job(job, route, generate_fn=None, models_dir=None):
    """Run one language-model job on its route, through the
    same generation path the three-brain run uses (so the
    per-server lock behaviour is identical: same-server work
    serializes, different-server work overlaps). The part is
    labelled with the brain or slot that actually ran it —
    for a specialist job that is the slot's plain label
    ("Programming"), never the slot key. ``generate_fn`` is
    the test hook (see parallel_brains._run_one). Returns a
    part dict. Never raises."""
    try:
        part = parallel_brains._run_one(
            route, job, generate_fn, models_dir,
            slot=job.get("slot") or "brain")
    except Exception as e:
        part = {"slot": job.get("slot") or "brain",
                "label": job.get("label") or "a brain",
                "capability": job.get("capability"),
                "model": (route or {}).get("model"),
                "ok": False,
                "error": ("that piece could not run (%s)."
                          % e.__class__.__name__),
                "elapsed_seconds": 0.0, "backend": None}
    if job.get("kind") == "specialist":
        part["label"] = job.get("label") or _specialist_label(
            job.get("slot") or "")
    elif job.get("label"):
        part["label"] = job["label"]
    # Where this part actually ran: the card or the CPU, from
    # the plan's placement — so the merged answer can say
    # which models ran where.
    part["device"] = job.get("device") or "cpu"
    return part


def _run_gen_job(job, gen_fn=None, base=None):
    """Run one tune/picture job on its own engine, on demand.
    ``gen_fn`` is a test hook: gen_fn(kind, prompt,
    output_path, **kwargs) -> {"ok", "path"/"error", ...}.
    Without it the real runner generates (load-on-use) and
    the file lands under runs/ with a timestamped name. The
    part is labelled "Music" or "Picture", and its text says
    where the file was saved. Returns a part dict. Never
    raises."""
    started = time.monotonic()
    kind = job.get("kind") or "music"
    label = "Music" if kind == "music" else "Picture"
    prompt = (job.get("prompt") or "").strip()

    def _fail(error):
        return {"slot": kind, "label": label, "capability": None,
                "model": None, "ok": False, "error": error,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "backend": None}

    def _done(path, seconds=None):
        noun = "tune" if kind == "music" else "picture"
        return {"slot": kind, "label": label, "capability": None,
                "model": None, "ok": True,
                "text": ("The %s is saved at %s."
                         % (noun, path)),
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "backend": None}

    try:
        if not prompt:
            return _fail("I need some words for that — the prompt "
                         "was empty.")
        root = Path(base) if base else BASE
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if kind == "music":
            out_path = root / "runs" / ("scheduler-music-%s.wav"
                                        % stamp)
        else:
            out_path = root / "runs" / ("scheduler-picture-%s.png"
                                        % stamp)
        kwargs = {}
        if kind == "music" and job.get("duration_s") is not None:
            kwargs["duration_s"] = job["duration_s"]
        if kind == "picture":
            if job.get("seed") is not None:
                kwargs["seed"] = job["seed"]
            if job.get("size") is not None:
                kwargs["size"] = job["size"]
        if gen_fn is not None:
            try:
                result = gen_fn(kind, prompt, str(out_path),
                                **kwargs)
            except Exception as e:
                return _fail("that %s could not be made (%s: %s)."
                             % (kind, e.__class__.__name__, e))
            if not isinstance(result, dict) or not result.get("ok"):
                return _fail((result or {}).get("error")
                             or "that %s could not be made."
                             % kind)
            return _done(result.get("path") or str(out_path))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if kind == "music":
            result = music_gen.get_music_runner().generate(
                prompt, str(out_path), **kwargs)
        else:
            result = image_gen.get_image_runner().generate(
                prompt, str(out_path), **kwargs)
        if not isinstance(result, dict) or not result.get("ok"):
            return _fail((result or {}).get("error")
                         or "that %s could not be made." % kind)
        return _done(result.get("path") or str(out_path),
                     seconds=result.get("seconds"))
    except Exception as e:
        return _fail("that %s could not be made (%s)."
                     % (kind, e.__class__.__name__))


def run(jobs, switches, models_dir=None, base=None, ram_gb=None,
        cores=None, generate_fn=None, loader=None, gen_fn=None,
        gen_estimates=None, gpu_info=None, gpu_binary=None,
        gpu_enabled=None):
    """Plan the jobs and run the plan, wave by wave.

    Together: the plan's models load up front and stay loaded
    for the run; each LLM wave generates concurrently (at
    most three language models at once); a GEN wave runs on
    its own step. Sequential: Brain 1 loads once and stays;
    every job runs one at a time, and a specialist slot the
    scheduler loaded for one job is released afterwards (a
    slot that was already loaded before the run is left
    alone). Master OFF: nothing runs at
    all. A job that failed at plan time is a failed part in
    the merged result, and the rest still run.

    ``generate_fn`` is the test hook for language-model
    generations, ``loader`` for model loads, ``gen_fn`` for
    tune/picture generations (see _run_gen_job). When a
    generate_fn hook is given and no loader was passed, the
    test loader runs instead of real servers — the same
    convention parallel_brains uses.

    Returns merge_results() plus "plan" and
    "elapsed_seconds". Never raises."""
    started = time.monotonic()
    try:
        if generate_fn is not None and loader is None:
            loader = _test_loader
        made = plan(jobs, switches, models_dir, base,
                    ram_gb=ram_gb, cores=cores,
                    gen_estimates=gen_estimates,
                    gpu_info=gpu_info, gpu_binary=gpu_binary,
                    gpu_enabled=gpu_enabled)
        if made.get("blocked"):
            return {"ok": False, "text": "",
                    "parts": [], "failures": [],
                    "mode": "sequential",
                    "reason": made["reason"],
                    "error": made["blocked_reason"],
                    "plan": made,
                    "elapsed_seconds": round(
                        time.monotonic() - started, 3)}
        parts = []
        for failed in (made.get("failed") or []):
            parts.append({"slot": failed.get("slot") or "brain",
                          "label": failed.get("label") or (
                              _specialist_label(failed["slot"])
                              if failed.get("kind") == "specialist"
                              else parallel_brains._slot_label(
                                  "brain")),
                          "capability": failed.get("capability"),
                          "model": None, "ok": False,
                          "error": failed.get("error")
                                 or "could not run.",
                          "elapsed_seconds": 0.0, "backend": None})
        waves = made.get("waves") or []
        if not waves and not parts:
            return {"ok": False, "text": "",
                    "parts": [], "failures": [],
                    "mode": made["mode"], "reason": made["reason"],
                    "error": "There were no jobs to run.",
                    "plan": made,
                    "elapsed_seconds": round(
                        time.monotonic() - started, 3)}
        # The runner's per-model placement: the plan decided
        # which binary each model starts on (card or CPU), so
        # tell the runner before anything loads — the loader
        # and the generation path both start servers through
        # it, and a model with no hint starts on the CPU.
        for wave in waves:
            if wave.get("kind") != "llm":
                continue
            for job in wave.get("jobs") or []:
                route = job.get("route") or {}
                path = ((route.get("on_disk") or {}).get("path")
                        or route.get("file"))
                if path:
                    runner.set_model_device(
                        path, job.get("device") or "cpu")
        together = made["mode"] == "together"
        # The models the plan needs, distinct by file. In
        # together mode they all load up front; in sequential
        # mode Brain 1 loads once and the specialists load
        # one at a time, per job.
        llm_routes = []
        seen = set()
        for wave in waves:
            if wave["kind"] != "llm":
                continue
            for job in wave["jobs"]:
                identity = _route_identity(job.get("route"))
                if identity is None or identity in seen:
                    continue
                seen.add(identity)
                llm_routes.append(job["route"])
        loaded = {}
        load_errors = {}
        if together and llm_routes:
            result = _load_routes(llm_routes, loader, models_dir,
                                  base)
            loaded = result["loaded"]
            for entry in result["failed"]:
                load_errors[_route_identity(entry.get("route"))] = \
                    entry.get("error") or "could not be loaded."
        brain1_identity = None
        brain1_route = None
        for entry in (made.get("brains") or []):
            if entry.get("slot") == "brain":
                route = entry.get("route") or {}
                if route.get("model"):
                    brain1_route = route
                    brain1_identity = _route_identity(route)
                break
        if not together and brain1_route is not None:
            # Sequential: Brain 1 is the one brain the run
            # needs. Load it once, unless it is already held.
            if not _is_loaded(
                    (brain1_route.get("on_disk") or {}).get("path")
                    or brain1_route.get("file")):
                use_loader = loader
                if use_loader is None:
                    use_loader = (lambda r: _default_loader(
                        r, models_dir, base))
                try:
                    done = use_loader(brain1_route)
                except Exception as e:
                    done = {"ok": False,
                            "error": ("that brain could not be "
                                      "loaded (%s)."
                                      % e.__class__.__name__)}
                if isinstance(done, dict) and done.get("ok"):
                    loaded[brain1_identity] = brain1_route
                else:
                    load_errors[brain1_identity] = (
                        (done or {}).get("error")
                        if isinstance(done, dict)
                        else "could not be loaded.")
            else:
                loaded[brain1_identity] = brain1_route

        def _route_for_llm(job):
            """(route, label) for a language-model job: its own
            planned route when that route loaded, else Brain 1
            when Brain 1 loaded, else any loaded route — with
            the label of the brain that actually runs it. A
            specialist job has no fallback: its own route or
            nothing. Returns (route, label) or (None, label)
            with the plain load error attached to the job."""
            if job.get("kind") == "specialist":
                identity = _route_identity(job.get("route"))
                if identity in loaded:
                    return loaded[identity], job.get("label")
                return None, job.get("label")
            identity = _route_identity(job.get("route"))
            if identity in loaded:
                return loaded[identity], job.get("label")
            if brain1_identity in loaded:
                return (loaded[brain1_identity],
                        parallel_brains._slot_label("brain"))
            for route in loaded.values():
                label = None
                for entry in (made.get("brains") or []):
                    if _route_identity(
                            entry.get("route")) == \
                            _route_identity(route):
                        label = entry.get("label")
                        break
                return route, label or \
                    parallel_brains._slot_label("brain")
            return None, job.get("label")

        def _failed_part(job, error):
            return {"slot": job.get("slot") or "brain",
                    "label": job.get("label")
                    or parallel_brains._slot_label("brain"),
                    "capability": job.get("capability"),
                    "model": None, "ok": False, "error": error,
                    "elapsed_seconds": 0.0, "backend": None}

        def _run_llm_wave(wave):
            """One LLM wave: together runs its jobs at the same
            time (one thread each); sequential runs them one at
            a time, in order. Returns the wave's parts, in job
            order."""
            jobs_in_wave = wave["jobs"]
            if together:
                def _one(job):
                    route, label = _route_for_llm(job)
                    if route is None:
                        error = load_errors.get(
                            _route_identity(job.get("route")))
                        return _failed_part(
                            dict(job, label=label), error or
                            "that model could not be loaded — "
                            "nothing ran for this job.")
                    part = _run_llm_job(
                        job, route, generate_fn, models_dir)
                    part["label"] = label
                    return part

                if len(jobs_in_wave) == 1:
                    return [_one(jobs_in_wave[0])]
                with ThreadPoolExecutor(
                        max_workers=len(jobs_in_wave)) as pool:
                    return list(pool.map(_one, jobs_in_wave))
            out_parts = []
            for job in jobs_in_wave:
                if job.get("kind") == "specialist":
                    route = job.get("route")
                    identity = _route_identity(route)
                    model_path = ((route or {}).get("on_disk")
                                  or {}).get("path") \
                        or (route or {}).get("file")
                    was_loaded = _is_loaded(model_path) \
                        if model_path else True
                    if not was_loaded:
                        use_loader = loader
                        if use_loader is None:
                            use_loader = (lambda r: _default_loader(
                                r, models_dir, base))
                        try:
                            done = use_loader(route)
                        except Exception as e:
                            done = {"ok": False,
                                    "error": ("that slot could "
                                              "not be loaded (%s)."
                                              % e.__class__.__name__)}
                        if isinstance(done, dict) and done.get("ok"):
                            loaded[identity] = route
                        else:
                            out_parts.append(_failed_part(
                                job, (done or {}).get("error")
                                if isinstance(done, dict)
                                else "could not be loaded."))
                            continue
                    else:
                        loaded[identity] = route
                    out_parts.append(_run_llm_job(
                        job, route, generate_fn, models_dir))
                    if not was_loaded:
                        try:
                            slots.release_slot(job["slot"],
                                               models_dir)
                        except Exception:
                            pass
                        loaded.pop(identity, None)
                    continue
                route, label = _route_for_llm(job)
                if route is None:
                    error = load_errors.get(
                        _route_identity(job.get("route")))
                    out_parts.append(_failed_part(
                        dict(job, label=label), error or
                        "that brain could not be loaded — "
                        "nothing ran for this job."))
                    continue
                part = _run_llm_job(job, route, generate_fn,
                                    models_dir)
                part["label"] = label
                out_parts.append(part)
            return out_parts

        for wave in waves:
            if wave["kind"] == "gen":
                for job in wave["jobs"]:
                    parts.append(_run_gen_job(job, gen_fn, base))
            else:
                parts.extend(_run_llm_wave(wave))
        merged = parallel_brains.merge_results(
            parts, made["mode"], made["reason"])
        merged["plan"] = made
        merged["elapsed_seconds"] = round(
            time.monotonic() - started, 3)
        return merged
    except Exception as e:
        return {"ok": False, "text": "",
                "parts": [], "failures": [],
                "mode": "sequential", "reason": "",
                "error": ("The scheduled run could not start (%s) "
                          "— nothing ran." % e.__class__.__name__),
                "plan": None,
                "elapsed_seconds": round(time.monotonic() - started, 3)}


def status(switches, models_dir=None, base=None, ram_gb=None,
           cores=None):
    """The scheduler's state in plain words, for the CLI and
    diagnostics: the mode this machine would plan in, the
    plain reason, measured RAM and the three brains' cost,
    physical cores, and which models are loaded right now.
    Returns a dict with "text" (multi-line plain words) plus
    the shape. Never raises."""
    try:
        s = switches or {}
        shape = parallel_brains.parallel_shape(
            switches, models_dir, base, ram_gb=ram_gb)
        measured = cpu_cores()
        use_cores = cores if cores is not None \
            else measured.get("cores")
        physical = (True if cores is not None
                    else bool(measured.get("physical")))
        ram_shape = model_picker.brains_status(
            models_dir, base, ram_gb=ram_gb)
        lines = []
        lines.append("Scheduler: %s." % shape["mode"])
        lines.append(shape["reason"])
        ram = ram_shape.get("ram_gb")
        total = ram_shape.get("total_gb")
        lines.append("Measured RAM: %s; the three brains need "
                     "about %s."
                     % ("%s GB" % ram if ram is not None
                        else "could not be measured",
                        "%s GB" % total if total is not None
                        else "unknown"))
        if use_cores is not None:
            lines.append("Cores: %d %s." % (
                use_cores, "physical cores" if physical
                else "CPUs (physical cores could not be "
                     "measured)"))
        else:
            lines.append("Cores: could not be measured.")
        lines.append(
            "The scheduler never runs more than three language "
            "models at once; a tune or a picture runs on its "
            "own step, never alongside the brains. On a weak "
            "machine everything runs one job at a time, with "
            "the plain reason why.")
        try:
            lines.extend(gpu.gpu_status_text(base).splitlines())
        except Exception:
            lines.append("Graphics card: could not be checked.")
        try:
            held = [entry.get("model")
                    for entry in runner.active_servers()]
            held += [entry.get("model")
                     for entry in gpt4all_backend.active_models()]
        except Exception:
            held = []
        held = [h for h in held if h]
        lines.append("Loaded right now: %s."
                     % (", ".join(sorted(set(held)))
                        if held else "nothing — no server is running"))
        try:
            held_dev = {}
            for entry in runner.active_servers():
                if entry.get("model"):
                    held_dev[entry["model"]] = (
                        entry.get("device") or "cpu")
            on_gpu = [m for m, d in held_dev.items() if d == "gpu"]
            if on_gpu:
                lines.append("Running on the graphics card right "
                             "now: %s." % ", ".join(sorted(on_gpu)))
        except Exception:
            pass
        out = dict(shape)
        out["cores"] = use_cores
        out["cores_physical"] = physical
        out["text"] = "\n".join(lines)
        return out
    except Exception as e:
        return {"mode": "sequential", "blocked": False,
                "blocked_reason": "", "brains": [],
                "total_gb": None, "ram_gb": None,
                "reason": ("The scheduler state could not be "
                           "checked (%s)." % e.__class__.__name__),
                "parallel": {}, "enabled": [], "cores": None,
                "cores_physical": False,
                "text": "The scheduler state could not be checked."}


def format_plan(made):
    """A plan in plain words: the mode and reason, then each
    wave with its jobs, then the jobs that cannot run and
    why. Never raises."""
    try:
        lines = []
        if made.get("blocked"):
            lines.append("Scheduler: blocked.")
            lines.append(made.get("blocked_reason") or "")
            return "\n".join(lines)
        lines.append("Scheduler: %s." % made.get("mode"))
        lines.append(made.get("reason") or "")
        _gpu = made.get("gpu") or {}
        _gpu_in_play = bool(_gpu.get("found"))
        if _gpu_in_play:
            _vram = _gpu.get("vram_gb")
            lines.append(
                "Graphics card: %s (%s) — %s of VRAM%s; the card "
                "runner is %s."
                % (_gpu.get("name") or "unknown",
                   _gpu.get("backend") or "unknown",
                   ("%.2f GB measured" % _vram
                    if _vram is not None else "unmeasured"),
                   " (shared memory — the RAM check governs)"
                   if _gpu.get("unified") else "",
                   ("installed" if _gpu.get("binary")
                    else "not installed")))
        for index, wave in enumerate(made.get("waves") or [], 1):
            jobs = wave.get("jobs") or []
            if wave.get("kind") == "gen":
                job = jobs[0]
                lines.append("Step %d — %s on its own: %s."
                             % (index, job.get("label") or
                                job.get("kind"),
                                (job.get("prompt") or "")[:80]))
                continue
            bits = []
            for job in jobs:
                label = job.get("label") or job.get("slot")
                bit = "%s — %s" % (
                    label, (job.get("prompt") or "")[:60])
                if _gpu_in_play:
                    if job.get("device") == "gpu":
                        bit += " (on the graphics card)"
                    else:
                        _why = (job.get("device_reason") or "").strip()
                        bit += (" (on the CPU — %s)"
                                % _why.rstrip(".") if _why
                                else " (on the CPU)")
                bits.append(bit)
            lines.append("Wave %d (%s): %s." % (
                index, made.get("mode"), "; ".join(bits)))
        for failed in (made.get("failed") or []):
            label = failed.get("label") or failed.get("slot") \
                or failed.get("kind") or "a job"
            error = (failed.get("error") or "no reason given.")
            lines.append("Cannot run — %s: %s."
                         % (label, error.rstrip(".").strip()))
        return "\n".join(lines)
    except Exception:
        return "The plan could not be shown."
