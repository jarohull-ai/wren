"""Genuine step-by-step reasoning path (Stage 3 S3-6b).

S3-6 wired two models together (thinker + checker), but a
single-pass answer is not reasoning. This module is the real
path Bunny asked for (Nov 12 ~04:41 CST): ALL builds get real
AI reasoning — thinking things through step by step, not just
answering. For Wren PC it lands here:

1. DECOMPOSE — the task is broken into an explicit step list
   BEFORE anything is answered. The list is part of the
   record the caller gets back: it is worked through, not
   hidden inside one generation.
2. WORK STEP BY STEP — each step is worked in turn on the
   thinker path (S3-6's generate_thinker_thought route), with
   the why-frame in front for reasoning-heavy tasks.
3. CHECK THE REASONING — the critic checks the STEPS and the
   why behind them, per step, not just the final answer. A
   flawed step is caught by the check.
4. ABSTAIN PLAINLY — if the check fails and one correction
   round does not hold, the path says plainly "I can't work
   this out" and returns no answer at all. NEVER a made-up
   answer in place of one it could not work out.
5. SWAPPABLE THINKER-MODEL SLOT — the reasoner role maps to
   a model key from the existing "reasoner" slot
   (tools/brain.py CHAINS["reasoner"]). TODAY the slot
   resolves to Dolphin: with the models on disk now, the
   reasoner chain falls through to dolphin-8b (no R1 file is
   on disk), and that is what this path runs on — see
   reasoner_model_today(). A dedicated reasoning model is
   ONLY a candidate for the role later: DeepSeek R1 Distill
   Qwen 14B abliterated (model key "r1-14b-abliterated") —
   permission was granted Nov 9, it was NOT downloaded, and
   no code here fetches it. The slot takes a model key
   (reason(..., reasoner_model="r1-14b-abliterated")), so the
   model can be slotted in later; which model reasons better
   is decided by measurement on her PC, not by a guess in
   code. There is no model fetching anywhere in this module:
   no network, no file fetching, no installer — the slot
   only ever picks a file already on disk.

No new switch: the path rides the existing why-frame (on by
default, no switch) and the multi-model machinery. Ordinary
chat is untouched — the path runs only for reasoning-heavy
tasks (brain.WHY_TASKS) when the caller asks for it
(brain.generate(reasoning=True), or reason() directly).

Error handling on everything: every public function returns
a plain dict and never raises. One failed step, one failed
check, or one missing model never takes the caller down —
the worst outcome is a plain abstention, never a crash and
never a fabricated answer.
"""

import re

from tools import brain

# The plain abstention. It is the ONLY text returned when the
# reasoning could not be worked out or could not be verified
# — the flawed or unchecked answer is never returned beside
# it, so it cannot be mistaken for an answer.
ABSTAIN_TEXT = (
    "I can't work this out — I tried to think it through step "
    "by step and the check on my reasoning didn't hold, so I'm "
    "not going to guess an answer.")

# The candidate reasoning model for the reasoner slot, later:
# DeepSeek R1 Distill Qwen 14B abliterated. NOT on disk, NOT
# fetched by any code here — it is a candidate only, decided
# by measurement on her PC. The key must be one of
# brain.CHAINS["reasoner"]; anything else is refused plainly
# by resolve_reasoner_route().
REASONING_MODEL_CANDIDATE_KEY = "r1-14b-abliterated"
REASONING_MODEL_CANDIDATE_NAME = (
    "DeepSeek R1 Distill Qwen 14B abliterated")

# How many times a failed step is retried before it is marked
# not-worked (the checker then sees it and decides), and how
# many correction rounds a failed check gets before the path
# abstains. One round only: a second round would be the path
# arguing with itself, and the owner is better served by a
# plain "I can't work this out".
_STEP_RETRIES = 1
_MAX_CORRECTION_ROUNDS = 1


def is_reasoning_task(task):
    """Is this a reasoning-heavy task (the WHY_TASKS set)?
    The reasoning path is for these tasks; ordinary chat is
    untouched."""
    return task in brain.WHY_TASKS


def reasoner_model_today(models_dir=None):
    """Which model the reasoning path runs on TODAY, measured
    from the disk, not asserted: route("reason") against the
    models actually on disk. Returns {"model", "file", "slot",
    "status"} — or {"model": None, ...} with the plain status
    when no reasoner model is on disk at all. With the models
    on disk now this is dolphin-8b: the reasoner chain falls
    through to it because no R1 file is on disk. Never raises."""
    try:
        r = brain.route("reason", models_dir)
    except Exception as e:
        return {"model": None, "file": None, "slot": "reasoner",
                "status": "the reasoner model could not be checked "
                          "(%s)." % e}
    return {"model": r.get("model"), "file": r.get("file"),
            "slot": r.get("slot"), "status": r.get("status")}


def resolve_reasoner_route(models_dir=None, model_key=None):
    """Resolve the reasoner slot to a route.

    model_key None: the normal route — brain.route("reason"),
    which walks the reasoner chain and takes the first file
    on disk (dolphin-8b today).
    model_key given: that key must be in the reasoner chain
    AND its file must be on disk (header checked, size
    checked, same gates as brain.route). That is the slot the
    future reasoning model is dropped into: pass
    model_key="r1-14b-abliterated" once that file is on disk
    and the steps run on it instead — decided by measurement,
    not by code.

    Returns {"ok": True, "route": ...} or {"ok": False,
    "error": ...}. Never raises, never fetches anything."""
    try:
        if not model_key:
            r = brain.route("reason", models_dir)
            if not r.get("model"):
                return {"ok": False, "error": r.get("status") or
                        "no reasoner model is on disk."}
            return {"ok": True, "route": r}
        chain = {key: (filename, size_gb, tier)
                 for key, filename, size_gb, tier
                 in brain.CHAINS.get("reasoner", [])}
        if model_key not in chain:
            return {"ok": False,
                    "error": ("%r is not a reasoner-slot model "
                              "(the reasoner slot holds: %s) — "
                              "nothing was changed and nothing was "
                              "fetched."
                              % (model_key, ", ".join(chain)))}
        filename, size_gb, tier = chain[model_key]
        found = brain.scan_models(models_dir) or {}
        entry = found.get(filename)
        if not entry or not entry.get("header", {}).get("ok"):
            return {"ok": False,
                    "error": ("%s (%s) is not on disk with a valid "
                              "model header — the reasoning model "
                              "has to be on disk first; nothing was "
                              "fetched." % (model_key, filename))}
        if entry.get("gb", 0) < size_gb * 0.5:
            return {"ok": False,
                    "error": ("%s (%s) is on disk but too small "
                              "(%.2f GB) to be a real model file — "
                              "it is not used."
                              % (model_key, filename, entry.get("gb", 0)))}
        # Tier from measurement when the file parses, else the
        # chain tier — the same rule brain.route() uses.
        tier_source = "chain"
        params_b = None
        ctx_len = None
        try:
            measured = brain.gguf_parameter_count(entry["path"])
        except Exception:
            measured = {"ok": False}
        if measured.get("ok"):
            tier = brain.tier_for_parameters(measured["parameters"])
            tier_source = "measured"
            params_b = round(measured["parameters"] / 1e9, 2)
            ctx_len = measured.get("context_length")
            if ctx_len:
                tier, _dropped, _note = brain.apply_header_ceiling(
                    tier, ctx_len)
        ctx, reserve = brain.BUDGETS[tier]
        route = {"task": "reason", "slot": "reasoner",
                 "model": model_key, "file": filename, "tier": tier,
                 "tier_source": tier_source,
                 "parameters_billions": params_b,
                 "context_length": ctx_len,
                 "context": ctx, "output_reserve": reserve,
                 "prompt_budget": ctx - reserve,
                 "on_disk": entry,
                 "fallback_chain": [c[0] for c in
                                    brain.CHAINS["reasoner"]],
                 "status": "routed to %s (%s), tier %s"
                           % (model_key, filename, tier)}
        return {"ok": True, "route": route}
    except Exception as e:
        return {"ok": False,
                "error": "the reasoner model could not be resolved "
                         "(%s)." % e}


def _generate(route, prompt, max_tokens, temperature, generate_fn):
    """One generation through the injected hook (tests) or the
    real thinker path (S3-6's generate_thinker_thought, one
    fresh runner per pass, released afterwards — llama-server
    or GPT4All, whichever this install uses). Returns a
    runner-style {"ok", "text", ...} dict, never raises."""
    try:
        if generate_fn is not None:
            out = generate_fn(route, prompt, max_tokens, temperature)
        else:
            out = brain.generate_thinker_thought(
                prompt, route, max_tokens=max_tokens,
                temperature=temperature)
        if not isinstance(out, dict):
            return {"ok": False,
                    "error": "the generation gave back nothing usable."}
        return out
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _parse_steps(text):
    """Parse a numbered step list out of model text. Lines of
    the form "1. ...", "2) ..." or "Step 1: ..." count, in
    order, de-duplicated by number (the first wording wins).
    Anything else is not a step. Returns the list of step
    texts, in order — [] when the text lists no steps at
    all."""
    steps = {}
    try:
        for line in (text or "").splitlines():
            line = line.strip()
            if not line:
                continue
            m = re.match(r"^(?:step\s+)?(\d+)\s*[.)]\s*(.+)$",
                         line, re.IGNORECASE)
            if m:
                n = int(m.group(1))
                if n not in steps and m.group(2).strip():
                    steps[n] = m.group(2).strip()
                continue
            m = re.match(r"^step\s+(\d+)\s*:\s*(.+)$", line,
                         re.IGNORECASE)
            if m:
                n = int(m.group(1))
                if n not in steps and m.group(2).strip():
                    steps[n] = m.group(2).strip()
    except Exception:
        return []
    return [steps[n] for n in sorted(steps)]


def decompose(task, prompt, generate_fn=None, route=None,
              models_dir=None, max_tokens=200):
    """Break a reasoning-heavy task into an explicit step list
    BEFORE answering. The model is asked for numbered steps
    only; the parsed list is the list the rest of the path
    works through, and it is returned in the record — visible,
    not hidden inside one generation. When the model lists no
    usable steps, the fallback is a single step ("work out the
    answer to ..."), clearly marked decomposed_by="fallback"
    so the record never pretends the model decomposed it.
    Returns {"steps", "decomposed_by", "raw"}. Never raises."""
    try:
        if route is None:
            resolved = resolve_reasoner_route(models_dir)
            route = resolved.get("route") if resolved.get("ok") else None
        if not route or not route.get("model"):
            return {"steps": ["Work out the answer to: %s" % prompt],
                    "decomposed_by": "fallback",
                    "raw": "",
                    "error": "no reasoner model to decompose with."}
        framed = brain.apply_why_frame(task, prompt)
        ask = ("Break this task into numbered steps, and reply "
               "with the numbered steps only — one step per line, "
               "no answer yet, no extra text:\n\n%s" % framed)
        out = _generate(route, ask, max_tokens, 0.7, generate_fn)
        raw = (out.get("text") or "") if out.get("ok") else ""
        steps = _parse_steps(raw)
        if steps:
            return {"steps": steps, "decomposed_by": "model",
                    "raw": raw}
        return {"steps": ["Work out the answer to: %s" % prompt],
                "decomposed_by": "fallback", "raw": raw}
    except Exception as e:
        return {"steps": ["Work out the answer to: %s" % prompt],
                "decomposed_by": "fallback", "raw": "",
                "error": str(e)}


def build_step_critique_prompt(task, prompt, steps, step_results,
                               final_text):
    """The critic's prompt for the reasoning path: check the
    STEPS and the why behind them, not just the final answer.
    Each step is shown with the work done on it, so the critic
    reads the reasoning itself. The critic answers per step —
    "Step N: OK" or "Step N: FLAWED — <the reason>" — and ends
    with exactly one verdict line, "VERDICT: PASS" or
    "VERDICT: FAIL". A step that was never worked is shown as
    NOT WORKED: there is no reasoning to check for it, so it
    is a flaw, not a pass. The why-check from
    build_critique_prompt is kept: a step with no reason given
    for it, or a cause never looked for, is a finding like any
    other. The opening line matches brain.build_critique_prompt
    so the same check-only contract holds."""
    lines = [
        "You are checking another model's answer to a request. "
        "Do not answer the request again and do not repeat the "
        "answer. Read it only for mistakes, step by step.",
        "",
        "Request (%s): %s" % (task, prompt),
        "",
        "The reasoning, step by step — check EACH step, and the "
        "why behind it, not just the final answer:",
    ]
    for i, step in enumerate(steps, 1):
        result = step_results[i - 1] if i - 1 < len(step_results) else {}
        worked = (result or {}).get("text") or ""
        if (result or {}).get("ok") and worked.strip():
            lines.append("Step %d: %s" % (i, step))
            lines.append("  Worked as: %s" % worked.strip())
        else:
            lines.append("Step %d: %s" % (i, step))
            lines.append("  Worked as: NOT WORKED — no reasoning was "
                         "produced for this step, so there is nothing "
                         "to check. That is a flaw.")
    lines += [
        "",
        "Final answer, put together from the steps above:",
        "%s" % (final_text or "(no final answer was produced)"),
        "",
        "For EACH step, say whether the reasoning holds: does "
        "the worked step follow from the step before it, are "
        "the numbers and units right, does the step actually "
        "work, and does it say WHY it is needed — the cause or "
        "reason behind it, not just what to do? A step that "
        "mistakes a symptom for a cause, or that acts without "
        "asking why, is flawed. A step with no reason given is "
        "flawed. List only what is wrong, missing, or risky, "
        "one short line per step, in this exact form:",
        "Step 1: OK",
        "Step 2: FLAWED — <one short reason>",
        "Then, on its own last line, exactly one of these:",
        "VERDICT: PASS",
        "VERDICT: FAIL",
        "If every step holds and nothing is wrong, missing, or "
        "risky, reply with exactly this line and nothing else: "
        "NO CORRECTIONS — the reasoning looks right.",
    ]
    return "\n".join(lines)


def parse_step_check(text):
    """Read a critic's step-check reply. Returns {"verdict":
    "pass"|"fail"|"unknown", "per_step": {n: True|False},
    "failed_steps": [n], "notes": text}. The verdict line
    decides when it is there; any FLAWED step fails the check
    even beside a PASS line (a flawed step is a flawed
    check); NO CORRECTIONS with no flawed step passes; a
    reply with no verdict, no per-step lines and no
    no-corrections line is "unknown" — the reasoning was not
    verified, and the caller abstains rather than trusting
    it. An empty reply is unknown. Never raises."""
    try:
        raw = (text or "").strip()
        per_step = {}
        if not raw:
            return {"verdict": "unknown", "per_step": {},
                    "failed_steps": [], "notes": ""}
        upper = raw.upper()
        for m in re.finditer(r"STEP\s+(\d+)\s*:\s*(OK|FLAWED)",
                             upper):
            per_step[int(m.group(1))] = (m.group(2) == "OK")
        failed = sorted(n for n, ok in per_step.items() if not ok)
        if "VERDICT: FAIL" in upper or failed:
            verdict = "fail"
        elif "VERDICT: PASS" in upper:
            verdict = "pass"
        elif brain.CRITIQUE_NO_CORRECTIONS in upper:
            verdict = "pass"
        else:
            verdict = "unknown"
        return {"verdict": verdict, "per_step": per_step,
                "failed_steps": failed, "notes": raw}
    except Exception:
        return {"verdict": "unknown", "per_step": {},
                "failed_steps": [], "notes": (text or "")}


def _work_one_step(step, number, total, task, prompt, route,
                   generate_fn, critic_note=None, max_tokens=300):
    """Work one step on the thinker path, with one retry on
    failure. A critic note (from a failed check) is handed to
    the rework so the correction is aimed at what was wrong.
    Returns {"ok", "text"/"error", "step", "number",
    "attempts"}. Never raises."""
    framed = brain.apply_why_frame(task, prompt)
    ask = ("Reasoning step %d of %d: %s\n\n"
           "Work this step, step by step, and say why each part "
           "of it is needed. Do not answer the whole request — "
           "only this step. Original request: %s"
           % (number, total, step, framed))
    if critic_note:
        ask += ("\n\nThe check on the earlier try found this wrong "
                "with this step — fix it: %s" % critic_note)
    attempts = 0
    last_error = ""
    while attempts <= _STEP_RETRIES:
        attempts += 1
        out = _generate(route, ask, max_tokens, 0.7, generate_fn)
        if out.get("ok") and (out.get("text") or "").strip():
            return {"ok": True, "text": out["text"].strip(),
                    "step": step, "number": number,
                    "attempts": attempts}
        last_error = out.get("error") or "the step produced nothing."
    return {"ok": False, "error": last_error, "step": step,
            "number": number, "attempts": attempts}


def _synthesize(task, prompt, steps, step_results, route,
                generate_fn, max_tokens=400):
    """Put the worked steps together into the final answer,
    using ONLY the worked steps — no new facts, no guessing
    past them. Returns a runner-style dict. Never raises."""
    worked = []
    for i, result in enumerate(step_results, 1):
        if (result or {}).get("ok"):
            worked.append("Step %d: %s\n  Worked as: %s"
                          % (i, steps[i - 1],
                             (result.get("text") or "").strip()))
    framed = brain.apply_why_frame(task, prompt)
    ask = ("Answer the original request using only the worked "
           "steps below. Do not add facts that are not in the "
           "steps, and do not guess past them. Say why each step "
           "is needed in the answer.\n\nOriginal request: %s\n\n"
           "Worked steps:\n%s"
           % (framed, "\n".join(worked)))
    return _generate(route, ask, max_tokens, 0.7, generate_fn)


def _run_check(task, prompt, steps, step_results, final_text,
               critic_route, generate_fn, max_tokens=400):
    """One critic pass over the steps and the final answer.
    Returns {"check": parse_step_check(...), "critique": text,
    "critic_failed": error|None}. A critic that errors or
    returns nothing is a failed check, not a pass — an
    unchecked answer is never presented as checked. Never
    raises."""
    try:
        ask = build_step_critique_prompt(
            task, prompt, steps, step_results, final_text)
        if generate_fn is not None:
            out = generate_fn(critic_route, ask, max_tokens, 0.0)
        else:
            out = brain._run_single_pass(critic_route, ask,
                                         max_tokens, temperature=0.0)
        if not isinstance(out, dict) or not out.get("ok"):
            error = ((out or {}).get("error")
                     if isinstance(out, dict) else None) or \
                "the critic pass gave back nothing usable."
            return {"check": {"verdict": "unknown", "per_step": {},
                              "failed_steps": [], "notes": ""},
                    "critique": "", "critic_failed": error}
        critique = (out.get("text") or "").strip()
        if not critique:
            return {"check": {"verdict": "unknown", "per_step": {},
                              "failed_steps": [], "notes": ""},
                    "critique": "", "critic_failed":
                        "the critic pass returned nothing."}
        return {"check": parse_step_check(critique),
                "critique": critique, "critic_failed": None}
    except Exception as e:
        return {"check": {"verdict": "unknown", "per_step": {},
                          "failed_steps": [], "notes": ""},
                "critique": "", "critic_failed": str(e)}


def _abstain(record, why):
    """The plain abstention, in the shape of a reason() result:
    ok False, abstained True, the ONLY text is the plain
    abstention plus the plain reason — the flawed or
    unchecked answer is never in it."""
    record = dict(record)
    record["ok"] = False
    record["abstained"] = True
    record["text"] = ABSTAIN_TEXT + " (%s)" % why
    record["abstain_reason"] = why
    return record


def reason(task, prompt, models_dir=None, generate_fn=None,
           thinker_route=None, reasoner_model=None,
           max_tokens=None):
    """Run one reasoning-heavy task through the genuine
    reasoning path: decompose into explicit steps, work each
    step in turn on the reasoner slot, put the steps together
    into a final answer, and have the critic check the steps
    and the why behind them. A failed check gets ONE
    correction round (the flawed steps re-worked with the
    critic's note, then re-checked); if the re-check still
    fails, or the check itself fails, the path abstains
    plainly — "I can't work this out" — and returns no
    answer at all, never a made-up one.

    thinker_route (a route dict) wins when given — the think
    tick passes the second model's route here. Else
    reasoner_model (a model key in the reasoner slot) wins.
    Else the slot resolves itself (dolphin-8b today).

    generate_fn is a test hook only, with the same shape as
    brain.generate_multimodel's: generate_fn(route, prompt,
    max_tokens, temperature) -> {"ok", "text", ...}. With no
    hook the real thinker/critic passes run.

    Returns the full record: {"ok", "text", "abstained",
    "steps", "step_results", "check", "critique",
    "reasoner_model", "critic_model", "weak_check",
    "decomposed_by", "corrections_applied",
    "correction_rounds", "route", "critic_route",
    "models_used", "multimodel", "reasoning_task"}. Never
    raises: the worst outcome is an error dict or a plain
    abstention."""
    record = {"ok": False, "abstained": False, "text": "",
              "steps": [], "step_results": [], "check": None,
              "critique": "", "reasoner_model": None,
              "critic_model": None, "weak_check": False,
              "decomposed_by": "fallback",
              "corrections_applied": False,
              "correction_rounds": 0, "route": None,
              "critic_route": None, "models_used": [],
              "reasoning_task": task in brain.WHY_TASKS,
              "reasoning": True}
    try:
        blocked = brain.switch_block()
        if blocked:
            record["error"] = blocked
            return record
        if thinker_route and thinker_route.get("model"):
            route = thinker_route
        else:
            resolved = resolve_reasoner_route(
                models_dir, model_key=reasoner_model)
            if not resolved.get("ok"):
                record["error"] = resolved.get("error")
                return record
            route = resolved["route"]
        record["route"] = route
        record["reasoner_model"] = route.get("model")
        try:
            pick = brain.pick_critic(task, models_dir)
            critic_route = pick.get("critic") or route
            weak_check = bool(pick.get("weak_check"))
        except Exception:
            critic_route = route
            weak_check = True
        record["critic_route"] = critic_route
        record["critic_model"] = critic_route.get("model")
        record["weak_check"] = weak_check
        models_used = [route.get("model")]
        if critic_route.get("model") != route.get("model"):
            models_used.append(critic_route.get("model"))
        record["models_used"] = models_used
        record["multimodel"] = {
            "mode": "reasoning",
            "heavy_task": task in brain.HEAVY_TASKS,
            "why_reasoning": task in brain.WHY_TASKS,
            "primary_model": route.get("model"),
            "critic_model": critic_route.get("model"),
            "models_used": models_used,
            "weak_check": weak_check,
            "loaded_together": False,
            "reason": ("reasoning path: decompose into steps, work "
                       "each step on %s, critic %s checks the "
                       "steps and the why."
                       % (route.get("model"),
                          critic_route.get("model")))}
        # 1. Decompose, before anything is answered.
        dec = decompose(task, prompt, generate_fn=generate_fn,
                        route=route, models_dir=models_dir)
        steps = dec.get("steps") or []
        record["steps"] = steps
        record["decomposed_by"] = dec.get("decomposed_by")
        if not steps:
            return _abstain(record, "no steps could be worked out "
                                     "for this task")
        cap = max_tokens if max_tokens is not None else 300

        def work_all(notes_by_step=None):
            notes_by_step = notes_by_step or {}
            results = []
            for i, step in enumerate(steps, 1):
                results.append(_work_one_step(
                    step, i, len(steps), task, prompt, route,
                    generate_fn,
                    critic_note=notes_by_step.get(i),
                    max_tokens=cap))
            return results

        # 2. Work each step in turn.
        step_results = work_all()
        record["step_results"] = step_results
        # 3. Put the worked steps together into the answer.
        synth = _synthesize(task, prompt, steps, step_results,
                            route, generate_fn,
                            max_tokens=max_tokens or 400)
        if not synth.get("ok") or not (synth.get("text") or "").strip():
            return _abstain(
                record, "the steps were worked but the answer "
                        "could not be put together from them")
        final_text = synth["text"].strip()
        # 4. Check the reasoning — the steps and the why, per step.
        checked = _run_check(task, prompt, steps, step_results,
                             final_text, critic_route, generate_fn)
        record["check"] = checked["check"]
        record["critique"] = checked["critique"]
        if checked["critic_failed"] is not None:
            return _abstain(
                record, "the check on the reasoning itself failed "
                        "(%s) — the answer is unchecked, so it is "
                        "not given" % checked["critic_failed"])
        if checked["check"]["verdict"] == "fail":
            # One correction round: re-work the flawed steps
            # with the critic's note, put them together again,
            # and check again. Anything else still failing
            # after that is an abstention, not a guess.
            record["correction_rounds"] = 1
            notes = {}
            critique = checked["critique"] or ""
            for n in checked["check"]["failed_steps"]:
                notes[n] = critique
            # Steps the check named as flawed but the record
            # has no number for still get the note on the
            # first step, so the rework is aimed, not blind.
            if not notes and critique:
                notes[1] = critique
            step_results = work_all(notes_by_step=notes)
            record["step_results"] = step_results
            synth = _synthesize(task, prompt, steps, step_results,
                                route, generate_fn,
                                max_tokens=max_tokens or 400)
            if not synth.get("ok") or not (synth.get("text") or "").strip():
                return _abstain(
                    record, "the corrected steps could not be put "
                            "together into an answer")
            final_text = synth["text"].strip()
            checked = _run_check(task, prompt, steps, step_results,
                                 final_text, critic_route, generate_fn)
            record["check"] = checked["check"]
            record["critique"] = checked["critique"]
            if checked["critic_failed"] is not None:
                return _abstain(
                    record, "the re-check on the reasoning itself "
                            "failed (%s) — the answer is unchecked, "
                            "so it is not given"
                            % checked["critic_failed"])
            if checked["check"]["verdict"] != "pass":
                return _abstain(
                    record, "the check on the reasoning failed even "
                            "after correcting the flawed steps")
            record["corrections_applied"] = True
        elif checked["check"]["verdict"] != "pass":
            return _abstain(
                record, "the reasoning could not be verified — the "
                        "check gave no clear pass")
        # 5. The check passed: merge the critic's notes in,
        # for real, the same way the multi-model path does.
        merged = brain.merge_with_critique(
            final_text, checked["critique"], route.get("model"),
            critic_route.get("model"), weak_check=weak_check)
        record["ok"] = True
        record["text"] = merged["text"]
        record["critique_found_issues"] = merged.get(
            "critique_found_issues")
        record["critique_empty"] = merged.get("critique_empty")
        return record
    except Exception as e:
        record["error"] = ("the reasoning path failed (%s) — "
                           "nothing was answered." % e)
        return record
