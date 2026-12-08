"""Ollama HTTP client (Phase 7) — local Ollama only, never a remote host.

Deliberate choices, recorded so a later reader can see why:
- Ollama is an OPTIONAL backend, not the default. The default
  generation path is still llama-server serving a GGUF in models/
  (see tools/runner.py). Ollama exists because it is the simpler
  Windows install (OllamaSetup.exe / winget), and Bunny's T430
  may already have it — but an Ollama model is NOT a file in
  models/, so the router cannot see it. The Ollama path therefore
  takes an explicit model name (or a single installed model, see
  pick_model()), and reports its own status separately.
- Localhost only, enforced here, not just documented: the URL
  must point at 127.0.0.1, localhost, or ::1. Anything else is
  refused before any request is made — no model name, prompt, or
  image ever leaves the machine. Ollama is never auto-installed
  or auto-started here; if it is not running, the caller is told
  so plainly and the llama-server path is the fallback.
- The chat endpoint (/api/chat) is used, not /api/generate with
  a raw prompt: /api/chat applies the model's own chat template,
  so the Helper does not have to guess it. The system prompt is
  the same short owner-free prompt as the llama path
  (tools/runner.py SYSTEM_PROMPT).
- Stdlib only (urllib), like the rest of the Helper. No new
  dependency, nothing to install.
- What is NOT proven here: no real Ollama server was running in
  this sandbox, so live Ollama generation is UNPROVEN until
  Bunny runs it (see TESTS_PHASE7.md). What IS proven: the
  not-running error, the localhost-only refusal, and the full
  HTTP round-trip (list, pick, chat, error paths) against a
  local fake Ollama server that speaks the same endpoints.
"""
import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlparse

from tools import runner  # stop flag, generation lock, stop-aware read

DEFAULT_URL = "http://127.0.0.1:11434"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def ollama_url():
    """Ollama base URL: HELPER_OLLAMA_URL, else the localhost
    default. No validation here — checked_url() does that, and
    every public function goes through it."""
    return os.environ.get("HELPER_OLLAMA_URL", DEFAULT_URL)


def checked_url(url=None):
    """Return (url, None) if the URL is a local Ollama address,
    else (None, error). Refused BEFORE any request is made."""
    u = url or ollama_url()
    try:
        host = urlparse(u).hostname
    except Exception:
        host = None
    if host is None or host.lower() not in LOCAL_HOSTS:
        return None, (f"Ollama URL must be local (127.0.0.1, localhost, "
                      f"or ::1). Refused without connecting: {u}. "
                      f"Ollama runs on this machine only.")
    return u.rstrip("/"), None


def _get(url, path, timeout=3):
    """GET helper. Returns (data_dict, None) or (None, error)."""
    base, err = checked_url(url)
    if err:
        return None, err
    try:
        with urllib.request.urlopen(base + path, timeout=timeout) as r:
            return json.loads(r.read().decode()), None
    except urllib.error.HTTPError as e:
        return None, f"Ollama answered HTTP {e.code} for {path}."
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        return None, (f"Ollama not running at {base} ({reason}). "
                      f"Start Ollama, or use the llama-server path "
                      f"(the default). No text was generated.")
    except Exception as e:
        return None, f"Could not reach Ollama at {base}: {e}"


def _post(url, path, payload, timeout=300):
    """POST helper. Returns (data_dict, None) or (None, error)."""
    base, err = checked_url(url)
    if err:
        return None, err
    try:
        req = urllib.request.Request(
            base + path, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(runner._read_with_stop(r).decode()), None
    except runner.GenerationStopped:
        # A stop is not a failure: the caller turns this marker
        # into the plain stopped reply and throws the partial
        # answer away. The marker string never reaches the owner.
        return None, "__STOPPED__"
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode()).get("error", "")
        except Exception:
            detail = ""
        return None, (f"Ollama answered HTTP {e.code} for {path}"
                      + (f": {detail}" if detail else "."))
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        return None, (f"Ollama not running at {base} ({reason}). "
                      f"Start Ollama, or use the llama-server path "
                      f"(the default). No text was generated.")
    except Exception as e:
        return None, f"Ollama request failed: {e}"


def ping(url=None, timeout=3):
    """Is Ollama up? Returns {"ok": True, "version": ...} or
    {"ok": False, "error": ...}. A short timeout on purpose:
    brain status calls this, and it must not hang when Ollama
    is simply not installed."""
    data, err = _get(url, "/api/version", timeout=timeout)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "version": data.get("version"),
            "url": (url or ollama_url()).rstrip("/")}


def list_models(url=None, timeout=5):
    """Models Ollama itself has. Returns {"ok": True, "models":
    [names]} or {"ok": False, "error": ...}. These are Ollama
    model names (e.g. a tag), NOT GGUF files in models/."""
    data, err = _get(url, "/api/tags", timeout=timeout)
    if err:
        return {"ok": False, "error": err}
    names = []
    for m in data.get("models") or []:
        name = m.get("name")
        if name:
            names.append(name)
    return {"ok": True, "models": names}


def pick_model(wanted=None, url=None):
    """Choose which Ollama model to generate with. An explicit
    name wins, but only if Ollama actually has it. With no name:
    exactly one installed model is used; zero is an error; more
    than one is an error listing them, because guessing between
    models would be a silent choice the user did not make."""
    listed = list_models(url)
    if not listed["ok"]:
        return {"ok": False, "error": listed["error"]}
    models = listed["models"]
    if wanted:
        if wanted in models:
            return {"ok": True, "model": wanted}
        return {"ok": False,
                "error": (f"Ollama does not have model {wanted!r}. "
                          f"Installed models: "
                          + (", ".join(models) if models else "(none)")
                          + ". Pull it with `ollama pull`, or name one "
                            "that is installed.")}
    if not models:
        return {"ok": False,
                "error": "Ollama is running but has no models installed. "
                         "Pull one with `ollama pull <tag>` first."}
    if len(models) == 1:
        return {"ok": True, "model": models[0]}
    return {"ok": False,
            "error": ("Ollama has more than one model installed: "
                      + ", ".join(models)
                      + ". Name one with --ollama-model.")}


def generate(model, user_text, url=None, max_tokens=None,
             temperature=0.7, system_prompt=None, timeout_s=300,
             max_continuations=None):
    """One chat generation through a running Ollama. Returns the
    same ok/error shape as the llama runner. `model` must be an
    Ollama model name, not a GGUF filename. Never returns canned
    text as model output. The text is the MERGED answer: when a
    chunk ends with done_reason "length" mid-sentence, the
    partial answer is fed back as a trailing assistant turn
    carrying its tail (the prefill form — the same as the llama
    path in tools/runner.py, fixer #5), up to max_continuations
    extra chunks. If it still cannot finish, the merged text
    says so plainly with the runner's ran-out note, and
    "truncated" is True only in that case. One generation at a
    time (the runner's lock) and stoppable like the llama path:
    a stop returns the stopped dict, never a partial reply.
    max_continuations None (the default) scales the cap by the
    output reserve like the llama path (see
    runner.continuations_for_reserve); with no reserve given
    it falls back to 3. The carried context is bounded like
    the llama path: each leg's assistant turn carries only the
    TAIL of what was said so far, never the whole merged
    answer — carrying the whole answer would grow the prompt
    by a full chunk per leg and outgrow a small model's
    context."""
    if max_continuations is None:
        max_continuations = (
            runner.continuations_for_reserve(max_tokens)
            if max_tokens is not None else runner.MAX_CONTINUATIONS)
    with runner._GENERATION_LOCK:
        runner.clear_stop()
        return _generate_locked(
            model, user_text, url=url, max_tokens=max_tokens,
            temperature=temperature, system_prompt=system_prompt,
            timeout_s=timeout_s, max_continuations=max_continuations)


def _generate_locked(model, user_text, url=None, max_tokens=None,
                     temperature=0.7, system_prompt=None, timeout_s=300,
                     max_continuations=3):
    # Runs with the runner's generation lock already held.
    system = system_prompt if system_prompt is not None else runner.SYSTEM_PROMPT
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_text},
    ]
    text = ""
    total_tokens = 0
    continuations = 0
    ran_out = False
    # Leg sizes (fixer #6, as on the llama path): the chars
    # added by each generation leg, in order. A pass that added
    # nothing (DONE, empty, or all overlap) records 0, so the
    # list always has continuations_used + 1 entries.
    leg_sizes = []
    # NO-TIMEOUT RULE: generation waits as long as the brain
    # needs — no timeout on the POST (timeout=None), like the
    # llama path. timeout_s is accepted for compatibility and
    # ignored.
    chunk_timeout = None
    while True:
        if runner.stop_requested():
            return {"ok": False,
                    "error": "Generation stopped by the owner.",
                    "stopped": True}
        payload = {
            "model": model,
            "messages": list(messages),
            "stream": False,
            "think": False,
            "options": {"temperature": temperature},
        }
        if max_tokens is not None:
            payload["options"]["num_predict"] = int(max_tokens)
        data, err = _post(url, "/api/chat", payload,
                          timeout=chunk_timeout)
        if err == "__STOPPED__":
            return {"ok": False,
                    "error": "Generation stopped by the owner.",
                    "stopped": True}
        if err:
            if text:
                # A continuation request failed: keep what was
                # already said and say the rest could not be
                # fetched, instead of failing the whole turn.
                ran_out = True
                break
            return {"ok": False, "error": err}
        msg = (data.get("message") or {})
        chunk = (msg.get("content") or "").strip()
        if not chunk:
            if text:
                leg_sizes.append(0)
                ran_out = True
                break
            return {"ok": False,
                    "error": "Ollama returned empty content. "
                             "No text was faked in its place.",
                    "raw": data}
        truncated = bool(data.get("done_reason") == "length")
        total_tokens += data.get("eval_count") or 0
        upper = chunk.upper()
        if text and (upper in ("DONE", "DONE.")
                     or upper.startswith(("DONE\n", "DONE. "))):
            leg_sizes.append(0)
            break
        chunk = runner.trim_chunk_overlap(text, chunk) if text else chunk
        if text and not chunk:
            leg_sizes.append(0)
            break
        text = (runner.join_reply_chunks(text, chunk) if text
                else chunk)
        leg_sizes.append(len(chunk))
        if not runner.is_cut_off(
                chunk, truncated,
                predicted_n=data.get("eval_count"),
                output_reserve=max_tokens):
            break
        if continuations >= max_continuations:
            ran_out = True
            break
        messages.append({"role": "assistant",
                         "content": text[-runner.CONTINUATION_TAIL_CHARS:]})
        # Prefill form (research note #34, fixer #5): the
        # continuation is a single trailing assistant message
        # carrying the tail of what was said so far — the model
        # continues its own sentence. The old form appended a
        # second user message ("What you have said so far — do
        # not repeat any of it: <tail>" + CONTINUE_INSTRUCTION),
        # which is the instruction form: on the llama path that
        # form restarted the answer from the top (proven live
        # on 1B — the list restarted 3x), and the prefill form
        # is what fixed it there, so the Ollama path uses the
        # same form. The DONE check above becomes dead code
        # under prefill (the model stops naturally at the end
        # of its answer instead of emitting DONE) — it stays,
        # defensively, for any backend that still emits it.
        # The carried context stays bounded exactly as before:
        # only the tail, never the whole merged answer.
        # The continuation pass is queued — count it now, so
        # the cap counts passes attempted.
        continuations += 1
    if ran_out:
        text = text + runner.RAN_OUT_NOTE
    return {"ok": True, "text": text,
            "truncated": bool(ran_out),
            "model_output_tokens": total_tokens,
            "continuations_used": continuations,
            "leg_sizes": leg_sizes,
            "ran_out_of_room": bool(ran_out),
            "backend": "ollama", "ollama_model": model}
