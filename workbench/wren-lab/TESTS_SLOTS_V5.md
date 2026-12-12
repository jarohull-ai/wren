# TESTS_SLOTS_V5.md — Model slots tree (V5)

Date: 2026-11-08. Worker: slots tree only (registry + music/picture
runners + CLI + Models-tab tree). No model was downloaded, nothing
was uploaded or shared, and `~/workspace/noor-helper-ai-v4/` was
not touched. `VERSION` in main.py was left alone.

## Files added
- `tools/gen_slots.py` — shared hardware gate (AVX2 + >= 8 GiB RAM +
  >= 2 cores; unknown FAILS the gate).
- `tools/image_gen.py` — picture runner (SD 1.5 / diffusers).
- `tools/music_gen.py` — music runner (MusicGen-small / transformers).
- `tools/slots.py` — slot registry (8 slots, load/release, summary).
- `tests/test_slots.py` — 57 tests (see §3).

## Files edited (surgical only)
- `main.py` — `_DEFAULT_SWITCHES` gains `music_gen` / `image_gen`
  (both False); new `cmd_slots` + `slots` subparser + dispatch.
  `VERSION` untouched.
- `gui/switches_info.py` — same two switches in `_DEFAULTS` and
  `SWITCHES` (labels/explanations imported from the runners, so the
  switch list and the runners can never disagree).
- `gui/app.py` — Models tab gains the slots `Treeview` (slot /
  model / status / RAM), Load / Release buttons for the selected
  slot, and the RAM-honest line. The existing brain + multi-model
  text is unchanged; `slots_tree_values()` /
  `format_slots_ram_line()` are pure helpers for the tests.
- `MODEL_GUIDE.md` — new §11 (music + picture slots, repos, folders,
  sizes, gate, no-singing rule). Nothing else in the guide changed.
- `tests/test_gui.py` — one assertion updated: the switch-key set
  now includes `music_gen` and `image_gen` (intentional change).

## Research (done first)
Read `~/workspace/neuro-sentin-pc/TESTS_IMAGE_MUSIC.md` and the PC
runners `gen_slots.py`, `image_gen.py`, `music_gen.py`, and ported
the PATTERN to Wren's own modules (fresh implementations, not
copy-paste): SD 1.5 (`runwayml/stable-diffusion-v1-5`, 25 steps,
~4.3 GB) as the picture pick (V37: the default changed from SD
Turbo to SD 1.5; SD Turbo stays offered as the fast 1-step
option), MusicGen-small (`facebook/musicgen-small`,
instrumental only, up to 30 s) as the music pick, same hardware
gate. Free/open models only, downloaded separately, NEVER bundled.
Honest limits are in the code and the UI copy: a picture model
will NOT run on a weak machine, MusicGen is slow on CPU (minutes
for seconds of audio), singing is NOT possible (MusicGen has no
vocals — refused plainly), T430-class machines are refused by the
gate naming the reason.

Wren differences from the PC pattern, all deliberate:
- Switches live in `self/switches.json` (a plain dict), not a
  store object — the runners read that file directly
  (`switches_path` is a test hook, same pattern as
  `tools/voice.py`), honouring master + Private Mode + their own
  switch. The registry passes a caller's `switches_path` through
  to a GEN runner for the duration of one call only, then
  restores it.
- GGUF chains are NOT duplicated: the registry reads them live
  from `tools/brain.py` `CHAINS` (`TASK_SLOTS` / `HEAVY_TASKS`
  untouched). A GGUF slot's RAM estimate reuses
  `brain.resident_cost_gb()`.
- An injected test pipeline skips the library check (the factory
  supplies the pipeline); the production path always checks
  torch/diffusers/transformers with `find_spec`, never an import.

## Tests

`python3 -m pytest tests/test_slots.py` → **56 passed, 1 skipped**
(2.2 s, no display — the skip is the live-window GUI test).
`xvfb-run -a python3 -m pytest tests/test_slots.py
tests/test_multimodel.py tests/test_gui.py` → **123 passed**.

Full regression (excluding `test_soak.py`, slow by design):
`xvfb-run -a python3 -m pytest tests/ -q --ignore=tests/test_soak.py`
→ **754 passed, 1 failed, 11 skipped** (210 s). The one failure,
`tests/test_tasks.py::test_gui_run_posts_report_in_worker_thread`,
passes alone (1.59 s) and passes with the slots/GUI/task suites
together (147 passed, 1 skipped) — its full-run output ends in a
Tcl `after`-script error for the avatar sync tick, i.e. a
destroyed-window timing flake in the long run, not a slots
regression: this work touches neither the avatar sync tick nor
the task worker thread.

Coverage: registry (all 8 slots, numbers/labels/kinds, room for
more via `register_slot`, duplicate/unknown-kind refusals),
status logic (missing model, hardware gate refuses T430-class /
low-RAM / unknown, modern PC passes via injected probe, real
sandbox probe refuses honestly — see §4), GGUF load/release
through injected server hooks (start called once, already-loaded
is a no-op, release stops it, vision refuses without mmproj and
passes it when present, no-model refuses), GEN runners' state
machine (missing model, missing library on the real path, switch
off, Private Mode, master off, empty prompt refuses without
loading, failed load cached + retried after release, no file
written on any failure path, no-network source check,
`MODEL_SHA256 = None`), clamps (picture 256–1024 px, tune 1–30 s,
prompt 500 chars), singing refuses without loading or writing a
file, real PNG bytes verified with Pillow, real 32 kHz mono WAV
verified with stdlib `wave` (64,000 frames for 2 s), CLI
commands (list/status/load/release, unknown slot, missing slot
arg, blocked when master is off, new switches default off), GUI
tree (pure helpers + live window under Xvfb: 8 rows, RAM line,
existing brain text still shown, Load with nothing selected says
so, Signal load works end to end).

Live CLI proof (this sandbox, real tree, real model files on
disk): `python3 main.py slots list` shows all 8 slots — brain /
coder / security / vision / reasoner `waiting` with their real
routed files and estimates, music / picture `disabled` (switches
off), signal `loaded` (tools ready, no resident RAM);
`slots status` reports "Loaded now (1): signal — 0.00 GB" and
"all slots at once: 36.48 GB estimated, against 7.7 GB measured
RAM"; `slots load signal` / `slots release signal` work;
`slots load nope` fails plainly with exit 1. No GGUF server was
started live (no real load was attempted).

## Live proof — and what is honestly unproven

**Proven live in the sandbox (2026-11-08):**
- The real hardware probe: AVX2 present, **7.75 GiB total RAM —
  below the 8 GiB floor, so the real gate refuses HERE too**
  (test `test_real_sandbox_probe_reports_honestly` asserts exactly
  that). The gate works; the sandbox is simply not a strong
  enough PC for these slots.
- The full runner code path end to end (load → generate real PNG
  / real WAV → release → reload on use) with injected pipelines.
- The full registry path end to end (list / status / load /
  release) with injected server hooks and injected runners.
- The GUI tree builds live under Xvfb with all 8 rows.
- torch is NOT installed in the sandbox, diffusers/transformers
  are absent, and no music/picture model files exist — so both
  runners honestly report `disabled` (switch off) on this machine
  before the library check is even reached.

**NOT proven (stated plainly, not assumed):**
- A real SD 1.5 load + generation, and a real MusicGen-small
  load + generation — no torch, no multi-GB models in the sandbox,
  and none were downloaded. The real factories
  (`_real_pipeline_factory` in both modules) are written from the
  diffusers / transformers documented APIs but have never executed.
- A real GGUF slot load through `slots load <slot>` — the server
  lifecycle is proven only through injected hooks; a real
  8B-model server start was deliberately not attempted here.
- Speeds on any real PC: all timings are published figures from
  FastSD CPU / the AudioCraft docs, not measurements.
- Windows behaviour: AVX2/RAM detection via the Windows APIs and
  `local_files_only` loading on Windows are code-reviewed, not run.
