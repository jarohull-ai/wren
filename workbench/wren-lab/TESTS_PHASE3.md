# TESTS_PHASE3.md — real brain runner (Phase 3)

Status: IN PROGRESS — generation results are added only after a real
llama-server run. Nothing in this file is claimed before it runs.

## Runner choice, and why (deliberation, not speed)

- llama.cpp v0.8.0, built from source, CPU only, pinned tag.
  Prebuilt release binaries were checked first: the v0.8.0 release
  page lists no Linux binary assets, so "download a binary" was
  not an available route. Building from a pinned tag is slower
  but verifiable: the tag, the targets (llama-server, llama-cli),
  and the version output are all recorded here.
- Ollama was NOT wired: it adds a daemon + registry layer, and an
  Ollama-only model is not seen by `brain status` until its GGUF
  is in `models/`. It remains a documented alternative, not the
  wired path.
- Server lifetime: started per generation on 127.0.0.1, killed
  afterwards. No long-lived server, no open port left behind.

## Model choice, and why

- Dolphin 1B Q4_K_M, repo `bartowski/Dolphin3.0-Llama3.2-1B-GGUF`,
  file `Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf` — verified via the HF
  file list before downloading (not a guessed filename).
  On disk: 807,697,440 bytes (771 MiB), GGUF version 3, 147
  tensors, 81 metadata entries (read by tools/brain.py).
- Why 1B first: this sandbox measures 7.7 GB total RAM with
  ~420 MB free at Phase 3 start. A 3B model (~2 GB weights + KV
  cache) was not the careful first test here; a 1B model fits the
  measured machine. A bigger model is a later, on-Bunny's-machine
  step, not a claim made from this sandbox.
- Prompt format: explicit ChatML (system / user / assistant,
  `<|im_start|>` / `<|im_end|>`), matching Dolphin's template.
  The prompt string sent is the prompt string logged locally.

## Results — real runs, 2026-11-03, this sandbox only

Server: llama.cpp v0.8.0, built from source, CPU only.
`llama-server --version` reports "version: 0.8.0-dev (build 1,
commit 8642541), built with GNU 13.3.0 for Linux x86_64".
Binary copied to `bin/llama-server` (20 MB). `--log-disable`
was verified present in this build's `--help` before use.

Model: Dolphin 1B Q4_K_M (see above). Route: chat → brain →
dolphin-1b, tier phone, context 1536, output reserve 512,
prompt budget 1024. Other slots (coder, reasoner, security,
vision) correctly report NO BRAIN LOADED — only the 1B file
is on disk, and the coder chain does not include 1B.

### Generation 1 — arithmetic, short
Command: `python3 main.py brain generate --task chat
--text "What is 2+2? Answer with just the number."
--max-tokens 64`
Verbatim model output: `4`
Generation line: `2 tokens in 1.41s (1.42 tok/s, this machine,
this run only)`. Total wall time 6.7s including server start
and model load. The 1.42 tok/s figure is a 2-token sample —
do not quote it as a speed claim; see Generation 2.

### Generation 2 — sentence reply
Command: `... --text "In one short sentence, what is a
helper AI for?" --max-tokens 120`
Verbatim model output: `A helper AI is an assistant or tool
designed to provide information, support, and assistance to
users in their daily tasks or projects.`
Generation line: `27 tokens in 2.89s (9.35 tok/s, this
machine, this run only)`. Not truncated. Stop on
`<|im_end|>` worked — no rambling past the sentence.

### Talk path
`python3 main.py talk "Say hello in one short sentence."`
routed to dolphin-1b, generated `Hello.` via the runner,
then printed the (now corrected) footer. The old footer
claiming a brain runner was "a later step" was found during
testing and fixed in main.py before this log was written —
that is a fix, not a cover-up, and the old wording is not
in the shipped copy.

### Self survival on a model swap
A test fact was added to memory before Generation 2.
After generation, memory differed from before by exactly
that one fact — the fact added by the tester, not by the
model. Generation never writes memory. The test fact was
then removed, so Bunny's copy starts with its original
4 facts, not test data.

### Private Mode kill — fixed, then proven
Review found `talk` did not enforce Private Mode (it
generated while `brain generate` was blocked). Fixed at
both layers: `tools/brain.py:switch_block()` (library
level) and `main.py:cmd_talk()` (CLI level). Test, with
Private Mode ON: `talk` → "Private Mode is ON — everything
stops, nothing is written." exit 1; `brain generate` →
same, exit 1. Switches restored afterwards, verified by
a clean `brain route` showing dolphin-1b again.

### Fake-GGUF rejection (re-run, temp dir only)
A 124-byte header-only file named like the real model,
in /tmp/fakemodels (never in models/): header parses
(version 3, 100 tensors, 20 metadata) but route returns
model None / NO BRAIN LOADED, because the size check
(≥ half the expected Q4 size) rejects it. Generation
with only the fake returns the NO BRAIN LOADED error,
no fake text.

### Rule-tool regression — no regressions
Projectile 20 m/s @ 45° → 40.7886 m / 2.8842 s / 10.1972 m.
H2O → 18.015 g/mol; C6H12O6 → 180.156 g/mol.
Ohm's 12 V / 4 Ω → 3.0 A / 36.0 W.
Security example.com → refused, no probe sent.
Workbench ls → returncode 0, logged.

### Server lifetime
After every generation, `pgrep -x llama-server` shows
no server process and no leftover listener. Per-generation
server, killed afterwards, as designed.

## Still NOT done / NOT proven (plainly)

- No 3B, 8B, coder, reasoner, vision, or voice model was
  run here. Only Dolphin 1B chat was run, in this sandbox.
- Speed figures above are this sandbox, this run only —
  not Bunny's phone, not her T430, not a promise.
- No Ollama wiring. No Windows binary (the shipped
  `bin/llama-server` is Linux x86_64; Bunny's T430 needs
  its own build or Ollama — see README.md Phase 3).
- The Phase 3 zip EXCLUDES `models/` (771 MB) and `bin/`
  (Linux-only binary) on purpose: shipping a 790 MB zip
  with a binary Bunny's Windows PC cannot run would be
  worse than the honest install steps in README.md.
- Name still NOT locked (Wren / Tinker / Forge / Bunny's
  own). The Helper still calls itself "the Helper".
- No RDKit / FreeCAD / KiCad / Kali run (same as Phases 1–2).
- No robot-body design (later, not started).
