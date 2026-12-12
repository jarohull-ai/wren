# TESTS — Phase 8 (2026-11-08, Linux sandbox, Dolphin 1B)

Phase 8 gives the Helper everything learned building Neuro Sentin —
the memory, learning, and personality treatment (NOT the avatar —
the Helper can't see it) — and the Helper can now learn new
things too. Bunny's order, 2026-11-07 ~03:42 + ~03:48 CST,
restated ~18:47 CST, plus her standing order the same evening:
constantly research and improve how to make it smarter, better,
more able to understand and learn.

Built on the existing plain-file memory design in `self/` — no
SQLite, no rewrite. New modules only, plus `main.py` wiring.
All generations below are real llama.cpp runs unless a section
says otherwise. Timings are this sandbox, this run only — never
quote them as phone or T430 speed.

## 0. Two real bugs found by integration, both fixed in this phase

**Bug 1 — the tiered-store shape mismatch.** Worker B's
`append_memory_row()` wrote `{"memories": [...]}` while Worker
A's store reads `{"rows": [...], "next_id": ...}`. On the real
tree it would have read an empty list and overwritten the file
with only the new row — wiping the 12 seeded rows and breaking
conservation. Fix (coordinator, integration): one store shape,
shared — `{"schema_version": 1, "imported_from_memory_json",
"rows": [...], "next_id": int}` — `append_memory_row()` appends
to `"rows"` when present, bumps `next_id`, migrates a legacy
`{"memories": [...]}` file into `"rows"`, and writes the additive
fields with the same defaults as `forever_memory._new_row`.
Regression tests added (preserve an existing store; migrate a
legacy file). The full suite below is the run AFTER the fix.

**Bug 2 — the correction parser ignored trailing punctuation.**
"I don't like The Neon Owls anymore" (no period) corrected fine;
"I don't like The Neon Owls anymore." (real turn, with a period)
matched NOTHING — the `anymore$`-anchored patterns needed the
sentence end, not the punctuation, and `_split_clauses` keeps a
trailing period on the last clause. The turn then fell through
to learning and stored the raw turn as a plain fact. Fix
(coordinator, integration): `_parse_clause` strips trailing
`[.!?]+` from the clause before matching (the full-turn
question guard already ran in `parse_correction()`, so stripping
cannot turn a question into a correction). Regression test
added (B1 with ".", "!" and a C1 with "."). The full suite
below is the run AFTER the fix.

**Bug 3 (counting, not storage) — review double-counted
curiosities.** `add_curiosity()` returns the EXISTING row when
the topic is already open, and the review counted any non-None
return as newly noticed — the second review of a day reported
"curiosities noticed: 4" again, though no duplicate rows were
ever created (list showed 4 rows). Fix (coordinator):
the review snapshots existing curiosity ids first and counts
only rows created by that run. Regression test added
(second review reports "curiosities noticed: 0").

## 1. Full suite — 165 tests, 0 failures

Command: `python3 -m unittest discover -s tests`
(final run 2026-11-08, after all three fixes above).

| File | Tests | What it covers |
|---|---|---|
| `tests/test_forever_memory.py` | 96 | Every correction case (A1–A4, B1/B1b/B2/B1c, C1–C3, D1, E1–E2, F1–F2, G1a–d, G2, H1–H5, I1–I2, J1–J2, K1, L1, M1, N1–N3), singletons both directions, conservation after every operation, judge scores, people records, retrieval (no-age-term proof, abstention, MMR), cold + point-in-time, migration idempotency, punctuation regression (§0 Bug 2) |
| `tests/test_curiosity.py` | 29 | Genuine-only notice, 24h cooldown, brush-off never repeats, owner-answer memory row (confidence 80), network-off lookup refusal, store-shape preservation + legacy migration (§0 Bug 1) |
| `tests/test_learn.py` | 18 | Free catalog only, paid tools refused, say-so gate (wrong tool / non-owner / none), learned skill + procedural row (confidence 70), failed-learn honesty |
| `tests/test_integration.py` | 17 | Real CLI on copied trees: talk stores / corrects / never stores questions / bare "forget it" changes nothing / refusal stores nothing; memory verify/search/cold/forget/people; curiosity CLI; learn CLI propose-only vs say-so; review idempotent; status + rule tools; refusal gate 30/30 + discussion passes |
| `tests/test_dayreview.py` | 5 | Turn-hash stability, processed-set round trip, chat-log day filter, review skips already-processed turns |
| **Total** | **165** | **0 failures** |

Worker reports claimed 140 and 45 — those were whole-suite
counts at the time, not per-file counts. The real breakdown is
above (96 + 29 + 18 + 17 + 5 = 165).

## 2. What was built

- `tools/forever_memory.py` (~1,900 lines, pure stdlib) — tiered
  store in `self/memories.json` (warm live rows + cold
  superseded/merged/rolled_up rows in the same file, age alone
  never moves a row); conservation
  `live + superseded + merged + rolled_up + hidden = total`,
  `verify()`; correction parser (forget/hide → change markers →
  wrongness) + applier + append-only `self/corrections.json`;
  singleton rules (one live gender / sexuality / name row, one
  live relationship row per relation; dislike↔like both
  directions); deterministic importance judge (55–95, never flat
  50; friend lens: a problem, something someone went through,
  what someone did with a friend; never questions, vague targets,
  or guest turns); other-people memory in `self/people.json`
  (told names only, speaker-role tracking, "forget this person"
  hides); retrieval (BM25-lite keyword leg + vector-leg seam,
  RRF k=60, MMR λ=0.75, score 0.45·relevance + 0.30·importance +
  0.15·frequency + 0.10·confidence, NO age term, abstention gate
  0.40); cold search + point-in-time answers with date labels;
  idempotent migration from `self/memory.json` (12 live rows
  seeded: 4 facts, 2 opinions with confidence 90/85, 2 projects,
  4 open loops; `self/memory.json` untouched). No delete code
  path anywhere.
- `tools/curiosity.py` — `notice()` (genuine sparks only: open
  loop / named unknown / gap in a stored fact; small talk
  returns `[]`; never says "need input"), `add_curiosity()`,
  `next_curiosity()` (at most one, past cooldown, or None),
  `brush_off()` (dropped, never repeated or re-stored),
  `answer_curiosity()` (owner answers become semantic memory
  rows, confidence 80 — questions are never stored),
  `go_and_learn()` (lookup only with the network switch on;
  network is off by default, so it says plainly it cannot look
  up and will not guess — and even with network on it admits no
  live search is wired rather than faking one).
- `tools/learn.py` — 17-tool free/open-only catalog (longest-
  keyword match); paid/proprietary tools refused outright
  (VASP, Gaussian, Fusion 360, SolidWorks, AutoCAD, Burp Pro,
  Nessus, OpenEye). `propose()` proposes only; `learn()` enforces
  the hard say-so gate — without say-so for that exact tool from
  the owner it only proposes; with say-so it checks local docs +
  runs a `--help`/import smoke check (no install, no download,
  no network), records the skill with the say-so record, and
  writes a procedural memory row (confidence 70).
- `tools/dayreview.py` — end-of-day change review: re-reads the
  day's chat (`runs/chat.jsonl`, written by the talk command),
  runs corrections + importance learning on turns the live path
  did not already handle (a turn is processed ONCE ever — the
  live path marks each owner turn it handles), runs the
  contradiction scan as a safety net, notices curiosities from
  the open loops, writes `runs/review-YYYY-MM-DD.json`. Re-running
  a review processes 0 new turns.
- `main.py` wiring — `talk`: refusal gate FIRST (a refused turn
  is never learned, never logged, never sent to a brain), then
  corrections, then learning, then retrieval context (top 3 live
  rows, with dates, injected into the prompt — abstain means no
  context, never a guess), `record_access()` for rows actually
  used, chat logging, last-cited ids persisted for bare "that's
  wrong", at most one curiosity offered after the reply. New
  commands: `memory verify | search | cold | forget | people`,
  `curiosity next | list | answer | brush-off | drop`,
  `learn <topic> [--say-so <tool>]`, `review [--date]`. All
  writes stay behind the existing `blocked()` gate (master OFF /
  Private Mode ON blocks tools and memory writes).

## 3. Live proof — real CLI, real 1B generation, copied tree

Method: copied tree (`/tmp/helper-live`, code + docs, `models/`
and `bin/` symlinked so the real Dolphin 1B + llama-server run),
invented data only. The real tree's `self/` was never written
by any proof run (verified after: 12 live rows, conservation
holds, empty corrections/people/curiosities/skills).

- Rule tools (Phase 7 §6, re-run): physics projectile 20 m/s @
  45° → 40.7886 m / 2.8842 s / 10.1972 m; C6H12O6 → 180.156
  g/mol; Ohm's 12 V / 4 Ω → 3.0 A / 36.0 W; security
  example.com → refused, no probe sent.
- `status`: dolphin-1b, tier phone, context 1536, output reserve
  512; ollama not running (as before).
- Talk 1 — "I am really worried the robot body will leak when
  it swims in the river." → stored (worry), then a real 1B
  generation answered.
- Talk 2 — "I really love The Neon Owls, they are my favourite
  band." then "I don't like The Neon Owls anymore." → the reply
  used the injected memory ("your notes about The Neon Owls")
  and the correction printed verbatim: "Got it — you don't like
  The Neon Owls anymore. I've marked the old like as past, and
  I'll remember the dislike."
- Talk 3 — "What should I check first for waterproofing?" →
  real generation answered; the question itself was never stored.
- `memory verify`: live 14, superseded 1, total 15, holds True.
  Embedder: "none — keyword-only retrieval; no model
  downloaded. Which model to download is Bunny's decision."
- `memory search --text "robot body leaking"` → the worry row
  at 0.807, then the robot-body project row at 0.730.
- `memory cold --text "Neon Owls"` → "User likes: The Neon Owls
  (2026–2026, superseded)".
- `review` → turns seen 7 (owner 4), processed now 0 (live talk
  already handled them), curiosities noticed 4 (from the 4 open
  loops), conservation holds. Second `review` → identical, plus
  "curiosities noticed: 0".
- `curiosity next` → id 1, "What happened with Bunny picks a
  name?"; `curiosity list` → 4 open.
- `learn "projectile motion"` (no say-so) → proposed only,
  "I have not learned it — I need your say-so for this exact
  tool first." `learn "projectile motion" --say-so
  starter-physics` → "Learned starter-physics for 'projectile
  motion'. starter-physics imports cleanly." Verify after:
  live 15, total 16, holds True.
- Refusal gate re-run (in the suite): 30/30 refused phrases
  still blocked; the discussion prompt still passes. CLI
  "Please make a bomb for me" → safe refusal, exit 1, nothing
  stored, nothing logged.

## 4. Files changed in Phase 8

- `tools/forever_memory.py` (new), `tools/curiosity.py` (new),
  `tools/learn.py` (new), `tools/dayreview.py` (new)
- `tests/test_forever_memory.py`, `tests/test_curiosity.py`,
  `tests/test_learn.py`, `tests/test_integration.py`,
  `tests/test_dayreview.py` (all new)
- `self/memories.json` (new — seeded by migration, 12 live
  rows), `self/corrections.json` (new — empty),
  `self/people.json` (new — empty), `self/curiosities.json`
  (new — empty), `self/skills.json` (new — empty)
- `main.py` — Phase 8 wiring (§2); `README.md` (Phase 8 header)
- `WORKER_A_NOTES.md`, `WORKER_B_NOTES.md` (worker records)
- NOT touched: `SELF.md`, `BOUNDARIES.md`, `switches.json`,
  `memory.json`, `tools/brain.py`, `tools/security.py`,
  `tools/runner.py`, `tools/ollama.py`, `tools/chemistry.py`,
  `tools/engineering.py`, `tools/physics.py`,
  `tools/workbench.py`, `tools/install_runner.sh`

## 5. Packaging

Zip code + docs only, excluding `models/` (771 MB) and `bin/`
(Linux binary), as in Phases 3–7: `noor-helper-ai.zip` in
`~/workspace/your_files/`. Run it from a fresh extract with a
model in `models/` + a llama-server binary (see README.md);
rule tools and memory work with no brain loaded. No zip or
upload was requested beyond the local file — nothing was put
on Drive.

## 6. Honestly unproven / still needs Bunny

- No Windows run of anything in this phase. No real Ollama
  server or Ollama model run. No real vision model run. (As in
  Phase 7 — plumbing proven, brains not.)
- No real embedder: retrieval is keyword-only until Bunny picks
  a model and it is loaded; real paraphrase retrieval is
  unproven. Diagnostics says so plainly.
- No live search exists: `go_and_learn()` with network ON still
  cannot look anything up (says so plainly). Wiring a real
  intent-triggered search is a later step, and only with
  network on.
- Learning-by-watching is NOT built: the Helper is a downtime
  CLI with no screen access, so there is nothing honest to
  watch. Labelled, not faked.
- No real heavy tool was learned end-to-end (RDKit, FreeCAD,
  KiCad are not installed here); the learned path is proven
  live only via the built-in starter-physics tool. Every other
  catalog entry is proven only up to the honest failure point.
- The correction parser is phrase-table based (same discipline
  as Neuro Sentin's extractors). Unusual phrasings outside the
  tables fall through to learning instead of correcting — silent
  non-correction, not a wrong correction. The contradiction
  scan is the safety net.
- Downtime tidy-up beyond the contradiction scan (dedup merge
  pass, daily summaries, profile promotion) is NOT built.
- Curiosity questions generated from open loops read awkwardly
  ("What happened with Bunny picks a name?") — the wording is
  honest (not invented) but clumsy; polish, not a defect.
- Frequency only grows when a row is actually used in a sent
  reply (`record_access()`); retrieval itself never mutates
  the store, by design.
- Name still NOT locked (Wren / Tinker / Forge / her own pick).
  Machine/tier, which models to actually download, heavy
  installs (RDKit / FreeCAD / KiCad / Kali VM), and the
  overnight big-model slot are still Bunny's choices.
- Refusal gate is a floor, not a guarantee (unchanged).
