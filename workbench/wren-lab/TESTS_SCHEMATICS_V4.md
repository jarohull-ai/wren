# Wren V4 schematics — what changed and how it was proven (2026-11-08)

Owner's orders, 2026-11-08 ~01:53–01:54 CST: Wren makes
schematics / blueprints / technical drawings, and Wren looks at a
job and says what it needs. (The needs-assessment half is in
TESTS_NEEDS_V4.md.)

## Research first

- **KiCad `.kicad_sch`** — read the KiCad developer docs
  (dev-docs.kicad.org/en/file-formats/sexpr-schematic/) before
  generating anything. What was used: the file is one
  s-expression, `(kicad_sch (version 20250114) (generator ...)
  (uuid ...) (paper ...) (lib_symbols ...) ... )`; KiCad 9 format
  version is 20250114; coordinates are millimetres on the 1.27 mm
  grid; library pin coordinates are +Y up while sheet coordinates
  are +Y down; third-party scripts must NOT use `eeschema` as the
  generator id; every symbol instance needs a `lib_id`, an
  `(instances (project ... (path "/<root-uuid>/<symbol-uuid>" ...)))`
  block, and a matching cached definition in `lib_symbols`; wires
  are two-point `(wire (pts (xy x1 y1) (xy x2 y2)) (stroke ...)
  (uuid ...))`; UTF-8, no BOM.
- **SVG** — stdlib `xml.etree.ElementTree` only, no new
  dependencies; every SVG is parsed back with `ET.parse` in tests
  and in the live proof.
- **BOM / netlist** — KiCad's default BOM columns are Reference,
  Qty, Value, Footprint, Datasheet, Description (grouped by
  value + footprint); the netlist here is a plain-text net list
  (`NET <name>: <ref>-<pin>, ...`), one line per net, matching
  the wiring SVG. No live prices anywhere.

## 1. Schematics (`tools/schematics.py`, CLI `schematic` / `wiring`)

From a plain description, `generate_schematic` writes five real
files under `projects/<slug>/`, plain names for the GUI:

- `<slug>.kicad_sch` — KiCad 9 s-expression schematic, series loop
  of the named parts (VCC in, GND on the return rail, N1.. between
  parts), one cached `lib_symbols` definition per part type, placed
  symbols with Reference / Value / Footprint properties, wires on
  the 1.27 mm grid, deterministic UUIDs (uuid5, so regenerating
  the same description makes the same file).
- `<slug>.svg` — the same circuit drawn, with reference, value,
  net labels and a notes block.
- `<slug>_bom.txt` + `<slug>_bom.csv` — bill of materials,
  grouped by value + footprint, KiCad column order in the CSV.
- `<slug>_netlist.txt` — plain-text net list.

`generate_wiring` writes the same set minus the `.kicad_sch`:
`<slug>_wiring.svg` (parts as blocks, pads, routed traces) +
netlist + BOM. `generate_blueprint` writes
`<slug>_blueprint.svg` (front / top / side views with dimension
lines and labels) + `<slug>_blueprint_materials.txt`.

Parsing: parts are picked out by keyword in description order,
with values (`330 ohm`, `100nF`, `4.7k`, `9V`) and counts (`two
resistors`, `3 LEDs`). Values must sit right next to their
keyword — a value from an earlier part is never stolen by a later
one. Parts the tool knows: resistor, potentiometer, capacitor,
inductor, LED, diode, battery, switch, fuse, buzzer, motor,
speaker, sensor, module.

Honest additions, always stated in the output: an LED with no
resistor gets a 330 ohm current-limiting resistor added (with a
note saying why); a circuit with no power source gets a 9V battery
added (with a note saying to swap it for the real supply). A
module (controller / board) is drawn as a two-terminal block and
the output says plainly its other pins are NOT drawn. A
description naming no known part writes nothing and says so
plainly (`ok: False`) instead of inventing a circuit.

Brain: `schematic --brain` (or `use_brain=True`) lets a loaded
brain refine the title only. Generation never depends on a model:
with no brain loaded the result says "no brain used —
deterministic template output". The brain path is never called by
default, so generation stays fast and deterministic.

## 2. Blueprints (`tools/schematics.py`, CLI `blueprint`)

Dimensions are pulled from the description (mm / cm / m, up to
three, taken as W x D x H). When none are given the drawing uses
a STATED default (100 x 60 x 40 mm) and says so on the drawing
and in the materials list — never a hidden guess. Material is
picked out when named (wood, steel, aluminium, plastic, ...).

## Tests — 31 new in `tests/test_schematics.py`

- Parse: parts in description order, values keep units, counts
  (`two 10k resistors`, `3 LEDs`), value-adjacency regression
  (a switch after "9V battery" does NOT steal the 9V), LED
  auto-resistor + note, battery auto-add + note, unknown
  description names no parts, module note says pins are not drawn.
- KiCad: required headers present, generator is never `eeschema`,
  balanced s-expressions (including parens inside strings and
  `;` comments not counting), unbalanced text caught, every used
  `lib_id` has a cached definition, placed symbols carry
  reference/value/footprint, wires and nets (VCC/N1/GND) present,
  all `(xy ...)` coordinates on the 1.27 mm grid, deterministic
  output, `check_kicad` catches missing headers.
- SVG: schematic and wiring SVGs parse as XML and contain the
  reference/value/net labels.
- Blueprint: mm/cm/m parsing, stated default when no dimensions,
  SVG parses and shows FRONT/TOP/SIDE plus "200 mm" / "120 mm" /
  "80 mm" labels, default size stated on the drawing.
- BOM/netlist: identical parts grouped (`R1, R2`), KiCad CSV
  headers, every net and pin listed, "No live prices" stated.
- File generation: schematic writes 5 real files (names from the
  slug), unknown description writes nothing, blueprint writes SVG
  + materials, wiring writes SVG + netlist + BOM, slugify is
  file-safe.

## Live proof (this copy, CLI)

```
python3 main.py schematic "9V battery, 330 ohm resistor and a red LED"
python3 main.py blueprint "wooden box 200mm x 120mm x 80mm"
python3 main.py wiring "9V battery, switch and a buzzer"
```

Files in `projects/`:

- `projects/9v_battery_330_ohm_resistor_and_a_red_led/` —
  `.kicad_sch` (check: ok, balanced, no problems), `.svg`
  (XML parse OK), `_bom.txt`, `_bom.csv`, `_netlist.txt`
- `projects/wooden_box_200mm_x_120mm_x_80mm/` —
  `_blueprint.svg` (XML parse OK), `_blueprint_materials.txt`
- `projects/9v_battery_switch_and_a_buzzer/` — `_wiring.svg`
  (XML parse OK), `_netlist.txt`, `_bom.txt`, `_bom.csv`

## Honest gaps

- KiCad is NOT installed on this machine, so no generated
  `.kicad_sch` has been opened in KiCad here. The files follow
  the published format and pass the balance/header/grid checks,
  but the owner should open one in KiCad and run ERC before
  ordering parts — the CLI says so every time.
- V4 schematics are series-loop drafts of two-terminal parts
  only. Anything needing more terminals is a two-terminal block
  with an honest note, not a real schematic of that part.
- No PCB layout file (`.kicad_pcb`) is made — the wiring output
  says so; footprints from the BOM go into KiCad to lay out a
  board.
- No simulation (no ngspice run here) and no ERC run here — the
  checks are structural (balance, headers, grid), not electrical.

## Suite

310 tests, 0 failures (263 V3 baseline + 47 new), 1 skipped —
`python3 -m unittest discover -s tests`, 41.2 s. Baseline before
this work, same command: 263 tests OK, 1 skipped.
