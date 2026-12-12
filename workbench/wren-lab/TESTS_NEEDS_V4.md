# Wren V4 needs assessment — what changed and how it was proven (2026-11-08)

Owner's orders, 2026-11-08 ~01:53–01:54 CST: Wren looks at a job
and says what it needs. (The schematics half is in
TESTS_SCHEMATICS_V4.md.)

## 1. Needs assessment (`tools/needs.py`, CLI `needs`)

`generate_needs` assesses a job and writes
`projects/<slug>/needs_<slug>.txt` — a real file, plain name for
the GUI. Every assessment has the same five sections, always:

1. **Requirements** — what counts as done, what must be true first
2. **Parts and materials**
3. **Tools**
4. **Steps, in order**
5. **Knowledge** — what to know or learn first

Plus the related capabilities, in the same report:

- **Requirements analysis** — constraints (budget, time, skill),
  unknowns (what the description did not say — short
  descriptions and missing sizes are flagged plainly), and what
  would change the plan.
- **Step planning** — order and dependencies, with the rule that
  a failed check stops the job at that step instead of building
  on it.
- **Sourcing hints** — generic only (where to look, buy spares
  of cheap parts, match by make/model). No live prices, no
  specific seller, no links.
- **Time / cost estimates** — every one labeled ESTIMATE, with
  the note that both are rough, not quotes, and no live prices
  were checked.
- **Safety** — per-domain safety notes, including when a step
  belongs to a qualified person (mains, gas, pressure).

Domains (keyword-detected, several can apply): electronics,
woodworking, metalwork, 3D printing, sewing, software, repair,
robot. Every job also gets the generic base items, so an unknown
job still gets a full five-section answer instead of a shrug.

Brain: `needs --brain` (or `use_brain=True`) asks a loaded brain
for extra notes — those are labeled "Extra notes from the model
(brain output, not the template)". With no brain loaded (or a
failed brain call) the template stands alone and the result says
so plainly: "template only — no brain loaded, so this assessment
is from the built-in template, not a model." It never pretends a
model answered when one did not.

## Tests — 16 new in `tests/test_needs.py`

- All five sections present and non-empty, for a known job and
  for a generic one ("organise the garage").
- Domain detection (woodworking / electronics / repair /
  software / general) and domain items joining the base items
  (clamps and tape measure for a shelf, multimeter for a circuit).
- Estimates labeled ESTIMATE; sourcing generic with no live
  prices and no links.
- Unknowns flag missing measurements; a short job is flagged as
  generic.
- No-brain fallback says so (source line + empty brain notes).
- Brain unavailable (stubbed route, no model) falls back and
  says so, sections intact; brain failure (stubbed exception)
  falls back the same way; brain notes, when present, are labeled
  as model output.
- Render contains all five headings plus constraints, unknowns,
  sourcing, time/cost, safety; render says "template only"
  without a brain.
- File generation: `needs_<slug>.txt` written with all five
  headings and ESTIMATE; slugify is file-safe.

The brain-path tests stub the brain module — models ARE on disk
in this tree, so a real brain call would start a local model
server and does not belong in a unit test.

## Live proof (this copy, CLI)

```
python3 main.py needs "build a small wooden shelf"
```

Wrote
`projects/build_a_small_wooden_shelf/needs_build_a_small_wooden_shelf.txt`
— domain woodworking, source "template only — no brain loaded",
time "Half a day to a day for a small piece (ESTIMATE)", cost
"Timber plus screws, glue and finish (ESTIMATE — check a timber
yard for current prices)". The file contains all five sections
plus constraints, unknowns, sourcing, estimates and safety.

## Honest gaps

- The template knows 8 domains. A job outside them gets the
  generic base only — full sections, but no domain specifics.
  That is stated in the report as an unknown when the description
  is thin, not papered over.
- Estimates are rough template ranges, not quotes, and no prices
  were checked live. The report says so in three places.
- The brain is never consulted by default; `--brain` notes are
  extras, and the five template sections never depend on them.

## Suite

310 tests, 0 failures (263 V3 baseline + 47 new: 31 schematics +
16 needs), 1 skipped — `python3 -m unittest discover -s tests`,
41.2 s. Baseline before this work, same command: 263 tests OK,
1 skipped, 37.9 s. (An intermediate full run failed one test —
the brain-mock test in `test_needs.py`, which passed alone but
failed when run after `test_integration`: patching `sys.modules`
does not work once `main` has bound the `tools.brain` attribute,
so the test called a real model server instead. Fixed by
patching the attributes on the real `tools.brain` module; the
re-run is green. No product code changed for this — the mock
strategy was the bug.)
