# TESTS_MULTIMODEL_V4.md — multi-model policy (V4)

Policy (2026-11-08): multi-model for CERTAIN heavy tasks only — the
big jobs where the extra brains earn the wait — single model for
everything else, so the helper stays fast.

## 1. What the policy is

Heavy tasks (tools/brain.py `HEAVY_TASKS`): `design`, `schematics`,
`engineering`, `reason`, `math`, `physics`, `security`, `review`.
For these, the primary model answers, a SECOND model critiques
that answer (check-only prompt, temperature 0), and the reply
merges the critique in — labelled with which model checked it.
Everything else runs single-model through the existing fast path.

The critic must be a different model file from a different slot,
or it is not a second brain. If no second model file is on disk,
the critic pass re-reads the same model and the reply says so
plainly ("weak check"). A critic failure never fails the task:
the primary answer is returned with a plain note that it is
unchecked. A primary failure is a failure — there is nothing to
check.

## 2. Research verdict — how llama.cpp holds or swaps models

Researched 2026-11-08 (web, three searches; sources below).
Zero-cost / free / open / offline only — nothing here needs a
new download, account, or service.

- **One model per server process, historically.** A single
  `llama-server` loads one model (`-m`). That is still true of
  the pinned build's default mode, and it is how this package
  has always run: one fresh server per generation, killed after.
- **Router mode is real, and the pinned build has it.**
  `bin/llama-server` here is v0.8.0-dev (build 1, commit
  8642541), and `--help` lists `--models-dir`, `--models-preset`,
  `--models-max`, and `--models-autoload`. In router mode one
  process tree serves several models, each in its own child
  process, loading on first request and evicting least-recently-
  used when `--models-max` is reached. Switching is a full
  unload-and-reload cycle (community reports roughly 3–10 s).
- **"Simultaneous" honestly means: resident at the same time,
  which costs the sum of the weights plus the sum of the KV
  caches.** Two 7–8B Q4_K_M models need about 5 GB of weights
  each, plus roughly 1 GB of KV cache each at 8K context, plus
  runtime overhead — about 12–14 GB before the system itself.
  A 16 GB machine can hold two mid-size models; a 64 GB machine
  can hold several; an 8 GB machine cannot hold two 7–8B models
  at all. Router mode does not change this — it only manages
  which models are resident, under a cap.
- **RAM rule used here:** resident cost per model = file size +
  KV estimate (~0.125 MB per context token for an 8B-class
  model at 16-bit KV, scaled down for smaller models) + 0.5 GB
  overhead. Together needs both costs + 2 GB system headroom
  inside measured RAM, or the run is sequential. The estimate
  is labelled as an estimate in every report.
- **Why V4 does NOT adopt router mode yet.** Router mode would
  replace the no-long-lived-server guarantee with a persistent
  dispatcher process, needs its own testing (preset files,
  per-model context, LRU behaviour on weak machines), and buys
  nothing on a machine that cannot hold two models anyway — the
  common case here. V4 implements the smallest real mechanism
  instead: the existing per-generation server, plus a held-open
  server lifecycle (`tools/runner.py`: `start_server()` /
  `generate_on_server()` / `stop_server()`), so "together" is
  two real server processes on two ports at the same time, and
  "sequential" is one server at a time. Router mode stays a
  documented future option, not a claim.
- **One honest distinction:** the two passes always run one
  after the other, even in "together" mode — the critic reads
  the primary's answer, so it cannot start first. "Together"
  saves the unload/reload cycle between passes; it is not
  parallel generation, and the report says so.

Sources (retrieved 2026-11-08): llama-server router-mode
write-ups — https://glukhov.org/llm-hosting/llama-cpp/llama-server-router-mode/
and https://www.freshlab.es/blog/llamacpp-model-router-local-llm ;
server tuning / router reference —
https://github.com/jr2804/llama-cpp-optimizer/blob/HEAD/skills/llama-cpp-optimizer/references/server-tuning.md ;
multi-model serving guide —
https://github.com/gaztrabisme/llm-server/blob/HEAD/docs/dev/001-research-and-setup/research/local-llm-serving-guide.md ;
RAM sizing — https://andrew.ooo/answers/how-much-vram-do-you-need-to-run-a-local-llm-2026-guide/
(Q4_K_M ≈ 0.6 GB per billion parameters for weights; 8B at
32K context ≈ 10 GB total) and
https://github.com/maystudios/claude-skills/blob/HEAD/llama-cpp/references/quantization-guide.md
(KV cache ≈ 0.5 GB per 4K tokens for a 7–8B model).
Pinned-server capability was verified locally, not from a
web page: `./bin/llama-server --version` reports 0.8.0-dev
and `--help` lists the `--models-*` flags.

## 3. What changed (V4 copy only)

- `tools/runner.py` — the real generation path, extended not
  rewritten. New: `start_server()` (start one server, keep it
  running), `stop_server()` (always stop it, no leftovers),
  `generate_on_server()` (one generation on a running server),
  `active_servers()` (which models are loaded right now — a
  model counts only while its server process runs).
  `generate_with_server()` and `generate_vision()` are now thin
  wrappers over those pieces; their signatures, return shapes,
  and error strings are unchanged.
- `tools/brain.py` — the policy, added after `route()`:
  `HEAVY_TASKS`, `CRITIC_SLOT_ORDER`, `resident_cost_gb()`,
  `decide_multimodel_mode()`, `pick_critic()`,
  `build_critique_prompt()`, `merge_with_critique()`,
  `generate_multimodel()`, `multimodel_enabled()` /
  `set_multimodel()` (switch in `self/switches.json`,
  `"multimodel"`, default ON), `multimodel_status()`, and
  `brain.status()` now carries a `"multimodel"` section.
  `brain.generate()` routes heavy tasks to `generate_multimodel()`
  (unless the switch is off or `force_single` is set) and
  attaches a `"multimodel"` report to every result; light tasks
  are unchanged. New task slot: `"schematics"` → coder.
  The Ollama backend stays single-model and says so.
- `main.py` — `brain multimodel` prints the status view;
  `brain multimodel --on` / `--off` flips the switch;
  `brain generate --single` forces single-model for one call;
  `brain generate` prints the multi-model report lines for
  heavy tasks. `status` shows one multi-model line. VERSION
  was NOT bumped and no zip was packaged (coordinator's job).
- `tests/test_multimodel.py` — 37 tests (see §4).
- `TESTS_MULTIMODEL_V4.md` — this file.

No personal names in any new or changed line (whole-word grep
verified; the only hits in the three edited files are
pre-existing lines from earlier phases, which the packaging
scrub handles — no new ones were added). No files outside this
V4 copy were touched. Nothing was uploaded or shared.

## 4. Tests — what is proven (fake brain, no model loaded)

Run: `python3 -m pytest tests/test_multimodel.py -q`
Result: **37 passed** (0.60 s).

- Heavy-task routing: `HEAVY_TASKS` is the documented set;
  `schematics` routes to coder; `pick_critic("design")`
  picks a different model file (`dolphin-8b` primary,
  `qwen-coder-7b-abliterated` critic); with only one model
  file on disk the pick is a labelled weak check; with no
  model it is plain.
- RAM-mode decision: low RAM (7.7 GB) → sequential, with the
  "does not fit" reason and the numbers; high RAM (64 GB) →
  together; unmeasurable RAM → sequential ("could not be
  measured"); same-file critic → sequential.
- Critique actually changes the output: with a fake brain the
  merged reply contains the primary answer AND the critique
  ("12 mm" correction), names both models, and records
  `critique_found_issues`; the critic prompt contains the
  primary text; the critic runs at temperature 0; a
  no-corrections critique adds a "no corrections found" note;
  an empty critique says "unchecked"; a weak check labels
  itself in the merged text.
- Plain reporting: `multimodel_status()` names the heavy tasks,
  the mode for the representative pair, and `loaded_now: []`
  when nothing runs; `brain.status()` carries the section; the
  last run is recorded; every `generate_multimodel()` result
  carries a `"multimodel"` report (mode, models used, RAM
  estimates, reason, what the critic found).
- Together mechanism (fake runner lifecycle): both servers are
  started BEFORE either pass runs, both are stopped after, and
  a critic-start failure still stops the primary server that
  did start. This proves the ordering that "together" means.
- Force-single: `brain.generate("design", force_single=True)`
  runs one pass; `multimodel=False` likewise; switch off
  keeps a heavy task single; `multimodel=True` runs a light
  task multi; a light task via `generate()` is single and says
  "light task".
- Failure honesty: critic failure still returns the primary
  answer marked unchecked; primary failure is a failure naming
  the model; no model on disk is "NO BRAIN LOADED".
- Switch: defaults ON when the file is missing or corrupt;
  `set_multimodel()` round-trips and keeps other keys.
- A test hook that replaces the runner can only run one model
  at a time, so a high-RAM decision plus a hook reports
  sequential, not together — the report never claims together
  for passes that ran one after another.

## 5. Live proof (real models, this sandbox)

Sandbox: 7.7 GB RAM, 4 CPUs. Models on disk (symlink to the
shared models dir): Dolphin 8B, Dolphin 3B, Dolphin 1B,
Qwen Coder 7B abliterated, Qwen VL 7B + mmproj.

- `brain multimodel` (live, real models dir): ON; heavy tasks
  listed; representative pair design = dolphin-8b primary +
  qwen-coder-7b-abliterated critic; **mode sequential** —
  "estimated 13.73 GB for both models plus 2.0 GB headroom
  does not fit in 7.75 GB measured RAM"; loaded right now:
  nothing. The decision the policy makes on this machine is
  visible in one command.
- 1B single-model smoke through the real runner: a temp models
  dir holding only the 1B file, `brain.generate("chat", "Say
  the word river and nothing else.", max_tokens=20)` → ok,
  model `dolphin-1b`, real text ("A river is formed by the
  natural accumulation of water in a valley, with its course
  shaped by erosion"), report `single / light task — fast
  path`. Took ~95 s under heavy load (sibling workers, load
  average ~13). The 1B model ignored the "nothing else"
  instruction — that is the small model being loose, not a
  fake: the text is what the model actually returned.
- 8B chat attempt on this sandbox FAILED HONESTLY: `brain
  generate --task chat` (routes to dolphin-8b, 8K context)
  returned "llama-server did not become healthy within 180s"
  and exit 1 — no fake reply, no crash, no stray process left
  behind by that run. Cause: the sandbox was under heavy load
  from sibling workers at the time (load average ~13, RAM
  nearly full). An 8B server needs room and quiet this box
  did not have in that moment. That is exactly the situation
  the RAM policy exists for.
- Together mechanism, LIVE with real models: a temp models
  dir holding only the 1B + 3B files, `_run_together_passes`
  → ok, primary text "River" (the 3B model followed the
  instruction this time), critic text "NO CORRECTIONS — the
  answer looks right.", loaded before `[]`, loaded after `[]`
  — both servers started, both generated, both stopped, nothing
  left running. NOTE THE EXACT CONSTRUCTION: both routes
  landed on the SAME file (`dolphin-3b`) — the brain chain
  prefers 3B over 1B, and the coder chain ends at 3B — so this
  proves two real server processes resident at once, NOT a
  different-model pair. A different-model together run needs
  a bigger pair (smallest genuinely different pair on disk is
  3B + 7B coder, ~9 GB estimated) and a machine with room
  for it. One earlier together attempt was killed by its own
  280 s timeout while the box was loaded; it orphaned a 3B
  server, which was found by `ps` and killed by hand. The
  retry above (unbuffered, 600 s timeout) completed cleanly.
  Lesson recorded: a killed parent orphans its servers —
  `stop_server()` in a `finally` only runs while the parent
  lives, so a hard kill still needs a manual sweep.

## 6. Full suite

Run: `python3 -m pytest tests/ -q`
Baseline (before this work): 262 passed, 1 skipped.
After this work: **299 passed, 1 skipped in 28.90 s**
(262 baseline + 37 new multi-model tests). The suite stays
green; no existing test was changed.

## 7. Honest gaps — what is NOT proven here

- **Real 7–8B multi-model generation is device-gated, not
  proven in this sandbox.** Two 7–8B models need ~13.7 GB
  estimated and this sandbox has 7.7 GB, so the policy
  correctly refuses together here and runs sequential. A real
  sequential 8B + 7B run was not completed in the sandbox
  either: each 7–8B generation on 4 CPU cores takes minutes,
  and the sandbox is the wrong place to burn that time. The
  real two-model run needs a strong machine (16 GB+ RAM for
  together, 8 GB+ with patience for sequential) — that is the
  device test, and it is still open.
- **Together mode with real models is proven only for the
  same-file pair** (§5: two 3B servers, both resident, both
  generating, clean shutdown). A different-model together run
  is still open and needs a 16 GB+ machine. The ordering
  (both servers up before either pass) is proven by the unit
  test with different fake models, and the code path is the
  same either way — but the live different-model run has not
  happened yet.
- **A hard-killed parent orphans its servers.** `stop_server()`
  in a `finally` only runs while the parent lives. If the
  helper itself is killed mid-run, a `ps` sweep for
  `llama-server` is needed. Worth a note in the operator docs
  later; not fixed here because no fix short of a supervisor
  process exists inside this codebase.
- **Router mode was researched, not adopted** (§2). If it is
  ever adopted it needs its own testing (preset files,
  per-model context, LRU on weak machines) and the
  no-long-lived-server guarantee would have to change
  deliberately, not silently.
- **Ollama multi-model is not implemented.** The Ollama
  backend stays single-model and says so; two Ollama models
  in sequence would need an explicit critic model name and
  its own testing.
- **The KV-cache figure is an estimate**, not a measurement.
  The together threshold is conservative on purpose (2 GB
  headroom, 0.5 GB overhead per model); a machine near the
  boundary may be told sequential when together would have
  fit. That errs toward not crashing, which is the right
  direction for this policy.
