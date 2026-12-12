# Phase 8 — Curiosity + Learning (Worker B notes)

Date: 2026-11-07. Built from the curiosity + learning brief
(`~/workspace/goals/neuro-sentin/briefs/curiosity-learning-v6noor.md`,
Bunny order 2026-11-06), adapted to the Helper: the Helper is a CLI
run at downtime — there is NO always-on loop — so curiosity surfaces
through the `talk` command and a CLI command, never by interrupting
anyone. Plain files only, no SQLite. Stdlib only, no network, no
model calls. Genderless language throughout. Invented examples only
(Alex Rivera, Jordan Lee, Sam Okafor).

## What was built

### `tools/curiosity.py` — curiosity drive
- `notice(context, today=None)` — takes a recent turn / stored fact /
  open loop and returns candidate curiosities ONLY when the context
  carries a real spark: an `open_loop`, a named `unknown`, or a `gap`
  in a stored fact. Small talk, greetings, and vague context return
  `[]`. At most 2 candidates per call. Never says "need input"
  (a `FORBIDDEN_PHRASES` guard strips it in `_clean_question()`).
- `add_curiosity(topic, question, source, today=None, path=None)` —
  stores an open row in `self/curiosities.json`. An open row on the
  same topic is never duplicated; a brushed-off topic is never stored
  again (returns `None`).
- `next_curiosity(today=None, path=None)` — offers at most one open
  curiosity past cooldown, or `None`. One per conversation turn.
- `brush_off(curiosity_id, today=None, path=None)` — status
  `"brushed_off"`, dropped and never repeated or re-stored.
- `drop_curiosity(curiosity_id, path=None)` — status `"dropped"` for
  curiosities that are simply no longer relevant.
- `answer_curiosity(curiosity_id, answer, source="owner"|"learned"|"observed", ...)`
  — marks answered. An **owner** answer is stored as a semantic memory
  row (confidence 80, source `"curiosity:<id> owner answer"`) via
  `append_memory_row()`. Only answers are stored — never questions.
- `append_memory_row(kind, text, importance, confidence, source, topic, today=None, memories_path=None)`
  — the ONE helper, in this module. Appends the exact tiered row shape
  to `self/memories.json` (creating `{"memories": [...]}` if absent):
  `{"id", "kind", "text", "importance", "confidence", "frequency",
  "status": "live", "tier": "warm", "created", "valid_from",
  "valid_to": null, "superseded_by": null, "merged_into": null,
  "source", "topic"}`.
- `go_and_learn(curiosity_id, network=None, today=None, path=None)` —
  lookup ONLY with the network switch on. Network is OFF by default
  (verified: `self/switches.json` has `"network": false`), so the
  normal path says plainly it cannot look things up and will not
  guess. Even with network on, no live search is wired in this module,
  so it says that plainly too — never fakes a lookup.
- `network_on(switches_path=None)` — reads the network switch.

### `tools/learn.py` — learn-new-things
- `CATALOG` — 17 free/open local tools only, drawn from
  `research/TOOL_DOWNLOADS.md` + `TOOLS.md` (RDKit, Open Babel, PySCF,
  Psi4, ASE, pymatgen, FreeCAD, OpenSCAD, KiCad, ngspice, nmap,
  Wireshark, Ollama, PyBullet, plus the Helper's own built-in
  starter-chemistry / starter-physics / starter-engineering rule
  tools, which are genuinely learnable here). No paid tool, no cloud
  service. `EXCLUDED_TOOLS` refuses VASP, Gaussian, ORCA, Fusion 360,
  SolidWorks, AutoCAD, Burp Suite Professional, Nessus, OpenEye.
- `find_tool(topic, catalog=None)` — longest-keyword match, so
  "quantum chemistry" finds PySCF, not RDKit's bare "chemistry".
- `propose(topic, today=None, catalog=None, skills_path=None)` —
  proposes only: name, what, why, licence, install needs. Records a
  skill row with status `"proposed"` and `say_so: null`. Installs
  nothing, learns nothing.
- `learn(topic, say_so=None, today=None, catalog=None, skills_path=None, memories_path=None)`
  — the SAY-SO GATE. Without say-so (or say-so for a different tool,
  or say-so not from the owner) it only proposes. With say-so
  `{"by": "owner", "date": "YYYY-MM-DD", "tool": "<exact tool>"}` it
  checks the local docs mention the tool, then runs a smoke check
  (`<binary> --help` or a Python import — no install, no download,
  no network). Success: status `"learned"`, steps recorded,
  confidence 70, say-so recorded, and a procedural memory row
  (confidence 70, source `"learn:<topic>"`) via
  `append_memory_row()` imported from `curiosity.py` — one helper,
  one place. Failure: status `"failed"` with the plain reason, never
  claimed as known.
- `refusal_reason(topic)` — plain reason for paid/proprietary topics.

### Stores (created empty; live proof ran against temp copies)
- `self/curiosities.json` — `{"curiosities": []}`
- `self/skills.json` — `{"skills": []}`
- `self/memories.json` is NOT created by this phase until the first
  answer/skill is recorded (the helper creates it with the right
  shape on first write).

## Files created (nothing existing was edited)
- `tools/curiosity.py`
- `tools/learn.py`
- `self/curiosities.json`
- `self/skills.json`
- `tests/test_curiosity.py` (27 tests)
- `tests/test_learn.py` (18 tests)
- `WORKER_B_NOTES.md` (this file)

Not touched, as ordered: `main.py`, `SELF.md`, `BOUNDARIES.md`,
`switches.json`, `memory.json`, everything in `tools/` that already
existed. `main.py` is NOT wired — the coordinator integrates (see
below).

## Tests
Command: `python3 -m unittest discover -s tests -v` (from
`~/workspace/noor-helper-ai/`).

**45 tests, 45 passed, 0 failed. 189 assertion lines** (95 in
test_curiosity.py, 94 in test_learn.py — well over the 80 target).

Covered: notice() genuine-only + never "need input"; small talk
returns nothing; 24h cooldown (same topic twice in a day → existing
row, no duplicate); next_curiosity() at most one, skips cooldown /
answered / dropped; brush-off drops and never repeats (including
re-add on a later day → `None`); owner answer stored as a semantic
memory row with confidence 80 and the exact shape (question itself
not stored); learned/observed answers write no owner row; bad answer
source raises; `append_memory_row()` creates the file with the right
shape and increments ids; go-and-learn with network off says plainly
it cannot look up and invents nothing; network-on still never fakes;
learn() without say-so proposes but does not learn/record as learned
and writes no memory; learn() with say-so records the skill +
procedural row (confidence 70, say-so record shape); say-so for the
wrong tool / not from the owner does not learn; failed learn (RDKit
not installed) records status `"failed"` with the plain reason and
no memory row; paid tools (VASP, Fusion 360, Gaussian, SolidWorks)
refused; no catalog entry is paid or a cloud service.

## Live proof (run 2026-11-07, invented data, temp stores)
- `notice({"unknown": "how Alex Rivera tunes a guitar", ...})` →
  `[{"topic": "how Alex Rivera tunes a guitar", "question": "How Alex
  Rivera tunes a guitar?", "source": "Alex Rivera mentioned it in
  passing"}]`; `notice({"text": "hello"})` → `[]`.
- Added curiosity id 1, open; `next_curiosity()` offered it;
  `go_and_learn()` with the real switches (network off) → `"I cannot
  look that up — the network switch is off, so I have no way to check
  current facts. ... I will not guess."`
- `brush_off(1)` → status `"brushed_off"`; `next_curiosity()` after
  → `None`; re-add on the next day → `None`.
- Owner answer "Jordan Lee likes smoky lapsang souchong." → semantic
  memory row id 1, confidence 80, source `"curiosity:2 owner answer"`,
  tier warm, status live.
- `learn("projectile motion")` without say-so → proposed
  starter-physics, `"I have not learned it — I need your say-so for
  this exact tool first."`, skill row status `"proposed"`, no memory.
- `learn("projectile motion", say_so={"by": "owner", "date":
  "2026-11-07", "tool": "starter-physics"})` → `{"ok": true,
  "status": "learned", ...}` with steps and a procedural memory row
  id 2, confidence 70, source `"learn:projectile motion"`.
- `learn("cheminformatics", say_so for RDKit)` → `{"ok": false,
  "status": "failed", "message": "RDKit is not installed here (cannot
  import rdkit: No module named 'rdkit')."}` — honest, recorded.
- `learn("VASP calculation")` → refused: `"VASP is licensed, not
  free — not a default, and never proposed."`

## Honestly unproven / not built
- No live search exists: `go_and_learn()` with network ON still
  cannot look anything up (says so plainly). Wiring a real
  intent-triggered search is a later step, and only with network on.
- Learning-by-watching (the brief's item 3) is NOT built here: the
  Helper is a downtime CLI with no screen access, so there is nothing
  honest to watch. Labelled, not faked.
- No real heavy tool was learned end-to-end (RDKit, FreeCAD, KiCad,
  etc. are not installed here); the learned path is proven live only
  via the built-in starter-physics tool. Every other catalog entry's
  learn path is proven only up to the honest failure point.
- Think-and-speak surfacing is not wired: `next_curiosity()` exists
  for the coordinator to call from `talk`; no loop, no interruption,
  no quiet-hours logic lives in this phase (the Helper has no
  always-on loop to interrupt from).
- `self/memories.json` does not exist yet in the real tree — it is
  created on first answer/skill, with the right shape. The memory
  module that will read it has not been pointed at it by this phase.

## Wiring calls for main.py integration (coordinator only)
```python
from tools import curiosity, learn

# Talk command: offer at most one curiosity, never push.
row = curiosity.next_curiosity()          # dict or None; show its
                                          # "question" once, then stop.
# Noticing from a turn / fact / open loop (call site decides what counts):
cands = curiosity.notice({"open_loop": "..."} )   # or {"unknown": ...},
                                          # or {"fact": ..., "gap": ...}
for c in cands:
    curiosity.add_curiosity(c["topic"], c["question"], c["source"])

# Owner brushes one off / answers one:
curiosity.brush_off(curiosity_id)
curiosity.answer_curiosity(curiosity_id, answer, source="owner")
curiosity.go_and_learn(curiosity_id)      # honours the network switch

# Learn-new-things CLI command (suggested: `learn <topic>` and
# `learn <topic> --say-so <exact tool>`):
learn.propose(topic)                      # proposal only
learn.learn(topic, say_so={"by": "owner",
                           "date": "YYYY-MM-DD",
                           "tool": "<exact tool>"})
```
Suggested CLI surface (not wired): `curiosity` (show next open
curiosity), `curiosity answer <id> <answer>`, `curiosity drop <id>`,
`learn <topic>`, `learn <topic> --say-so <tool>`. All of these must
stay behind the existing `blocked()` gate (master OFF / Private Mode
ON blocks tools and memory writes) — curiosity and learning write to
`self/`, so they are writes.
