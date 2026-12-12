"""Three brains running at once (parallel multitasking, Bunny,
Nov 13 ~16:49 CST) — the piece the model slot picker was
waiting for.

The picker (tools/model_picker.py) already holds three brain
picks and already decides the RAM shape (brains_status():
"together" when all three picked brains plus headroom fit in
measured RAM, else "sequential"), and Stage 3 already wired
five parallel switches (tools/two_model.py: parallel_all
master + parallel_listen / parallel_watch / parallel_respond /
parallel_act, all default OFF). What was missing was the run
itself: nothing ever ran the three brains concurrently. This
module is that run.

What it does, in plain words: when the RAM gate says
"together" and the parallel switches allow it, it loads the
picked Brains 1-3 at the same time and runs work across them
at the same time — the listen/watch/respond/act split is the
natural shape (one brain listening, one watching, one
responding/acting), plus genuinely parallel independent tasks
when the owner asks for several things at once. Results come
back merged in plain words, each part saying which brain did
it when there is more than one part to tell apart.

How the concurrency is real: each brain runs on its own
server (llama-server on its own port, or its own GPT4All
instance), and generation takes a lock per server, not one
global lock — tools/runner.py _lock_for(). Two generations
on the SAME server still wait for each other (a llama-server
has one slot); generations on DIFFERENT servers overlap in
time. That is the whole trick, and the overlap tests prove
it with timed mocked brains.

The rules, all inherited, none re-invented:
- RAM gating is honest: "together" only when
  brains_status() says so; otherwise the same work runs one
  brain at a time on Brain 1, with the plain reason naming
  the RAM shortfall (tiered-features rule: strong hardware
  runs it, weaker hardware skips it gracefully — never
  broken, never blocking, never a crash).
- Master OFF = nothing runs at all, not
  even sequentially (the same wall as tools/brain.py
  switch_block()).
- One brain failing never takes the others down: each task
  is caught on its own, the failure is named plainly in the
  merged result, and the other answers still come back
  (error-handling rule: catch it, say plainly what went
  wrong, fall back safely, keep going, never lose her words).
- The permission gate stands (master OFF
  ON = nothing runs; costly actions ask) — this
  module never touches any of those, and it never generates
  without the caller's prompt passing through the usual
  generation path.
- NO new switch: the five parallel switches are the
  controls. A task for a capability runs in the parallel
  batch only when that capability's switch (or the master
  all-on) allows it; a task for a capability that is off
  runs sequentially on its assigned brain instead, in order
  (falling back to Brain 1 when that brain did not load).
  A task with no capability named runs in parallel when any
  parallel capability is on.
- On a GPT4All install the same either-runner rules apply
  (vision refuses plainly at pick time, as today) — the
  three brain slots are plain chat models, so they run on
  either runner; only the backend differs.

Stdlib only (concurrent.futures for the threads). Never
raises: every public function returns a dict, and a failure
is a plain reason inside it.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools import brain
from tools import gpt4all_backend
from tools import model_picker
from tools import runner
from tools import two_model

# The three brain slots, in the order tasks are assigned to
# them when a task names no slot: Brain 1 first, then 2, then
# 3, then round again from Brain 1.
BRAIN_SLOT_KEYS = ("brain", "brain2", "brain3")

# The listen/watch/respond/act split, mapped onto three
# brains. Brain 1 is the main brain — it talks to the owner,
# so it responds. Brain 2 listens; Brain 3 watches. Acting
# shares Brain 2 with listening: both are background work
# (listening for the next turn, acting on the last one), and
# Brain 1 stays the talker while Brain 3 stays the watcher.
# (My call — Bunny ordered the split, not the mapping; four
# capabilities on three brains means one brain doubles up,
# and the background pair is the honest doubling.)
SPLIT_SLOT = {"listen": "brain2", "watch": "brain3",
              "respond": "brain", "act": "brain2"}


def _slot_label(slot_key):
    """The plain label for a brain slot, from the picker's
    rows ("Brain 1 — main brain", "Brain 2", "Brain 3").
    Never raises."""
    try:
        for row in model_picker.PICKER_ROWS:
            if row["key"] == slot_key:
                return row["label"]
    except Exception:
        pass
    return slot_key


def _route_identity(route):
    """What identifies a resolved route's file: the on-disk
    path when there is one, else the file name. The same
    helper the picker uses, inlined here so this module does
    not reach into the picker's privates. Never raises."""
    try:
        on_disk = (route or {}).get("on_disk") or {}
        return on_disk.get("path") or (route or {}).get("file")
    except Exception:
        return None


def parallel_shape(switches, models_dir=None, base=None,
                   ram_gb=None):
    """The three-brain shape, in one place. Returns {"mode",
    "blocked", "blocked_reason", "brains", "total_gb",
    "ram_gb", "reason", "parallel", "enabled"}.

    mode is "together" only when every gate passes: master
    on, the two-model switch on, at least
    one parallel capability on, and brains_status() saying
    the three picked brains fit in measured RAM. Anything
    else is "sequential" with the plain reason why — except
    master OFF, which BLOCK the run
    entirely (blocked=True: nothing runs, not even
    sequentially — the same wall as switch_block()). "enabled"
    is the list of capabilities that may run in parallel.
    Never raises."""
    try:
        s = switches or {}
        shape = {"mode": "sequential", "blocked": False,
                 "blocked_reason": "", "brains": [],
                 "total_gb": None, "ram_gb": None, "reason": "",
                 "parallel": two_model.parallel_status(s),
                 "enabled": []}
        if s.get("master") is False:
            shape["blocked"] = True
            shape["blocked_reason"] = (
                "Master switch is OFF — nothing runs, not even " "one brain at a time, until it is back on. Turn the Master switch on in the Switches tab.")
            shape["reason"] = shape["blocked_reason"]
            return shape
        ram = model_picker.brains_status(models_dir, base,
                                         ram_gb=ram_gb)
        shape["brains"] = ram.get("brains") or []
        shape["total_gb"] = ram.get("total_gb")
        shape["ram_gb"] = ram.get("ram_gb")
        enabled = [cap for cap in two_model.PARALLEL_CAPABILITIES
                   if two_model.parallel_enabled(s, cap)]
        shape["enabled"] = enabled
        if not s.get("two_model"):
            shape["reason"] = (
                "parallel mode is off — the two-model switch is "
                "OFF, so everything runs one brain at a time.")
            return shape
        if not enabled:
            shape["reason"] = (
                "parallel mode is off — no parallel capability "
                "switch is on (turn on parallel_all, or one "
                "capability at a time). Everything runs one "
                "brain at a time.")
            return shape
        if ram.get("mode") != "together":
            shape["reason"] = ram.get("reason") or (
                "the brains do not fit together in measured RAM "
                "— one at a time instead.")
            return shape
        shape["mode"] = "together"
        shape["reason"] = (
            "%s The parallel capabilities on are: %s — those "
            "run together; anything else runs one at a time."
            % (ram.get("reason", ""), ", ".join(enabled)))
        return shape
    except Exception as e:
        return {"mode": "sequential", "blocked": False,
                "blocked_reason": "", "brains": [],
                "total_gb": None, "ram_gb": None,
                "reason": ("The three-brain shape could not be "
                           "checked (%s) — one brain at a time."
                           % e.__class__.__name__),
                "parallel": {}, "enabled": []}


def _default_loader(route, models_dir=None, base=None):
    """The real loader for one brain route: the picker's own
    start-up loader (llama-server held, or a GPT4All load,
    whichever this install uses; an already-loaded model is
    a no-op that says so). Never raises."""
    try:
        return model_picker._load_route_at_startup(
            route, models_dir, base)
    except Exception as e:
        return {"ok": False,
                "error": ("that brain could not be loaded (%s)."
                          % e.__class__.__name__)}


def _test_loader(route, models_dir=None, base=None):
    """A loader that loads nothing: used when a generate_fn
    test hook is given and no real loader was passed, so
    tests prove the concurrency without starting servers.
    Never raises."""
    try:
        name = (route or {}).get("model") or "that brain"
    except Exception:
        name = "that brain"
    return {"ok": True, "already": False,
            "detail": "%s loaded (test hook — no server started)."
                      % name}


def load_brains(switches, models_dir=None, base=None,
                ram_gb=None, loader=None):
    """Load the brains for a parallel run, at the same time.

    Together: the distinct resolved routes start concurrently
    (one thread each, at most three) through the loader. A
    brain that fails to load is recorded and the others still
    load — one failure never stops the rest. Sequential: only
    Brain 1 loads (that is the brain the sequential run
    needs). Master OFF: nothing loads.
    A duplicate pick (two brains on the same file) loads
    once, and the other waits with the plain reason.

    ``loader`` is a test hook: a callable taking a route dict
    and returning {"ok": bool, "detail"/"error": str,
    "already": bool}. With no loader the real runner loads.

    Returns {"loaded": [...], "failed": [...], "waiting":
    [...], "mode": ..., "reason": ...}: loaded/failed/waiting
    entries are {"slot", "label", "file", "route",
    "detail"/"reason"}. Never raises."""
    try:
        shape = parallel_shape(switches, models_dir, base,
                               ram_gb=ram_gb)
        if shape["blocked"]:
            return {"loaded": [], "failed": [],
                    "waiting": [
                        {"slot": b.get("slot"), "label": b.get("label"),
                         "file": b.get("file"), "route": b.get("route"),
                         "reason": shape["blocked_reason"]}
                        for b in (shape.get("brains") or [])],
                    "mode": "sequential",
                    "reason": shape["blocked_reason"]}
        load = (loader if loader is not None
                else (lambda r: _default_loader(r, models_dir, base)))
        brains = shape.get("brains") or []
        entries = {b.get("slot"): b for b in brains
                   if b.get("slot")}
        together = shape["mode"] == "together"
        slots = (("brain", "brain2", "brain3") if together
                 else ("brain",))
        wanted = []
        seen = set()
        for slot in slots:
            entry = entries.get(slot)
            if (not entry or not entry.get("route")
                    or not entry["route"].get("model")):
                continue
            identity = _route_identity(entry["route"])
            if identity in seen:
                continue
            seen.add(identity)
            wanted.append((slot, entry))
        loaded, failed, waiting = [], [], []
        # The duplicate-file slots wait with the plain reason
        # instead of loading the same model twice.
        for slot in ("brain", "brain2", "brain3"):
            entry = entries.get(slot)
            if not entry:
                continue
            identity = _route_identity(entry.get("route") or {})
            if identity is None:
                continue
            if slot not in [s for s, _e in wanted] and \
                    identity in seen:
                waiting.append(
                    {"slot": slot, "label": entry.get("label"),
                     "file": entry.get("file"),
                     "route": entry.get("route"),
                     "reason": ("the same model as another brain "
                                "— already loaded once, not "
                                "twice.")})
        if not wanted:
            return {"loaded": [], "failed": [], "waiting": waiting,
                    "mode": shape["mode"], "reason": shape["reason"]}

        def _load_one(pair):
            slot, entry = pair
            try:
                result = load(entry["route"])
            except Exception as e:
                result = {"ok": False,
                          "error": ("that brain could not be "
                                    "loaded (%s)."
                                    % e.__class__.__name__)}
            return slot, entry, result

        results = []
        if len(wanted) == 1:
            results.append(_load_one(wanted[0]))
        else:
            with ThreadPoolExecutor(max_workers=len(wanted)) as pool:
                results = list(pool.map(_load_one, wanted))
        for slot, entry, result in results:
            if isinstance(result, dict) and result.get("ok"):
                loaded.append(
                    {"slot": slot, "label": entry.get("label"),
                     "file": entry.get("file"),
                     "route": entry.get("route"),
                     "detail": (result.get("detail")
                                or "%s loaded." % entry.get("label"))})
            else:
                err = ((result or {}).get("error")
                       if isinstance(result, dict)
                       else "could not be loaded")
                failed.append(
                    {"slot": slot, "label": entry.get("label"),
                     "file": entry.get("file"),
                     "route": entry.get("route"), "error": err})
                waiting.append(
                    {"slot": slot, "label": entry.get("label"),
                     "file": entry.get("file"),
                     "route": entry.get("route"), "reason": err})
        return {"loaded": loaded, "failed": failed,
                "waiting": waiting, "mode": shape["mode"],
                "reason": shape["reason"]}
    except Exception as e:
        return {"loaded": [], "failed": [], "waiting": [],
                "mode": "sequential",
                "reason": ("The brains could not be loaded (%s) — "
                           "nothing is running."
                           % e.__class__.__name__)}


def _run_one(route, task, generate_fn=None, models_dir=None,
             slot=None):
    """Run one task on one resolved brain route and return its
    part dict: {"slot", "label", "capability", "model", "ok",
    "text"/"error", "elapsed_seconds", "backend", "guide"}.
    The guide steers on the piece's prompt before the brain
    is called (V28, item 9) and its decisions ride back on
    the part under "guide". ``slot`` is the slot of the brain
    actually running it — the part is labelled with that brain,
    never with the slot the task merely asked for (in
    sequential mode every task runs on Brain 1, so every part
    says Brain 1, however the tasks were assigned). The prompt
    is trimmed to the route's budget first, exactly as the
    single-pass path does.
    ``generate_fn`` is a test hook with the usual shape —
    generate_fn(route, prompt, max_tokens, temperature) ->
    a runner-style {"ok", "text", ...} dict. Without it the
    real runner runs: a held llama-server for this model
    (reused when already loaded, left running afterwards) or
    a held GPT4All instance, whichever this install uses. A
    failure is a part with ok=False and the plain error —
    never a raise, never a fake answer."""
    slot = slot or task.get("slot") or "brain"
    label = _slot_label(slot)
    capability = task.get("capability")
    started = time.monotonic()
    # The guide runs here too (V28, item 9): steer on the
    # piece's prompt before the brain is called. A parallel
    # piece is a task prompt, never a fitted chat turn, so
    # there is no injection — but the steering decisions ride
    # back on the part, the same as the single path. The
    # closures below read this at call time, so a part that
    # fails before the steer carries the empty steering.
    _guide = {"tone": None, "swearing": None, "dearest": [],
              "inject": False, "inject_text": ""}

    def _fail(error):
        return {"slot": slot, "label": label,
                "capability": capability,
                "model": (route or {}).get("model"),
                "ok": False, "error": error,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "backend": None, "guide": _guide}

    def _done(out):
        text = ((out or {}).get("text") or "").strip()
        if not text:
            return _fail((out or {}).get("error")
                         or "that brain gave back nothing usable.")
        return {"slot": slot, "label": label,
                "capability": capability,
                "model": (route or {}).get("model"),
                "ok": True, "text": text,
                "elapsed_seconds": round(
                    time.monotonic() - started, 3),
                "backend": (out or {}).get("backend"),
                "guide": _guide}

    try:
        prompt = (task.get("prompt") or "").strip()
        if not prompt:
            return _fail("no prompt was given for this piece — "
                         "nothing ran for it.")
        if not route or not route.get("model"):
            return _fail("that brain has no model to run on — "
                         "nothing ran for this piece.")
        try:
            from tools import self_guide as _guidemod
            _guide = _guidemod.steer(prompt)
        except Exception:
            pass
        reserve = route.get("output_reserve") or 512
        if task.get("max_tokens") is not None:
            try:
                reserve = min(reserve, int(task["max_tokens"]))
            except Exception:
                pass
        temperature = task.get("temperature", 0.7)
        try:
            temperature = float(temperature)
        except Exception:
            temperature = 0.7
        if generate_fn is not None:
            try:
                out = generate_fn(route, prompt, reserve,
                                  temperature=temperature)
            except Exception as e:
                return _fail("that brain failed (%s: %s)."
                             % (e.__class__.__name__, e))
            if not isinstance(out, dict):
                return _fail("that brain gave back nothing usable.")
            if not out.get("ok"):
                return _fail(out.get("error")
                             or "that brain could not answer.")
            return _done(out)
        context = route.get("context") or 4096
        try:
            prompt = brain.fit_prompt_to_budget(
                prompt, context, reserve,
                overhead_chars=runner.prompt_overhead_tokens(),
                margin=brain.tier_margin(route.get("tier")))
        except Exception:
            pass
        model_path = Path((route.get("on_disk") or {}).get("path")
                          or route.get("file"))
        if brain.local_runner_for_route(route) == "gpt4all":
            loaded = gpt4all_backend.load(model_path)
            if not loaded.get("ok"):
                return _fail(loaded.get("error")
                             or "that brain could not be loaded.")
            try:
                out = gpt4all_backend.generate_on_handle(
                    loaded["handle"], prompt, context, reserve,
                    temperature=temperature)
            except Exception as e:
                return _fail("that brain failed (%s: %s)."
                             % (e.__class__.__name__, e))
            if not isinstance(out, dict) or not out.get("ok"):
                return _fail((out or {}).get("error")
                             or "that brain could not answer.")
            return _done(out)
        started_server = runner.server_for(model_path, context)
        if not started_server.get("ok"):
            return _fail(started_server.get("error")
                         or "that brain could not be started.")
        try:
            out = runner.generate_on_server(
                started_server["handle"], prompt, context, reserve,
                temperature=temperature)
        except Exception as e:
            return _fail("that brain failed (%s: %s)."
                         % (e.__class__.__name__, e))
        if not isinstance(out, dict) or not out.get("ok"):
            return _fail((out or {}).get("error")
                         or "that brain could not answer.")
        return _done(out)
    except Exception as e:
        return _fail("that piece could not run (%s)."
                     % e.__class__.__name__)


def merge_results(parts, mode, reason):
    """Merge one run's parts into the owner's answer. Returns
    {"ok", "text", "parts", "failures", "mode", "reason"}.

    One good part reads as its own text, with no label — there
    is nothing to tell apart. Two or more good parts are
    headed by which brain did each ("Brain 2 — watching: ..."),
    so the owner can tell the answers apart. Failures are
    named plainly at the end, with what went wrong, and the
    good answers still stand. No good part at all is a failed
    run, and the text says so instead of faking an answer.
    Never raises."""
    try:
        parts = list(parts or [])
        good = [p for p in parts if p.get("ok")]
        bad = [p for p in parts if not p.get("ok")]
        failures = [{"slot": p.get("slot"), "label": p.get("label"),
                     "capability": p.get("capability"),
                     "error": p.get("error") or "could not answer."}
                    for p in bad]
        if not good:
            if failures:
                text = ("None of the brains could answer: "
                        + "; ".join(
                            "%s (%s)" % (f["label"] or f["slot"],
                                         f["error"])
                            for f in failures))
            else:
                text = "There was nothing to run."
            return {"ok": False, "text": text, "parts": parts,
                    "failures": failures, "mode": mode,
                    "reason": reason, "error": text}
        if len(good) == 1:
            text = good[0].get("text") or ""
        else:
            chunks = []
            for p in good:
                head = p.get("label") or p.get("slot") or "a brain"
                if p.get("capability"):
                    head = "%s — %s" % (head, p["capability"])
                chunks.append("%s:\n%s" % (head, p.get("text") or ""))
            text = "\n\n".join(chunks)
        if failures:
            notes = "\n".join(
                "%s could not answer (%s) — the answers above "
                "are from the brains that could."
                % ((f["label"] or f["slot"]), f["error"])
                for f in failures)
            text = text + "\n\n" + notes
        return {"ok": True, "text": text, "parts": parts,
                "failures": failures, "mode": mode, "reason": reason}
    except Exception as e:
        return {"ok": False, "text": "",
                "parts": list(parts or []), "failures": [],
                "mode": mode, "reason": reason,
                "error": ("The answers could not be merged (%s) — "
                          "nothing is presented as finished."
                          % e.__class__.__name__)}


def _normalise_tasks(tasks):
    """Tasks into shape: a list of dicts with "prompt",
    "slot", "capability", "max_tokens", "temperature". A
    task carries no label of its own: the part is labelled
    with the brain that actually ran it (see _run_one), so
    a caller-supplied label could never be trusted. A task
    with no slot gets the next brain in order (Brain 1, 2,
    3, then round again). A task that is not a dict, or names
    an unknown slot, becomes a failed part later with the
    plain reason — it is kept, never silently dropped. Never
    raises."""
    out = []
    try:
        items = list(tasks or [])
    except Exception:
        items = []
    slot_turn = 0
    for raw in items:
        if not isinstance(raw, dict):
            out.append({"prompt": "", "slot": "brain",
                        "capability": None,
                        "max_tokens": None, "temperature": 0.7,
                        "bad": "that piece was not a task — "
                               "nothing ran for it."})
            continue
        slot = (raw.get("slot") or "").strip()
        if slot not in BRAIN_SLOT_KEYS:
            if slot:
                out.append({"prompt": raw.get("prompt") or "",
                            "slot": "brain", "capability": None,
                            "max_tokens": None,
                            "temperature": 0.7,
                            "bad": ("there is no brain slot called "
                                    "%r — the brains are Brain 1, "
                                    "Brain 2 and Brain 3." % slot)})
                continue
            slot = BRAIN_SLOT_KEYS[slot_turn % len(BRAIN_SLOT_KEYS)]
            slot_turn += 1
        capability = (raw.get("capability") or None)
        if capability is not None:
            capability = str(capability).strip() or None
        if capability not in (None,) + two_model.PARALLEL_CAPABILITIES:
            out.append({"prompt": raw.get("prompt") or "",
                        "slot": slot, "capability": capability,
                        "max_tokens": raw.get("max_tokens"),
                        "temperature": raw.get("temperature", 0.7),
                        "bad": ("there is no parallel capability "
                                "called %r — listen, watch, respond "
                                "and act are the four." % capability)})
            continue
        out.append({"prompt": raw.get("prompt") or "",
                    "slot": slot, "capability": capability,
                    "max_tokens": raw.get("max_tokens"),
                    "temperature": raw.get("temperature", 0.7)})
    return out


def run_parallel(tasks, switches, models_dir=None, base=None,
                 ram_gb=None, generate_fn=None, loader=None):
    """Run several tasks across the three brains, at the same
    time when the shape allows it.

    ``tasks`` is a list of {"prompt", "slot" (Brain 1/2/3 —
    assigned in order when unnamed), "capability" (listen /
    watch / respond / act, or None for a plain parallel
    piece), "max_tokens", "temperature"}.
    ``switches`` is the switches dict; ``generate_fn`` and
    ``loader`` are test hooks (see _run_one / load_brains).

    Together: the brains load at once, the tasks whose
    capability is on run concurrently (one thread each, on
    their own brain's server), and the tasks whose capability
    is off run first, one at a time, on their assigned brains
    (falling back to Brain 1 when that brain did not load).
    Sequential (RAM too small, or no capability on): every
    task runs one at a time on Brain 1, in order, with the
    plain reason why. Master OFF: nothing
    runs at all, and the error says so. A brain that failed
    to load hands its tasks to Brain 1 when Brain 1 is
    loaded; a task with no brain to run on fails plainly and
    the rest still run.

    Returns merge_results() plus "elapsed_seconds". Never
    raises."""
    started = time.monotonic()
    try:
        shape = parallel_shape(switches, models_dir, base,
                               ram_gb=ram_gb)
        if shape["blocked"]:
            return {"ok": False, "text": "",
                    "parts": [], "failures": [],
                    "mode": "sequential",
                    "reason": shape["reason"],
                    "error": shape["blocked_reason"],
                    "elapsed_seconds": round(
                        time.monotonic() - started, 3)}
        items = _normalise_tasks(tasks)
        if not items:
            return {"ok": False, "text": "",
                    "parts": [], "failures": [],
                    "mode": shape["mode"],
                    "reason": shape["reason"],
                    "error": "There were no tasks to run.",
                    "elapsed_seconds": round(
                        time.monotonic() - started, 3)}
        routes = {}
        for entry in (shape.get("brains") or []):
            if entry.get("slot") and entry.get("route"):
                routes[entry["slot"]] = entry["route"]
        brain1 = routes.get("brain")
        if not brain1 or not brain1.get("model"):
            return {"ok": False, "text": "",
                    "parts": [], "failures": [],
                    "mode": shape["mode"],
                    "reason": shape["reason"],
                    "error": ("Brain 1 has no model to run on — "
                              "nothing ran."),
                    "elapsed_seconds": round(
                        time.monotonic() - started, 3)}

        def _part_for_bad(item):
            slot = item.get("slot") or "brain"
            return {"slot": slot,
                    "label": _slot_label(slot),
                    "capability": item.get("capability"),
                    "model": None, "ok": False,
                    "error": item.get("bad") or "could not run.",
                    "elapsed_seconds": 0.0, "backend": None}

        if shape["mode"] != "together":
            parts = []
            for item in items:
                if item.get("bad"):
                    parts.append(_part_for_bad(item))
                    continue
                parts.append(_run_one(brain1, item, generate_fn,
                                      models_dir, slot="brain"))
            merged = merge_results(parts, "sequential",
                                   shape["reason"])
            merged["elapsed_seconds"] = round(
                time.monotonic() - started, 3)
            return merged

        # Together: load the brains at once, then split the
        # work — the capabilities that are on run concurrently,
        # the ones that are off run first, one at a time.
        use_loader = loader
        if generate_fn is not None and use_loader is None:
            use_loader = _test_loader
        loaded = load_brains(switches, models_dir, base,
                             ram_gb=ram_gb, loader=use_loader)
        loaded_routes = {}
        for entry in (loaded.get("loaded") or []):
            if entry.get("slot") and entry.get("route"):
                loaded_routes[entry["slot"]] = entry["route"]
        if not loaded_routes:
            errors = "; ".join(
                "%s (%s)" % (f.get("label") or f.get("slot"),
                             f.get("error") or "could not load.")
                for f in (loaded.get("failed") or []))
            return {"ok": False, "text": "",
                    "parts": [], "failures": [],
                    "mode": "together",
                    "reason": shape["reason"],
                    "error": ("None of the brains could be loaded"
                              + (": " + errors if errors else ".")
                              + " Nothing ran."),
                    "elapsed_seconds": round(
                        time.monotonic() - started, 3)}

        def _route_for(item):
            """(slot, route) for a task: its own brain's route
            when that brain loaded, else Brain 1's, else any
            loaded brain's — (None, None) only when no brain
            at all is loaded."""
            route = loaded_routes.get(item["slot"])
            if route is not None:
                return item["slot"], route
            if loaded_routes.get("brain") is not None:
                return "brain", loaded_routes["brain"]
            for slot in BRAIN_SLOT_KEYS:
                if loaded_routes.get(slot) is not None:
                    return slot, loaded_routes[slot]
            return None, None

        def _eligible(item):
            cap = item.get("capability")
            if cap is None:
                return bool(shape.get("enabled"))
            try:
                return two_model.parallel_enabled(switches, cap)
            except Exception:
                return False

        ordered = [None] * len(items)
        sequential_items = []
        parallel_items = []
        for index, item in enumerate(items):
            if item.get("bad"):
                ordered[index] = _part_for_bad(item)
            elif _eligible(item):
                parallel_items.append((index, item))
            else:
                sequential_items.append((index, item))
        for index, item in sequential_items:
            run_slot, route = _route_for(item)
            if route is None:
                ordered[index] = {
                    "slot": item.get("slot") or "brain",
                    "label": _slot_label(item.get("slot") or "brain"),
                    "capability": item.get("capability"),
                    "model": None, "ok": False,
                    "error": ("no brain is loaded to run this "
                              "piece on."),
                    "elapsed_seconds": 0.0, "backend": None}
            else:
                ordered[index] = _run_one(route, item, generate_fn,
                                          models_dir, slot=run_slot)

        def _run_indexed(pair):
            index, item = pair
            run_slot, route = _route_for(item)
            if route is None:
                return index, {
                    "slot": item.get("slot") or "brain",
                    "label": _slot_label(item.get("slot") or "brain"),
                    "capability": item.get("capability"),
                    "model": None, "ok": False,
                    "error": ("no brain is loaded to run this "
                              "piece on."),
                    "elapsed_seconds": 0.0, "backend": None}
            return index, _run_one(route, item, generate_fn,
                                   models_dir, slot=run_slot)

        if parallel_items:
            if len(parallel_items) == 1:
                index, part = _run_indexed(parallel_items[0])
                ordered[index] = part
            else:
                with ThreadPoolExecutor(
                        max_workers=len(parallel_items)) as pool:
                    for index, part in pool.map(_run_indexed,
                                                parallel_items):
                        ordered[index] = part
        parts = [p for p in ordered if p is not None]
        merged = merge_results(parts, "together", shape["reason"])
        merged["elapsed_seconds"] = round(
            time.monotonic() - started, 3)
        return merged
    except Exception as e:
        return {"ok": False, "text": "",
                "parts": [], "failures": [],
                "mode": "sequential", "reason": "",
                "error": ("The parallel run could not start (%s) — "
                          "nothing ran." % e.__class__.__name__),
                "elapsed_seconds": round(time.monotonic() - started, 3)}


def run_split(pieces, switches, models_dir=None, base=None,
              ram_gb=None, generate_fn=None, loader=None):
    """The listen/watch/respond/act split as one call:
    ``pieces`` maps capability -> prompt ("listen", "watch",
    "respond", "act" — only the ones with a prompt run).
    Listening goes to Brain 2, watching to Brain 3,
    responding to Brain 1, acting to Brain 2 (see
    SPLIT_SLOT — four capabilities on three brains means one
    brain doubles up, and the background pair is the honest
    doubling). Returns run_parallel()'s shape. Never raises."""
    try:
        tasks = []
        for cap in two_model.PARALLEL_CAPABILITIES:
            prompt = (pieces or {}).get(cap)
            if prompt is None:
                continue
            prompt = str(prompt).strip()
            if not prompt:
                continue
            tasks.append({"prompt": prompt,
                          "slot": SPLIT_SLOT[cap],
                          "capability": cap})
        if not tasks:
            return {"ok": False, "text": "",
                    "parts": [], "failures": [],
                    "mode": "sequential", "reason": "",
                    "error": "There were no pieces to run.",
                    "elapsed_seconds": 0.0}
        return run_parallel(tasks, switches, models_dir, base,
                            ram_gb=ram_gb, generate_fn=generate_fn,
                            loader=loader)
    except Exception as e:
        return {"ok": False, "text": "",
                "parts": [], "failures": [],
                "mode": "sequential", "reason": "",
                "error": ("The split run could not start (%s) — "
                          "nothing ran." % e.__class__.__name__),
                "elapsed_seconds": 0.0}


def status(switches, models_dir=None, base=None, ram_gb=None):
    """The three-brain state in plain words, for the CLI and
    diagnostics: the mode, the plain reason, each brain's
    file and estimated RAM, which capabilities are on, and
    which models are loaded right now. Returns a dict with
    "text" (multi-line plain words) plus the shape. Never
    raises."""
    try:
        shape = parallel_shape(switches, models_dir, base,
                               ram_gb=ram_gb)
        lines = []
        lines.append("Parallel multitasking: %s."
                     % shape["mode"])
        lines.append(shape["reason"])
        for entry in (shape.get("brains") or []):
            cost = entry.get("estimated_gb")
            lines.append(
                "%s: %s%s."
                % (entry.get("label") or entry.get("slot"),
                   entry.get("file") or "no model",
                   (" — about %s GB to hold" % cost)
                   if cost is not None else ""))
        on = shape.get("enabled") or []
        lines.append("Parallel capabilities on: %s."
                     % (", ".join(on) if on else "none"))
        try:
            held = [s.get("model") for s in runner.active_servers()]
            held += [m.get("model")
                     for m in gpt4all_backend.active_models()]
        except Exception:
            held = []
        held = [h for h in held if h]
        lines.append("Loaded right now: %s."
                     % (", ".join(sorted(set(held)))
                        if held else "nothing — no server is running"))
        out = dict(shape)
        out["text"] = "\n".join(lines)
        return out
    except Exception as e:
        return {"mode": "sequential", "blocked": False,
                "blocked_reason": "", "brains": [],
                "total_gb": None, "ram_gb": None,
                "reason": ("The parallel state could not be "
                           "checked (%s)." % e.__class__.__name__),
                "parallel": {}, "enabled": [],
                "text": "The parallel state could not be checked."}


# --- Bigger-brain escalation (V36) ---------------------------------

def _decider_label(route):
    """Which brain a resolved route is, in plain words: "8B",
    "3B (stand-in)", or the routed model itself (the current
    brain). The size is read from the model file's name and
    the model key, never assumed from the slot: "8b" in either
    means the 8B, "3b" the 3B. Never raises."""
    try:
        name = ("%s %s" % ((route or {}).get("file") or "",
                           (route or {}).get("model") or "")).lower()
        if "8b" in name:
            return "8B"
        if "3b" in name:
            return "3B (stand-in)"
        return (route or {}).get("model") or "the current brain"
    except Exception:
        return "the current brain"


def decide_with_bigger_brain(decision_prompt, switches, models_dir=None,
                             generate_fn=None):
    """Ask the bigger brain to decide, and say which brain
    decided. The decider is the brain slot's own pick, resolved
    the same way the router resolves it (the owner's pick first,
    then the chain): the 8B when it is configured and present,
    the 3B as the stand-in when the 8B is not, else whatever
    brain is running now. The decision call is the same shape
    as the do-channel's: temperature 0, the caller's prompt
    carried whole — any grammar lives in the prompt text the
    caller passes, and the decider's raw text comes back
    untouched. ``generate_fn`` is the test hook (same shape as
    _run_one's: generate_fn(route, prompt, max_tokens,
    temperature=...) -> a runner-style {"ok", "text", ...}
    dict); without it the real brain.generate runs the call.

    Returns {"ok", "text", "error", "decider"}: "decider" is
    "8B", "3B (stand-in)", or the current brain's model key.
    Never raises, and never fails the turn: any error returns
    ok=False and the caller falls back to TRY (the small brain
    decides for itself). Master OFF blocks
    it the same way it blocks every generation — the block
    reason comes back as the error."""
    try:
        prompt = (decision_prompt or "").strip()
        if not prompt:
            return {"ok": False, "text": "",
                    "error": ("There was no decision to make — no "
                              "prompt was given."),
                    "decider": ""}
        blocked = brain.switch_block()
        if blocked:
            return {"ok": False, "text": "", "error": blocked,
                    "decider": ""}
        route = brain.route("chat", models_dir=models_dir)
        if not route or not route.get("model"):
            return {"ok": False, "text": "",
                    "error": ("No brain is loaded to decide with — "
                              "the small brain decides for itself."),
                    "decider": ""}
        decider = _decider_label(route)
        if generate_fn is not None:
            try:
                out = generate_fn(route, prompt, 512,
                                  temperature=0.0)
            except Exception as e:
                return {"ok": False, "text": "",
                        "error": ("the decider brain failed (%s)."
                                  % e.__class__.__name__),
                        "decider": decider}
        else:
            try:
                out = brain.generate(
                    "chat", prompt, models_dir=models_dir,
                    temperature=0.0, force_single=True)
            except Exception as e:
                return {"ok": False, "text": "",
                        "error": ("the decider brain failed (%s)."
                                  % e.__class__.__name__),
                        "decider": decider}
        if not isinstance(out, dict) or not out.get("ok"):
            return {"ok": False, "text": "",
                    "error": ((out or {}).get("error")
                              or "the decider brain could not "
                                 "answer."),
                    "decider": decider}
        text = ((out or {}).get("text") or "").strip()
        if not text:
            return {"ok": False, "text": "",
                    "error": ("the decider brain gave back nothing "
                              "usable."),
                    "decider": decider}
        return {"ok": True, "text": text, "error": "",
                "decider": decider}
    except Exception as e:
        return {"ok": False, "text": "",
                "error": ("the decider brain could not run (%s)."
                          % e.__class__.__name__),
                "decider": ""}
