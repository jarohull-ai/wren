"""Two-model option for Wren PC (V15, approved 2026-11-10 ~18:26,
split by JOB not by chat).

The main model handles the user; a second smaller model (1B/3B)
does the background thinking at the same time and delivers to
the tray, never into the chat. Wren PC already has the
hold-two-models machinery (tools/brain.py decide_multimodel_mode
— "together" = two llama-server processes on two ports when
measured RAM says both fit, else "sequential"). This module
wires that hold to the thinker: it decides whether the
background thinker may run on the second model, and on which
model.

Own switch (two_model, default OFF) + a slot for the
background-thinker model (the thinker_model setting — the
owner picks it; empty means the smallest other loaded slot).
The RAM gate refuses plainly when both do not fit; the CPU
splits too, so both run slower. If the second model fails to
load or fails mid-run, the app carries on with one model and
says so plainly.

Stdlib only. Never raises.
"""

from tools import brain
from tools import model_picker


def _route_for_file(filename, entry):
    """A route-shaped dict for one model file on disk: model,
    file, on_disk, tier, context, output_reserve,
    prompt_budget — everything _run_single_pass reads. Tier
    from the file's own tensor table, like brain.route();
    a file that cannot be measured runs on the phone budget,
    the smallest there is. Never raises."""
    tier = "phone"
    measured_ok = False
    try:
        measured = brain.gguf_parameter_count(entry.get("path"))
        if measured.get("ok"):
            tier = brain.tier_for_parameters(measured["parameters"])
            measured_ok = True
    except Exception:
        tier = "phone"
    try:
        ctx, reserve = brain.BUDGETS[tier]
    except Exception:
        ctx, reserve = (1536, 512)
    return {"model": filename, "file": filename,
            "on_disk": entry, "tier": tier,
            "tier_source": ("measured" if measured_ok
                            else "phone-fallback"),
            "context": ctx, "output_reserve": reserve,
            "prompt_budget": ctx - reserve}


def thinker_model_choice(models_dir=None, switches=None):
    """Which model the background thinker would use: the
    owner's thinker_model setting when it names a model on
    disk, else the critic pick (the first different-slot model).
    Returns {"model", "file", "route", "reason"} or
    {"model": None, ...}."""
    switches = switches or {}
    wanted = (switches.get("thinker_model") or "").strip()
    if wanted and not model_picker.is_brain_model(wanted):
        # A stored thinker pick from before V31 naming the
        # memory helper (or a projector): not a brain, so it
        # is ignored and the critic pick below is used instead.
        wanted = ""
    if wanted:
        try:
            found = brain.scan_models(models_dir) or {}
        except Exception:
            found = {}
        # An exact file name wins outright. Otherwise the same
        # substring rule set_thinker_model stores by: one match
        # is the pick, several matches are refused plainly (the
        # old code took the first match in scan order, so "3B"
        # could silently pick the wrong model). Only chat brains
        # are candidates, never the memory helpers or projectors.
        # A FULL route-shaped dict, not just the RAM maths:
        # _run_single_pass reads output_reserve (and the trimmer
        # reads context/tier), so the old hand-rolled dict
        # without them made every thinker generation on an
        # owner-picked model fail at once with KeyError
        # 'output_reserve' — the picked thinker never thought
        # at all (bug-hunt, Nov 16).
        if wanted in found:
            filename = wanted
            entry = found[filename]
            route = _route_for_file(filename, entry)
            return {"model": filename, "file": filename,
                    "route": route,
                    "reason": "the owner's thinker_model pick"}
        matches = [(fn, e) for fn, e in found.items()
                   if model_picker.is_brain_model(fn)
                   and (wanted in fn
                        or wanted in (e.get("path") or ""))]
        if len(matches) == 1:
            filename, entry = matches[0]
            route = _route_for_file(filename, entry)
            return {"model": filename, "file": filename,
                    "route": route,
                    "reason": "the owner's thinker_model pick"}
        if len(matches) > 1:
            return {"model": None, "file": None, "route": None,
                    "reason": ("%r matches more than one model on "
                               "disk (%s) — pick one file name."
                               % (wanted, ", ".join(
                                   sorted(fn for fn, _ in matches))))}
        return {"model": None, "file": None, "route": None,
                "reason": ("thinker_model %r is not on disk — pick a "
                           "model that is loaded." % wanted)}
    try:
        pick = brain.pick_critic("chat", models_dir)
    except Exception as e:
        return {"model": None, "file": None, "route": None,
                "reason": "the second model could not be picked (%s)." % e}
    critic = pick.get("critic") or {}
    if not critic.get("model"):
        return {"model": None, "file": None, "route": None,
                "reason": "no second model file is on disk."}
    return {"model": critic.get("model"), "file": critic.get("file"),
            "route": critic, "reason": pick.get("reason", "")}


def list_thinker_candidates(models_dir=None):
    """The GGUF files on disk the owner can pick as the thinker
    model, sorted by name — chat brains only, never the memory
    helpers (MiniLM) or the vision projector files (mmproj).
    A missing or unreadable models dir is an empty list, never
    a crash."""
    try:
        found = brain.scan_models(models_dir) or {}
    except Exception:
        return []
    return sorted(n for n in found if model_picker.is_brain_model(n))


def set_thinker_model(name, models_dir=None, switches_path=None):
    """Store the owner's pick for the background-thinker model
    (the thinker_model setting), durably, in self/switches.json.
    Other switches are kept as they are.

    ``name`` is a model file name (or a unique part of one);
    "" or "auto" clears the pick, so the smallest other loaded
    slot is used instead. A name that matches no file on disk
    is refused plainly and nothing changes. Returns
    {"ok": True, "thinker_model": stored} or
    {"ok": False, "error": reason}. `switches_path` is a test
    hook only."""
    import json
    from pathlib import Path

    from tools import safe_io

    wanted = (name or "").strip()
    stored = ""
    if wanted and wanted.lower() != "auto":
        refusal = model_picker.non_brain_refusal(wanted)
        if refusal is not None:
            return refusal
        candidates = list_thinker_candidates(models_dir)
        if wanted in candidates:
            stored = wanted
        else:
            matches = [c for c in candidates if wanted in c]
            if len(matches) == 1:
                stored = matches[0]
            elif len(matches) > 1:
                return {"ok": False, "error": (
                    "%r matches more than one model on disk (%s) — "
                    "pick one file name." % (wanted, ", ".join(matches)))}
            else:
                return {"ok": False, "error": (
                    "There is no model file called %r in models/ — "
                    "nothing changed." % wanted)}
    path = (Path(switches_path) if switches_path
            else brain.BASE / "self" / "switches.json")
    try:
        current = json.loads(path.read_text()) if path.exists() else {}
    except Exception:
        current = {}
    if not isinstance(current, dict):
        current = {}
    current["thinker_model"] = stored
    # Never overwrite the switches file from empty (Bunny,
    # Nov 21 ~22:40 CST — audit decision 1): a damaged file
    # still reads fail-open, but no flip may destroy it.
    from tools import switches as _switches_mod

    reason = _switches_mod.write_guard_reason(path, current)
    if reason:
        return {"ok": False, "error": reason}
    try:
        safe_io.atomic_write_json(path, current)
    except Exception as e:
        return {"ok": False, "error": (
            "Could not save the thinker-model pick (%s) — "
            "nothing changed." % e)}
    return {"ok": True, "thinker_model": stored}


def status(models_dir=None, switches=None):
    """The two-model decision, in one place. Returns {"on",
    "mode", "primary", "thinker", "reason", "detail"} — mode is
    "together" only when the switch is ON and measured RAM says
    both fit; anything else is sequential (one model at a time)
    with the plain reason why."""
    switches = switches or {}
    on = bool(switches.get("two_model"))
    try:
        primary = brain.route("chat", models_dir)
    except Exception as e:
        return {"on": on, "mode": "sequential", "primary": None,
                "thinker": None,
                "reason": "the main model could not be checked (%s)." % e,
                "detail": ""}
    choice = thinker_model_choice(models_dir, switches)
    if not choice.get("model") or not choice.get("route"):
        return {"on": on, "mode": "sequential",
                "primary": primary.get("model"),
                "thinker": None, "reason": choice.get("reason", ""),
                "detail": "The background thinker uses the main model."}
    decision = brain.decide_multimodel_mode(primary, choice["route"])
    mode = decision.get("mode") if on else "sequential"
    reason = decision.get("reason", "")
    if not on:
        reason = ("the two-model switch is OFF — the background "
                  "thinker uses the main model. " + reason)
    elif mode == "together":
        reason = ("both models fit in measured RAM — the thinker "
                  "runs on %s at the same time as the main model "
                  "(both run slower: the CPU splits). " % choice["model"] + reason)
    else:
        reason = ("the second model cannot be held at the same "
                  "time — " + reason +
                  " The thinker uses the main model instead.")
    return {"on": on, "mode": mode, "primary": primary.get("model"),
            "thinker": choice.get("model"), "reason": reason,
            "detail": decision.get("reason", ""),
            "parallel": parallel_status(switches),
            "cpu_cores": _cpu_cores()}


# ---------------------------------------------------------------------------
# Parallel mode (Stage 3 S3-6, decision 38 — Bunny, Nov 12 ~04:24 CST)
# ---------------------------------------------------------------------------
# One switch per capability (listen, watch, respond, act) plus ONE
# master all-on switch for the mode. ALL default OFF (see
# main.py _DEFAULT_SWITCHES and gui/switches_info.py _DEFAULTS).
# "Together" requires the two_model switch ON + the relevant
# capability switch(es) + the RAM gate saying both models fit.
# The Master switch stops all of it; master off kills all of it.
# These switches are the controls for the three-brain runner
# (tools/parallel_brains.py): when the RAM gate says the
# brains fit, the enabled capabilities run at the same time;
# otherwise they run one at a time. The decider still picks
# one thing per tick (tools/board.py) — the runner
# parallelises the brains, not the decider.

PARALLEL_CAPABILITIES = ("listen", "watch", "respond", "act")

PARALLEL_SWITCHES = {
    "listen": "parallel_listen",
    "watch": "parallel_watch",
    "respond": "parallel_respond",
    "act": "parallel_act",
}

PARALLEL_MASTER_SWITCH = "parallel_all"


def _cpu_cores():
    """Logical CPU cores, or None when unmeasurable. Reported
    with the status — the RAM gate is the decider, and the
    core count is the honest context: two models at once is a
    CPU problem as well as a RAM problem, and a 2-core machine
    never runs them well. There is no separate core gate in
    decide_multimodel_mode (it is RAM-only); the cores are
    reported, not used to refuse, so a strong-RAM weak-CPU
    machine still gets the gate's plain reason, not a second
    silent refusal."""
    try:
        import os
        return os.cpu_count() or None
    except Exception:
        return None


def parallel_enabled(switches, capability):
    """May this capability run in parallel mode? True only
    when the two-model switch is ON, master is on, and either the
    master all-on switch or this
    capability's own switch is ON. An unknown capability is
    never enabled. Never raises."""
    try:
        s = switches or {}
        key = PARALLEL_SWITCHES.get(capability)
        if not key:
            return False
        if not s.get("two_model"):
            return False
        if s.get("master") is False:
            return False
        if s.get(PARALLEL_MASTER_SWITCH):
            return True
        return bool(s.get(key))
    except Exception:
        return False


def parallel_status(switches):
    """The parallel shape in one place: each capability's
    switch state and whether it is effectively enabled, plus
    the master all-on state and the plain reason when nothing
    is enabled. Never raises."""
    try:
        s = switches or {}
        per = {}
        for cap in PARALLEL_CAPABILITIES:
            key = PARALLEL_SWITCHES[cap]
            per[cap] = {"switch": key,
                        "switch_on": bool(s.get(key)),
                        "enabled": parallel_enabled(s, cap)}
        any_enabled = any(v["enabled"] for v in per.values())
        if not s.get("two_model"):
            reason = ("parallel mode is off — the two-model switch "
                      "is OFF, so everything runs sequentially.")
        elif s.get("master") is False:
            reason = "parallel mode is off — the master switch is OFF."
        elif not any_enabled:
            reason = ("parallel mode is off — no parallel capability "
                      "switch is on (turn on parallel_all, or one "
                      "capability at a time). Everything runs "
                      "sequentially.")
        else:
            on = [c for c in PARALLEL_CAPABILITIES if per[c]["enabled"]]
            reason = ("parallel mode is on for: %s. Those run "
                      "together when the RAM gate says both models "
                      "fit; everything else stays sequential."
                      % ", ".join(on))
        return {"master_all_on": bool(s.get(PARALLEL_MASTER_SWITCH)),
                "capabilities": per, "any_enabled": any_enabled,
                "reason": reason}
    except Exception:
        return {"master_all_on": False, "capabilities": {},
                "any_enabled": False,
                "reason": "parallel mode could not be checked."}


# ---------------------------------------------------------------------------
# Sampling cadences (decision 39 — Bunny, Nov 12: "Whenever it
# wants. Let it check them separately or all together.")
# ---------------------------------------------------------------------------
# Wren decides per tick whether to sample pieces together or
# separately. The numbers below are STARTING values taken from
# the notes and from the tree itself — measurement, not
# guessing, sets the real ones. No single rate is fixed in
# code: decide_sampling() works out, per tick, which pieces
# are due and whether they fall in the same tick.
#
#   screen hash  every 2 s   (tools/screen_watch.py
#                            DEFAULT_INTERVAL_SECONDS = 2.0)
#   decider tick every few seconds — 5 s starting value
#   chat buffer  2-5 s — 3 s starting value (inside the range)
#   think        3-15 min foreground (tools/think.py
#                            MIN/MAX_FOREGROUND_SECONDS)
#   look         3-15 min — same range as think, starting value

SAMPLE_CADENCES_SECONDS = {
    "screen": 2.0,
    "decider": 5.0,
    "chat_buffer": 3.0,
    "think": 3 * 60.0,
    "look": 3 * 60.0,
}

SAMPLE_CADENCE_RANGES = {
    "screen": (2.0, 2.0),
    "decider": (2.0, 10.0),
    "chat_buffer": (2.0, 5.0),
    "think": (3 * 60.0, 15 * 60.0),
    "look": (3 * 60.0, 15 * 60.0),
}


def decide_sampling(now, last_sampled=None, together_ok=False):
    """Which pieces are due to be sampled on this tick, and
    whether to sample them together or separately. ``now`` is
    epoch seconds; ``last_sampled`` maps piece -> last sampled
    epoch (a missing piece has never been sampled, so it is
    due). A piece is due when its starting cadence has
    elapsed since it was last sampled. Together only when
    more than one piece is due on this same tick AND the
    mode allows it (together_ok — the RAM gate plus the
    relevant parallel switches); otherwise each due piece is
    sampled separately, in cadence order. Returns {"together",
    "due", "separate", "reason"}. Pure logic, no I/O, never
    raises — the tick decides, the numbers come from
    measurement, and a wrong guess here costs one tick."""
    try:
        now = float(now)
    except Exception:
        now = 0.0
    last = last_sampled or {}
    due = []
    try:
        for piece, cadence in SAMPLE_CADENCES_SECONDS.items():
            prev = last.get(piece)
            if prev is None:
                due.append(piece)
            else:
                try:
                    if now - float(prev) >= cadence:
                        due.append(piece)
                except Exception:
                    due.append(piece)
    except Exception:
        due = []
    order = list(SAMPLE_CADENCES_SECONDS)
    due.sort(key=lambda p: order.index(p) if p in order else 99)
    if len(due) > 1 and together_ok:
        return {"together": True, "due": due, "separate": [],
                "reason": ("%d pieces are due on this tick (%s) "
                           "and the mode allows it, so they are "
                           "sampled together."
                           % (len(due), ", ".join(due)))}
    if not due:
        return {"together": False, "due": [], "separate": [],
                "reason": "nothing is due to be sampled on this tick."}
    return {"together": False, "due": due, "separate": list(due),
            "reason": ("sampled separately: %s — %s."
                       % (", ".join(due),
                          "only one piece is due"
                          if len(due) == 1
                          else "the mode does not allow sampling "
                               "them together on this tick"))}


# ---------------------------------------------------------------------------
# Thinker timing measurement (always-aware Q3 — Bunny, Nov 12)
# ---------------------------------------------------------------------------
# The build MEASURES both shapes and reports: how long the
# thinker takes to generate on the second model vs on the
# main model. In this sandbox no model can be loaded, so
# there are no numbers yet — the record starts empty, and
# the summary says so plainly instead of inventing any.
# Real numbers need her machine.

TIMING_PATH_NAME = "thinker_timing.json"
_TIMING_KEEP = 100


def record_thinker_timing(model, elapsed_seconds, ok=True, path=None):
    """Record one thinker generation time: which model
    generated, how many seconds it took, whether it worked.
    Appended to self/thinker_timing.json (last 100 kept).
    A failed write is quiet — timing must never break a
    think tick. Returns the entry, or None when it could
    not be recorded. Never raises."""
    import json
    import time
    from pathlib import Path

    from tools import safe_io

    try:
        entry = {"at": time.time(),
                 "model": str(model or "main"),
                 "seconds": round(float(elapsed_seconds), 3),
                 "ok": bool(ok)}
    except Exception:
        return None
    try:
        p = Path(path) if path else brain.BASE / "self" / TIMING_PATH_NAME
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        entries = data.get("entries")
        if not isinstance(entries, list):
            entries = []
        entries.append(entry)
        data["entries"] = entries[-_TIMING_KEEP:]
        safe_io.atomic_write_json(p, data)
        return entry
    except Exception:
        return None


def thinker_timing_summary(path=None):
    """The thinker timing so far: how many generations were
    measured on each model, and the mean/min/max seconds —
    or a plain 'no measurements yet' when the record is
    empty. No number here is ever guessed: an empty record
    reports empty. Never raises."""
    import json
    from pathlib import Path

    try:
        p = Path(path) if path else brain.BASE / "self" / TIMING_PATH_NAME
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        entries = data.get("entries") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            entries = []
    except Exception:
        entries = []
    by_model = {}
    for e in entries:
        if not isinstance(e, dict) or not e.get("ok"):
            continue
        try:
            secs = float(e.get("seconds"))
        except Exception:
            continue
        m = str(e.get("model") or "main")
        bucket = by_model.setdefault(m, [])
        bucket.append(secs)
    summary = {}
    for model, secs in by_model.items():
        summary[model] = {"n": len(secs),
                          "mean_seconds": round(sum(secs) / len(secs), 3),
                          "min_seconds": round(min(secs), 3),
                          "max_seconds": round(max(secs), 3)}
    out = {"measurements": len(entries),
           "measured_ok": sum(len(v) for v in by_model.values()),
           "by_model": summary}
    if not summary:
        out["note"] = ("No thinker timing measured yet — no model "
                       "has generated a thought on this machine. "
                       "Real numbers need her machine: the 1B "
                       "thinker on the T430, and the second model "
                       "on a strong machine, each timed against "
                       "the main model.")
    elif len(summary) < 2:
        out["note"] = ("Only one model has timed generations so "
                       "far — the comparison needs both.")
    else:
        models = sorted(summary)
        faster = min(models,
                     key=lambda m: summary[m]["mean_seconds"])
        out["note"] = ("On the measurements so far, %s is faster "
                       "for thinking (mean %.3f s vs %s)."
                       % (faster, summary[faster]["mean_seconds"],
                          ", ".join(
                              "%s %.3f s" % (m, summary[m]["mean_seconds"])
                              for m in models if m != faster)))
    return out


# ---------------------------------------------------------------------------
# Thought-generation routing (the S3-6 wiring itself)
# ---------------------------------------------------------------------------

def route_thought_generation(two_model_status, switches):
    """Which model generates this thought: the second model
    only when the mode is "together" AND the parallel
    respond capability is enabled (the thinker's wording is
    what Wren will say, so it rides the respond capability;
    listen/watch/act do not gate thinking). Anything else —
    sequential mode, respond off, switch off — stays on the
    main model between replies. Returns {"model": "second" |
    "main", "thinker", "reason"}. Never raises."""
    try:
        st = two_model_status or {}
        thinker = st.get("thinker")
        if st.get("mode") == "together" and thinker:
            if parallel_enabled(switches, "respond"):
                return {"model": "second", "thinker": thinker,
                        "reason": ("mode is together and parallel "
                                   "respond is on — the thought is "
                                   "generated on %s." % thinker)}
            return {"model": "main", "thinker": thinker,
                    "reason": ("mode is together, but parallel "
                               "respond is off — the thought stays "
                               "on the main model.")}
        return {"model": "main", "thinker": thinker,
                "reason": ("mode is %s — the thought is generated "
                           "on the main model between replies."
                           % (st.get("mode") or "sequential"))}
    except Exception:
        return {"model": "main", "thinker": None,
                "reason": "the thought route could not be checked — "
                          "the main model generates it."}


def route_and_generate_thought(thought, two_model_status, switches,
                               memory=None, generate_fn=None,
                               models_dir=None, timing_path=None,
                               reasoning_task=None):
    """Route one picked thought to its generating model and,
    when it is the second model, have that model word it.
    The picked thought is the fallback, always: a second-model
    failure keeps the picked text, says so plainly, and records
    the failed timing — the tray still gets a thought, never a
    crash and never an empty slot. reasoning_task, when it
    names a reasoning-heavy task (brain.WHY_TASKS — "reason",
    "design", "engineering", "physics", "math"), runs the
    second-model wording through the genuine step-by-step
    reasoning path (tools/reasoning.py, S3-6b) instead of a
    single thinker generation: the thought is decomposed into
    steps, each step worked and critic-checked, and a failed
    check abstains — in which case the picked thought is kept
    exactly as worded, as with any other second-model failure.
    The think tick passes reasoning_task from the thinker's own
    decision (tools/think.py: decide_reasoning — Bunny,
    Nov 12 ~05:53: reasoning-heavy is Wren's call, judged on
    the thought's shape, never a fixed list of tasks and never
    a caller-side label). The thought's delivery is
    unchanged: it goes to the tray, never straight to chat —
    the talker is the only voice in chat. Returns (thought,
    info): thought carries "generated_on" ("second" or
    "main") and "thinker_model"; info carries the route, the
    timing, and any generation error. Never raises.

    Identity guard (V37, integration fix): the returned text
    — whether the second model reworded it or the picked
    thought is kept as worded — is a brain reply that reaches
    the owner (tray release, the CLI `think` print), so it
    passes the guard here, at the single exit, before any
    caller sees it. The guard only corrects a self-claim of
    the owner's name, so a picked thought that never claims a
    name passes through unchanged."""
    thought, info = _route_and_generate_thought(
        thought, two_model_status, switches, memory=memory,
        generate_fn=generate_fn, models_dir=models_dir,
        timing_path=timing_path, reasoning_task=reasoning_task)
    try:
        text = (thought or {}).get("text") or ""
        if text.strip():
            from tools import identity_guard as _idguard
            thought = dict(thought)
            thought["text"] = _idguard.guard_text_best_effort(text)
    except Exception:
        pass
    return thought, info


def _route_and_generate_thought(thought, two_model_status, switches,
                                memory=None, generate_fn=None,
                                models_dir=None, timing_path=None,
                                reasoning_task=None):
    """The routing + generation itself — see
    route_and_generate_thought above (the wrapper guards the
    returned text; this body is unchanged)."""
    import time

    info = {"route": {"model": "main", "thinker": None, "reason": ""},
            "generated": False, "elapsed_seconds": None,
            "generation_error": None}
    try:
        thought = dict(thought or {})
    except Exception:
        thought = {}
    if not (thought.get("text") or "").strip():
        info["route"]["reason"] = "no thought text to generate."
        thought["generated_on"] = "main"
        thought["thinker_model"] = None
        return thought, info
    try:
        routing = route_thought_generation(two_model_status, switches)
    except Exception:
        routing = {"model": "main", "thinker": None,
                   "reason": "the route could not be checked."}
    info["route"] = routing
    thought["generated_on"] = routing["model"]
    thought["thinker_model"] = routing.get("thinker")
    if routing["model"] != "second":
        return thought, info
    # Second model: word the picked thought, with the
    # thinker's own memory in front of it when there is any.
    prompt = ("Say this thought in your own words, in one short "
              "sentence. Keep it a question if it is one. Do not "
              "add facts that are not in the thought or the "
              "memories below.\nThought: %s"
              % thought["text"].strip())
    try:
        from tools import thinker_memory as tmem
        context = tmem.format_context(memory) if memory else ""
    except Exception:
        context = ""
    if context:
        prompt = prompt + "\n" + context
    try:
        choice = thinker_model_choice(models_dir, switches)
        route = choice.get("route")
    except Exception:
        route = None
    if not route:
        info["generation_error"] = ("the second model could not "
                                    "be picked — the picked thought "
                                    "is kept as worded.")
        thought["generated_on"] = "main"
        return thought, info
    if reasoning_task in brain.WHY_TASKS:
        # Stage 3 S3-6b: a reasoning-heavy thought goes
        # through the genuine step-by-step reasoning path
        # instead of a single thinker generation — the
        # thought itself is the task to reason about, with
        # the thinker's memory in front of it when there is
        # any. A failed check abstains, and the picked
        # thought is kept exactly as worded, like any other
        # second-model failure.
        from tools import reasoning as reasoningmod
        reasoning_prompt = thought["text"].strip()
        if context:
            reasoning_prompt = reasoning_prompt + "\n" + context
        started = time.monotonic()
        # The guide runs here too (V28, item 9): the think
        # tick's second model reasons through the genuine
        # step-by-step path directly — it passes its own
        # thinker route, which generate() does not take, so
        # this call steers first, the same as generate()'s
        # reasoning dispatch. No injection — the prompts are
        # decomposed into steps, never a self-question turn —
        # but the steering decisions ride back on the result.
        _guide = {"tone": None, "swearing": None, "dearest": [],
                  "inject": False, "inject_text": ""}
        try:
            from tools import self_guide as _guidemod
            _guide = _guidemod.steer(reasoning_prompt)
        except Exception:
            pass
        try:
            result = reasoningmod.reason(
                reasoning_task, reasoning_prompt,
                models_dir=models_dir, generate_fn=generate_fn,
                thinker_route=route)
        except Exception as e:
            result = {"ok": False, "error": str(e)}
        if isinstance(result, dict):
            result["guide"] = _guide
        elapsed = time.monotonic() - started
        info["elapsed_seconds"] = round(elapsed, 3)
        info["reasoning"] = result
        try:
            record_thinker_timing(
                routing.get("thinker") or "second", elapsed,
                ok=bool(result.get("ok")), path=timing_path)
        except Exception:
            pass
        if result.get("ok") and (result.get("text") or "").strip():
            thought["text"] = result["text"].strip()
            # The second model already worded it — these ARE
            # the brain's words, so the release may speak them
            # as they are (V40.7: needs_brain is cleared).
            thought["needs_brain"] = False
            info["generated"] = True
            return thought, info
        if result.get("abstained"):
            info["generation_error"] = (
                "the reasoning path could not work this thought "
                "out, so it abstained — the picked thought is "
                "kept as worded.")
        else:
            info["generation_error"] = (
                result.get("error")
                or "the second model gave back nothing usable.")
        thought["generated_on"] = "main"
        return thought, info
    started = time.monotonic()
    try:
        from tools import brain as brainmod
        result = brainmod.generate_thinker_thought(
            prompt, route, generate_fn=generate_fn, max_tokens=120)
    except Exception as e:
        result = {"ok": False, "error": str(e)}
    elapsed = time.monotonic() - started
    info["elapsed_seconds"] = round(elapsed, 3)
    try:
        record_thinker_timing(
            routing.get("thinker") or "second", elapsed,
            ok=bool(result.get("ok")), path=timing_path)
    except Exception:
        pass
    if result.get("ok") and (result.get("text") or "").strip():
        thought["text"] = result["text"].strip()
        # The second model already worded it — these ARE the
        # brain's words, so the release may speak them as they
        # are (V40.7: needs_brain is cleared).
        thought["needs_brain"] = False
        info["generated"] = True
        return thought, info
    info["generation_error"] = (
        result.get("error")
        or "the second model gave back nothing usable.")
    thought["generated_on"] = "main"
    return thought, info
