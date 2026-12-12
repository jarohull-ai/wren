# GUI tests — Wren V4 window (wren_gui.py)

How the window is proven, what was proven live, and what is
still device-gated (a real display, a real microphone and
speakers, a real Windows run).

## What the window is

`wren_gui.py` at the tree root starts the window. `gui/app.py`
holds the window itself (tkinter, standard library only — no
new dependency). The support modules are small and headless-
testable:

- `gui/svg_render.py` — the SVG reader (see the research note
  below).
- `gui/project_store.py` — plain-file project notes
  (`notes.md`) and tasks (`tasks.md`).
- `gui/switches_info.py` — every switch, its plain explanation,
  and the same flip the CLI does.
- `gui/chat.py` — one chat turn through the same modules, in the
  same order, as the CLI talk path.

The CLI (`main.py`) is untouched. The installer (`install.py`)
gained only a tkinter check (a warning, not a stop) and
`run-wren-gui` launchers.

## Research verdict — showing images in tkinter

tkinter's `PhotoImage` shows PNG/GIF (JPG with Pillow) but NOT
SVG, and this project's own generators write SVG (schematics,
blueprints, wiring diagrams, spectrum plots). The options
checked:

1. **Shell out to an external converter** (e.g. a system SVG
   tool): needs a program that may not be installed, and adds a
   dependency the project does not already have. Rejected.
2. **Open every SVG in the system viewer**: always works, but
   leaves the app for the most common drawings. Kept as the
   fallback, not the main path.
3. **Render the subset of SVG the project's own generators emit,
   straight onto a Canvas**: the generators in
   `tools/schematics.py` and `tools/signals.py` emit only `line`,
   `rect`, `circle`, `polyline`, `polygon`, `path` (`M`/`L`/`A`
   arc segments for coil glyphs), `text` and `title`, inside
   `<g>` groups with `translate` / `scale` / `rotate`
   transforms. That is a known, bounded subset — and it is what
   `gui/svg_render.py` does. **This is the option built.**

Honest limits, stated in the code and in the window:

- Anything outside the subset (an `<image>`, a gradient fill,
  an unknown path command, a smooth curve it can only
  straight-line) is listed in the viewer as "not shown in this
  window" — never silently skipped, never a blank box pretending
  to show it.
- A file that is not parseable SVG at all is an error message,
  not a crash.
- Raster images go through Pillow when it is there, else plain
  `PhotoImage` (PNG/GIF only). A raster that neither can show
  says so and offers the system viewer.
- Anything that is not an image at all says so and offers the
  system viewer.

Zero-cost, free, open, offline: tkinter is standard library,
Pillow is already in this sandbox (10.2.0) and is optional, not
required. No new package is needed to run the window.

## What was proven live (this sandbox)

Run: `python3 -m pytest tests/test_gui.py -q` (and the full
suite `python3 -m pytest tests/ -q` for the no-regression check).

- **SVG renderer on the real drawings**: all four SVGs under
  `projects/` parse with no error, real drawing commands, and
  nothing unsupported — including the blueprint, whose `rotate()`
  transforms are applied (its text lands inside the sheet).
- **Path flattening**: the coil-glyph arc (`M … A …`) becomes a
  polyline with real intermediate points; cubic curves are
  sampled; an unknown element / unknown path command / malformed
  file is reported, not silent and not a crash; percentage-sized
  rects resolve against the viewBox.
- **Project notes/tasks**: notes and tasks round-trip through
  plain files in the project folder (add, toggle, re-read from
  disk); empty tasks are refused; out-of-range toggles change
  nothing; a binary file is refused as text.
- **Switch wiring**: every switch flips and reads back through
  the same file the CLI uses; other switches survive a flip;
  multi-model defaults ON; system sound refuses to turn on
  here (no loopback tap on this system) and stays OFF, plainly.
- **Chat turn**: a stubbed brain reply comes back with the turn
  logged (owner + reply, both kept); no brain means a plainly
  labelled rule reply; a refused turn is never learned, never
  logged, and never reaches the brain; a brain failure is
  answered plainly with the words already safe.
- **Status text**: brain / multi-model / voice status formatters
  render honestly with no brain loaded and with a weak-check
  multi-model pair.
- **No personal names**: the new files (`gui/`, `wren_gui.py`,
  `tests/test_gui.py`, this doc) pass the same whole-word scan
  the packaging gate uses.
- **Window smoke test under Xvfb**: the window builds with all
  seven tabs (Chat, Memory, Tools, Switches, Models, Images,
  Projects), all ten switch checkboxes present, every real
  project SVG draws on the Canvas without the viewer giving up,
  and a raster PNG draws via Pillow.

## Full suite (no-regression check)

Baseline before the GUI work: 534 passed, 10 skipped.
After the GUI work: **561 passed, 11 skipped** (full run,
`python3 -m pytest tests/ -q`, 104 s). The +27 passed / +1
skipped is exactly the new GUI file: 27 of its tests pass
headless and the window smoke test skips without a display —
it passes separately under `xvfb-run` (28/28 there). No
regressions: the CLI is untouched and its suite stays green.

## Device-gated — not proven here, needs the real thing

- **A real display**: Xvfb proves the window builds and draws,
  not that it looks right or feels right on a real screen. The
  layout, text sizes and the Canvas fit need eyes on a real
  monitor.
- **Real microphone and speakers**: listening (`listen_once`)
  and spoken replies (`Speaker`) are wired to the real modules
  and their status paths are proven, but no phrase was actually
  heard and no reply was actually spoken here — there is no mic
  or speaker in this sandbox. Duplex echo behaviour is
  unproven here by design (it needs headphones or speakers and
  a room).
- **A real Windows run**: system sound (WASAPI loopback) is
  Windows-only and refuses plainly on Linux, as designed — it
  has not been turned on here. The Windows installer path
  (tkinter bundled with Python, `run-wren-gui.bat`) is
  unproven here.
- **A real brain reply in the window**: the chat path is proven
  with a stubbed brain; a live generation through the window
  needs a model run on the owner's machine (the CLI path it
  shares is already proven by the existing suite).
- **KiCad / OpenSCAD / real radio hardware**: the window only
  writes the files and reports hardware presence, exactly like
  the CLI — it does not run CAD or a radio, and nothing here
  changes that.

## How to run the window

`python3 wren_gui.py` (or `run-wren-gui.sh` / `run-wren-gui.bat`
after installing). Without tkinter it prints a plain message
saying how to get it (Linux: the `python3-tk` system package;
Windows: reinstall Python with Tcl/Tk) and the command-line
version still works.
