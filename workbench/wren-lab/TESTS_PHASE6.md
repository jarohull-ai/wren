# TESTS — Phase 6 (2026-11-03, Linux sandbox, Dolphin 1B)

Phase 6 resumed the Helper after the Android V333.2 voice fix and
the V333.2a robot-eye interruptions (both done and on Drive by the
parent; no Neuro Sentin work in this phase, no FPS work — the FPS
stays paused to next week). All generations below are real
llama.cpp runs, not canned text. Timings are this sandbox, this
run only — never quote them as phone or T430 speed.

## 1. Reasoner + vision slots re-verified — two real bugs found and fixed

Method: Hugging Face README quant tables and file-link targets,
read 2026-11-03. No large model was downloaded in Phase 6: this
sandbox cannot fit a 9 GB reasoner or a 6.3 GB vision pair
alongside the 1B model, and the task forbade downloading models
that do not fit. The rows below are verified file listings, NOT
runs. A direct file-page fetch for the tensorblock Q4_K_M file
failed in the browser tool (404 on the blob URL); that is a tool
fetch failure, not proof the file is absent — the repo's own
README file table, read in full, lists it. The table listing is
the verification evidence, and the guide says to re-check the
file list before downloading, as always.

### Reasoner — the router ignored the guide's own recommendation

Before Phase 6, `tools/brain.py`'s reasoner chain contained ONLY
the stock (aligned) R1 distills, while MODEL_GUIDE §3 told Bunny
to use the uncensored variant. A correctly downloaded uncensored
14B file would NEVER have matched — the same class of bug as the
Phase 4 coder lowercase filenames.

Verified 2026-11-03:
- `tensorblock/DeepSeek-R1-Distill-Qwen-14B-abliterated-GGUF` /
  `DeepSeek-R1-Distill-Qwen-14B-abliterated-Q4_K_M.gguf` — HF
  README file table: Q4_K_M 8.988 GB, "medium, balanced quality
  — recommended". This is now the router-first reasoner file.
- `mradermacher/DeepSeek-R1-Distill-Qwen-14B-abliterated-GGUF` /
  `DeepSeek-R1-Distill-Qwen-14B-abliterated.Q4_K_M.gguf` — dot-name
  follows the same publisher pattern as its verified Qwen2.5-VL
  files; check the file list before downloading.
- `bartowski/uncensoredai_UncensoredLM-DeepSeek-R1-Distill-Qwen-14B-GGUF`
  / `UncensoredLM-DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf` (8.64 GB,
  imatrix) — filename/size from a secondary index listing, NOT
  re-verified on the HF page in Phase 6; check the HF file list
  before downloading. The Phase 5 guide row calling this
  "Q4_K_L class" was imprecise: Q4_K_M (8.64 GB) and Q4_K_L
  (9.22 GB) both exist; Q4_K_M is the file the router looks for.

Fix (`tools/brain.py`, reasoner chain): uncensored 14B first
(tensorblock → mradermacher → bartowski), then stock 14B, stock
7B, Dolphin 8B. MODEL_GUIDE §3 and §10 updated to match.

### Vision — a route did not mean vision worked

Before Phase 6, a vision route reported "routed to qwen2vl-7b"
with no check for the mmproj (vision projector) file — and a
vision model without its projector cannot see. The route implied
more than it proved.

Verified 2026-11-03:
- `mradermacher/Qwen2.5-VL-7B-Instruct-abliterated-GGUF` /
  `Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf` (4.8 GB, "fast,
  recommended") + `Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf`
  (1.5 GB) — HF README quant table + file-link targets. Total
  6.3 GB. This is now the router-first vision file.
- `mradermacher/Qwen2-VL-7B-Instruct-abliterated-GGUF` — Q4_K_M
  4.8 GB, mmproj listed as "mmproj-fp16" (1.5 GB). The Phase 5
  guide's generic "mmproj-f16" for Qwen2-VL was imprecise: the
  projector label differs by generation (fp16 for Qwen2-VL,
  f16 for Qwen2.5-VL). Qwen2-VL kept as fallback; its exact
  mmproj filename follows the publisher dot pattern and must be
  confirmed on the file list before downloading.

Fix (`tools/brain.py`, vision chain + route): Qwen2.5-VL first,
Qwen2-VL fallback, and `route()` now reports `mmproj` (filename
present, or None) plus a WARNING in the status string when the
projector is missing. Unit-checked directly: mmproj present →
filename returned; absent → None; non-vision key → None.

Honest limit, unchanged: vision *generation* (image input) is
still NOT wired — the runner sends text prompts only. Routing +
mmproj reporting is preparation, not a vision run. No vision
model was run in Phase 6.

## 2. Clean-copy end-to-end test — passed, from a fresh copy

Method: fresh copy of the current (Phase 6) tree into
`phase6-clean-test/helper/` (not the source tree), model file
(807,697,440 bytes) and Linux `llama-server` binary copied in,
as the README instructs. The staging directory lived under the
workspace, not /tmp, because /tmp here is a 512 MB tmpfs and
the 771 MB model does not fit it (same sandbox quirk as
Phase 5). Staging removed afterwards; the source tree's memory
and switches were verified byte-identical to pre-test backups
afterwards, so no test data leaked into Bunny's copy.

- `brain status` (clean copy): dolphin-1b, tier phone, context
  1536, output reserve 512, GGUF v3, 147 tensors, 81 metadata.
  Coder / reasoner / security / vision correctly NO BRAIN LOADED.
- `brain route --task vision` (clean copy): NO BRAIN LOADED,
  fallback chain now `[qwen25vl-7b, qwen2vl-7b]` — the Phase 6
  chain, live, not the old single-entry chain.
- `brain route --task reason` and `--task code` (source tree):
  NO BRAIN LOADED, with the new uncensored-first reasoner chain
  listed in full — chain edits did not break routing.
- Generation (clean copy):
  `python3 main.py brain generate --task chat --text "What is 2+2? Answer with just the number." --max-tokens 64`
  Verbatim output: `4`
  Generation line: 2 tokens in 1.31s (1.53 tok/s, this machine,
  this run only). No llama-server process left running.
- Rule tools (clean copy): physics projectile 20 m/s @ 45° →
  40.7886 m / 2.8842 s / 10.1972 m; chemistry H2O → 18.015 g/mol.
- Memory (clean copy): `memory add --kind fact --text "phase6
  tester fact: the helper's test colour is violet"` → remembered,
  listed back. The fact lived only in the staging copy and died
  with it when staging was removed.
- `status` (clean copy): "Helper (name not yet chosen by Bunny)",
  master/tools/security True, network/private_mode False, brain
  dolphin-1b, all other slots NO BRAIN LOADED.
- Private Mode kill (clean copy): with private_mode set True,
  `brain generate` → "Private Mode is ON — everything stops,
  nothing is written.", exit 1; `tool physics projectile` →
  same message, exit 1. Switches restored afterwards, verified
  by a clean `brain route --task chat` showing dolphin-1b again.

One operator error during this test, not a Helper bug: the
chemistry call was first run as `tool chemistry molar-mass H2O`
(positional), which the CLI rejects — the correct form is
`tool chemistry molar-mass --formula H2O`, which then returned
18.015. The CLI's own `--help` shows the flag form.

## 3. Observations, deliberately NOT changed

- The shipped `self/memory.json` still lists a Phase 2 open loop
  ("Wire a real generation runner — Phase 2 deliberately did not
  fake one"), which Phase 3 already closed. This is the Helper's
  own self-memory, not a doc file, so a test pass does not
  silently rewrite it — tidying it is a job for the Helper's own
  downtime tidy-up (or Bunny), not for this phase. Flagged here
  so it is not mistaken for a current to-do.
- No other papercut was found in the end-to-end run: routing,
  status, generation, rule tools, memory, and the Private Mode
  kill all behaved as documented. No CLI wording change was made,
  because none was needed — shipping a rebuild for its own sake
  would violate the minimal-touch rule.

## 4. Zipped-copy generation check (after the zip was built)

The Phase 6 zip itself was then unzipped to a fresh directory,
model + binary copied in as the README instructs, and run from
there: "What is 2+2? Answer with just the number." → verbatim
`4` (2 tokens in 1.57s, this run only), no llama-server left
running. Staging removed afterwards. So the shipped zip, not
just the source tree, is generation-tested.

## Packaging

Phase 6 DOES ship a new zip, because `tools/brain.py`,
`MODEL_GUIDE.md`, and `README.md` genuinely changed (plus the new
`TESTS_PHASE6.md`). Like Phases 3–5 it excludes `models/`
(771 MB) and `bin/` (Linux binary), with empty `models/` and
`bin/` directory entries included — code + docs only, with
install steps in README / WINDOWS.md / WINDOWS_CHECKLIST.md.

## Still unproven / still needs Bunny

- No 3B/8B/coder/reasoner/vision/voice model run. No Windows run.
  No RDKit / FreeCAD / KiCad / Kali run. No body design.
- Refusal gate is a floor, not a guarantee (Phases 4–5).
- Vision routing + mmproj reporting is NOT a vision run: no
  image was ever fed to a vision model here.
- Name still NOT locked (Wren / Tinker / Forge / her own pick).
  Machine/tier, which models to actually download, heavy
  installs, and the overnight big-model slot are still Bunny's
  choices.
