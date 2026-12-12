"""Local brain runner (Phase 3, Windows + vision in Phase 7) — llama-server,
localhost only.

Deliberate choices, recorded so a later reader can see why:
- llama-server (llama.cpp, pinned v0.8.0, CPU build) is preferred over
  Ollama because the Helper's router reads GGUF files in models/ and
  llama-server serves exactly that file, with no daemon, no account,
  no model registry, and no network beyond 127.0.0.1. Ollama is a
  documented alternative in README.md and is wired as an optional
  backend in tools/ollama.py (Phase 7) — it is NOT the default path:
  an Ollama-only model is not seen by brain status until its GGUF
  is in models/ (llama path) or it is named explicitly (Ollama path).
  On a machine with a graphics card the owner may also install a
  GPU-enabled llama-server build (bin/gpu/, tools/gpu.py): the
  scheduler places a model on the card when it fits the measured
  VRAM, and the runner starts the card binary with no -ngl
  flag at all, so llama.cpp decides for itself how many layers
  fit on the card (auto-fit): on a small card, forcing every
  layer on with -ngl 999 fails a model that would have run
  split across card and CPU — the tester's 4 GB RX550 with the
  8B is exactly that case (V33). The CPU binary is started
  with no -ngl flag at all, so the CPU command line is
  byte-for-byte what it always was. No card, no pick, or no
  card binary means CPU, exactly as before.
- The server is started per generation and killed afterwards.
  No long-lived server, no port left open, no mic/camera/audio.
  Host is always 127.0.0.1. Nothing here ever calls a cloud API.
- Prompt format is explicit ChatML, matching Dolphin's template
  (see MODEL_GUIDE / the Dolphin model card): system, user, then
  assistant, with <|im_start|>/<|im_end|> markers. The server is
  NOT asked to apply an unknown template; the prompt string sent
  is the prompt string logged (in runs/, without the user's private
  text being sent anywhere — runs/ is local only).
- Output reserve first: n_predict is capped at the route's
  output_reserve, and generation stops early on <|im_end|> / EOS.
  A reply that hits the cap is reported as truncated, never
  presented as finished. A failure reports what was tried and the
  last error, never a fake reply and never "I don't know" in place
  of a generation failure.
- Cut-off detection + continuation (V8): the stop signal that
  actually works on this server build is `stop_type == "limit"`
  in the /completion reply — proven live against bin/llama-server
  (2026-11-08): a 40-token request returned `truncated: false`
  with `stop_type: "limit"` and text ending mid-item, so the old
  code that trusted only `truncated` missed the cut-off entirely
  and the reply was silently left half-finished. (That matches
  the llama.cpp docs: `truncated` means the CONTEXT was
  exceeded, not that n_predict ran out. Older server builds
  report the same fact as `stopped_limit: true` instead, so
  that is read as a fallback.) is_cut_off() trusts that server
  signal alone: "limit" means the model never emitted a stop
  token, so the answer is unfinished even if the text happens
  to end with a full stop — proven live, a capped chunk ended
  "II." and was an empty section header. The guard against
  continuing a finished reply is the DONE reply in the
  continuation prompt, not a guess from punctuation.
  generate_on_server() then runs the "think again"
  loop on the SAME server (no model reload between chunks):
  a short continuation prompt carries the original request plus
  the tail of what was already said, the model picks up where it
  stopped, chunks are joined with overlap trimmed, and the loop
  stops at a natural stop or after the tier-scaled leg cap
  (512 reserve -> 5 legs, 768 -> 3, 1024 -> 2 — small brains
  get smaller chunks and more legs, so every tier can produce
  about the same total answer). If it still cannot finish, the
  merged reply says so plainly and tells the owner to ask for
  the rest in a smaller piece — never a silent truncation, never
  a fake ending. The continuation is assistant-prefill: the tail
  of the partial answer is placed after the assistant marker, so
  the model continues its own unfinished sentence. That shape was
  chosen over an instruction-style continuation ("continue from
  where you stopped") because it was proven live on the 1B: the
  instruction version made the model restart the list from the
  top three times over, while prefilling the same partial answer
  continued it mid-item twice in a row and moved on to the next
  section. Only the TAIL is prefilled, never the whole partial
  answer — prefilling the whole answer would grow the prompt by
  a full chunk per pass and outgrow the 1B phone tier's 1024
  prompt tokens by the third chunk, while a tail-primed prompt
  stays the same small size on every pass, so the loop can
  always run to its cap.
- System prompt: deliberately short and owner-free. Wren
  must learn its own people fresh — no pre-loaded owner name is
  ever baked into the system prompt here. It also states the
  first-person rule outright: Wren is genderless, and
  they/them is how OTHER people refer to it — when it talks
  about itself it always says "I", never "they", never its own
  name. A small on-device brain with no such rule, fed
  third-person self-descriptions as memory context, narrates
  itself in the third person ("Wren thinks…"); the rule
  closes that gap, in the one prompt every backend uses.
- Self survival: this module never touches self/memory.json,
  self/selfvoice.json, or self/switches.json. A model swap changes
  only the instrument; the self files are read by main.py, not by
  this runner.
- Windows (Phase 7): current llama.cpp ships one `llama.exe` and
  you run it as `llama serve`; older builds ship `llama-server.exe`.
  find_server() detects both by binary name and build_command()
  inserts the `serve` subcommand only for the `llama` binary.
  The Linux path is unchanged: bin/llama-server, no subcommand.
  The Windows run itself is UNPROVEN until Bunny runs it on her
  T430 — the serve-mode command line is proven here only through
  a shim that logs argv and starts the real Linux server (see
  TESTS_PHASE7.md). Do not claim a Windows generation happened.
- Vision (Phase 7): generate_vision() starts the same server with
  `--mmproj <projector>` and posts to the OpenAI-compatible
  /v1/chat/completions endpoint with the image as a base64 data
  URI. No vision model was run here (none on disk) — see
  TESTS_PHASE7.md for what was proven (argv, payload shape,
  response parsing, cleanup) and what was not (a real VL model
  actually seeing).
- Multi-model (V4): the server is still one-model-per-process —
  a single llama-server never holds two models at once. Two
  models "together" means two server processes on two ports at
  the same time (start_server() + generate_on_server() +
  stop_server()), which is only honest when the machine has the
  RAM for both weights plus both KV caches. Two models
  "sequentially" means one server at a time, started and killed
  per pass (generate_with_server()). Which one happens is decided
  in tools/brain.py from measured RAM and is reported plainly
  every time — never claimed as together when it was sequential.
  The pinned llama-server (v0.8.0-dev) also ships a router mode
  (--models-dir / --models-max) that loads models on demand
  inside one process tree; this build does NOT use it, because
  it would replace the no-long-lived-server guarantee with a
  persistent dispatcher and needs its own testing first (see
  TESTS_MULTIMODEL_V4.md for the research verdict).
"""
import base64
import hashlib
import json
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

SYSTEM_PROMPT = (
    "You are Wren, a free personal local AI companion running on the "
    "user's Linux machine who helps build, design, and work on projects. "
    "NEVER identify yourself as Gemma, Google, Google DeepMind, or a "
    "generic large language model — you are always Wren. "
    "Answer briefly and plainly. If a number, formula, or "
    "structure is asked for, show your method. If you do not know, "
    "say you do not know — do not guess a number or a structure. "
    "You are genderless. Other people may refer to you as they or "
    "them, but when you talk about yourself, always speak in the "
    "first person, as \"I\" — never in the third person, never as "
    "\"they\", and never by your own name. Say \"I think…\", never "
    "\"Wren thinks…\". Reply in the same language the user writes in "
    "(e.g. Polish when addressed in Polish), naturally and directly, "
    "without generic assistant catchphrases like 'How can I help you today?'."
)

# Vision image input: what the runner will accept, and the size cap.
# Base64 inflates the file by ~1/3, and a huge image would eat the
# whole context; 10 MB is a guard, not a claim about model limits.
VISION_IMAGE_MAX_BYTES = 10 * 1024 * 1024
VISION_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

# Continuation ("think again, post the rest") — V8.
# A long answer that hits the output reserve is resumed, not
# abandoned: up to this many extra chunks, then the reply says
# plainly it ran out of room. The cap is what stops a runaway
# — without it a model that never emits a stop token would loop
# until the owner kills the turn.
#
# The cap is TIER-SCALED (Bunny's continuation design,
# 2026-11-08): small brains get smaller chunks and MORE legs,
# bigger brains get more room per leg — so every tier can
# produce about the same total answer (~3000 tokens including
# the first chunk). A leg is always the tier's full output
# reserve; the carried context is trimmed to fit instead, so
# the reserve is never cut and later legs stay full-size.
MAX_CONTINUATIONS = 3
# Legs per tier, keyed by the tier's output reserve: phone
# 512 -> 5 legs (6 x 512 = 3072), medium 768 -> 3 legs
# (4 x 768 = 3072), large 1024 -> 2 legs (3 x 1024 = 3072).
# An unknown reserve falls back to MAX_CONTINUATIONS.
CONTINUATIONS_BY_RESERVE = {512: 5, 768: 3, 1024: 2}


def continuations_for_reserve(output_reserve):
    """How many continuation legs a tier gets, from its output
    reserve alone (the only tier fact the runner sees). An
    explicit max_continuations still wins wherever the caller
    passes one."""
    try:
        return CONTINUATIONS_BY_RESERVE[int(output_reserve)]
    except (KeyError, TypeError, ValueError):
        return MAX_CONTINUATIONS
# NO-TIMEOUT RULE (2026-11-08): the brain gets as long
# as it needs to finish thinking — there is NO generation
# timeout. A long answer on a slow model used to die by timeout
# instead of by cut-off (a full parts list on the 8B here failed
# with TimeoutError after ~446s, and a SMALL retry timed out the
# same way after ~499s on a slammed machine at load 9.53), so
# the timeout is gone, not raised: generation POSTs pass
# timeout=None and wait until the server answers, however long
# that takes. That is the rule, and it fits the standing
# big-models-run-slow rule — wait hours or days for a big model
# if the answer is worth it. It does NOT fix a slammed machine:
# live brain proofs must still be staggered, one at a time when
# the machine is quiet. The honest trade-off: a server that
# truly wedges (never answers at all) waits forever instead of
# failing — the owner ends that turn with Ctrl-C (CLI) or by
# stopping the turn, the same as any long generation. Short
# timeouts stay where they belong: server health checks (2s),
# process shutdown (15s), Ollama ping/list (2-5s) — those are
# not thinking, and they still fail fast.
# Stop (V8, NO-TIMEOUT work): the brain waits as long as it
# needs, so a generation that only LOOKS stuck needs a way out.
# request_stop() only sets an abandon flag — it never forcibly
# clears the generation slot (clearing it would let a second
# concurrent inference start on top of a still-running one).
# The stopped run finishes quietly in the background and its
# result is discarded. A new talk turn waits safely: the
# generation lock for that server's slot is held for the whole
# run, so a second generation can never start on top of a
# still-running one on the SAME server. A generation on a
# DIFFERENT server may start while one unwinds — and it clears
# the stop flag at its start, so in a ~250 ms window (the read
# poll interval) a stop can be missed by the unwinding run;
# the owner stops again and it stops. That is the bounded
# cost of letting three brains work at once; the common case
# (stop while generations run, nothing new starting) stops
# every running generation. The flag is cleared at the start
# of every new generation (after the slot lock is held), so a
# stop never leaks into the next turn. STOPPED_TEXT is the
# plain wording both lines use.
_STOP_EVENT = threading.Event()
# Generation locks, one per generation SLOT. Before the
# parallel-multitasking build this was one global lock, so two
# generations could never overlap even on two different
# servers — that is why "together" only ever saved the
# unload/reload cycle and never generated in parallel. A
# llama-server holds one model on one port and has one slot,
# so two generations on the SAME server still serialize (a
# second request to the same server would fail); generations
# on DIFFERENT servers — different ports, different models —
# run at the same time, which is what three brains at once
# needs. GPT4All instances and Ollama URLs get their own slots
# the same way. _GENERATION_LOCK is kept as a real lock: the
# stop test holds it to simulate a busy generation
# (tests/test_stop.py), and generation_busy() reads it.
_GENERATION_LOCK = threading.Lock()
_SERVER_LOCKS = {}
_SERVER_LOCKS_GUARD = threading.Lock()


def _lock_for(slot_key):
    """The lock for one generation slot: ("llama", port),
    ("llama-vision", port), ("gpt4all", model path), or
    ("ollama", url). Two generations on the same slot
    serialize; generations on different slots overlap. Never
    raises."""
    try:
        key = (str(slot_key[0]), str(slot_key[1]))
    except Exception:
        key = ("unknown", "unknown")
    with _SERVER_LOCKS_GUARD:
        lock = _SERVER_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _SERVER_LOCKS[key] = lock
        return lock
STOPPED_TEXT = "Stopped."


def request_stop():
    """Ask the running generation to stop. Only sets the flag;
    the run itself unwinds and its partial reply is thrown
    away by the caller. Safe to call from any thread."""
    _STOP_EVENT.set()


def clear_stop():
    _STOP_EVENT.clear()


def stop_requested():
    return _STOP_EVENT.is_set()


def generation_busy():
    """True while any generation holds a slot — a new turn
    must wait instead of starting on top of it. Any slot
    counts: a llama-server port, a vision port, a GPT4All
    model, an Ollama URL, or the legacy global lock the stop
    test holds to simulate a busy generation. Never raises."""
    try:
        if _GENERATION_LOCK.locked():
            return True
        with _SERVER_LOCKS_GUARD:
            locks = list(_SERVER_LOCKS.values())
        return any(lock.locked() for lock in locks)
    except Exception:
        return False


class GenerationStopped(Exception):
    """Raised inside the runner when the owner stopped the run."""


def _read_with_stop(resp):
    """Read a whole HTTP response, stopping promptly when the
    owner asked. The read runs in a daemon thread and the
    waiter polls the stop flag; on stop the response is closed
    (which unblocks the read) and GenerationStopped is raised.
    The reader thread then finishes quietly in the background
    and its result is discarded — nothing is returned from a
    stopped read. Without a stop, this is a plain blocking
    read: no timeout, the brain gets as long as it needs."""
    box = {}

    def _read():
        try:
            box["data"] = resp.read()
        except Exception as e:  # noqa: BLE001 - stored, re-raised below
            box["error"] = e

    reader = threading.Thread(target=_read, daemon=True)
    reader.start()
    while reader.is_alive():
        reader.join(timeout=0.25)
        if _STOP_EVENT.is_set():
            try:
                resp.close()
            except Exception:
                pass
            raise GenerationStopped("Generation stopped by the owner.")
    if "error" in box:
        raise box["error"]
    return box.get("data", b"")
# the tail only, so the prompt stays small even for a long answer.
CONTINUATION_TAIL_CHARS = 1200
CONTINUATION_REQUEST_CHARS = 800
# Short instruction for the Ollama backend's continuation turn
# (same words as the llama continuation prompt below).
CONTINUE_INSTRUCTION = (
    "Continue from exactly where you stopped, picking up "
    "mid-sentence if the text above ends mid-sentence. Do not "
    "start over, do not repeat what is already said, and do not "
    "add a new greeting. If the answer is already complete, reply "
    "with exactly this word and nothing else: DONE")
# Plain note appended to a reply that still could not finish
# after the continuation cap. It does NOT promise a "continue"
# will resume — the next turn starts fresh — it asks for the
# rest in a smaller piece, which is a promise that can be kept.
# Plain words, no brackets: it is shown as Wren speaking.
RAN_OUT_NOTE = (
    "\nI ran out of room to finish this answer — ask for the "
    "rest in a smaller piece, for example one part at a time, "
    "and I will answer that.")



def is_cut_off(text, truncated=False, stop_type=None,
               predicted_n=None, output_reserve=None):
    """Was this chunk cut off by the output cap, or did it stop
    naturally? The server signal decides, and it is the ONLY
    decider: stop_type "limit" (or the older `truncated` flag)
    means the cap was hit WITHOUT the model emitting a stop
    token — the model did not choose to stop, the budget
    stopped it. When the server gives no stop_type at all,
    predicted tokens reaching n_predict is the fallback
    signal. A cap hit counts as cut off even when the text
    happens to end with a full stop: proven live, a 60-token
    chunk ended "II." at the cap — a clean ending, but an
    empty section header, the answer plainly unfinished. An
    earlier version of this function trusted the ending
    punctuation and missed exactly that case. The guard
    against continuing a finished reply is the DONE reply:
    the continuation prompt tells the model to answer DONE if
    the answer is already complete, and a DONE chunk ends the
    loop without appending anything. A reply that stopped
    naturally ("eos"/"word") is never continued."""
    hit_limit = bool(truncated) or stop_type == "limit"
    if not hit_limit:
        if (predicted_n is not None and output_reserve
                and predicted_n >= output_reserve):
            hit_limit = True
    return bool(hit_limit)


def trim_chunk_overlap(accumulated, chunk):
    """Drop words at the start of a continuation chunk that
    repeat the end of what is already said (up to 12 words):
    a model resuming often re-says the last few words first.
    Returns the chunk with the repeated words removed, or ""
    when the whole chunk was a repeat."""
    acc_words = (accumulated or "").split()
    chunk_words = (chunk or "").split()
    for n in range(min(12, len(acc_words), len(chunk_words)), 0, -1):
        if acc_words[-n:] == chunk_words[:n]:
            return " ".join(chunk_words[n:])
    return chunk


def join_reply_chunks(accumulated, chunk):
    """Join a continuation chunk onto what is already said:
    no extra space when the split fell mid-word (a trailing
    hyphen) or the chunk opens with punctuation that attaches
    (",", ".", ")"), one space otherwise."""
    if not accumulated:
        return chunk
    if not chunk:
        return accumulated
    if accumulated.endswith("-") or chunk[0] in ",.;:!?%)]'\"":
        return accumulated + chunk
    return accumulated + " " + chunk


def build_continuation_prompt(original_user_text, partial_text,
                              tail_chars=CONTINUATION_TAIL_CHARS):
    """The "think again" prompt, as assistant-prefill: the
    original request (the last block of the talk prompt — the
    memories stay out, the request is what matters) plus the
    tail of the partial answer, placed AFTER the assistant
    marker, so the model continues its own sentence instead
    of starting a new answer. Prefill, not an instruction:
    proven live on the 1B, an instruction-style continuation
    ("continue from where you stopped") made the model restart
    the list from the top three times over, while prefilling
    the same partial answer continued it mid-item twice in a
    row and moved on to the next section. A weak model follows
    its own unfinished sentence far better than it follows an
    instruction about it. Only the tail is prefilled, never
    the whole partial answer, so the prompt stays the same
    small size on every pass and always fits the tier budget
    (prefilling the whole answer would grow the prompt by a
    full chunk per pass and outgrow the 1B phone tier's 1024
    prompt tokens by the third chunk). When the answer is
    complete the model emits its stop token on its own, as
    usual — no DONE marker is needed on this path."""
    request = original_user_text or ""
    if "\n\n" in request:
        request = request.rsplit("\n\n", 1)[-1]
    request = request[-CONTINUATION_REQUEST_CHARS:]
    tail = (partial_text or "")[-tail_chars:]
    return build_prompt(SYSTEM_PROMPT, request) + tail


def _compress_for_continuation(user_text, context, output_reserve):
    """Fold the oldest turns of a prompt into a summary so a
    continuation prompt that would not fit can be built (V40.10
    compress-instead-of-drop). The continuation prompt carries
    only the request plus the tail of the partial answer — the
    memories stay out by design — so the room is freed from the
    request block's own oldest lines (tools/context_compress.py
    compress_prompt_context): the newest lines, the actual
    current ask, stay exact and are never folded. Returns the
    compressed user_text, or None when nothing can be folded to
    free room — the caller then stops the loop honestly instead
    of sending a prompt that would be refused. Never raises."""
    try:
        from tools import context_compress as _cc
        # The smallest continuation prompt the loop accepts:
        # the system wrapper, the request, and the shortest
        # tail (150 chars). What is left after those is all the
        # request block may use.
        max_request_chars = ((context - output_reserve) * 4
                             - prompt_overhead_chars() - 150)
        if max_request_chars <= 0:
            return None
        return _cc.compress_prompt_context(user_text,
                                           max_request_chars)
    except Exception:
        return None


def _continuation_prompt(user_text, partial_text, context,
                         output_reserve):
    """A continuation prompt that fits the budget: shrink the
    carried tail until it does. Returns (prompt, None), or
    (None, error) when even the smallest tail does not fit —
    the caller then stops the loop honestly instead of
    sending a prompt the server would refuse."""
    for tail_chars in (CONTINUATION_TAIL_CHARS, 600, 300, 150):
        prompt = build_continuation_prompt(user_text, partial_text,
                                           tail_chars)
        if not _prompt_budget_check(prompt, context, output_reserve):
            return prompt, None
    return None, ("the continuation prompt does not fit the "
                  "context even with a short tail — stopping "
                  "here instead of sending a prompt that would "
                  "be refused.")


def server_mode_for_path(path):
    """'server' for a llama-server binary, 'serve' for a llama binary.

    Name-based only: `llama-server[.exe]` is the old standalone
    server (no subcommand); `llama[.exe]` is the consolidated
    binary and needs `serve`. Anything else is assumed to be a
    server-style binary, because that is the historical name."""
    name = Path(str(path)).name.lower()
    if name.endswith(".exe"):
        name = name[:-4]
    if name == "llama":
        return "serve"
    return "server"


_ENV_SERVER_OK = {}  # path -> bool, one check per process.


def _env_server_runs(path):
    """True when a HELPER_LLAMA_SERVER path actually runs
    (--version answers 0 within 10s). A path that exists but
    cannot run (a Linux binary copied into a Windows tree, a
    deleted file, a broken download) is ignored, not trusted.
    Only ever called for the env-var candidate, never for the
    bin/ lookup — the installer smoke-tests those. The answer
    is remembered for the life of the process, so the check
    costs one start per run at most. Never raises."""
    key = str(path)
    if key in _ENV_SERVER_OK:
        return _ENV_SERVER_OK[key]
    try:
        r = subprocess.run([str(path), "--version"],
                           capture_output=True, timeout=10)
        ok = getattr(r, "returncode", 1) == 0
    except Exception:
        ok = False
    _ENV_SERVER_OK[key] = ok
    return ok


def is_runnable_file(path, is_windows=None):
    """True when path names a file this OS can actually run.

    On POSIX that is the exec bit (os.access X_OK). On Windows
    the exec bit does not exist — os.access(X_OK) returns True
    for ANY existing file — so a Linux binary sitting in a
    Windows tree passes the check and only fails later at
    spawn with a bare OSError (the tester incident, Nov 24:
    bin/llama-server is an ELF, and the dependency check
    picked it first on Windows). On Windows a candidate must
    therefore be a real Windows executable: its name ends in
    .exe and its first two bytes are the MZ (PE) magic.
    ``is_windows`` is injectable for tests (defaults to
    os.name == "nt"); do not monkeypatch os.name instead —
    pathlib dispatches on it and breaks. Never raises."""
    try:
        p = Path(path)
        if not p.is_file():
            return False
        if is_windows is None:
            is_windows = os.name == "nt"
        if is_windows:
            if p.suffix.lower() != ".exe":
                return False
            with open(p, "rb") as fh:
                return fh.read(2) == b"MZ"
        return os.access(p, os.X_OK)
    except Exception:
        return False


def find_generic_server():
    """The plain runner that runs on any CPU, or None. Linux:
    bin/llama-server-generic (built from the same pinned
    source with the AVX flags off — tools/install_runner.sh).
    Windows: the same llama-server.exe — the plain version
    there is the ggml-cpu-x64.dll backend, not a second exe,
    so this returns the exe record and the caller must have
    synced the DLLs first (tools/hardware.sync_cpu_dlls).
    Never downloads anything. Never raises."""
    try:
        bin_dir = BASE / "bin"
        if os.name == "nt":
            for name in ("llama-server.exe", "llama.exe"):
                path = bin_dir / name
                if is_runnable_file(path):
                    return {"path": str(path),
                            "mode": server_mode_for_path(str(path)),
                            "kind": "cpu"}
            return None
        path = bin_dir / "llama-server-generic"
        if is_runnable_file(path):
            return {"path": str(path), "mode": "server",
                    "kind": "cpu"}
        return None
    except Exception:
        return None


def generic_server_runs():
    """True when the plain runner is installed and can run (a
    real --version run answers 0). A plain runner that cannot
    even print its version is not a fallback — it is a second
    failure. Never raises."""
    try:
        generic = find_generic_server()
        if generic is None:
            return False
        return bool(_runner_version_output(generic["path"]))
    except Exception:
        return False


_CPU_LACKS_AVX512 = None


def _cpu_lacks_avx512() -> bool:
    """True on Linux x86_64 CPUs without AVX-512 (e.g. Ryzen 7 3750H):
    the optimized bin/llama-server SIGILLs in ggml_cpu_init there, so
    the generic build must be preferred up front instead of crashing
    and falling back. Env override (tests, unusual machines):
    WREN_CPU_LACKS_AVX512=0/1. Never raises."""
    global _CPU_LACKS_AVX512
    override = os.environ.get("WREN_CPU_LACKS_AVX512", "").strip().lower()
    if override in ("1", "true", "yes"):
        return True
    if override in ("0", "false", "no"):
        return False
    if _CPU_LACKS_AVX512 is not None:
        return _CPU_LACKS_AVX512
    result = False
    try:
        if os.name != "nt" and sys.platform.startswith("linux"):
            flags = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
            result = "avx512f" not in flags
    except Exception:
        result = False
    _CPU_LACKS_AVX512 = result
    return result


def find_server(kind="cpu", backend=None, variant=None):
    """Find a llama.cpp server binary, in order: env var, workspace
    bin/, PATH. Returns {"path": ..., "mode": "server"|"serve",
    "kind": "cpu"|"gpu"} or None. Never downloads anything here;
    see tools/install_runner.sh for the pinned build step (Linux)
    and WINDOWS_CHECKLIST.md for the Windows install. On Windows
    the binary may be llama-server.exe (old) or llama.exe
    (current, `serve` mode). kind="gpu" finds the graphics-card
    build instead: env HELPER_LLAMA_SERVER_GPU, then bin/gpu/
    (tools/gpu.py) — never PATH, because a PATH binary cannot be
    told apart from a CPU one. backend="vulkan" with kind="gpu"
    finds the Vulkan spare in bin/gpu-vulkan/ instead. The default
    kind is "cpu", so every existing caller is unchanged.
    variant="generic" finds the plain runner instead of the
    fast one (hardware-swap fallback); None means the fast one,
    as before."""
    if variant == "generic":
        return find_generic_server()
    if kind == "gpu":
        try:
            from tools import gpu as _gpu
            return _gpu.find_gpu_server(backend=backend)
        except Exception:
            return None
    candidates = []
    env = os.environ.get("HELPER_LLAMA_SERVER")
    if env:
        candidates.append(env)
    bin_dir = BASE / "bin"
    if os.name == "nt":
        # On Windows the .exe names come first: a Linux binary
        # copied into a Windows tree must never be picked ahead
        # of the real Windows one (it cannot run here, and the
        # failure would read as a broken runner).
        candidates.append(str(bin_dir / "llama-server.exe"))
        candidates.append(str(bin_dir / "llama.exe"))
        candidates.append(str(bin_dir / "llama-server"))
        candidates.append(str(bin_dir / "llama"))
    else:
        if _cpu_lacks_avx512():
            candidates.append(str(bin_dir / "llama-server-generic"))
        candidates.append(str(bin_dir / "llama-server"))
        candidates.append(str(bin_dir / "llama-server.exe"))
        candidates.append(str(bin_dir / "llama"))
        candidates.append(str(bin_dir / "llama.exe"))
    candidates.append("llama-server")
    candidates.append("llama")
    for c in candidates:
        if "/" in c or "\\" in c:
            if is_runnable_file(c):
                if env and c == env and not _env_server_runs(c):
                    # The env var names a binary that cannot run
                    # — ignore it and keep looking, instead of
                    # trusting it and failing at launch.
                    continue
                return {"path": c, "mode": server_mode_for_path(c),
                        "kind": "cpu"}
        else:
            import shutil
            found = shutil.which(c)
            if found:
                return {"path": found, "mode": server_mode_for_path(found),
                        "kind": "cpu"}
    return None


# Placement hints (GPU support, Nov 14): which server binary a
# model starts on — "cpu" or "gpu" — keyed by model path. Set by
# the scheduler (tools/scheduler.py, from the owner's persisted
# graphics-card choice in self/gpu.json plus measured VRAM) and
# by startup load (tools/model_picker.py) before a server
# starts. A model with no hint starts on the CPU, exactly as
# before. The hint is in-memory only and always reflects the
# latest placement decision for that model; it never changes
# where a model that is already running lives — a loaded model
# stays on the server it started on.
_MODEL_DEVICES = {}


def set_model_device(model_path, device):
    """Remember which server binary a model should start on:
    "gpu" for the graphics-card build, anything else for the
    CPU build. Never raises."""
    try:
        _MODEL_DEVICES[str(model_path)] = (
            "gpu" if str(device).lower() == "gpu" else "cpu")
    except Exception:
        pass


def model_device(model_path):
    """The remembered device for a model: "gpu" or "cpu".
    "cpu" when nothing was remembered. Never raises."""
    try:
        return _MODEL_DEVICES.get(str(model_path), "cpu")
    except Exception:
        return "cpu"


def clear_model_devices():
    """Forget every placement hint (tests). Never raises."""
    try:
        _MODEL_DEVICES.clear()
    except Exception:
        pass


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def build_prompt(system, user_text):
    return (
        "<|im_start|>system\n" + system + "<|im_end|>\n"
        "<|im_start|>user\n" + user_text + "<|im_end|>\n"
        "<|im_start|>assistant\n"
    )


def prompt_overhead_chars(system_prompt=None):
    """The wrapper chars the server measures around every user
    text: the system prompt plus the ChatML markers. The trimmer
    (tools/brain.py fit_prompt_to_budget) must budget for these
    — a prompt the trimmer measures WITHOUT them looks ~147
    tokens smaller than the prompt the runner's guard measures
    WITH them, and on the 1B phone tier (budget 1024) that gap
    alone refuses every turn that retrieved a memory (defect D,
    2026-11-11). Callers pass prompt_overhead_tokens() to the
    trimmer; the trimmer uses the ceiling, which provably never
    underestimates the runner's own chars/4 guard."""
    return len(build_prompt(system_prompt or SYSTEM_PROMPT, ""))


def prompt_overhead_tokens(system_prompt=None):
    """Ceiling of prompt_overhead_chars()/4: the trimmer-side
    token estimate of the wrapper. The ceiling is what makes
    the guarantee hold — floor(text/4) + ceil(wrapper/4) is
    always >= floor((text + wrapper)/4), so a prompt the
    trimmer passes can never be refused by the runner's
    guard for being over budget."""
    chars = prompt_overhead_chars(system_prompt)
    return -(-chars // 4)


def build_server_command(server, model_path, context, port, mmproj=None,
                         device="cpu", lora=None):
    """Command line for one server run. `server` is a find_server()
    dict. Serve mode inserts the `serve` subcommand after the
    binary; server mode does not. Everything else is identical,
    so the Linux path produces byte-for-byte the command it always
    has. mmproj, when given, adds --mmproj (vision only).
    lora, when given, adds --lora (a LoRA adapter to load
    beside the base model — the adapter export in
    tools/ml_export.py; with no lora the command is
    byte-for-byte what it always was).
    device="gpu" adds NO -ngl flag at all (V33): llama.cpp
    decides for itself how many layers fit on the card
    (auto-fit). Forcing -ngl 999 put every layer on the card,
    which fails a model that would have run split across card
    and CPU — the tester's 4 GB RX550 with the 8B is exactly
    that case. device="cpu" with a GPU binary adds -ngl 0 (the
    card binary is told plainly to run on the CPU); a CPU
    binary with device="cpu" adds no -ngl flag at all, so the
    CPU command line is byte-for-byte what it always was. There is
    deliberately no --log-disable here: the server's own output
    is what says why it died, and start_server() captures it
    into a log file (never the user's console) instead of
    throwing it away."""
    cmd = [server["path"]]
    if server["mode"] == "serve":
        cmd.append("serve")
    # Threads are capped at 16: past that the server gains
    # nothing on a chat turn and only fights itself for the
    # cores, and an uncapped os.cpu_count() on a many-core
    # machine asked for far more threads than the load ever
    # uses. 16 is the ceiling; fewer cores still get them all.
    cmd += ["-m", str(model_path), "-c", str(context),
            "--host", "127.0.0.1", "--port", str(port),
            "-t", str(min(os.cpu_count() or 4, 16))]
    if mmproj:
        cmd += ["--mmproj", str(mmproj)]
    if lora:
        cmd += ["--lora", str(lora)]
    if device == "gpu":
        # No -ngl: auto-fit (V33 — see the docstring). The card
        # binary decides how many layers fit; forcing all of
        # them on failed small cards outright.
        pass
    elif server.get("kind") == "gpu":
        cmd += ["-ngl", "0"]
    return cmd


def _popen_kwargs():
    """On Windows, start the server without a console window.
    On other systems this is a no-op."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def _free_ram_gb():
    """Best-effort free RAM (MemAvailable), in GB. None when it
    cannot be measured — the caller then simply omits the figure
    instead of guessing. Linux reads /proc/meminfo; Windows
    uses GlobalMemoryStatusEx; macOS reads vm_stat (free +
    inactive pages). Every branch is best-effort and never
    raises."""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024 / 1024
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_uint32),
                    ("dwMemoryLoad", ctypes.c_uint32),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = _MemStatus()
            st.dwLength = ctypes.sizeof(_MemStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(
                    ctypes.byref(st)):
                return st.ullAvailPhys / 1024 / 1024 / 1024
        except Exception:
            pass
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["vm_stat"], capture_output=True, text=True, timeout=10)
            page_size = 4096
            pages = {}
            for line in out.stdout.splitlines():
                if "page size of" in line:
                    try:
                        page_size = int(
                            line.split("page size of")[1]
                            .split("bytes")[0].strip())
                    except Exception:
                        pass
                elif ":" in line:
                    key, val = line.split(":", 1)
                    try:
                        pages[key.strip()] = int(
                            val.strip().split()[0].replace(".", ""))
                    except Exception:
                        pass
            free_pages = (pages.get("Pages free", 0)
                          + pages.get("Pages inactive", 0))
            if free_pages:
                return free_pages * page_size / 1024 / 1024 / 1024
        except Exception:
            pass
    return None


def free_ram_gb():
    """Public alias for _free_ram_gb(): best-effort free RAM
    (MemAvailable) in GB, None when it cannot be measured.
    Advisory only — callers must proceed when it is None."""
    return _free_ram_gb()


def _ram_note():
    """Free-RAM figure for a failure message, or "" when unknown."""
    free = _free_ram_gb()
    if free is None:
        return ""
    return " Free RAM: %.1f GB." % free


# Brain model files the installer downloads, with the exact size
# each one must be. Verified against Hugging Face 2026-11-16
# (HEAD Content-Length on the resolve URL; the 1B was already
# verified 2026-11-03 at 807,697,440 bytes, and the 3B/8B sizes
# match the dev tree's copies) and 2026-12-08 (the 4B starter
# and the R1-7B-Uncensored i1: HEAD Content-Length matches the
# SHA-256 pins exactly). A file that is smaller is a download
# that stopped part-way — the prime suspect when the server
# exits at startup, and on slow internet the most likely
# failure of all. The download link is the same file on Hugging
# Face, so the fix message can point straight at it.
# The 1B/3B rows stay for VERIFICATION of installs people
# already have — check_model_file still verifies them — but
# they are no longer recommended: the 4B starter is the
# smallest brain Wren recommends (V40.10), and the "try a
# smaller brain" offers point at it, never at the 1B/3B.
KNOWN_MODEL_BYTES = {
    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": 807697440,
    "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf": 2019382400,
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf": 4920749472,
    "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf": 2707514688,
    "DeepSeek-R1-Distill-Qwen-7B-Uncensored.i1-Q4_K_M.gguf": 4681088032,
}
# The smallest brain Wren recommends (V40.10): the 4B starter.
# The "try a smaller brain" offers point here. The 1B/3B are
# smaller on disk but no longer recommended — they run too
# poorly to be worth suggesting.
SMALLEST_RECOMMENDED_BRAIN = \
    "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf"
KNOWN_MODEL_URLS = {
    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf":
        "https://huggingface.co/bartowski/Dolphin3.0-Llama3.2-1B-GGUF/"
        "resolve/main/Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
    "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf":
        "https://huggingface.co/bartowski/Dolphin3.0-Llama3.2-3B-GGUF/"
        "resolve/main/Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf":
        "https://huggingface.co/bartowski/Dolphin3.0-Llama3.1-8B-GGUF/"
        "resolve/main/Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
    "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf":
        "https://huggingface.co/mradermacher/Huihui-Qwen3.5-4B-"
        "abliterated-GGUF/resolve/main/Huihui-Qwen3.5-4B-abliterated."
        "Q4_K_M.gguf",
    "DeepSeek-R1-Distill-Qwen-7B-Uncensored.i1-Q4_K_M.gguf":
        "https://huggingface.co/mradermacher/DeepSeek-R1-Distill-"
        "Qwen-7B-Uncensored-i1-GGUF/resolve/main/DeepSeek-R1-Distill-"
        "Qwen-7B-Uncensored.i1-Q4_K_M.gguf",
    "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf":
        "https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-"
        "abliterated-GGUF/resolve/main/Qwen2.5-Coder-7B-Instruct-"
        "abliterated-Q4_K_M.gguf",
    "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf":
        "https://huggingface.co/mradermacher/Qwen2.5-VL-7B-Instruct-"
        "abliterated-GGUF/resolve/main/Qwen2.5-VL-7B-Instruct-"
        "abliterated.Q4_K_M.gguf",
    "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf":
        "https://huggingface.co/mradermacher/Qwen2.5-VL-7B-Instruct-"
        "abliterated-GGUF/resolve/main/Qwen2.5-VL-7B-Instruct-"
        "abliterated.mmproj-f16.gguf",
}


# Official SHA-256 fingerprints for the brain files, verified
# 2026-11-17 against Hugging Face's own file records (the LFS
# oid each repo publishes) and against the dev tree's copies,
# which hash to exactly these values. A file whose fingerprint
# differs is not the official file — a bad or unfinished
# download — even when its size and header look right. The
# mmproj (vision projector) is pinned the same way: it is
# loaded by the server too, so a damaged one fails the same
# way. If Hugging Face ever re-issues one of these files under
# the same name, this table must be updated with the new
# fingerprint — a stale pin refuses a good new file, and the
# refusal message says so by naming the download link.
KNOWN_MODEL_SHA256 = {
    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf":
        "7ed39ee0638e18d3e47bf12e60e917c792ca5332606a72bd1882ab1f62a13a7a",
    "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf":
        "5d6d02eeefa1ab5dbf23f97afdf5c2c95ad3d946dc3b6e9ab72e6c1637d54177",
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf":
        "268390e07edd407ad93ea21a868b7ae995b5950e01cad0db9e1802ae5049d405",
    "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf":
        "fdf02c16fb654ff60b2c30f1e91573ebc603a7084df3449df89120dca2b18170",
    "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf":
        "adc8b3a0478606fc1a5dd3b61bff9756f9f66ca9affd92e91ff4135e553621c9",
    "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf":
        "7e109bb576519e2c3f8d14bad3d5402ad851fc5b149610dfee5063ccd28623e8",
    # The bigger test brain Bunny picked Nov 21: Qwen3.5-4B
    # abliterated, 2,707,514,688 B. SHA-256 taken from the file
    # itself (sha256sum, Nov 21) — not the HuggingFace API
    # object id, which looks like a hash but is not one.
    "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf":
        "423f10b6ec2d99c3378143d7cd3b80eb4887b3ed92103103ac59173b404f4f7c",
    # The reasoning brain for the deeper-understanding build
    # (Nov 21): DeepSeek-R1-Distill-Qwen-7B uncensored i1,
    # 4,681,088,032 B. SHA-256 taken from the file itself
    # (sha256sum, Nov 21), load-tested generating sensibly.
    "DeepSeek-R1-Distill-Qwen-7B-Uncensored.i1-Q4_K_M.gguf":
        "46163e3bbb5076a1ce025a4d65862f95f411989e765799b4c9204666b819f0bd",
}


# GGUF tensor element types (ggml_type) -> (block size, bytes per
# block). Used only by the tail check: how many bytes one
# tensor's data takes, so a download that stopped part-way is
# caught when its last tensor runs past the end of the file. A
# type not listed here is skipped, never refused — the header
# check above it is what refuses an unknown kind.
_GGUF_TENSOR_TYPE = {
    0: (1, 4), 1: (1, 2), 2: (32, 18), 3: (32, 20), 4: (32, 20),
    5: (32, 24), 6: (32, 22), 7: (32, 24), 8: (32, 34), 9: (32, 36),
    10: (256, 84), 11: (256, 110), 12: (256, 144), 13: (256, 176),
    14: (256, 210), 15: (256, 292), 16: (256, 66), 17: (256, 74),
    18: (256, 98), 19: (256, 50), 20: (32, 18), 21: (256, 110),
    22: (256, 82), 23: (256, 74), 24: (1, 1), 25: (1, 2),
    26: (1, 4), 27: (1, 8), 28: (1, 8), 29: (256, 56), 30: (1, 2),
    31: (32, 18), 32: (32, 18), 33: (32, 18),
}


_HASH_CACHE_PATH = None  # Test hook: override the cache file location.


def _hash_cache_path():
    """Where verified fingerprints are remembered: self/ in the
    tree, or the test override. Never raises."""
    if _HASH_CACHE_PATH is not None:
        return Path(_HASH_CACHE_PATH)
    return BASE / "self" / "model_hashes.json"


def _read_hash_cache():
    """The fingerprint cache as a dict, {} when there is none
    or it cannot be read. Never raises."""
    try:
        data = json.loads(_hash_cache_path().read_text(
            encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_HASH_CACHE_WARNED = False  # The unwritable-cache warning is once.


def _write_hash_cache(cache):
    """Save the fingerprint cache (write-then-replace, so a
    crash never leaves a half file). Never raises. A cache that
    cannot be saved is said once, plainly: without it the
    fingerprints are re-checked on the next start, so a silent
    failure would look like a slow start every time."""
    global _HASH_CACHE_WARNED
    try:
        path = _hash_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, indent=2, sort_keys=True),
                       encoding="utf-8")
        tmp.replace(path)
    except Exception as e:
        if not _HASH_CACHE_WARNED:
            _HASH_CACHE_WARNED = True
            print("I could not save the model fingerprint cache "
                  "(%s) — the fingerprints will be re-checked on "
                  "the next start." % e.__class__.__name__)


def verify_model_hash(model_path):
    """(ok, problem): this file's SHA-256 matches the official
    fingerprint for its name, or (True, None) when the name is
    not pinned — an unpinned file is judged by its header and
    size only. The result is cached in self/model_hashes.json
    keyed by path + size + mtime, so a 5 GB file is hashed
    once, not on every start; a file that changed since it was
    checked is hashed again. A mismatch is a hard failure: the
    file is not the official file. Never raises: an unreadable
    file reports, it does not crash."""
    try:
        path = Path(model_path)
        name = path.name
    except Exception:
        return False, "the file path is not usable"
    expected = KNOWN_MODEL_SHA256.get(name)
    if expected is None:
        return True, None
    try:
        st = path.stat()
    except OSError as e:
        return False, "it cannot be read (%s)" % e
    key = str(path)
    cache = _read_hash_cache()
    entry = cache.get(key)
    if (isinstance(entry, dict)
            and entry.get("size") == st.st_size
            and entry.get("mtime") == st.st_mtime_ns
            and entry.get("sha256")):
        if str(entry["sha256"]).lower() == expected.lower():
            return True, None
        return False, ("its fingerprint (SHA-256) does not match "
                       "the official file")
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        got = h.hexdigest()
    except OSError as e:
        return False, "it cannot be read fully (%s)" % e
    cache[key] = {"size": st.st_size, "mtime": st.st_mtime_ns,
                  "sha256": got}
    _write_hash_cache(cache)
    if got.lower() == expected.lower():
        return True, None
    return False, ("its fingerprint (SHA-256) does not match the "
                   "official file")


def _gb_str(n):
    return "%.2f GB" % (n / 1e9)


def _smaller_brain_offer(model_path):
    """What to try when the brain genuinely did not fit in
    memory: the smallest RECOMMENDED brain by name and size,
    with its download link — or, when the failing brain already
    IS the smallest recommended one, the plain fact that there
    is nothing smaller to try. The 1B/3B are smaller on disk
    but no longer recommended (V40.10), so they are never
    offered. Never raises."""
    try:
        smallest = SMALLEST_RECOMMENDED_BRAIN
        smallest_gb = _gb_str(KNOWN_MODEL_BYTES[smallest])
        name = Path(model_path).name if model_path else ""
        if name == smallest:
            return ("This is already the smallest brain Wren "
                    "recommends — there is nothing smaller to "
                    "try. Close other programs to free memory, "
                    "or add memory to this PC.")
        plain = {"1B": "Dolphin 1B", "3B": "Dolphin 3B",
                 "4B": "Qwen 4B abliterated (the starter)",
                 "8B": "Dolphin 8B"}
        label = next((v for k, v in plain.items() if k in smallest),
                     smallest)
        return ("Try the smallest brain instead — %s (about %s): %s"
                % (label, smallest_gb,
                   KNOWN_MODEL_URLS.get(smallest, "")))
    except Exception:
        return "Try a smaller brain instead."


# GGUF header validation (V31) — the check V30 was missing.
# V30's wholeness check looked only at a file's size and its
# first four bytes ("GGUF"). A file with the right size and the
# right magic but a damaged header — the part that says what the
# model is — passed that check, and then the real server refused
# it at load time. Proven live: a 1B copy with its metadata
# zeroed passes V30's check and dies in llama-server with
# "failed to load model" — the exact message the tester's
# machine showed for two different models. The header is the
# first few KB of the file, so reading it whole costs nothing.
# Tensor DATA is deliberately never read here: zeroed weights
# still load (they are valid numbers, just wrong ones), so only
# the server can judge the data — a file whose header reads
# fine is never blocked here, whatever its size. The size table
# is a warning only (see model_file_size_warning): a table can
# be wrong, a header cannot be faked by a number. Value sizes
# and caps mirror tools/brain.py's GGUF reader.
_GGUF_VALUE_SIZE = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4,
                    7: 1, 10: 8, 11: 8, 12: 8}
_GGUF_MAX_ENTRIES = 100000
_GGUF_MAX_STRING = 1024 * 1024
_GGUF_MAX_ARRAY = 2000000
_GGUF_MIN_PARAMETERS = 1_000_000


def _read_gguf_string(f):
    """One length-prefixed GGUF string from an open file, or
    None when it cannot be read. Never raises."""
    try:
        raw = f.read(8)
        if len(raw) < 8:
            return None
        (n,) = struct.unpack("<Q", raw)
        if n > _GGUF_MAX_STRING:
            return None
        data = f.read(n)
        if len(data) < n:
            return None
        return data.decode("utf-8", errors="replace")
    except Exception:
        return None


def _skip_gguf_string(f, file_size):
    """Skip one length-prefixed GGUF string without reading
    its body: the 8-byte length is read and checked (sane,
    inside the file), then the body is seeked past. The body
    itself is never needed here — a tokenizer array is ~128K
    strings, and reading + decoding every one on each
    validation (which runs on every route) costs real time
    on a big-vocab model for nothing. The checks are the
    same ones _read_gguf_string makes: a length past the end
    of the file, or longer than _GGUF_MAX_STRING, still
    fails. Never raises."""
    try:
        raw = f.read(8)
        if len(raw) < 8:
            return False
        (n,) = struct.unpack("<Q", raw)
        if n > _GGUF_MAX_STRING:
            return False
        if f.tell() + n > file_size:
            return False
        f.seek(n, 1)
        return True
    except Exception:
        return False


def _skip_gguf_value(f, vtype, file_size):
    """Skip one GGUF metadata value of the given type — the
    value itself is not needed, only that it is there and
    shaped right. True when skipped, False when the value is
    of an unknown kind or runs past the end of the file.
    Array bodies are skipped by seeking, never read element
    by element: a tokenizer array is ~128K entries, and
    reading them one by one would take seconds. String
    bodies are seeked past too (see _skip_gguf_string) — the
    length prefix is still read and checked, so a damaged
    string is still refused, just without copying its body.
    Never raises."""
    try:
        if vtype == 8:  # string
            return _skip_gguf_string(f, file_size)
        if vtype == 9:  # array
            raw = f.read(4)
            if len(raw) < 4:
                return False
            (etype,) = struct.unpack("<I", raw)
            raw_n = f.read(8)
            if len(raw_n) < 8:
                return False
            (n,) = struct.unpack("<Q", raw_n)
            if n > _GGUF_MAX_ARRAY:
                return False
            if etype == 8:
                for _ in range(n):
                    if not _skip_gguf_string(f, file_size):
                        return False
                return True
            size = _GGUF_VALUE_SIZE.get(etype)
            if size is None:
                return False
            if f.tell() + size * n > file_size:
                return False
            f.seek(size * n, 1)
            return True
        size = _GGUF_VALUE_SIZE.get(vtype)
        if size is None:
            return False
        data = f.read(size)
        return len(data) == size
    except Exception:
        return False


def _validate_gguf_header(path, file_size):
    """Walk a GGUF file's header — magic, counts, metadata
    key-value pairs, tensor infos — and check it reads as a
    real model file. Returns None when the header is sound,
    else plain words for what is wrong. Only the header is
    read (the first few KB); the tensor data is never touched.
    Never raises."""
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
            if magic != b"GGUF":
                return "it does not start with the GGUF header"
            raw = f.read(20)
            if len(raw) < 20:
                return "its header is cut off after %d bytes" % (
                    4 + len(raw))
            version, tensor_count, metadata_kv = struct.unpack(
                "<IQQ", raw)
            if version not in (2, 3):
                return ("its GGUF version is %d, which this "
                        "runner does not read" % version)
            if tensor_count < 1 or tensor_count > _GGUF_MAX_ENTRIES:
                return ("its header says it has %d tensors, which "
                        "is not a model file" % tensor_count)
            if metadata_kv < 1 or metadata_kv > _GGUF_MAX_ENTRIES:
                return ("its header says it has %d pieces of "
                        "information, which is not a model file"
                        % metadata_kv)
            alignment = 32
            for _ in range(metadata_kv):
                key = _read_gguf_string(f)
                if key is None:
                    return ("its header's information cannot be "
                            "read — the file is damaged near the "
                            "start")
                if not key:
                    return ("its header has an entry with no name "
                            "— the file is damaged near the start")
                raw_type = f.read(4)
                if len(raw_type) < 4:
                    return ("its header is cut off in the middle "
                            "of its information")
                (vtype,) = struct.unpack("<I", raw_type)
                if key == "general.alignment" and vtype == 4:
                    # The data section starts on this boundary
                    # after the header — needed by the tail check
                    # below. A silly value is ignored (the
                    # default 32 stands) rather than trusted.
                    raw_align = f.read(4)
                    if len(raw_align) < 4:
                        return ("its header is cut off in the "
                                "middle of its information")
                    (got_align,) = struct.unpack("<I", raw_align)
                    if 1 <= got_align <= 2 ** 20 and (
                            got_align & (got_align - 1)) == 0:
                        alignment = got_align
                    continue
                if not _skip_gguf_value(f, vtype, file_size):
                    return ("its header has an entry of a kind "
                            "this runner does not know (%d) — the "
                            "file is damaged near the start" % vtype)
            total = 0
            tensors = []
            for _ in range(tensor_count):
                tname = _read_gguf_string(f)
                if tname is None or not tname:
                    return ("its header has a tensor with no name "
                            "— the file is damaged near the start")
                raw_nd = f.read(4)
                if len(raw_nd) < 4:
                    return ("its header is cut off in the middle "
                            "of its tensor list")
                (ndims,) = struct.unpack("<I", raw_nd)
                if ndims > 32:
                    return ("its header lists a tensor with %d "
                            "dimensions, which is not a model file"
                            % ndims)
                dims_raw = (f.read(8 * ndims) if ndims else b"")
                if len(dims_raw) < 8 * ndims:
                    return ("its header is cut off in the middle "
                            "of its tensor list")
                dims = (struct.unpack("<%dQ" % ndims, dims_raw)
                        if ndims else ())
                raw_type = f.read(4)
                if len(raw_type) < 4:
                    return ("its header is cut off in the middle "
                            "of its tensor list")
                (etype,) = struct.unpack("<I", raw_type)
                if etype > 64:
                    return ("its header lists a tensor of a kind "
                            "this runner does not know (%d)"
                            % etype)
                raw_off = f.read(8)
                if len(raw_off) < 8:
                    return ("its header is cut off in the middle "
                            "of its tensor list")
                (offset,) = struct.unpack("<Q", raw_off)
                if offset > file_size:
                    return ("its header points at data past the "
                            "end of the file — the file is damaged")
                elements = 1
                for d in dims:
                    elements *= d
                total += elements
                tensors.append((offset, elements, etype))
            if total < _GGUF_MIN_PARAMETERS:
                return ("its header lists only %d parameters — "
                        "too small to be a brain model" % total)
            # Tail check (V32): every tensor's data must end
            # inside the file. A download that stopped part-way
            # leaves the header intact — the header is at the
            # start — but cuts the weights, so the last tensor
            # runs past the end of the file. V31 checked only
            # the header, so a cut file passed every check and
            # died in the server; the tail is what catches it.
            # Tensor offsets are relative to the data section,
            # which starts on the alignment boundary after the
            # header. A kind with no size in the table is
            # skipped, never refused.
            try:
                data_start = ((f.tell() + alignment - 1)
                              // alignment * alignment)
                for (offset, elements, etype) in tensors:
                    spec = _GGUF_TENSOR_TYPE.get(etype)
                    if spec is None or elements <= 0:
                        continue
                    block, tsize = spec
                    nbytes = ((elements + block - 1) // block) * tsize
                    if data_start + offset + nbytes > file_size:
                        return ("its header lists a tensor whose "
                                "data runs past the end of the file "
                                "— the download stopped part-way")
                f.seek(max(0, file_size - 16))
                if len(f.read(16)) < min(16, file_size):
                    return ("its end cannot be read — the file is "
                            "cut short")
            except OSError:
                return ("its end cannot be read — the file is "
                        "cut short")
            return None
    except OSError as e:
        return "it cannot be read (%s)" % e
    except Exception:
        return ("its header cannot be read — the file is damaged "
                "near the start")


def model_file_size_warning(model_path):
    """The size note for a brain file whose size does not match
    the recorded size for its name — a WARNING, never a
    refusal. A file whose magic is valid and whose header
    reads fine is launched and judged by the server (see
    check_model_file); this note travels with the start so the
    owner still sees the size looks off. None when the size
    matches, the name is not recorded, or the file cannot be
    read. Never raises."""
    try:
        path = Path(model_path)
        name = path.name
        expected = KNOWN_MODEL_BYTES.get(name)
        if expected is None:
            return None
        size = path.stat().st_size
        if size == expected:
            return None
        link = KNOWN_MODEL_URLS[name]
        if size < expected:
            return ("Note: the brain file %s is %s but should be "
                    "%s — it may be an unfinished download. If "
                    "the brain fails to load, download it again "
                    "from %s (it goes in the models/ folder)."
                    % (name, _gb_str(size), _gb_str(expected), link))
        return ("Note: the brain file %s is %s but should be %s "
                "— the wrong size. If the brain fails to load, "
                "download it again from %s (it goes in the "
                "models/ folder)."
                % (name, _gb_str(size), _gb_str(expected), link))
    except Exception:
        return None


_SHARD_NAME = re.compile(r"-(\d{5})-of-(\d{5})(\.gguf)$",
                          re.IGNORECASE)


def _split_shard_pieces(path):
    """A split-GGUF file's pieces, or None when the name is not
    a shard name (model-00001-of-00003.gguf). Returns
    (part, total, missing): which piece this file is, how many
    pieces there are, and the names of the sibling pieces not
    in the same folder. Never raises."""
    try:
        name = path.name
        m = _SHARD_NAME.search(name)
        if m is None:
            return None
        part = int(m.group(1))
        total = int(m.group(2))
        if part < 1 or total < 1 or part > total:
            return None
        stem = name[:m.start()]
        ext = m.group(3)
        missing = []
        for i in range(1, total + 1):
            if i == part:
                continue
            piece = "%s-%05d-of-%05d%s" % (stem, i, total, ext)
            if not (path.parent / piece).is_file():
                missing.append(piece)
        return (part, total, missing)
    except Exception:
        return None


def check_model_file(model_path):
    """Is this brain file whole, before the server is launched?

    Returns None when the file looks whole, else plain words
    for what is wrong and what to do. Hard failures only:
    missing, unreadable, not a GGUF at all (a common
    slow-internet failure is a download that saved an error
    page instead of the model), or a damaged header — the part
    that says what the model is, which V30 never looked at
    (a right-sized file with a damaged header was the
    tester's live bug). A file whose magic is valid and whose
    header reads fine is NEVER refused here for its size alone:
    the size table can be wrong, and the server is the judge of
    the rest — the size is a warning only, from
    model_file_size_warning(). A PINNED file (one with an
    official SHA-256 in KNOWN_MODEL_SHA256) is refused when its
    fingerprint does not match, whatever its size — a wrong
    size means a wrong fingerprint, so the size-as-warning rule
    only reaches unpinned files. A brain whose size is not
    recorded gets the magic and header checks only. Never
    raises: a file that cannot even be read is reported, not
    crashed on.
    """
    try:
        path = Path(model_path)
    except Exception:
        return ("The brain file path is not usable: %s. Check the "
                "model is picked in the models folder, then try "
                "again." % model_path)
    name = path.name
    if not path.is_file():
        msg = ("The brain file is missing: %s. Wren cannot load a "
               "brain that is not there." % path)
        link = KNOWN_MODEL_URLS.get(name)
        if link:
            msg += (" Download it again from %s (it goes in the "
                    "models/ folder), then try again." % link)
        else:
            msg += (" Put the model file back in the models/ "
                    "folder, then try again.")
        return msg
    # Split-GGUF shards (V33): a model split across several
    # files is named model-00001-of-00003.gguf, and llama.cpp
    # only loads it when EVERY piece sits in the same folder
    # with its original name. A later piece on its own is not
    # a model at all (raw tensor data, no header), and a first
    # piece with a sibling missing fails in the server with a
    # bare read error — so the missing pieces are named here,
    # before any other check. Never raises.
    shard = _split_shard_pieces(path)
    if shard is not None:
        part, total, missing = shard
        if part != 1:
            return (("This is piece %d of %d of a split brain file "
                     "(%s) — it cannot be loaded on its own. Load "
                     "the first piece instead (-00001-of-%05d.gguf), "
                     "with all %d pieces in the same folder under "
                     "their original names.")
                    % (part, total, name, total, total))
        if missing:
            return (("This is the first piece of a split brain file "
                     "(%s), but %s missing from the same folder — "
                     "all %d pieces must be there with their "
                     "original names. Download the missing %s, "
                     "then try again.")
                    % (name,
                       (", ".join(missing)
                        if len(missing) <= 3 else
                        ("%d pieces (%s, ...)"
                         % (len(missing), missing[0]))),
                       total,
                       ("piece" if len(missing) == 1 else "pieces")))
    try:
        size = path.stat().st_size
    except OSError as e:
        return ("The brain file cannot be read: %s (%s). Check the "
                "file is really there and readable, then try again."
                % (path, e))
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
    except OSError as e:
        return ("The brain file cannot be read: %s (%s). Check the "
                "file is really there and readable, then try again."
                % (path, e))
    if magic != b"GGUF":
        msg = ("The brain file does not look like a brain model at "
               "all: %s does not start with the GGUF header — it "
               "may be an error page saved as a download instead "
               "of the model." % name)
        link = KNOWN_MODEL_URLS.get(name)
        if link:
            msg += (" Download it again from %s (it goes in the "
                    "models/ folder), then try again." % link)
        else:
            msg += " Download the model again, then try again."
        return msg
    header_problem = _validate_gguf_header(path, size)
    if header_problem is not None:
        expected = KNOWN_MODEL_BYTES.get(name)
        if expected is not None and size != expected:
            size_note = (" It is %s but should be %s — the "
                         "download stopped part-way, most likely "
                         "the slow internet giving up halfway "
                         "through." % (_gb_str(size),
                                      _gb_str(expected)))
        else:
            size_note = (" Its size looks right, but its insides "
                         "are not.")
        msg = ("The brain file's header is damaged — %s.%s The "
               "file cannot be loaded as a brain model; it is a "
               "bad download." % (header_problem, size_note))
        link = KNOWN_MODEL_URLS.get(name)
        if link:
            msg += (" Download it again from %s (it goes in the "
                    "models/ folder), then try again." % link)
        else:
            msg += " Download the model again, then try again."
        return msg
    # Fingerprint (V32): the header and the tail say the file is
    # shaped right, but only the fingerprint says it is the
    # official file. A same-size file with garbled weights
    # passes every check above and still will not load — or
    # loads and talks nonsense. The check is cached (see
    # verify_model_hash), so a 5 GB file is hashed once, not on
    # every start. A name with no pinned fingerprint is judged
    # by its header and size only.
    hash_ok, hash_problem = verify_model_hash(path)
    if not hash_ok:
        msg = ("The brain file does not match the official file "
               "— %s. It may be a bad or unfinished download, "
               "even though its size and header look right."
               % hash_problem)
        link = KNOWN_MODEL_URLS.get(name)
        if link:
            msg += (" Download it again from %s (it goes in the "
                    "models/ folder), then try again." % link)
        else:
            msg += " Download the model again, then try again."
        return msg
    return None


def open_server_log(port):
    """A temp file for one server start's own output (the log the
    server itself writes — the thing that says why it died).
    Returns (path, fileobj). (None, None) when no log can be
    opened — the server then runs with its output discarded, as
    before. The file is kept after a failed start (the failure
    message names its path, so the owner can send it) and
    deleted by close_server_log() on a clean stop. Never
    raises."""
    try:
        import tempfile
        f = tempfile.NamedTemporaryFile(
            mode="w+b", prefix="wren-llama-server-", suffix=".log",
            delete=False)
        return f.name, f
    except Exception:
        return None, None


def read_server_log_tail(log_path, max_lines=40):
    """The last lines of a server log file, as plain text. ""
    when there is no log or it is empty. Never raises. Wren's
    own start header line ("Wren start: ...") is skipped: it
    is Wren's note, not the server's words, and quoting it as
    "the server's last words" would mislead the next diagnosis
    (it carries RAM figures the server never said)."""
    if not log_path:
        return ""
    try:
        with open(log_path, "rb") as f:
            raw = f.read()
    except Exception:
        return ""
    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception:
        return ""
    lines = [ln for ln in text.splitlines()
             if ln.strip() and not ln.startswith("Wren start: ")]
    return "\n".join(lines[-max_lines:])


def close_server_log(target):
    """Close and delete the log file recorded on a handle or an
    _ACTIVE_SERVERS entry. Safe to call twice, with None, or
    with no log recorded. Never raises."""
    if not isinstance(target, dict):
        return
    f = target.pop("log_file", None)
    path = target.pop("log_path", None)
    try:
        if f is not None:
            f.close()
    except Exception:
        pass
    try:
        if path:
            os.unlink(path)
    except Exception:
        pass


_ARCH_VERSION_NEEDLES = (
    "unknown architecture",
    "unsupported architecture",
    "unsupported model",
    "unsupported gguf",
    "gguf version",
    "model version not supported",
    "unknown model type",
    "architecture not supported",
    "version not supported",
)


def _is_arch_version_failure(text):
    """True when a server log says the model needs a newer
    runner: an architecture or model-file version it does not
    know. Never raises."""
    try:
        text = (text or "").lower()
        return any(n in text for n in _ARCH_VERSION_NEEDLES)
    except Exception:
        return False


# Windows Smart App Control blocks an unsigned program by
# refusing to run it: exit code 0xC0E90002 as a signed
# 32-bit number. Only llama-server.exe itself is signed; the
# backend DLLs beside it are not, so SAC stops the runner
# even though the exe looks fine.
_SAC_EXIT_CODE = -1058000894


def diagnose_server_exit(exit_code, log_text, model_path, port=None,
                         log_path=None, free_ram_gb_at_start=None):
    """Plain words for a server that exited during startup: what
    went wrong, and what to do. The server's own last words (its
    log) decide — the message never guesses. RAM is blamed only
    when free RAM is actually short (measured first, and only
    for a kill or an allocation failure that says so); a server
    that died for another reason never gets "check that enough
    RAM is free". An unknown cause says so plainly and shows
    the server's last lines, with the full log's path. Never
    raises.

    ``free_ram_gb_at_start`` is the free RAM measured when the
    server was started: a kill frees the dead server's memory,
    so measuring after the death overstates how much was free
    when it died — the start-time figure is the honest one, and
    the post-death measurement is only the fallback. A kill is
    -9 from the process handle, or 137 (128+9) when the code
    comes through a shell — both mean the same thing, and both
    are diagnosed the same way."""
    try:
        text = (log_text or "").lower()
        name = Path(model_path).name if model_path else ""
        if any(n in text for n in (
                "failed to load model", "error loading model",
                "failed to load model from file",
                "could not load model", "failed to load the model",
                "bad magic", "invalid gguf", "not a gguf",
                "unexpected eof", "gguf_init_from_file failed")):
            # The file or the runner? The file is checked
            # properly first — missing, magic, and the whole
            # header (check_model_file), plus its size against
            # the recorded size. A file that passes every check
            # we have and still will not load is the runner's
            # fault, not the file's: V30 blamed the file here
            # and hid the server's own words, so a bad runner
            # looked exactly like a bad file — the tester's
            # live bug, two models failing the same way. The
            # server's last words are always shown now, so the
            # next diagnosis is never blind.
            file_problem = None
            try:
                file_problem = check_model_file(model_path)
            except Exception:
                file_problem = None
            tail = (log_text or "").strip()
            tail_part = ""
            if tail:
                lines = tail.splitlines()[-10:]
                tail_part = (" The server's last words were:\n"
                             + "\n".join(lines))
            link = KNOWN_MODEL_URLS.get(name)
            if file_problem is None:
                if _is_arch_version_failure(text):
                    # The file reads fine, but the server says it
                    # does not know this model's architecture or
                    # version: the runner is too old for the
                    # file, not the file damaged. Name that
                    # plainly instead of the generic "reinstall
                    # the runner" — the owner needs to know WHY
                    # a fresh runner is the fix.
                    return (("This brain model needs a newer runner "
                             "— the runner on this computer is too "
                             "old for this model file. Reinstall the "
                             "runner (run the installer again and let "
                             "it download the runner fresh), then try "
                             "again.") + tail_part)
                size_warning = None
                try:
                    size_warning = model_file_size_warning(model_path)
                except Exception:
                    size_warning = None
                if size_warning is not None:
                    try:
                        size = Path(model_path).stat().st_size
                        expected = KNOWN_MODEL_BYTES.get(name)
                    except Exception:
                        size = expected = None
                    msg = ("The brain file could not be loaded — "
                           "it looks damaged or unfinished.")
                    if size is not None and expected is not None:
                        msg += (" It is %s but should be %s — the "
                                "download stopped part-way."
                                % (_gb_str(size), _gb_str(expected)))
                    if link:
                        msg += (" Download it again from %s (it "
                                "goes in the models/ folder), then "
                                "try again." % link)
                    else:
                        msg += " Download the model again, then try again."
                    return msg + tail_part
                msg = ("The model file looks right — its size and "
                       "header check out — but the server still "
                       "could not load it. The runner itself is "
                       "probably the problem. Reinstall the runner "
                       "(run the installer again and let it "
                       "download the runner fresh), then try again.")
                if link:
                    msg += (" If a fresh runner still fails, "
                            "download the brain again from %s (it "
                            "goes in the models/ folder) — the file "
                            "may be damaged inside even though its "
                            "size looks right." % link)
                else:
                    msg += (" If a fresh runner still fails, "
                            "download the brain again.")
                return msg + tail_part
            msg = ("The brain file could not be loaded — it looks "
                   "damaged or unfinished. " + file_problem)
            return msg + tail_part
        if exit_code in (-4, -1073741795) or any(n in text for n in (
                "illegal instruction", "sigill", "bad cpu type",
                "exec format error",
                "is not a valid win32 application")):
            # Deep-test (V37): this check MUST come before the
            # missing-library check below. Exit -4 is SIGILL —
            # the process died on an instruction the CPU cannot
            # run — and the server's normal startup chatter
            # mentions "ggml" (the ggml-org link in the CORS
            # warning), so the library branch's bare "ggml"
            # needle matched first and every SIGILL was
            # misdiagnosed as "runner incomplete" (whose remedy
            # — reinstall the runner — downloads the same binary
            # and fails the same way). Exit codes are disjoint
            # (-4/-1073741795 here, -1073741515 for a missing
            # library), so this order changes nothing for a real
            # missing-library exit.
            return ("This runner was built for a newer computer "
                    "than this one — the computer's processor "
                    "cannot run it. Use the other runner (GPT4All "
                    "is made for older computers), or run Wren on "
                    "a newer computer.")
        if exit_code == -1073741515 or any(n in text for n in (
                "error while loading shared libraries",
                "cannot open shared object file",
                "the code execution cannot proceed",
                "vcruntime", "msvcp", "cudart64", "cublas64")):
            # Deep-test (V37): the bare "ggml" / "llama.dll" /
            # "libomp" / "dll" needles are gone from this outer
            # condition — they match the server's normal startup
            # chatter (the ggml-org link, the threadpool lines),
            # so any crash was misread as a missing library. Only
            # real load-failure phrasing (or the Windows missing-
            # DLL exit code) reaches this branch now. The inner
            # checks below still use the library names to split
            # runner-library from Visual C++ runtime — they only
            # run once real load-failure phrasing matched.
            # Split (V32): a missing runner library and a missing
            # Visual C++ runtime are different problems with
            # different fixes — lumping them together told the
            # owner to reinstall the runner, which cannot fix a
            # missing runtime (the reinstall downloads the same
            # binary, still without it).
            if any(n in text for n in ("vcruntime", "msvcp")):
                return ("This computer is missing the Visual C++ "
                        "runtime (vcruntime140.dll) that the runner "
                        "needs to start. Install it free from "
                        "Microsoft — https://aka.ms/vs/17/release/"
                        "vc_redist.x64.exe — then try again. (On a "
                        "32-bit Windows use vc_redist.x86.exe "
                        "instead, from the same page.)")
            if any(n in text for n in (
                    "ggml", "llama.dll", "llama-server-impl",
                    "libomp", "cudart", "cublas",
                    "cannot open shared object",
                    "error while loading shared libraries")):
                server_name = ("llama-server.exe" if os.name == "nt"
                               else "llama-server")
                if os.name != "nt" and any(n in text for n in (
                        "cannot open shared object",
                        "error while loading shared libraries")):
                    # Linux: a shared library the runner was built
                    # against (libssl, libgomp, libstdc++ …) is not
                    # on this computer — reinstalling the runner
                    # downloads the same binary, still without it.
                    return ("The runner is incomplete — a system "
                            "library it needs is missing on this "
                            "computer (a shared library it was built "
                            "against, such as libssl or libgomp). On "
                            "Debian/Ubuntu install them with: sudo "
                            "apt install libgomp1 libssl3 — then try "
                            "again. If that does not fix it, "
                            "reinstall the runner (run the installer "
                            "again and let it download the runner "
                            "fresh, with its library files).")
                return ("The runner is incomplete — a library file "
                        "the server needs (its ggml/llama files) "
                        "is not beside %s. Reinstall "
                        "the runner (run the installer again and "
                        "let it download the runner fresh, with "
                        "its library files), then try again."
                        % server_name)
            if os.name == "nt":
                return ("A part the runner needs is missing — either a "
                        "library file beside llama-server.exe (reinstall "
                        "the runner and let the installer download it "
                        "fresh, with its library files), or the Visual "
                        "C++ runtime (install it free from Microsoft — "
                        "https://aka.ms/vs/17/release/vc_redist.x64.exe "
                        "— then try again).")
            return ("A part the runner needs is missing — either a "
                    "library file beside llama-server (reinstall the "
                    "runner and let the installer download it fresh, "
                    "with its library files), or a system library "
                    "it was built against (on Debian/Ubuntu: sudo "
                    "apt install libgomp1 libssl3 — then try again).")
        if exit_code == _SAC_EXIT_CODE or any(n in text for n in (
                "smart app control", "0xc0e90002", "c0e90002")):
            # Windows 11 Smart App Control (V33): it refuses to
            # run unsigned programs, and only llama-server.exe
            # itself is signed — the backend DLLs beside it are
            # not — so the runner is stopped before it can say
            # anything. Turning it off is the fix, and the
            # owner must know the cost up front: Microsoft
            # does not let it be turned back on without
            # reinstalling Windows.
            return ("Windows Smart App Control blocked the runner "
                    "— it refuses to run the runner's unsigned "
                    "helper files (only llama-server.exe itself "
                    "is signed). Turn Smart App Control off in "
                    "Windows Security > App & browser control > "
                    "Smart App Control, then try again. Warning: "
                    "once it is off, it cannot be turned back on "
                    "without reinstalling Windows — that is "
                    "Microsoft's rule, not Wren's. If you would "
                    "rather keep it on, run the installer again "
                    "and pick GPT4All instead: it runs inside "
                    "Python, so Smart App Control does not block "
                    "it the same way.")
        if any(n in text for n in (
                "address already in use", "address in use",
                "couldn't bind", "could not bind", "failed to bind",
                "bind failed")):
            return ("Something else is already using port %s — "
                    "another copy of Wren, or another program. "
                    "Close the other copy, then try again."
                    % (port if port is not None else "?"))
        if "cuda" in text and "out of memory" in text:
            return ("The graphics card ran out of its own memory "
                    "(VRAM) while loading the brain — the card "
                    "does not have room for this brain. Use a "
                    "smaller brain, or run on the CPU instead.")
        if any(n in text for n in (
                "cuda error", "cuda driver", "no cuda-capable device",
                "failed to initialize cuda", "cudamalloc failed",
                "vulkan error", "failed to initialize vulkan",
                "no vulkan")):
            return ("The graphics card refused the runner — the "
                    "driver is missing or too old, the card is "
                    "powered off (a laptop on battery), or this "
                    "runner has no support for this card. Try the "
                    "other graphics-card runner, or run on the "
                    "CPU instead.")
        if "mmproj" in text and "failed to load" in text:
            return ("The vision file (mmproj) could not be loaded — "
                    "it looks damaged or unfinished. Download it "
                    "again, then try again.")
        if any(n in text for n in (
                "out of memory", "failed to allocate",
                "cannot allocate memory", "bad_alloc")):
            free = _free_ram_gb()
            try:
                size = (Path(model_path).stat().st_size
                        if model_path else None)
            except Exception:
                size = None
            offer = _smaller_brain_offer(model_path)
            if free is not None and size is not None:
                return ("The computer ran out of memory while "
                        "loading the brain — the brain file is about "
                        "%s and this machine has %.1f GB free. Close "
                        "other programs to free memory, or %s"
                        % (_gb_str(size), free, offer))
            if free is not None:
                return ("The computer ran out of memory while "
                        "loading the brain (%.1f GB free). Close "
                        "other programs to free memory, or %s"
                        % (free, offer))
            return ("The computer ran out of memory while loading "
                    "the brain. Close other programs to free "
                    "memory, or %s" % offer)
        if exit_code in (-9, 137):
            # -9 is the kill as the process handle reports it;
            # 137 is the same kill as a shell reports it (128+9).
            # Either way the server was killed while starting.
            if free_ram_gb_at_start is not None:
                free = free_ram_gb_at_start
            else:
                free = _free_ram_gb()
            try:
                size = (Path(model_path).stat().st_size
                        if model_path else None)
            except Exception:
                size = None
            if (free is not None and size is not None
                    and free * 1024 ** 3 < size):
                return ("The computer ran out of free memory while "
                        "loading the brain (%.1f GB free, the brain "
                        "file is %s). Close other programs to free "
                        "memory, or %s"
                        % (free, _gb_str(size),
                           _smaller_brain_offer(model_path)))
            if free is not None:
                return ("The computer stopped the server while it "
                        "was starting (killed, exit code %s). Free "
                        "RAM was %.1f GB, so memory was probably "
                        "not the cause — try again, and if it keeps "
                        "happening, send the server log to whoever "
                        "helps with Wren." % (exit_code, free))
            return ("The computer stopped the server while it was "
                    "starting (killed, exit code %s). Try again, "
                    "and if it keeps happening, send the server "
                    "log to whoever helps with Wren." % exit_code)
        if _is_arch_version_failure(text):
            # The log names an architecture or version the
            # runner does not know, without a load-failure line
            # above — same fix as the load-failure case: a
            # newer runner, not a new download of the model.
            tail = (log_text or "").strip()
            msg = ("This brain model needs a newer runner — the "
                   "runner on this computer is too old for this "
                   "model file. Reinstall the runner (run the "
                   "installer again and let it download the "
                   "runner fresh), then try again.")
            if tail:
                lines = tail.splitlines()[-10:]
                msg += " The server's last words were:\n" + "\n".join(lines)
            if log_path:
                msg += (" The full log is at %s — send that file to "
                        "whoever helps with Wren." % log_path)
            return msg
        tail = (log_text or "").strip()
        msg = ("I do not know why the server stopped — it exited "
               "with code %s and said nothing I recognise. "
               % exit_code)
        if tail:
            lines = tail.splitlines()[-10:]
            msg += "Its last words were:\n" + "\n".join(lines) + "\n"
        else:
            # A server that said nothing at all before it stopped
            # may never have started: Windows Defender or
            # SmartScreen can block or remove a freshly
            # downloaded, unsigned llama-server.exe without a
            # word from the server itself. Name the suspect
            # plainly instead of leaving the owner with nothing.
            msg += ("It said nothing at all before it stopped — "
                    "Windows Defender or SmartScreen may have "
                    "blocked or removed the runner file. Check "
                    "Windows Security > Protection history, and "
                    "make sure llama-server.exe is still in bin/. ")
        if log_path:
            msg += ("The full log is at %s — send that file to "
                    "whoever helps with Wren." % log_path)
        else:
            msg += ("Try again; if it keeps happening, tell whoever "
                    "helps with Wren.")
        return msg
    except Exception:
        return ("The server stopped during startup (exit code %s). "
                "Try again; if it keeps happening, tell whoever "
                "helps with Wren." % exit_code)


def is_chip_crash(exit_code, log_text):
    """True when a server died because the chip cannot run the
    runner — the signature the hardware fallback triggers on.
    Exit -4 is SIGILL (and -1073741795 is the same death on
    Windows); 132 is the same code seen through a shell. The
    log's own words ("illegal instruction", "sigill", "bad cpu
    type") name it too. Anything else — out of memory (-9),
    a damaged file, a missing library, a busy port — is NOT a
    chip-crash, and must never reach the fallback: the plain
    runner fails the same way on all of those, so retrying
    with it only repeats the failure. Never raises."""
    try:
        # A process that exited cleanly (0) or is still alive
        # (None) never crashed at all — no log line, however
        # it reads, makes a clean exit a chip-crash. Only an
        # abnormal death is judged, by its code or its words.
        if exit_code is None or exit_code == 0:
            return False
        if exit_code in (-4, -1073741795, 132):
            return True
        text = (log_text or "").lower()
        return any(n in text for n in (
            "illegal instruction", "sigill", "bad cpu type"))
    except Exception:
        return False


def _startup_failure_is_transient(exit_code, log_text):
    """Whether a startup exit is worth one retry. True for a
    port already in use (the retry takes a fresh port) and
    anything unrecognised (the old behaviour — one retry, in
    case it was a flake). False for a cause that will fail the
    same way every time: a damaged model file, a missing
    library, a binary this CPU cannot run, a graphics-card
    refusal — and an out-of-memory kill (-9): retrying blindly
    just repeats it, and the failure message already tells the
    owner to close other programs first, then try again."""
    if exit_code in (-1073741515, -1073741795, -4, -9, 137,
                     _SAC_EXIT_CODE):
        return False
    text = (log_text or "").lower()
    for needle in ("failed to load model", "error loading model",
                   "bad magic", "invalid gguf", "unexpected eof",
                   "error while loading shared libraries",
                   "cannot open shared object file",
                   "cuda error", "no cuda-capable device",
                   "failed to initialize cuda",
                   "vulkan error", "failed to initialize vulkan",
                   "illegal instruction", "bad cpu type",
                   "exec format error",
                   "smart app control", "0xc0e90002",
                   "unknown architecture",
                   "unsupported architecture",
                   "unsupported model", "unsupported gguf"):
        if needle in text:
            return False
    return True


# Startup wait (V37, any-size brains): the floor is 600s —
# an 8B load alone takes over 120s, and under load it can
# pass 180s — plus 30s per GB of model file above that.
# A 70B file (~40 GB) gets ~1200s, because loading 8x the
# weights from a slow disk takes 8x as long, and a server
# that is alive but still loading must not read as a
# failure. The per-GB rate is the observed 8B case (~25s/GB,
# ~37s/GB under load) with margin. An unknown size (no path,
# unreadable file) is the 600s floor, never a guess.
_STARTUP_WAIT_FLOOR_S = 600
_STARTUP_WAIT_PER_GB_S = 30


def _startup_wait_seconds(model_path):
    """How long a server gets to become healthy, in seconds:
    600s for any model, more for a big one (30s per GB of
    file). Never raises: an unknown size is the 600s floor."""
    try:
        if model_path is None:
            return _STARTUP_WAIT_FLOOR_S
        size = Path(model_path).stat().st_size
        per_gb = int(size / (1024 ** 3)) * _STARTUP_WAIT_PER_GB_S
        return max(_STARTUP_WAIT_FLOOR_S, per_gb)
    except Exception:
        return _STARTUP_WAIT_FLOOR_S


def _wait_until_healthy(proc, port, cmd, log_path=None, model_path=None,
                        free_ram_gb_at_start=None):
    """Wait for /health to answer 200. Returns an error string, or
    None when healthy. A server that exits during startup is
    reported with the ACTUAL reason — the server's own last
    words from its log decide, never a guess about RAM or the
    model file — plus its exit code and the exact command, so a
    bad flag is visible instead of hidden behind a timeout. A
    server that stays alive but never answers waits out the
    deadline; the failure then carries the log's last lines
    too, so a slow load reads as a slow load. The deadline
    scales with the model file (see _startup_wait_seconds):
    a big model gets longer than the 600s an 8B gets, because
    loading it takes longer — the wait is never the thing
    that refuses a large model. The owner's stop is honoured
    here too: a stop during startup ends the wait at once
    instead of holding the turn until the deadline."""
    health = f"http://127.0.0.1:{port}/health"
    # Generous startup wait: an 8B load alone takes over 120s,
    # and under load it can pass the old 180s — slow is fine.
    # A server that EXITS is still reported promptly (the poll
    # check below runs every loop, with its exit code and the
    # exact command) — only a server that stays alive but never
    # answers waits out the deadline.
    wait_s = _startup_wait_seconds(model_path)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if stop_requested():
            return ("The brain server was stopped while it was "
                    "starting — nothing was generated.")
        if proc.poll() is not None:
            code = proc.returncode
            log_text = read_server_log_tail(log_path)
            diagnosis = diagnose_server_exit(
                code, log_text, model_path, port=port,
                log_path=log_path,
                free_ram_gb_at_start=free_ram_gb_at_start)
            return (f"llama-server exited during startup "
                    f"(exit code {code}). {diagnosis} Command: "
                    f"{' '.join(cmd)}.")
        try:
            with urllib.request.urlopen(health, timeout=2) as r:
                if r.status == 200:
                    return None
        except Exception:
            time.sleep(1)
    log_text = read_server_log_tail(log_path)
    msg = ("llama-server did not become healthy within %ds. "
           "Last command: " % wait_s + " ".join(cmd) + _ram_note())
    if log_text.strip():
        msg += " The server's last words were:\n" + log_text
    return msg


def _write_start_header(log_file, model_path, context, device):
    """One line at the top of a server log: what was started,
    on which device, with how much free and measured RAM.
    The device decision and the RAM figures are what the next
    diagnosis needs, and the server's own log never carries
    them — so Wren writes them first. Never raises."""
    if log_file is None:
        return
    try:
        free = _free_ram_gb()
        free_text = ("%.1f GB" % free) if free is not None else "unknown"
        total_text = "unknown"
        try:
            from tools import gen_slots as _gs
            total = _gs.probe_hardware().get("total_ram_bytes")
            if total:
                total_text = "%.1f GB" % (total / 1024 ** 3)
        except Exception:
            pass
        line = ("Wren start: model=%s device=%s context=%s "
                "free RAM=%s measured RAM=%s\n"
                % (Path(model_path).name if model_path else "?",
                   device, context, free_text, total_text))
        log_file.write(line.encode("utf-8", "replace"))
        log_file.flush()
    except Exception:
        pass


def _terminate(proc):
    """Always kill the server afterwards. No leftover process,
    no port left open."""
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except Exception:
            proc.kill()


def _attach_job_object(proc):
    """Attach a server process to a Windows Job Object that
    kills it when the job handle closes (V33): a server that
    survives its parent — a crash, a killed window — dies
    with the job instead of lingering as an orphan holding
    the model file locked. Windows only; returns the job
    handle, or None when it could not be attached (the atexit
    handler and the startup orphan scan still cover that
    case). Never raises."""
    if os.name != "nt" or proc is None:
        return None
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class _ExtendedLimit(ctypes.Structure):
            # IO_COUNTERS is six 8-byte counters (48 bytes).
            _fields_ = [
                ("BasicLimitInformation", _BasicLimit),
                ("IoInfo", ctypes.c_byte * 48),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = _ExtendedLimit()
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000.
        info.BasicLimitInformation.LimitFlags = 0x2000
        # JobObjectExtendedLimitInformation = 9.
        if not kernel32.SetInformationJobObject(
                job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            kernel32.CloseHandle(job)
            return None
        handle = getattr(proc, "_handle", None)
        if handle is None:
            kernel32.CloseHandle(job)
            return None
        if not kernel32.AssignProcessToJobObject(job, handle):
            kernel32.CloseHandle(job)
            return None
        return job
    except Exception:
        return None


def _close_job_handle(handle):
    """Close a Job Object handle from a server handle dict (the
    process dies with it when KILL_ON_JOB_CLOSE was set — a
    second kill for a server that survived the terminate).
    Never raises."""
    try:
        if not isinstance(handle, dict):
            return
        job = handle.pop("job_handle", None)
        if job is None or os.name != "nt":
            return
        import ctypes
        ctypes.windll.kernel32.CloseHandle(job)
    except Exception:
        pass


# Servers currently held open by start_server(). Port -> handle.
# This is the honest "which models are loaded" record: a model is
# listed here only while its server process is actually running.
# generate_with_server() never leaves an entry behind — it stops
# its server in a finally block. The multi-model "together" path
# holds two entries at once, and only while both passes run.
_ACTIVE_SERVERS = {}


def active_servers():
    """Plain list of servers currently running: [{"port", "model"}].

    Empty means nothing is loaded right now. A non-empty list
    is normal too: a model loaded at startup stays loaded, and
    the multi-model path holds its servers. A model is never
    reported as loaded from a file listing alone."""
    return [{"port": port, "model": h.get("model"),
             "device": h.get("device") or "cpu"}
            for port, h in sorted(_ACTIVE_SERVERS.items())]


_NO_AVX2_OVERRIDE_ENV = "WREN_ALLOW_LLAMA_NO_AVX2"
_NO_AVX2_OVERRIDE_FILE = "allow-llama-no-avx2.json"


def _no_avx2_override_allowed():
    """True when the owner explicitly allowed llama on a CPU
    without AVX2: the WREN_ALLOW_LLAMA_NO_AVX2 environment
    variable, or the self/allow-llama-no-avx2.json file the
    installer writes when the owner picks llama anyway at
    install time. Never raises."""
    try:
        if os.environ.get(
                _NO_AVX2_OVERRIDE_ENV, "").strip().lower() in (
                    "1", "true", "yes"):
            return True
    except Exception:
        pass
    try:
        data = json.loads((BASE / "self" / _NO_AVX2_OVERRIDE_FILE
                           ).read_text(encoding="utf-8"))
        return bool(isinstance(data, dict) and data.get("allowed"))
    except Exception:
        return False


def llama_avx2_refusal():
    """Plain words when this CPU cannot run llama at all, or
    None when it can (or when it cannot be told). llama.cpp
    needs AVX2; a confirmed x86 CPU without it — Bunny's own
    ThinkPad T430 — dies with an illegal instruction, so
    starting the server would only fail. This is the
    install-time rule (V32) carried into every start (V33):
    the installer asks the same question, and an owner who
    picked llama anyway is not refused again (see the
    override). Unknown (None — including ARM machines, which
    have no x86 flags at all) is never a refusal. Never
    raises."""
    try:
        from tools import gen_slots as _gs
        probe = _gs.probe_hardware()
        has_avx2 = (probe.get("has_avx2")
                    if isinstance(probe, dict) else None)
    except Exception:
        return None
    if has_avx2 is not False:
        return None
    if _no_avx2_override_allowed():
        return None
    return ("This computer's CPU does not have AVX2, and the llama "
            "runner needs AVX2 to run — on this machine it cannot "
            "start at all. Use GPT4All instead: it is the runner "
            "made for older computers like the ThinkPad T430 "
            "(run the installer again and pick GPT4All). If you "
            "want llama tried anyway, run the installer, pick "
            "llama, and answer yes when it asks — or set "
            "WREN_ALLOW_LLAMA_NO_AVX2=1 before starting Wren.")


def _runner_version_output(path, run=None, timeout=30):
    """First line of `path --version`, or "" when it cannot be
    run or exits non-zero. Never raises. llama-server prints
    its version to STDERR, not stdout (V33 — the first version
    of this helper read stdout only, so it reported "" for a
    perfectly good runner and every start was refused), so
    stdout is read first and stderr is the fallback."""
    run = run or subprocess.run
    try:
        r = run([str(path), "--version"], capture_output=True,
                timeout=timeout)
        if getattr(r, "returncode", 1) != 0:
            return ""
        text = (getattr(r, "stdout", b"") or b"").decode(
            "utf-8", "replace")
        if not text.strip():
            text = (getattr(r, "stderr", b"") or b"").decode(
                "utf-8", "replace")
        out = text.strip().splitlines()
        return out[0].strip() if out else ""
    except Exception:
        return ""


def revalidate_runner(server, run=None):
    """Prove the runner binary on disk is still the one the
    installer recorded — cheaply. The record
    (self/runner.json) carries the binary's path, size and
    last-changed time; when they all match, nothing runs. When
    the record is missing, points at a different file, or the
    file's size or time changed (a folder carried over from an
    older version, a binary swapped by hand), the binary is
    re-checked with a real --version run: a binary that cannot
    even print its version is refused plainly, and a working
    one has its record refreshed to the file on disk. The
    check applies to the CPU runner only — the graphics-card
    binaries in bin/gpu/ were never recorded, and the start
    itself is their proof. Returns None when the runner is
    good, else plain words for what is wrong and what to do.
    Never raises."""
    try:
        if not isinstance(server, dict):
            return None
        if server.get("kind") != "cpu":
            return None
        path = server.get("path")
        if not path:
            return None
        try:
            st = Path(path).stat()
            size, mtime = st.st_size, st.st_mtime
        except Exception:
            size, mtime = None, None
        rec = None
        try:
            from tools import runner_choice as _rc
            rec = _rc.read_record(BASE)
        except Exception:
            rec = None
        rec = rec if isinstance(rec, dict) else {}
        # The binary's identity is its path, size and
        # last-changed time. The record's "runner" choice is
        # NOT part of it: record_runner_build alone never sets
        # "runner" (the installer writes the choice separately),
        # so requiring it would re-run --version on every start
        # for a record that is otherwise complete.
        needs_check = (
            rec.get("runner_path") != str(path)
            or rec.get("runner_size") is None
            or rec.get("runner_mtime") is None
            or rec.get("runner_size") != size
            or rec.get("runner_mtime") != mtime
        )
        if not needs_check:
            return None
        # A binary that is not there at all is not this
        # check's business: find_server only returns files
        # that exist and run, and an explicit server= that
        # names nothing is reported by the start itself
        # (FileNotFoundError, plainly). Refusing here would
        # also break every caller that starts a server from a
        # path it manages itself.
        try:
            if not is_runnable_file(path):
                return None
        except Exception:
            return None
        version = _runner_version_output(path, run=run)
        if not version:
            return ("The runner on this computer cannot start — "
                    "%s would not even print its version. It may "
                    "be from an older Wren version, damaged, or "
                    "blocked. Reinstall the runner (run the "
                    "installer again and let it download the "
                    "runner fresh), then try again." % path)
        try:
            from tools import runner_choice as _rc
            _rc.record_runner_build(
                BASE, path, version=version,
                tag=rec.get("runner_tag") or "",
                verified=rec.get("runner_verified"),
                real_load=rec.get("runner_real_load"),
                source=rec.get("runner_source") or "",
                size=size, mtime=mtime)
        except Exception:
            pass
        return None
    except Exception:
        return None


_KV_BYTES_PER_TOKEN_DEFAULT = 0.15 * 1024 * 1024


def _gguf_kv_bytes_per_token(path):
    """KV cache bytes per context token, from the model's own
    header (layers x KV heads x head size x K+V x 2 bytes), or
    the 0.15 MB default when the header cannot be read. The
    default is the largest of Wren's own models (the 3B, 36
    layers), so an unreadable header still warns on the safe
    side. Never raises."""
    try:
        file_size = Path(path).stat().st_size
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return _KV_BYTES_PER_TOKEN_DEFAULT
            raw = f.read(20)
            if len(raw) < 20:
                return _KV_BYTES_PER_TOKEN_DEFAULT
            _version, _tensors, metadata_kv = struct.unpack(
                "<IQQ", raw)
            blocks = kv_heads = head_dim = None
            for _ in range(min(metadata_kv, _GGUF_MAX_ENTRIES)):
                key = _read_gguf_string(f)
                if key is None:
                    break
                raw_type = f.read(4)
                if len(raw_type) < 4:
                    break
                (vtype,) = struct.unpack("<I", raw_type)
                if vtype == 4 and (
                        key.endswith("block_count")
                        or key.endswith(
                            "attention.head_count_kv")
                        or key.endswith("attention.head_dim")):
                    raw_val = f.read(4)
                    if len(raw_val) < 4:
                        break
                    (val,) = struct.unpack("<I", raw_val)
                    if key.endswith("block_count"):
                        blocks = val
                    elif key.endswith("attention.head_count_kv"):
                        kv_heads = val
                    else:
                        head_dim = val
                    if (blocks is not None and kv_heads is not None
                            and head_dim is not None):
                        break
                    continue
                if not _skip_gguf_value(f, vtype, file_size):
                    break
            if blocks and kv_heads and head_dim:
                return 2 * blocks * kv_heads * head_dim * 2
    except Exception:
        pass
    return _KV_BYTES_PER_TOKEN_DEFAULT


def ram_fit_warning(model_path, context):
    """A WARNING (never a refusal) when the brain plus its
    context will not fit free RAM: the file size, plus the KV
    cache for the context, plus half a GB for the runner
    itself, against measured free RAM. When it does not fit,
    the owner is told the numbers and offered the smaller
    brain or a smaller context as a choice — and the start
    goes ahead anyway, because the server maps the file and
    what it needs resident is often well under the file size
    (Bunny's standing order: Wren never refuses to run a
    brain for lack of RAM). None when it fits, when free RAM
    cannot be measured, or when the file cannot be read.
    Never raises."""
    try:
        size = Path(model_path).stat().st_size
        free = _free_ram_gb()
        if free is None:
            return None
        kv = int(context or 0) * _gguf_kv_bytes_per_token(model_path)
        need = size + kv + 512 * 1024 * 1024
        if need <= free * 1024 ** 3:
            return None
        try:
            smallest = SMALLEST_RECOMMENDED_BRAIN
            name = Path(model_path).name
            if name == smallest:
                offer = ("This is already the smallest brain Wren "
                         "recommends — there is nothing smaller "
                         "to try.")
            else:
                plain = {"1B": "Dolphin 1B", "3B": "Dolphin 3B",
                         "4B": "Qwen 4B abliterated (the starter)",
                         "8B": "Dolphin 8B"}
                label = next((v for k, v in plain.items()
                              if k in smallest), smallest)
                offer = ("Try the smallest brain instead — %s "
                         "(about %s): %s"
                         % (label, _gb_str(KNOWN_MODEL_BYTES[smallest]),
                            KNOWN_MODEL_URLS.get(smallest, "")))
        except Exception:
            offer = "Try a smaller brain instead."
        return ("Note: this brain needs about %s to load (the file "
                "is %s, plus about %s for the context), but only "
                "%.1f GB is free right now — it may be slow or fail "
                "to load. Close other programs to free memory. %s "
                "Or use a smaller context for this brain. The brain "
                "will still be tried."
                % (_gb_str(need), _gb_str(size), _gb_str(kv), free,
                   offer))
    except Exception:
        return None


def start_server(model_path, context, port=None, mmproj=None, device=None,
                 server=None, lora=None):
    """Start one llama-server for one model and keep it running.

    Returns {"ok": True, "handle": ..., "port": ..., "server": ...,
    "server_mode": ..., "device": "cpu"|"gpu", "device_note": ...}
    or {"ok": False, "error": ...}. The caller MUST stop the
    server with stop_server() afterwards — every start without a
    stop leaks a process and a port. The handle is an internal
    record (it holds the live process object); it is not JSON and
    is never written to a file or a log. One server holds exactly
    one model: two models together means two start_server() calls
    on two ports.
    device is "gpu" or "cpu"; None means the remembered hint for
    this model (tools/scheduler.py / startup load set it), else
    "cpu". A "gpu" start with no graphics-card binary installed
    falls back to the CPU binary and says so in "device_note" —
    the job still runs, on the CPU, and the caller can report
    which binary actually ran it. A "gpu" start with the binary
    present but unable to START (the discrete card powered off
    on a laptop, the driver missing, the CUDA build refusing
    the card — including a future card the CUDA build has no
    kernel for) tries the other graphics-card runner first,
    when a different one is on disk (the Vulkan spare in
    bin/gpu-vulkan/), and only then the CPU binary once — the
    model still answers instead of failing outright, and the
    note says which binary actually ran it. ``server`` is an
    explicit server record to start (the Vulkan retry passes
    it); None finds one by device, as before.
    ``lora`` is a LoRA adapter file to load beside the base
    model (--lora); None means no adapter, as before. A
    missing adapter file fails fast with plain words before
    anything is launched.
    A "gpu" start with the binary present uses it with no -ngl
    flag, so llama.cpp auto-fits the layers to the card (V33).
    Before anything is launched, the model file is checked
    (check_model_file): a missing, unfinished or not-a-model
    file fails fast with plain words and the download link,
    instead of launching a server that can only die. The
    server's own output goes into a log file (open_server_log),
    never the console and never /dev/null — its last words are
    what diagnose a startup exit, and the log is kept after a
    failed start so the owner can send it."""
    model_problem = check_model_file(model_path)
    if model_problem is not None:
        return {"ok": False,
                "error": model_problem + " No text was generated."}
    if lora is not None:
        # A LoRA adapter beside the base model (the adapter
        # export in tools/ml_export.py): a missing adapter
        # file fails fast with plain words, the same way a
        # missing brain file does — the server is never
        # launched to die on it. The decide slot activates
        # through a merged GGUF instead, so this path is
        # for callers that load an adapter at runtime.
        try:
            lora_exists = Path(lora).is_file()
        except Exception:
            lora_exists = False
        if not lora_exists:
            return {"ok": False,
                    "error": ("The LoRA adapter file is missing: "
                              "%s. Wren cannot load an adapter "
                              "that is not there. No text was "
                              "generated." % lora)}
    if mmproj is not None:
        # The vision projector is loaded by the server too, so
        # a damaged one fails the same way a damaged brain
        # does — check its fingerprint before launching, when
        # it is on disk and pinned. A missing mmproj is left
        # to the existing flow (the route already warns about
        # it, and the server says so plainly).
        try:
            mmproj_exists = Path(mmproj).is_file()
        except Exception:
            mmproj_exists = False
        if mmproj_exists:
            hash_ok, hash_problem = verify_model_hash(mmproj)
            if not hash_ok:
                link = KNOWN_MODEL_URLS.get(Path(mmproj).name, "")
                msg = ("The vision file (mmproj) does not match "
                       "the official file — %s. It may be a bad "
                       "or unfinished download, even though its "
                       "size and header look right." % hash_problem)
                if link:
                    msg += (" Download it again from %s (it goes "
                            "in the models/ folder), then try again."
                            % link)
                else:
                    msg += (" Download the vision file again, then "
                            "try again.")
                return {"ok": False,
                        "error": msg + " No text was generated."}
    # A size that looks off is a warning, never a refusal (see
    # check_model_file): it travels with the start — on the
    # success result, and appended to the failure below — so
    # the owner still sees it. The RAM fit warning travels the
    # same way (V33): a warning only, never a refusal.
    size_warning = model_file_size_warning(model_path)
    fit_warning = ram_fit_warning(model_path, context)
    warning = " ".join(w for w in (size_warning, fit_warning)
                       if w) or None
    # Orphans first (V32): a server left running by a crashed
    # run holds RAM and the model file's lock on Windows, and
    # the next start would just add a second server beside it.
    # Once per process, before the first launch.
    _orphan_scan_once()
    device = (device if device in ("cpu", "gpu")
              else model_device(model_path))
    # An explicitly handed-in server (the Vulkan retry, a test)
    # is never swapped for another one below.
    explicit_server = server is not None
    if server is None:
        server = find_server(kind=device)
    device_note = ""
    if not server and device == "gpu":
        server = find_server(kind="cpu")
        device = "cpu"
        device_note = ("the graphics-card runner is not installed, "
                       "so this model runs on the CPU instead.")
    if not server:
        return {"ok": False,
                "error": "No llama-server found (set HELPER_LLAMA_SERVER, "
                         "put it in bin/llama-server (or bin/llama.exe on "
                         "Windows), or run tools/install_runner.sh). "
                         "No text was generated."}
    # Runtime AVX2 refusal (V33): the install-time rule carried
    # into every start — a CPU without AVX2 cannot run this
    # binary at all, so refuse plainly instead of launching a
    # server that can only die with an illegal instruction. An
    # owner who picked llama anyway is not refused again.
    # Checked BEFORE the runner re-validation below, because
    # --version itself would die the same way on such a CPU
    # and read as a broken runner instead.
    server_is_generic = False
    avx2_problem = llama_avx2_refusal()
    if avx2_problem is not None:
        # A CPU without AVX2 cannot run the fast binary at all —
        # but the plain runner runs on any CPU, so when it is
        # installed there is nothing to refuse: go straight to
        # it, no probe, no crash. Only when no plain runner is
        # installed does the old refusal stand (GPT4All is still
        # the runner for such a machine then). CPU-only: a
        # graphics-card start keeps the refusal, and its CPU
        # fallback (below) picks the plain runner.
        generic = find_generic_server() if device == "cpu" else None
        if generic is None:
            return {"ok": False,
                    "error": avx2_problem + " No text was generated."}
        server = generic
        server_is_generic = True
        device_note = ("this computer's processor does not have "
                       "AVX2, so the fast runner cannot start here "
                       "at all — Wren uses the plain runner that "
                       "runs on any CPU instead (slower, but it "
                       "works).")
    # Remembered runner (hardware swap): this chip already
    # proved the fast runner crashes — start on the plain
    # runner straight away, no probe, no crash, fast start.
    # CPU starts only, and only when the server was found
    # here (an explicitly handed-in server is never swapped).
    # The AVX2 override above already switched when the chip
    # has no AVX2 at all; this is the chip that HAS the
    # features on paper but cannot run the fast binary.
    if (device == "cpu" and not explicit_server
            and not server_is_generic):
        try:
            from tools import hardware as _hw
            if _hw.preferred_runner(BASE) == "generic":
                _generic = find_generic_server()
                if (_generic is not None
                        and _runner_version_output(_generic["path"])):
                    server = _generic
                    server_is_generic = True
                    _generic_note = (
                        "this computer's processor cannot run the "
                        "fast runner — Wren uses the plain runner "
                        "that runs on any CPU instead (slower, but "
                        "it works).")
                    device_note = (device_note + " " + _generic_note
                                   if device_note else _generic_note)
        except Exception:
            pass
    # Runner re-validation (V33): a binary carried over from an
    # older version, or swapped by hand, is re-checked with a
    # real --version run before anything is launched. The plain
    # runner has no self/runner.json record (that record is the
    # fast binary's) — prove it with a real --version run
    # instead of revalidating the wrong record.
    if server_is_generic:
        if not _runner_version_output(server["path"]):
            return {"ok": False,
                    "error": ("The plain runner could not even "
                              "print its version — it looks damaged "
                              "or unfinished. Reinstall the runner "
                              "(run the installer again and let it "
                              "download the runner fresh), then try "
                              "again. No text was generated.")}
        runner_problem = None
    else:
        runner_problem = revalidate_runner(server)
    if runner_problem is not None:
        return {"ok": False,
                "error": runner_problem + " No text was generated."}
    try:
        port = port if port is not None else free_port()
    except Exception as e:
        return {"ok": False,
                "error": f"Could not open a local port to run the brain "
                         f"server on ({e}). No text was generated."}
    # One retry, and only when the server EXITED during startup
    # with a failure that might be transient (the observed case
    # is a port that was taken between the check and the bind).
    # An out-of-memory kill (exit -9) is NOT retried: retrying
    # blindly just repeats it, and the failure message already
    # tells the owner to close other programs first, then try
    # again. A cause that will fail the same way every time — a
    # damaged model file, a missing library, a binary this CPU
    # cannot run, a graphics-card refusal — is NOT retried: a
    # second launch only repeats it. A server that stays alive
    # but never answers healthy is NOT retried either: a second
    # wait would not help. The retry runs on a fresh port
    # after a short pause, so a dying server's port cannot
    # collide with the new one — the command is rebuilt per
    # attempt, because the port is part of it. No RAM preflight
    # refusal is made here on purpose: llama-server mmaps the
    # model file (no --no-mmap is passed), so what it needs
    # resident is well under the file size, and refusing on
    # file size + a margin would block starts that work on
    # this machine.
    last_err = None
    # Three attempts, not two: attempt 3 exists only for the
    # chip-crash fallback below (the fast runner dies, the plain
    # runner is tried once). The transient path never reaches
    # it — it breaks at attempt 2, as before.
    for attempt in (1, 2, 3):
        try:
            use_port = (port if attempt == 1 and port is not None
                        else free_port())
        except Exception as e:
            return {"ok": False,
                    "error": f"Could not open a local port to run the "
                             f"brain server on ({e}). "
                             f"No text was generated."}
        try:
            cmd = build_server_command(server, model_path, context,
                                       use_port, mmproj=mmproj,
                                       device=device, lora=lora)
        except Exception as e:
            return {"ok": False,
                    "error": f"Could not build the brain server "
                             f"command for model {model_path} ({e}). "
                             f"No text was generated."}
        log_path, log_file = open_server_log(use_port)
        _write_start_header(log_file, model_path, context, device)
        # Free RAM at start: a kill frees the dead server's
        # memory, so a post-death measurement would overstate
        # what was free when it died — the diagnosis below
        # prefers this snapshot.
        free_at_start = _free_ram_gb()
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=(log_file if log_file is not None
                        else subprocess.DEVNULL),
                stderr=(subprocess.STDOUT if log_file is not None
                        else subprocess.DEVNULL),
                **_popen_kwargs())
        except Exception as e:
            close_server_log({"log_file": log_file,
                              "log_path": log_path})
            # A runner file that was there at lookup and is
            # gone at launch was most likely removed in
            # between — Windows Defender or SmartScreen
            # removing a freshly downloaded, unsigned exe is
            # the usual way that happens. Name the suspect
            # instead of reporting a bare OS error.
            gone = False
            try:
                gone = not Path(server["path"]).exists()
            except Exception:
                gone = False
            if isinstance(e, FileNotFoundError) or gone:
                return {"ok": False,
                        "error": ("The runner file is gone — it "
                                  "was there a moment ago and is "
                                  "not now. Windows Defender or "
                                  "SmartScreen may have removed it: "
                                  "check Windows Security > "
                                  "Protection history, then reinstall "
                                  "the runner. No text was generated.")}
            if isinstance(e, PermissionError) and os.name == "nt":
                # The system refused to start the runner at all —
                # on Windows 11 that is Smart App Control (it
                # blocks unsigned programs) or Defender
                # (quarantine). Name both suspects instead of a
                # bare "Access is denied".
                return {"ok": False,
                        "error": ("Windows would not start the "
                                  "runner at all (access denied). "
                                  "Smart App Control may be blocking "
                                  "it — it refuses unsigned programs, "
                                  "and only llama-server.exe itself "
                                  "is signed. Turn it off in Windows "
                                  "Security > App & browser control > "
                                  "Smart App Control (warning: it "
                                  "cannot be turned back on without "
                                  "reinstalling Windows), or check "
                                  "Windows Security > Protection "
                                  "history for a Defender block, then "
                                  "try again. No text was generated.")}
            return {"ok": False,
                    "error": f"Could not start the brain server for "
                             f"model {model_path} ({e}). "
                             f"No text was generated."}
        err = _wait_until_healthy(proc, use_port, cmd,
                                  log_path=log_path,
                                  model_path=model_path,
                                  free_ram_gb_at_start=free_at_start)
        if not err:
            handle = {"port": use_port, "server": server, "proc": proc,
                      "model": str(model_path), "cmd": cmd,
                      "device": device,
                      "log_path": log_path, "log_file": log_file,
                      "mmproj": (str(mmproj) if mmproj else None)}
            # Job Object (V33): the server dies with Wren even
            # when Wren itself crashes — the handle is kept on
            # the record and closed by stop_server().
            job = _attach_job_object(proc)
            if job is not None:
                handle["job_handle"] = job
            _ACTIVE_SERVERS[use_port] = handle
            return {"ok": True, "handle": handle, "port": use_port,
                    "server": server["path"],
                    "server_mode": server["mode"],
                    "device": device, "device_note": device_note,
                    "warning": warning}
        exit_code = proc.poll()
        _terminate(proc)
        last_err = err
        # The log file is closed (flushed) but KEPT: the failure
        # message names its path when the cause is unknown, so
        # the owner can send it — and it costs a few KB.
        if log_file is not None:
            try:
                log_file.close()
            except Exception:
                pass
        if exit_code is None:
            # Still alive but never healthy: retrying would only
            # spend another 600s on the same outcome.
            break
        log_tail = read_server_log_tail(log_path)
        if (is_chip_crash(exit_code, log_tail)
                and not server_is_generic):
            # Chip-crash fallback (hardware swap): the fast
            # runner died on an instruction this chip cannot
            # run. Try the plain runner once — it runs on any
            # CPU, so the model still answers instead of failing
            # outright. Only a chip-crash reaches here: any
            # other exit (a damaged file, no memory, a busy
            # port) fails the same way on the plain runner, so
            # it keeps the existing fast failure below. The
            # plain runner must prove it can run first (a real
            # --version run — a broken plain runner is not a
            # fallback, it is a second failure). The choice is
            # remembered for this chip, and on Windows the
            # chip DLLs are hidden so the loader falls to x64.
            generic = find_generic_server()
            if (generic is not None
                    and _runner_version_output(generic["path"])):
                try:
                    from tools import hardware as _hw
                    _hw.sync_cpu_dlls(BASE, "generic")
                    _fp = _hw.fingerprint(BASE)
                    _hw.note_runner_choice(
                        BASE, _fp, "generic", "chip-crash fallback")
                except Exception:
                    pass
                server = generic
                server_is_generic = True
                device_note = (
                    "the fast runner crashed because this "
                    "computer's processor cannot run it, so Wren "
                    "uses the plain runner that runs on any CPU "
                    "instead (slower, but it works).")
                continue
        if not _startup_failure_is_transient(
                exit_code, log_tail):
            # A cause that will fail the same way every time.
            break
        if attempt == 2:
            last_err = (err + " Retried once; the server exited "
                        "during startup both times.")
            break
        time.sleep(5)
    if warning and last_err:
        last_err = last_err + " " + warning
    if device == "gpu":
        # The graphics-card runner is installed but could not
        # start (the discrete card powered off on a laptop, the
        # driver missing, the CUDA build refusing the card —
        # including a future card the CUDA build has no kernel
        # for). First the other graphics-card runner, when a
        # different one is on disk: the Vulkan spare in
        # bin/gpu-vulkan/. The spare's path must differ from
        # the binary that just failed, or the same binary
        # would be retried — a Vulkan primary that failed
        # goes straight to the CPU below. Then the CPU binary
        # once, so the model still answers instead of failing
        # outright. The note says which binary actually ran it.
        # The Vulkan retry is a fresh start_server call, and
        # it carries its own CPU fallback inside — if it
        # answers on the CPU, the note names both failures.
        alt = None
        try:
            alt = find_server(kind="gpu", backend="vulkan")
        except Exception:
            alt = None
        failed_path = (server or {}).get("path") \
            if isinstance(server, dict) else None
        if alt is not None and alt.get("path") != failed_path:
            retry = start_server(model_path, context, mmproj=mmproj,
                                 device="gpu", server=alt)
            if retry.get("ok"):
                if retry.get("device") == "gpu":
                    retry["device_note"] = (
                        "the graphics-card runner could not start "
                        "(%s), so this model runs on the Vulkan "
                        "runner instead." % (last_err or
                                            "it exited during startup"))
                else:
                    retry["device_note"] = (
                        "the graphics-card runner could not start "
                        "(%s), and the Vulkan runner could not "
                        "start either, so this model runs on the "
                        "CPU instead." % (last_err or
                                         "it exited during startup"))
                return retry
            return {"ok": False,
                    "error": (last_err + " The Vulkan fallback also "
                              "failed: " + str(retry.get("error", ""))
                              + " No text was generated.")}
        if find_server(kind="cpu") is not None:
            note = ("the graphics-card runner could not start "
                    "(%s), so this model runs on the CPU "
                    "instead." % (last_err or
                                 "it exited during startup"))
            retry = start_server(model_path, context, mmproj=mmproj,
                                 device="cpu")
            if retry.get("ok"):
                retry["device_note"] = note
                return retry
            return {"ok": False,
                    "error": (last_err + " The CPU fallback also "
                              "failed: " + str(retry.get("error", ""))
                              + " No text was generated.")}
    return {"ok": False,
            "error": last_err + " No text was generated."}


def server_for(model_path, context, mmproj=None):
    """The running server for a model, or start one and hold it.

    Returns {"ok": True, "handle": ..., "port": ..., "already": bool,
    "server": ..., "server_mode": ...} or {"ok": False, "error": ...}.
    A server already running for exactly this model file (and
    the same mmproj — a vision server and a text server for the
    same file are different servers) is returned as-is
    (already=True) — it is NOT restarted, so a model loaded at
    startup stays loaded across generations.
    The caller does NOT stop the returned server: it belongs to
    the held set (startup load, or the multi-model path) and is
    stopped only when the model is unloaded or the app closes.
    A different model on the same port is impossible: ports are
    keys of _ACTIVE_SERVERS, one model per port.
    A held server whose process has DIED (the laptop slept or
    hibernated, the server was killed, it crashed) is NOT
    returned: the stale record is dropped and a fresh server
    is started instead, so a turn after waking up answers
    instead of failing against a dead port. A handle with no
    process object (a test double) counts as alive."""
    try:
        wanted = str(model_path)
        wanted_mmproj = str(mmproj) if mmproj else None
        for port, handle in sorted(_ACTIVE_SERVERS.items()):
            if (handle.get("model") == wanted
                    and handle.get("mmproj") == wanted_mmproj):
                proc = handle.get("proc")
                dead = False
                if proc is not None:
                    try:
                        dead = proc.poll() is not None
                    except Exception:
                        dead = False
                if dead:
                    _ACTIVE_SERVERS.pop(port, None)
                    continue
                server = handle.get("server") or {}
                return {"ok": True, "handle": handle, "port": port,
                        "already": True,
                        "server": (server.get("path")
                                   if isinstance(server, dict)
                                   else server),
                        "server_mode": (server.get("mode", "")
                                        if isinstance(server, dict)
                                        else ""),
                        "device": handle.get("device") or "cpu",
                        "device_note": ""}
        started = start_server(model_path, context, mmproj=mmproj)
        if not started["ok"]:
            return {"ok": False, "error": started["error"]}
        started["already"] = False
        return started
    except Exception as e:
        return {"ok": False,
                "error": ("That model could not be started (%s). "
                          "No text was generated."
                          % e.__class__.__name__)}


def stop_server(handle):
    """Stop a server started by start_server(). Accepts the
    handle dict, or a bare port number. Safe to call with None
    or with a handle whose server already exited — it just
    makes sure nothing is left running and the record is gone."""
    if handle is None:
        return
    port = handle.get("port") if isinstance(handle, dict) else handle
    entry = _ACTIVE_SERVERS.pop(port, None)
    proc = None
    if entry is not None:
        proc = entry.get("proc")
    elif isinstance(handle, dict):
        proc = handle.get("proc")
    _terminate(proc)
    # The Job Object handle goes after the terminate: closing
    # it kills a server that survived the terminate (V33).
    _close_job_handle(entry if entry is not None else handle)
    # The server's log file goes with it: a clean stop needs no
    # evidence. (A failed start keeps its log — start_server
    # never hands a failed handle here.)
    close_server_log(entry if entry is not None else handle)


_ORPHAN_SCAN_DONE = False
_ORPHANS_STOPPED = 0


def stop_all_servers():
    """Stop every server this process holds. Safe to call twice,
    with none running, or at interpreter exit (atexit) — it just
    makes sure nothing is left running. Never raises."""
    try:
        for port in sorted(list(_ACTIVE_SERVERS)):
            try:
                stop_server(port)
            except Exception:
                pass
    except Exception:
        pass


def _live_pids():
    """The set of PIDs alive right now, or None when it cannot
    be listed. Never raises."""
    try:
        if os.name == "nt":
            r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                               capture_output=True, timeout=15)
            if getattr(r, "returncode", 1) != 0:
                return None
            pids = set()
            for line in r.stdout.decode("utf-8", "replace").splitlines():
                parts = [p.strip().strip('"')
                         for p in line.split('","')]
                if len(parts) >= 2 and parts[1].isdigit():
                    pids.add(int(parts[1]))
            return pids
        r = subprocess.run(["ps", "-eo", "pid="],
                           capture_output=True, timeout=15)
        if getattr(r, "returncode", 1) != 0:
            return None
        return {int(x) for x in
                r.stdout.decode("utf-8", "replace").split()
                if x.strip().isdigit()}
    except Exception:
        return None


def _orphan_server_pids():
    """PIDs of llama-server/llama processes whose parent is
    dead — leftovers from a run that crashed or was killed.
    A server whose parent is still alive belongs to a running
    Wren (maybe another copy) and is left alone, and so are
    this process's own live servers. [] on any failure. Never
    raises."""
    try:
        own = set()
        for h in _ACTIVE_SERVERS.values():
            proc = h.get("proc")
            if proc is not None:
                try:
                    own.add(proc.pid)
                except Exception:
                    pass
        live = _live_pids()
        if live is None:
            return []
        pairs = []
        if os.name == "nt":
            # wmic first (fast); PowerShell when wmic is gone
            # (it was removed from newer Windows 11 builds).
            got = False
            try:
                r = subprocess.run(
                    ["wmic", "process", "where",
                     "name='llama-server.exe' or name='llama.exe'",
                     "get", "ProcessId,ParentProcessId",
                     "/FORMAT:CSV"],
                    capture_output=True, timeout=15)
                if getattr(r, "returncode", 1) == 0:
                    got = True
                    for line in r.stdout.decode(
                            "utf-8", "replace").splitlines():
                        parts = [p.strip()
                                 for p in line.split(",")]
                        # CSV: Node,ParentProcessId,ProcessId
                        if len(parts) >= 3 and parts[2].isdigit():
                            ppid = (int(parts[1])
                                    if parts[1].isdigit() else None)
                            pairs.append((int(parts[2]), ppid))
            except Exception:
                got = False
            if not got:
                try:
                    r = subprocess.run(
                        ["powershell", "-NoProfile", "-Command",
                         "Get-CimInstance Win32_Process | "
                         "Where-Object { $_.Name -eq "
                         "'llama-server.exe' -or $_.Name -eq "
                         "'llama.exe' } | ForEach-Object { "
                         "\"$($_.ProcessId),$($_.ParentProcessId)\" }"],
                        capture_output=True, timeout=20)
                    if getattr(r, "returncode", 1) == 0:
                        for line in r.stdout.decode(
                                "utf-8", "replace").splitlines():
                            parts = [p.strip()
                                     for p in line.split(",")]
                            if len(parts) >= 2 and parts[0].isdigit():
                                ppid = (int(parts[1])
                                        if parts[1].isdigit() else None)
                                pairs.append((int(parts[0]), ppid))
                except Exception:
                    pairs = []
        else:
            r = subprocess.run(["ps", "-eo", "pid,ppid,comm"],
                               capture_output=True, timeout=15)
            if getattr(r, "returncode", 1) != 0:
                return []
            for line in r.stdout.decode(
                    "utf-8", "replace").splitlines()[1:]:
                parts = line.split()
                if len(parts) < 3:
                    continue
                if not (parts[0].isdigit() and parts[1].isdigit()):
                    continue
                if parts[2] not in ("llama-server", "llama"):
                    continue
                pairs.append((int(parts[0]), int(parts[1])))
        found = []
        for pid, ppid in pairs:
            if pid in own:
                continue
            if ppid is None or ppid == 1 or ppid not in live:
                found.append(pid)
        return found
    except Exception:
        return []


def cleanup_orphan_servers():
    """Stop llama-server processes left behind by a crashed
    run. Returns how many were stopped. Only processes whose
    parent is dead are stopped — a server belonging to a
    running Wren is left alone. Never raises."""
    global _ORPHANS_STOPPED
    stopped = 0
    try:
        for pid in _orphan_server_pids():
            try:
                if os.name == "nt":
                    r = subprocess.run(
                        ["taskkill", "/F", "/PID", str(pid)],
                        capture_output=True, timeout=15)
                    if getattr(r, "returncode", 1) == 0:
                        stopped += 1
                else:
                    os.kill(pid, 15)
                    stopped += 1
            except Exception:
                continue
    except Exception:
        pass
    _ORPHANS_STOPPED = stopped
    return stopped


def orphan_cleanup_report():
    """How many orphan servers the startup scan stopped (0 when
    it never ran). Never raises."""
    try:
        return int(_ORPHANS_STOPPED)
    except Exception:
        return 0


def _orphan_scan_once():
    """The orphan scan, once per process, before the first
    server start. Never raises."""
    global _ORPHAN_SCAN_DONE
    if _ORPHAN_SCAN_DONE:
        return 0
    _ORPHAN_SCAN_DONE = True
    try:
        return cleanup_orphan_servers()
    except Exception:
        return 0


try:
    import atexit as _atexit
    # The window closing (or the CLI exiting) must not leave
    # servers running behind it: stopping them here is what
    # keeps the next run from finding orphans at all.
    _atexit.register(stop_all_servers)
except Exception:
    pass


def _post_completion(port, prompt, output_reserve, temperature,
                     timeout_s, grammar=None):
    """POST one /completion request to a running server and parse
    the reply. Returns the same ok shape as generate_with_server
    (minus server/port, which the caller adds). Raises on HTTP
    or transport failure — the caller turns that into a plain
    generation error. An empty reply is an error, never a fake
    reply. Raises GenerationStopped when the owner stopped the
    run (the partial reply, if any, is discarded by the caller).
    timeout_s is accepted for compatibility and ignored:
    NO-TIMEOUT RULE — the read waits as long as the brain needs
    (see _read_with_stop). grammar, when given, is a GBNF string
    sent as the request's "grammar" field, constraining the whole
    output to that shape (llama-server /completion). It defaults
    to None — the main talk reply is NEVER grammar-constrained:
    a grammar applies only to the short extraction call that
    asks for it (see tools/note_extract.py)."""
    if _STOP_EVENT.is_set():
        raise GenerationStopped("Generation stopped by the owner.")
    payload_dict = {
        "prompt": prompt,
        "n_predict": output_reserve,
        "temperature": temperature,
        "stop": ["<|im_end|>", "<|im_start|>"],
    }
    if grammar is not None:
        payload_dict["grammar"] = grammar
    payload = json.dumps(payload_dict).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/completion", data=payload,
        headers={"Content-Type": "application/json"})
    started = time.time()
    with urllib.request.urlopen(req, timeout=timeout_s) as r:
        data = json.loads(_read_with_stop(r).decode())
    elapsed = time.time() - started
    text = (data.get("content") or "").strip()
    timings = data.get("timings", {}) or {}
    pred_n = timings.get("predicted_n")
    # The stop signal that actually works on this server build
    # is stop_type: "limit" means n_predict ran out, "eos" /
    # "word" means the model stopped on its own. The older
    # `truncated` flag is NOT trusted on its own — proven live:
    # a capped request returned truncated:false with
    # stop_type:"limit". When the server gives no stop_type,
    # predicted_n reaching n_predict is the fallback signal
    # (see is_cut_off()). Older builds report the same fact
    # as stopped_limit / stopped_eos / stopped_word booleans.
    stop_type = data.get("stop_type")
    if not stop_type:
        if data.get("stopped_limit"):
            stop_type = "limit"
        elif data.get("stopped_eos"):
            stop_type = "eos"
        elif data.get("stopped_word"):
            stop_type = "word"
    truncated = bool(data.get("truncated")) or stop_type == "limit"
    if not text:
        # Empty content, with the stop signal attached: the
        # caller decides what an empty reply means. A
        # continuation that comes back empty with stop_type
        # "eos" is the model stopping at once with nothing to
        # add — the answer was already complete (the cap hit
        # exactly as it finished). An empty first leg is still
        # a plain failure, never a fake reply.
        return {"ok": False,
                "error": "llama-server returned empty content. "
                         "No text was faked in its place.",
                "empty": True,
                "stop_type": stop_type,
                "raw": data}
    return {"ok": True, "text": text, "truncated": truncated,
            "stop_type": stop_type,
            "model_output_tokens": pred_n,
            "elapsed_seconds": round(elapsed, 2),
            "tokens_per_second": (
                round(pred_n / elapsed, 2)
                if pred_n and elapsed > 0 else None),
            "prompt_estimate_tokens": max(1, len(prompt) // 4)}


def _post_completion_stream(port, prompt, output_reserve, temperature,
                            on_delta, timeout_s=None, grammar=None):
    """POST one /completion request with stream:true and call
    on_delta(content) for each text delta as it arrives.
    Returns the same ok shape as _post_completion, with "text"
    the full RAW streamed text (the caller filters it — think
    tags, sentence splitting — before anyone hears it).
    Raises on HTTP or transport failure, and GenerationStopped
    when the owner stopped the run (the partial text is kept
    by the caller, which already holds the deltas). timeout_s
    is accepted for compatibility and ignored: NO-TIMEOUT RULE
    — the read waits as long as the brain needs. The SSE read
    runs in a daemon thread that puts lines on a queue; the
    main thread polls the queue and the stop event, the same
    shape as _read_with_stop — a blocked readline must never
    wedge the turn past an owner stop. The server's SSE lines
    are `data: {"content": "<delta>", "stop": false, ...}` and
    a final line with `"stop": true` carrying stop_type and
    timings; a bare `data: [DONE]` and a plain end of stream
    are also accepted as the end, with the stop signal then
    falling back to predicted_n like _post_completion. A
    failing on_delta never kills the generation — the delta
    is dropped, and the caller still holds the rest."""
    if _STOP_EVENT.is_set():
        raise GenerationStopped("Generation stopped by the owner.")
    payload_dict = {
        "prompt": prompt,
        "n_predict": output_reserve,
        "temperature": temperature,
        "stop": ["<|im_end|>", "<|im_start|>"],
        "stream": True,
    }
    if grammar is not None:
        payload_dict["grammar"] = grammar
    payload = json.dumps(payload_dict).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/completion", data=payload,
        headers={"Content-Type": "application/json"})
    started = time.time()
    resp = urllib.request.urlopen(req, timeout=timeout_s)
    line_q = queue.Queue()

    def _read_lines():
        try:
            while True:
                line = resp.readline()
                if not line:
                    break
                line_q.put(line)
        except Exception as exc:
            line_q.put(("__error__", exc))
        finally:
            line_q.put(("__eof__", None))

    reader = threading.Thread(target=_read_lines, daemon=True)
    reader.start()
    raw_text = ""
    stop_type = None
    truncated = False
    pred_n = None
    last_data = {}
    try:
        while True:
            if _STOP_EVENT.is_set():
                raise GenerationStopped(
                    "Generation stopped by the owner.")
            try:
                item = line_q.get(timeout=0.25)
            except queue.Empty:
                continue
            if isinstance(item, tuple):
                kind, val = item
                if kind == "__eof__":
                    break
                raise val
            line = item.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data_text = line[5:].strip()
            if data_text == "[DONE]":
                break
            try:
                data = json.loads(data_text)
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            last_data = data
            delta = data.get("content") or ""
            if delta:
                raw_text += delta
                try:
                    on_delta(delta)
                except Exception:
                    pass
            if data.get("stop"):
                # Final SSE line: carries the stop signal and
                # timings, the same fields _post_completion
                # reads from the finished reply.
                stop_type = data.get("stop_type")
                if not stop_type:
                    if data.get("stopped_limit"):
                        stop_type = "limit"
                    elif data.get("stopped_eos"):
                        stop_type = "eos"
                    elif data.get("stopped_word"):
                        stop_type = "word"
                truncated = bool(data.get("truncated")) \
                    or stop_type == "limit"
                timings = data.get("timings", {}) or {}
                pred_n = timings.get("predicted_n")
                break
    finally:
        try:
            resp.close()
        except Exception:
            pass
    elapsed = time.time() - started
    if not (raw_text or "").strip():
        return {"ok": False,
                "error": "llama-server returned empty content. "
                         "No text was faked in its place.",
                "empty": True,
                "stop_type": stop_type,
                "raw": last_data}
    return {"ok": True, "text": raw_text, "truncated": truncated,
            "stop_type": stop_type,
            "model_output_tokens": pred_n,
            "elapsed_seconds": round(elapsed, 2),
            "tokens_per_second": (
                round(pred_n / elapsed, 2)
                if pred_n and elapsed > 0 else None),
            "prompt_estimate_tokens": max(1, len(prompt) // 4)}


def generate_on_server_stream(handle, user_text, context, output_reserve,
                              timeout_s=300, temperature=0.7,
                              max_continuations=None, system_prompt=None,
                              grammar=None, on_progress=None,
                              on_sentence=None, job_id=None):
    """One talk turn on a server already running, streamed:
    sentences reach the caller through on_sentence(sentence,
    job_id) as soon as each one is complete, instead of the
    whole reply arriving at the end. The same first-chunk +
    continuation-legs loop as generate_on_server, with the
    same merged text, leg sizes, ran-out note, and DONE
    handling — the only difference is WHEN the words leave:
    a sentence is handed over the moment it ends, while the
    brain is still generating the next one. A reasoning
    model's <think> markup is stripped by a split-tag-safe
    filter before it can reach a sentence (see
    tools/stream_reply.py), a sentence is never spoken half
    finished, and a trailing fragment from a reply that ran
    out of room is never spoken. on_sentence, when given, is
    called once per complete sentence, in order, with the
    job_id the caller gave; a failing callback is ignored.
    Returns the same ok/error shape as generate_on_server,
    plus "streamed": True, "sentences_spoken" (how many
    sentences were handed over), and "think_only" (True when
    the brain's whole reply was private thinking — nothing
    was said, and the error says so plainly instead of
    faking a reply). A stop mid-stream keeps the sentences
    already spoken: the error return carries the merged text
    so far and "stopped": True, so the caller can record
    what was actually said."""
    if max_continuations is None:
        max_continuations = continuations_for_reserve(output_reserve)
    if not isinstance(handle, dict) or "port" not in handle:
        return {"ok": False,
                "error": "No running brain server was given to "
                         "generate on. No text was generated."}
    # The streaming pipeline state, created before the
    # generation try so a stop mid-stream can still report
    # what was already said.
    from tools import stream_reply as _sr
    think = _sr.ThinkFilter()
    buf = _sr.SentenceBuffer()
    merged = ""
    sentences_spoken = 0
    with _lock_for(("llama", handle["port"])):
        clear_stop()
        try:
            prompt = build_prompt(system_prompt or SYSTEM_PROMPT,
                                  user_text)
            budget_error = _prompt_budget_check(prompt, context, output_reserve)
            if budget_error:
                return {"ok": False, "error": budget_error}
            user_text, verify_method, real_tokens = \
                _shed_to_real_budget(
                    user_text, context, output_reserve,
                    handle["port"],
                    system_prompt or SYSTEM_PROMPT)
            if user_text is None:
                return {"ok": False,
                        "error": ("Prompt too long for this tier: "
                                  "measured %s tokens with the real "
                                  "tokeniser, prompt budget is %s. "
                                  "Shorten the prompt; the output "
                                  "reserve (%s) is never cut."
                                  % (real_tokens,
                                     context - output_reserve,
                                     output_reserve))}
            prompt = build_prompt(system_prompt or SYSTEM_PROMPT,
                                  user_text)

            def _emit(sentences):
                nonlocal sentences_spoken
                if on_sentence is None:
                    return
                for sentence in sentences or []:
                    if not (sentence or "").strip():
                        continue
                    sentences_spoken += 1
                    try:
                        on_sentence(sentence, job_id)
                    except Exception:
                        pass

            def _append_text(text):
                """Append one piece of filtered text to the merged
                reply and feed it to the sentence buffer, so the
                merged text and the spoken sentences always
                agree. Appends directly — a generation's own
                tokens carry their spacing (a continuation may
                complete a word cut mid-way). Returns the
                sentences that became ready."""
                nonlocal merged
                if not text:
                    return []
                merged = merged + text
                return buf.feed(text)

            def _run_leg(leg_prompt, is_first):
                """Stream one leg. Returns the leg's result
                dict (the _post_completion_stream shape), with
                "leg_done" True when the leg was a DONE
                sentinel — the model saying the answer was
                already complete. Sentences are handed to
                on_sentence as they complete."""
                seam = None if is_first else _sr.ContinuationSeam()
                opening_pending = seam is not None

                def _deliver(text):
                    nonlocal opening_pending
                    if not text:
                        return
                    if opening_pending:
                        # The leg's opening words: drop a
                        # repeat of what was already said
                        # (at most 12 words) before anyone
                        # hears them. When words were dropped
                        # the trim also stripped the leading
                        # space, so re-join with the usual
                        # space rule; when nothing was dropped
                        # the model's own tokens carry their
                        # spacing — a continuation may complete
                        # a word cut mid-way ("thr" + "ee"),
                        # so append directly.
                        opening_pending = False
                        trimmed = trim_chunk_overlap(merged, text)
                        if not trimmed:
                            return
                        if trimmed != text:
                            joined = join_reply_chunks(merged, trimmed)
                            _emit(_append_text(joined[len(merged):]))
                        else:
                            _emit(_append_text(text))
                        return
                    _emit(_append_text(text))

                def _on_delta(delta):
                    filtered = think.feed(delta)
                    if not filtered:
                        return
                    if seam is None:
                        _deliver(filtered)
                        return
                    released = seam.feed(filtered)
                    if released:
                        _deliver(released)

                post_kwargs = {}
                if grammar is not None:
                    post_kwargs["grammar"] = grammar
                result = _post_completion_stream(
                    handle["port"], leg_prompt, output_reserve,
                    temperature, _on_delta, None, **post_kwargs)
                if seam is not None:
                    if seam.is_done:
                        return dict(result, leg_done=True)
                    released = seam.finish()
                    if released:
                        _deliver(released)
                    if seam.is_done:
                        return dict(result, leg_done=True)
                return result

            # NO-TIMEOUT RULE: generation waits as long as the
            # brain needs — no timeout is passed to the POST
            # (timeout=None), whatever timeout_s the caller
            # gave. timeout_s is kept as a parameter only so
            # old callers still work; it no longer bounds
            # anything.
            try:
                first = _run_leg(prompt, True)
            except GenerationStopped:
                raise
            except Exception as e:
                cmd = " ".join(handle.get("cmd") or [])
                return {"ok": False,
                        "error": f"Generation failed: {type(e).__name__}: {e}. "
                                 + (f"Server command was: {cmd}" if cmd else
                                    f"Server was on port {handle['port']}.")}
            if not first["ok"]:
                return first
            last = first
            leg_sizes = [len(merged)]
            total_tokens = first.get("model_output_tokens") or 0
            total_elapsed = first.get("elapsed_seconds") or 0
            continuations = 0
            ran_out = False
            ran_out_reason = None
            context_compressed = False
            compressions_used = 0
            _report_progress(on_progress, 1, merged, total_tokens,
                             total_elapsed)
            while is_cut_off(merged, last.get("truncated"),
                             last.get("stop_type"),
                             last.get("model_output_tokens"),
                             output_reserve):
                if continuations >= max_continuations:
                    ran_out = True
                    ran_out_reason = (
                        "leg cap reached (%d continuations)"
                        % max_continuations)
                    break
                cont_prompt, cont_err = _continuation_prompt(
                    user_text, merged, context, output_reserve)
                if cont_err:
                    # The context filled mid-reply: the
                    # continuation prompt does not fit. Fold
                    # the oldest turns into a summary to free
                    # room, then continue where it stopped via
                    # the same loop — instead of giving up with
                    # the answer half said. One recovery per
                    # failure: the compressor folds as much as
                    # it can in one pass, so a second failure
                    # means there is nothing left to fold, and
                    # the loop stops honestly. (V40.10
                    # compress-instead-of-drop — the same hook
                    # as the non-streamed path.)
                    compressed = _compress_for_continuation(
                        user_text, context, output_reserve)
                    if compressed is not None and \
                            compressed != user_text:
                        user_text = compressed
                        context_compressed = True
                        compressions_used += 1
                        cont_prompt, cont_err = _continuation_prompt(
                            user_text, merged, context, output_reserve)
                    if cont_err:
                        ran_out = True
                        ran_out_reason = cont_err
                        break
                before = len(merged)
                try:
                    nxt = _run_leg(cont_prompt, False)
                except GenerationStopped:
                    raise
                except Exception as e:
                    # The continuation request itself failed:
                    # keep what was already said and say the
                    # rest could not be fetched, instead of
                    # failing the whole turn.
                    ran_out = True
                    ran_out_reason = (
                        "continuation request failed (%s)" % e)
                    break
                if not nxt["ok"]:
                    # An empty continuation with stop_type
                    # "eos" is the model stopping at once with
                    # nothing to add — the answer was already
                    # complete. Any other failure still stops
                    # the loop honestly as ran-out.
                    if nxt.get("empty") and \
                            nxt.get("stop_type") == "eos":
                        break
                    ran_out = True
                    ran_out_reason = (
                        "continuation failed: %s"
                        % nxt.get("error", "unknown error"))
                    break
                continuations += 1
                added = len(merged) - before
                if nxt.get("leg_done"):
                    leg_sizes.append(0)
                    break
                if added <= 0:
                    leg_sizes.append(0)
                    break
                leg_sizes.append(added)
                total_tokens += nxt.get("model_output_tokens") or 0
                total_elapsed += nxt.get("elapsed_seconds") or 0
                last = nxt
                _report_progress(on_progress, continuations + 1, merged,
                                 total_tokens, total_elapsed)
            # A reply that was all private thinking: nothing
            # was said, and the error says so plainly instead
            # of faking a reply. (An empty first leg already
            # returned above; this is a reply the model DID
            # generate, all of it inside <think>.)
            if not (merged or "").strip():
                return {"ok": False,
                        "error": ("The brain's reply was all private "
                                  "thinking — nothing was said, and no "
                                  "reply was faked in its place."),
                        "think_only": True,
                        "streamed": True,
                        "sentences_spoken": sentences_spoken,
                        "continuations_used": continuations,
                        "leg_sizes": leg_sizes,
                        "ran_out_of_room": bool(ran_out),
                        "ran_out_reason": ran_out_reason,
                        "server": handle["server"]["path"],
                        "server_mode": handle["server"]["mode"],
                        "port": handle["port"]}
            # The reply is complete (or ran out): flush the
            # sentence buffer. A complete reply speaks its
            # trailing remainder whole; a ran-out reply drops
            # the half sentence and says so plainly, the note
            # spoken as a complete sentence of its own.
            think.finish()
            if ran_out:
                buf.flush(False)
                merged = merged + RAN_OUT_NOTE
                _emit([RAN_OUT_NOTE.strip()])
            else:
                _emit(buf.flush(True))
            # The merged text is the record: strip it, like the
            # non-streamed path strips its text — a stripped
            # think block leaves blank lines behind it, and the
            # record should read like the reply that was spoken.
            merged = merged.strip()
            _server = handle.get("server") or {}
            out = {"ok": True, "text": merged,
                   "truncated": bool(ran_out),
                   "stop_type": last.get("stop_type"),
                   "model_output_tokens": total_tokens,
                   "elapsed_seconds": round(total_elapsed, 2),
                   "tokens_per_second": (
                       round(total_tokens / total_elapsed, 2)
                       if total_tokens and total_elapsed > 0 else None),
                   "prompt_estimate_tokens": max(1, len(prompt) // 4),
                   "prompt_tokens": (
                       real_tokens if real_tokens is not None
                       else max(1, len(prompt) // 4)),
                   "prompt_tokens_method": verify_method,
                   "continuations_used": continuations,
                   "leg_sizes": leg_sizes,
                   "ran_out_of_room": bool(ran_out),
                   "ran_out_reason": ran_out_reason,
                   "context_compressed": context_compressed,
                   "compressions_used": compressions_used,
                   "server": _server.get("path"),
                   "server_mode": _server.get("mode"),
                   "port": handle["port"],
                   "streamed": True,
                   "sentences_spoken": sentences_spoken,
                   "think_only": False}
            return out
        except GenerationStopped:
            return {"ok": False,
                    "error": "Generation stopped by the owner.",
                    "stopped": True,
                    "text": merged.strip(),
                    "sentences_spoken": sentences_spoken,
                    "streamed": True}


def _report_progress(on_progress, parts, text, total_tokens,
                     total_elapsed):
    """One progress note to the caller's callback, if it gave one.
    A failing callback never kills the generation — progress is
    a courtesy, not part of the answer."""
    if on_progress is None:
        return
    try:
        on_progress({"parts": parts,
                     "words": len((text or "").split()),
                     "tokens": total_tokens,
                     "elapsed_seconds": round(total_elapsed, 2)})
    except Exception:
        pass


def generate_on_server(handle, user_text, context, output_reserve,
                       timeout_s=300, temperature=0.7,
                       max_continuations=None, system_prompt=None,
                       grammar=None, on_progress=None):
    """One talk turn on a server already running (see
    start_server()): the first chunk, plus continuation chunks
    while the reply is cut off — the "think again, post the
    rest" loop. The server stays running afterwards — the
    caller owns its lifetime. Returns the same ok/error shape
    as generate_with_server, with the MERGED text: the whole
    finished answer, never just the first chunk. Extra fields:
    "continuations_used" (how many extra chunks ran),
    "leg_sizes" (chars added by each leg, in order — first
    chunk, then one entry per continuation pass; a pass that
    added nothing records 0, so the list always has
    continuations_used + 1 entries),
    "ran_out_of_room" (True when the cap still left the answer
    unfinished — the merged text then says so plainly), and
    "truncated" (True only in that ran-out case). A handle
    that is not a running server is an error, never a silent
    start of a new one. max_continuations=0 is a strict
    single shot; None (the default) scales the cap by the
    tier's output reserve — small brains get more, smaller
    legs (see continuations_for_reserve). A continuation
    request that fails does not lose what was already said:
    the merged text so far is returned with the ran-out note.
    The routing here never changes which model runs — the
    chains stay on the free models only (see tools/brain.py);
    continuation only finishes the same model's own answer.
    system_prompt, when given, replaces the helper's own
    system prompt for this call (the note-extraction call
    uses its own); grammar, when given, constrains ONLY the
    first chunk (continuations are free text) — and the main
    talk path never passes one, so the main reply is always
    unconstrained. on_progress, when given, is called after
    each chunk lands with {"parts", "words", "tokens",
    "elapsed_seconds"} — a long answer that runs many legs
    reports as it goes instead of silence until the end
    (Finding 7: a 44-minute answer once showed nothing at
    all). It never changes the answer, and a failing callback
    is ignored."""
    if max_continuations is None:
        max_continuations = continuations_for_reserve(output_reserve)
    if not isinstance(handle, dict) or "port" not in handle:
        return {"ok": False,
                "error": "No running brain server was given to "
                         "generate on. No text was generated."}
    # One generation at a time PER SERVER: the lock is for
    # this server's slot (see _lock_for), so a generation on
    # a different server runs at the same time, while a second
    # generation on this server waits — a llama-server has
    # one slot, and a second request to it would fail.
    with _lock_for(("llama", handle["port"])):
        clear_stop()
        try:
            prompt = build_prompt(system_prompt or SYSTEM_PROMPT,
                                  user_text)
            budget_error = _prompt_budget_check(prompt, context, output_reserve)
            if budget_error:
                return {"ok": False, "error": budget_error}
            # Real-tokeniser verification (research note #34,
            # fixer #1 — the Defect D closer): the chars/4
            # guard above can undercount dense text by ~40%,
            # so the FINAL prompt is verified against the
            # server's own tokeniser before sending, and one
            # more context block sheds if it is over. The
            # verifier has the last word. When the server
            # cannot be asked (a fake handle in tests, a
            # dead server), the estimate stands and the
            # method says so — a turn is never blocked by
            # the measuring itself.
            user_text, verify_method, real_tokens = \
                _shed_to_real_budget(
                    user_text, context, output_reserve,
                    handle["port"],
                    system_prompt or SYSTEM_PROMPT)
            if user_text is None:
                return {"ok": False,
                        "error": ("Prompt too long for this tier: "
                                  "measured %s tokens with the real "
                                  "tokeniser, prompt budget is %s. "
                                  "Shorten the prompt; the output "
                                  "reserve (%s) is never cut."
                                  % (real_tokens,
                                     context - output_reserve,
                                     output_reserve))}
            prompt = build_prompt(system_prompt or SYSTEM_PROMPT,
                                  user_text)
            # NO-TIMEOUT RULE: generation waits as long as the brain
            # needs — no timeout is passed to the POST (timeout=None),
            # whatever timeout_s the caller gave. timeout_s is kept
            # as a parameter only so old callers still work; it no
            # longer bounds anything.
            try:
                # grammar is passed only when given: the plain
                # call stays byte-identical to before (existing
                # callers and test fakes take five arguments).
                post_kwargs = {}
                if grammar is not None:
                    post_kwargs["grammar"] = grammar
                first = _post_completion(handle["port"], prompt, output_reserve,
                                         temperature, None,
                                         **post_kwargs)
            except GenerationStopped:
                raise
            except Exception as e:
                cmd = " ".join(handle.get("cmd") or [])
                return {"ok": False,
                        "error": f"Generation failed: {type(e).__name__}: {e}. "
                                 + (f"Server command was: {cmd}" if cmd else
                                    f"Server was on port {handle['port']}.")}
            if not first["ok"]:
                return first
            text = first["text"]
            # Leg sizes (research note #34, fixer #6): the chars
            # added by each generation leg, in order — the first
            # chunk, then one entry per continuation pass. A
            # pass that added nothing (a DONE sentinel, or a
            # chunk that was all overlap) records 0, so the list
            # always has continuations_used + 1 entries and the
            # run log can say how the answer was built, not just
            # how many passes it took.
            leg_sizes = [len(text)]
            total_tokens = first.get("model_output_tokens") or 0
            total_elapsed = first.get("elapsed_seconds") or 0
            last = first
            continuations = 0
            ran_out = False
            # Why a multi-part answer stopped early, when it
            # did: the run log (#6) should say more than "it
            # ran out" — the cap, a prompt that would not fit,
            # or a failed continuation request are different
            # facts, and the next fix depends on which one it
            # was.
            ran_out_reason = None
            # V40.10 compress-instead-of-drop: whether the
            # continuation loop had to fold the oldest turns
            # into a summary to free room mid-reply, and how
            # many times — the run log says the reply was
            # continued on compressed context, not on the full
            # past.
            context_compressed = False
            compressions_used = 0
            _report_progress(on_progress, 1, text, total_tokens,
                             total_elapsed)
            while is_cut_off(text, last.get("truncated"), last.get("stop_type"),
                             last.get("model_output_tokens"), output_reserve):
                if continuations >= max_continuations:
                    ran_out = True
                    ran_out_reason = (
                        "leg cap reached (%d continuations)"
                        % max_continuations)
                    break
                cont_prompt, cont_err = _continuation_prompt(
                    user_text, text, context, output_reserve)
                if cont_err:
                    # The context filled mid-reply: the
                    # continuation prompt does not fit. Fold
                    # the oldest turns into a summary to free
                    # room, then continue where it stopped via
                    # the same loop — instead of giving up with
                    # the answer half said. One recovery per
                    # failure: the compressor folds as much as
                    # it can in one pass, so a second failure
                    # means there is nothing left to fold, and
                    # the loop stops honestly.
                    compressed = _compress_for_continuation(
                        user_text, context, output_reserve)
                    if compressed is not None and \
                            compressed != user_text:
                        user_text = compressed
                        context_compressed = True
                        compressions_used += 1
                        cont_prompt, cont_err = _continuation_prompt(
                            user_text, text, context, output_reserve)
                    if cont_err:
                        ran_out = True
                        ran_out_reason = cont_err
                        break
                try:
                    nxt = _post_completion(handle["port"], cont_prompt,
                                           output_reserve, temperature,
                                           None)
                except GenerationStopped:
                    raise
                except Exception as e:
                    # The continuation request itself failed: keep what
                    # was already said and say the rest could not be
                    # fetched, instead of failing the whole turn.
                    ran_out = True
                    ran_out_reason = (
                        "continuation request failed (%s)" % e)
                    break
                if not nxt["ok"]:
                    # An empty continuation with stop_type "eos"
                    # is the model stopping at once with nothing
                    # to add — the answer was already complete
                    # (the cap hit exactly as it finished, and
                    # the model chose to stop rather than say
                    # DONE). End cleanly: the ran-out note would
                    # tell the owner the answer is unfinished
                    # when it is not. Any other failure still
                    # stops the loop honestly as ran-out.
                    if nxt.get("empty") and \
                            nxt.get("stop_type") == "eos":
                        break
                    ran_out = True
                    ran_out_reason = (
                        "continuation failed: %s"
                        % nxt.get("error", "unknown error"))
                    break
                # The continuation pass ran, whatever it said — count it
                # now, so a DONE answer still records the pass that
                # fetched it and the cap counts passes attempted.
                continuations += 1
                chunk = (nxt["text"] or "").strip()
                upper = chunk.upper()
                if upper in ("DONE", "DONE.") or upper.startswith(
                        ("DONE\n", "DONE. ")):
                    leg_sizes.append(0)
                    break
                chunk = trim_chunk_overlap(text, chunk)
                if not chunk:
                    leg_sizes.append(0)
                    break
                text = join_reply_chunks(text, chunk)
                leg_sizes.append(len(chunk))
                total_tokens += nxt.get("model_output_tokens") or 0
                total_elapsed += nxt.get("elapsed_seconds") or 0
                last = nxt
                _report_progress(on_progress, continuations + 1, text,
                                 total_tokens, total_elapsed)
            if ran_out:
                text = text + RAN_OUT_NOTE
            out = {"ok": True, "text": text,
                   "truncated": bool(ran_out),
                   "stop_type": last.get("stop_type"),
                   "model_output_tokens": total_tokens,
                   "elapsed_seconds": round(total_elapsed, 2),
                   "tokens_per_second": (
                       round(total_tokens / total_elapsed, 2)
                       if total_tokens and total_elapsed > 0 else None),
                   "prompt_estimate_tokens": max(1, len(prompt) // 4),
                   "prompt_tokens": (
                       real_tokens if real_tokens is not None
                       else max(1, len(prompt) // 4)),
                   "prompt_tokens_method": verify_method,
                   "continuations_used": continuations,
                   "leg_sizes": leg_sizes,
                   "ran_out_of_room": bool(ran_out),
                   "ran_out_reason": ran_out_reason,
                   "context_compressed": context_compressed,
                   "compressions_used": compressions_used,
                   "server": handle["server"]["path"],
                   "server_mode": handle["server"]["mode"],
                   "port": handle["port"]}
            return out
        except GenerationStopped:
            return {"ok": False,
                    "error": "Generation stopped by the owner.",
                    "stopped": True}


def count_tokens_real(prompt, port, timeout_s=10):
    """Real token count for a prompt from a running
    llama-server's /tokenize endpoint. Returns the count, or
    None when the server cannot be reached or answers
    anything unexpected — the caller falls back to the chars/4
    estimate and says so. Never raises, never guesses a
    count. Measured live 2026-11-11: the endpoint takes
    {"content": prompt} (a "prompt" field returns an empty
    token list — the wrong field looks like a zero-token
    prompt, so the field name matters); dense text (URLs +
    code) counts ~43% MORE than chars/4 (972 chars estimated
    243, real 348), which is exactly the gap that refused
    every 1B memory turn before the trimmer fix (defect D).
    The read goes through _read_with_stop, the same stoppable
    read as _post_completion: a stop during the count ends
    the turn (GenerationStopped propagates — it is NOT
    swallowed into the estimate fallback), and the call never
    holds the generation lock past a stop. That matters: the
    verifier runs inside the lock, before generation, so a
    blocking read here would wedge the whole turn and the
    next one after it."""
    if stop_requested():
        raise GenerationStopped("Generation stopped by the owner.")
    try:
        payload = json.dumps({"content": prompt}).encode()
        req = urllib.request.Request(
            "http://127.0.0.1:%d/tokenize" % port, data=payload,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            data = json.loads(_read_with_stop(r).decode())
        tokens = data.get("tokens")
        if not isinstance(tokens, list):
            return None
        return len(tokens)
    except GenerationStopped:
        raise
    except Exception:
        return None


def _shed_to_real_budget(user_text, context, output_reserve, port,
                        system_prompt=None):
    """Verify the FINAL prompt against the server's real
    tokeniser and shed one context block at a time until it
    fits (research note #34, fixer #1 — the Defect D closer).
    Returns (user_text, method, real_tokens): user_text is the
    text to send (possibly with one or more context lines
    shed), method is "real" when the server counted it or
    "estimate" when the server could not be asked (the chars/4
    guard then stands, as before). Returns (None, method,
    real_tokens) when even the bare request does not fit — the
    caller refuses honestly instead of sending a prompt the
    server would refuse. The trimmer in tools/brain.py keeps
    chars/4 for choosing what to shed; this verifier has the
    last word, on the prompt as built (system prompt + ChatML
    markers included), because the server measures that whole
    prompt. A server that cannot be asked never blocks a turn:
    the estimate is the fallback, labelled as such."""
    system = system_prompt or SYSTEM_PROMPT
    budget = context - output_reserve
    prompt = build_prompt(system, user_text)
    real = count_tokens_real(prompt, port)
    if real is None:
        return user_text, "estimate", None
    if real <= budget:
        return user_text, "real", real
    if "\n\n" not in user_text:
        return None, "real", real
    head, tail = user_text.rsplit("\n\n", 1)
    lines = head.split("\n")
    while lines:
        lines.pop()
        candidate = ("\n".join(lines) + "\n\n" + tail) if lines else tail
        prompt = build_prompt(system, candidate)
        real = count_tokens_real(prompt, port)
        if real is None:
            return candidate, "estimate", None
        if real <= budget:
            return candidate, "real", real
    return None, "real", real


def _prompt_budget_check(prompt, context, output_reserve):
    """Rough token estimate (chars/4) as a guard only, never as a
    claimed token count. Returns an error string, or None."""
    est_tokens = max(1, len(prompt) // 4)
    if est_tokens > context - output_reserve:
        return (f"Prompt too long for this tier: estimated "
                f"~{est_tokens} tokens, prompt budget is "
                f"{context - output_reserve}. Shorten the prompt; "
                f"the output reserve ({output_reserve}) is never cut.")
    return None


def generate_with_server(model_path, user_text, context, output_reserve,
                         timeout_s=300, temperature=0.7,
                         max_continuations=None, system_prompt=None,
                         grammar=None, on_progress=None):
    """Run one generation through a local llama-server.

    Returns {"ok": True, "text": ..., "truncated": bool, ...} or
    {"ok": False, "error": ...}. Never returns canned text as model
    output. A server already running for this model (startup load,
    or the multi-model path) is reused and left running — that is
    the point of loading at startup. A server started fresh here
    is stopped afterwards, as before. Built on server_for() /
    generate_on_server() / stop_server() — the same pieces the
    multi-model path uses to hold two servers at once; this path
    holds exactly one.
    The text is the MERGED answer: generate_on_server() runs
    the continuation loop, so a long answer that hits the
    output reserve comes back finished (up to the continuation
    cap), not cut off mid-sentence. max_continuations=0 is a
    strict single shot; None (the default) scales the cap by
    the tier's output reserve (see continuations_for_reserve).
    system_prompt and grammar are passed through to
    generate_on_server() — the note-extraction call uses both;
    the main talk path passes neither, so its reply is always
    the helper's own prompt, unconstrained. on_progress is
    passed through too (see generate_on_server)."""
    prompt = build_prompt(system_prompt or SYSTEM_PROMPT, user_text)
    budget_error = _prompt_budget_check(prompt, context, output_reserve)
    if budget_error:
        return {"ok": False, "error": budget_error}
    started = server_for(model_path, context)
    if not started["ok"]:
        return {"ok": False, "error": started["error"]}
    handle = started["handle"]
    try:
        return generate_on_server(handle, user_text, context,
                                  output_reserve, timeout_s=timeout_s,
                                  temperature=temperature,
                                  max_continuations=max_continuations,
                                  system_prompt=system_prompt,
                                  grammar=grammar,
                                  on_progress=on_progress)
    finally:
        if not started.get("already"):
            stop_server(handle)


def generate_with_server_stream(model_path, user_text, context,
                                output_reserve, timeout_s=300,
                                temperature=0.7, max_continuations=None,
                                system_prompt=None, grammar=None,
                                on_progress=None, on_sentence=None,
                                job_id=None):
    """Run one generation through a local llama-server, streamed.

    The streaming twin of generate_with_server: same server
    reuse/stop semantics (a server already running for this
    model is reused and left running; a server started fresh
    here is stopped afterwards), same merged text back — the
    only difference is WHEN the words leave: complete
    sentences reach the caller through on_sentence(sentence,
    job_id) as they finish, while the brain is still
    generating the next one. A reasoning model's <think>
    markup is stripped by a split-tag-safe filter before it
    can reach a sentence (see tools/stream_reply.py), a
    sentence is never handed over half finished, and a
    trailing fragment from a reply that ran out of room is
    never spoken. Returns the same ok/error shape as
    generate_with_server, plus "streamed": True and
    "sentences_spoken". A stop mid-stream keeps the sentences
    already spoken: the error return carries the merged text
    so far and "stopped": True."""
    prompt = build_prompt(system_prompt or SYSTEM_PROMPT, user_text)
    budget_error = _prompt_budget_check(prompt, context, output_reserve)
    if budget_error:
        return {"ok": False, "error": budget_error}
    started = server_for(model_path, context)
    if not started["ok"]:
        return {"ok": False, "error": started["error"]}
    handle = started["handle"]
    try:
        return generate_on_server_stream(
            handle, user_text, context, output_reserve,
            timeout_s=timeout_s, temperature=temperature,
            max_continuations=max_continuations,
            system_prompt=system_prompt, grammar=grammar,
            on_progress=on_progress, on_sentence=on_sentence,
            job_id=job_id)
    finally:
        if not started.get("already"):
            stop_server(handle)


def read_image_data_uri(image_path):
    """Read a local image file as a base64 data URI for a vision
    model. Returns (data_uri, None) or (None, error string).
    Only local files, only image extensions, capped at
    VISION_IMAGE_MAX_BYTES. A missing file, a non-image, or an
    oversized file is an error, never a silent skip — the caller
    must report it instead of generating as if the model saw
    something it did not."""
    p = Path(image_path)
    if not p.exists():
        return None, f"Image file not found: {image_path}"
    if not p.is_file():
        return None, f"Not a file: {image_path}"
    if p.stat().st_size > VISION_IMAGE_MAX_BYTES:
        return None, (f"Image too large: {p.stat().st_size} bytes "
                      f"(limit {VISION_IMAGE_MAX_BYTES}). Shrink it "
                      f"first; the model context is not infinite.")
    ext = p.suffix.lower()
    mime = VISION_IMAGE_MIME.get(ext)
    if mime is None:
        return None, (f"Not a supported image type: {ext or '(no extension)'} "
                      f"(supported: {', '.join(sorted(VISION_IMAGE_MIME))}).")
    try:
        raw = p.read_bytes()
    except Exception as e:
        return None, f"Could not read image {image_path}: {e}"
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}", None


def generate_vision(model_path, mmproj_path, image_path, user_text,
                    context, output_reserve, timeout_s=300,
                    temperature=0.7):
    """Run one vision generation through a local llama-server
    started with --mmproj, via the OpenAI-compatible
    /v1/chat/completions endpoint with the image as a base64 data
    URI. Returns the same ok/error shape as generate_with_server.
    A server already running for this model and this mmproj is
    reused and left running; a server started fresh here is
    stopped afterwards. If the model or projector file is wrong,
    the server exits during startup and that failure is reported
    with the exact command — never a fake description of an image
    the model never saw. Built on server_for() / stop_server()
    like the text path."""
    server = find_server()
    if not server:
        return {"ok": False,
                "error": "No llama-server found (set HELPER_LLAMA_SERVER, "
                         "put it in bin/llama-server (or bin/llama.exe on "
                         "Windows), or run tools/install_runner.sh). "
                         "No image was described."}
    data_uri, img_err = read_image_data_uri(image_path)
    if img_err:
        return {"ok": False, "error": img_err}
    # The text part of the prompt still counts against the budget;
    # the image itself is not counted here (the server charges it
    # against context as image tokens, which this estimate cannot
    # see — a too-large image fails honestly at the server).
    budget_error = _prompt_budget_check(
        build_prompt(SYSTEM_PROMPT, user_text), context, output_reserve)
    if budget_error:
        return {"ok": False, "error": budget_error}
    started = server_for(model_path, context, mmproj=mmproj_path)
    if not started["ok"]:
        return {"ok": False, "error": started["error"]}
    handle = started["handle"]
    port = started["port"]
    have_lock = False
    slot_lock = None
    try:
        # One generation at a time, like the text path: the
        # lock is for this vision server's slot, and a stop
        # request unwinds the read promptly.
        slot_lock = _lock_for(("llama-vision", port))
        slot_lock.acquire()
        have_lock = True
        clear_stop()
        if _STOP_EVENT.is_set():
            raise GenerationStopped("Generation stopped by the owner.")
        payload = json.dumps({
            "model": "vision",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url",
                     "image_url": {"url": data_uri}},
                ]},
            ],
            "max_tokens": output_reserve,
            "temperature": temperature,
            "stop": ["<|im_end|>"],
        }).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/chat/completions", data=payload,
            headers={"Content-Type": "application/json"})
        started_at = time.time()
        # NO-TIMEOUT RULE: vision generation waits as long as
        # the brain needs, like text generation — timeout_s is
        # accepted for compatibility and ignored.
        with urllib.request.urlopen(req, timeout=None) as r:
            data = json.loads(_read_with_stop(r).decode())
        elapsed = time.time() - started_at
        choices = data.get("choices") or []
        text = ""
        finish_reason = None
        if choices:
            msg = choices[0].get("message") or {}
            text = (msg.get("content") or "").strip()
            finish_reason = choices[0].get("finish_reason")
        truncated = finish_reason == "length"
        if not text:
            return {"ok": False,
                    "error": "Vision server returned empty content. "
                             "No description was faked in its place.",
                    "raw": data}
        usage = data.get("usage") or {}
        return {"ok": True, "text": text, "truncated": truncated,
                "model_output_tokens": usage.get("completion_tokens"),
                "elapsed_seconds": round(elapsed, 2),
                "server": started["server"],
                "server_mode": started["server_mode"],
                "port": port, "image": str(image_path)}
    except GenerationStopped:
        return {"ok": False,
                "error": "Generation stopped by the owner.",
                "stopped": True}
    except Exception as e:
        return {"ok": False,
                "error": f"Vision generation failed: {type(e).__name__}: {e}. "
                         f"Server command was: {' '.join(handle['cmd'])}"}
    finally:
        if have_lock and slot_lock is not None:
            slot_lock.release()
        if not started.get("already"):
            stop_server(handle)
