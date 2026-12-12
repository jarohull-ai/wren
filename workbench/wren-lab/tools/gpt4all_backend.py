"""GPT4All backend (Wren's own, native) — the second runner.

Wren runs its brain through one of two runners, picked at
install (see tools/runner_choice.py): llama-server (the
default path, tools/runner.py) or GPT4All (this module, for
older CPUs without AVX2, like a ThinkPad T430). The brain
paths call this module with the same ok/error shape as the
llama runner, so the callers never know which runner ran —
except where the runners genuinely differ, and then the
difference is said plainly (see below).

Only three GPT4All calls are ever used here — the ones Neuro
Sentin PC proved live against gpt4all 2.8.2 (Oct 2026):
GPT4All(path), model.generate(text, max_tokens=...), and
model.chat_session(system_prompt=...) as a context manager.
Nothing else from the library is relied on: no callback, no
streaming, no embedding API (the memory embedder still needs
the llama-server binary — see MODEL_GUIDE.md).

The October lesson, carried over from Neuro Sentin PC: on
her Windows/non-AVX2 machine GPT4All failed with "Invalid
format string" on several models at once — its prompt
processing, not the model files — and a generation once hung
("lost my train of thought" loop). So generation here tries
THREE prompt shapes in order, exactly as NS PC's fix did:
  (a) chat_session — the model's own chat template;
  (b) simple — system prompt + request as plain text, NO
      special tokens at all (the shape that got past the
      format failure);
  (c) chatml — Wren's own ChatML prompt (the format Dolphin
      models were trained on; NS PC used Llama-3 headers
      here, Wren uses its own format because its models are
      Dolphin).
The first strategy returning non-empty text wins, is cached
per model file, and is tried first next time. A cached
strategy that later fails re-probes the others instead of
giving up. A blank reply from every strategy is a plain
failure, never a fake reply.

Honest differences from the llama path, stated here so no
caller has to discover them:
- Single shot, no continuation loop: GPT4All does not report
  whether a reply was cut off by the token cap, so a long
  answer may end at the output reserve. Ask for the rest in a
  smaller piece. "truncated" in the result means "the runner
  reported a cut-off" — GPT4All never reports one, so it is
  always False here.
- No temperature: the calls used here take no temperature, so
  the critic pass runs at the model's default sampling, not
  at temperature 0. The check still happens; it is just not
  deterministic.
- No grammar: a grammar-constrained call is refused plainly
  before it reaches this module (see tools/brain.py).
- No vision: GPT4All cannot see images here — the vision
  slot needs the llama runner (see tools/brain.py
  generate_vision).
- Stop: the stop flag is checked before generation and
  between strategies. A stop DURING one native generate call
  takes effect when that call returns — the call itself
  cannot be interrupted mid-token.
- One generation at a time per model, like the llama path:
  the lock for that model's slot is held for the whole call,
  so a second generation on the same instance can never start
  on top of a running one — while generations on different
  loaded models run at the same time.

A loaded model is held in _ACTIVE_HANDLES (path -> handle)
until release() — that is what "loaded" means for the slots
view, the same way a running llama-server process is what
"loaded" means there. generate() is the one-shot form: load,
generate, release. Live GPT4All generation is UNPROVEN in
this sandbox (the package is not installed here) and on
Windows — the true proof is a real install on her T430.
"""
import time
from pathlib import Path

from tools import venv_pip

# Strategy names, in the order they are tried. The cached
# winner for a model file is tried first next time.
STRATEGIES = ("chat_session", "simple", "chatml")

# Winning strategy per model file, so the next turn starts
# with the shape that worked last time.
_STRATEGY_BY_MODEL = {}

# Loaded models, held resident: path string -> handle dict.
# A model counts as loaded only while it is in here.
_ACTIVE_HANDLES = {}


def is_available():
    """True when the gpt4all package can be found WITHOUT
    importing it (importing is heavy and, on a machine the
    wheel was not built for, can die before any Python code
    runs)."""
    try:
        import importlib.util
        return importlib.util.find_spec("gpt4all") is not None
    except Exception:
        return False


def load(model_path):
    """Load one GPT4All model and hold it.

    Returns {"ok": True, "handle": ...} or {"ok": False,
    "error": ...} in plain words. A model that is already
    loaded is returned as-is — loading twice never loads
    twice. Never raises."""
    path = str(model_path)
    if path in _ACTIVE_HANDLES:
        return {"ok": True, "handle": _ACTIVE_HANDLES[path]}
    try:
        from gpt4all import GPT4All
    except Exception as e:
        return {"ok": False,
                "error": ("GPT4All is not installed (import "
                          "gpt4all failed: %s). Install it with: "
                          "%s — or re-run "
                          "the installer and pick GPT4All."
                          % (e.__class__.__name__,
                             venv_pip.venv_pip_command(
                                 "gpt4all==2.8.2")))}
    # Validate the file BEFORE GPT4All(path) (V32): a damaged
    # file used to reach the native loader, where a crash was
    # fatal to the whole process instead of a plain refusal.
    # The same verdict the llama launch uses (magic, whole
    # header, tail, fingerprint), so the two runners can never
    # disagree about a file. The import check comes first: when
    # the package itself is missing, that is the error to fix.
    try:
        from tools import runner as _runner
        problem = _runner.check_model_file(path)
    except Exception:
        problem = None
    if problem is not None:
        return {"ok": False,
                "error": problem + " No text was generated."}
    try:
        model = GPT4All(path)
    except MemoryError:
        return {"ok": False,
                "error": ("GPT4All ran out of memory loading %s — "
                          "this PC does not have enough free RAM "
                          "for that model. Try a smaller model."
                          % path)}
    except Exception as e:
        return {"ok": False,
                "error": ("GPT4All could not load %s (%s: %s). "
                          "No text was generated."
                          % (path, e.__class__.__name__, e))}
    handle = {"model": model, "path": path,
              "strategy": _STRATEGY_BY_MODEL.get(path)}
    _ACTIVE_HANDLES[path] = handle
    return {"ok": True, "handle": handle}


def release(handle):
    """Drop a loaded model. Safe to call with None or with a
    handle that is already released — it just makes sure the
    record is gone."""
    if not isinstance(handle, dict):
        return
    _ACTIVE_HANDLES.pop(str(handle.get("path")), None)
    try:
        handle["model"] = None
    except Exception:
        pass


def release_model(model_path):
    """Release the loaded model for this file, if any. Used by
    the slots release path, which only knows the file."""
    handle = _ACTIVE_HANDLES.get(str(model_path))
    if handle is not None:
        release(handle)


def active_models():
    """Plain list of GPT4All models held right now:
    [{"model": path, "backend": "gpt4all"}]. Empty means
    nothing is loaded. A non-empty list is normal too: a
    model loaded at startup stays loaded."""
    return [{"model": path, "backend": "gpt4all"}
            for path in sorted(_ACTIVE_HANDLES)]


def _attempt(handle, strategy, system_prompt, user_text, max_tokens):
    """One strategy attempt. Returns the raw text (possibly
    blank). Raises on a library failure — the caller turns
    that into the next strategy."""
    from tools import runner as _runner
    gpt = handle["model"]
    if strategy == "chat_session":
        with gpt.chat_session(system_prompt=system_prompt):
            return gpt.generate(user_text, max_tokens=max_tokens)
    if strategy == "simple":
        # Plain text, NO special tokens at all — the shape
        # that got past the October "Invalid format string"
        # failure. The system prompt stays in as plain words,
        # so the identity and first-person rules are not lost
        # with the tokens.
        prompt = ((system_prompt + "\n\n" + user_text)
                  if system_prompt else user_text)
        return gpt.generate(prompt, max_tokens=max_tokens)
    # chatml: Wren's own ChatML prompt, the format Dolphin
    # models were trained on.
    return gpt.generate(
        _runner.build_prompt(system_prompt, user_text),
        max_tokens=max_tokens)


def generate_on_handle(handle, user_text, context, output_reserve,
                       system_prompt=None, temperature=None,
                       max_tokens=None, grammar=None,
                       on_progress=None):
    """One generation on a loaded handle. Returns the same
    ok/error shape as runner.generate_with_server (single
    shot — see the module docstring for why there is no
    continuation loop here).

    temperature is accepted and ignored: the library calls
    used here take no temperature. grammar, when given, is
    refused plainly — GPT4All cannot constrain the output
    shape. on_progress is accepted and ignored (one call,
    nothing to report part-way). context is accepted for
    shape-compatibility with the llama path and used only
    for the prompt-budget guard. Never raises."""
    from tools import runner as _runner
    if not isinstance(handle, dict) or handle.get("model") is None:
        return {"ok": False,
                "error": "No GPT4All model was loaded to generate "
                         "on. No text was generated."}
    if grammar is not None:
        return {"ok": False,
                "error": ("A grammar-constrained call needs the "
                          "llama runner — GPT4All cannot constrain "
                          "the output shape. No text was generated.")}
    system = (system_prompt if system_prompt is not None
              else _runner.SYSTEM_PROMPT)
    reserve = int(max_tokens) if max_tokens is not None \
        else int(output_reserve)
    # The budget guard uses the ChatML prompt — the longest
    # shape tried — so a prompt this guard passes fits every
    # strategy. The trimmer in tools/brain.py already cut
    # memory context to the same budget; this is the second
    # line of defence, in the runner's own terms.
    budget_error = _runner._prompt_budget_check(
        _runner.build_prompt(system, user_text), context, reserve)
    if budget_error:
        return {"ok": False, "error": budget_error}
    strategies = list(STRATEGIES)
    cached = handle.get("strategy")
    if cached in strategies:
        strategies = [cached] + [s for s in strategies if s != cached]
    last_error = None
    started = time.time()
    # One generation at a time PER MODEL: the lock is for this
    # model's slot (see tools/runner.py _lock_for), so a second
    # generation on the same GPT4All instance waits — the
    # instance is not thread-safe — while generations on
    # different loaded models run at the same time, which is
    # what three brains at once needs on a GPT4All install.
    with _runner._lock_for(("gpt4all", handle["path"])):
        _runner.clear_stop()
        for strat in strategies:
            if _runner.stop_requested():
                return {"ok": False,
                        "error": "Generation stopped by the owner.",
                        "stopped": True}
            try:
                text = _attempt(handle, strat, system, user_text,
                                reserve)
            except Exception as e:
                last_error = ("GPT4All strategy %s failed (%s: %s)."
                              % (strat, e.__class__.__name__, e))
                continue
            text = (text or "").strip()
            if text:
                handle["strategy"] = strat
                _STRATEGY_BY_MODEL[handle["path"]] = strat
                return {"ok": True, "text": text,
                        "truncated": False,
                        "model_output_tokens": None,
                        "elapsed_seconds": round(time.time() - started, 2),
                        "strategy": strat,
                        "backend": "gpt4all",
                        "model": handle["path"]}
            last_error = ("GPT4All strategy %s returned nothing."
                          % strat)
    return {"ok": False,
            "error": (last_error or "GPT4All returned nothing on "
                                   "every strategy. No text was "
                                   "generated."),
            "elapsed_seconds": round(time.time() - started, 2)}


def generate(model_path, user_text, context, output_reserve,
             system_prompt=None, temperature=None,
             max_tokens=None, grammar=None, on_progress=None):
    """One generation through GPT4All, mirroring
    runner.generate_with_server. Returns the same ok/error
    shape. A model already loaded (startup load) is reused
    and left loaded — that is the point of loading at
    startup. A model loaded fresh here is released
    afterwards, as before. Never raises."""
    already = str(model_path) in _ACTIVE_HANDLES
    loaded = load(model_path)
    if not loaded["ok"]:
        return {"ok": False, "error": loaded["error"]}
    handle = loaded["handle"]
    try:
        return generate_on_handle(
            handle, user_text, context, output_reserve,
            system_prompt=system_prompt, temperature=temperature,
            max_tokens=max_tokens, grammar=grammar,
            on_progress=on_progress)
    finally:
        if not already:
            release(handle)
