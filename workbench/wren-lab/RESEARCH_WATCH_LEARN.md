# Research — learning by watching (Wren V6 feature 5)

Researched 2026-11-08, before any implementation code was written.
Question: what can Wren honestly do when the owner says "watch me
do this", on the owner's Windows PC (T430-class) and in this Linux
sandbox? Conclusion up front: **a record-once, replay-on-demand
macro recorder honestly works; vision-based step understanding
does not, on this hardware, and was not built.**

## 1. What I read

### The pattern to learn from: Neuro Sentin (PC companion)

- `~/workspace/neuro-sentin-pc/neuro_sentin/watch_learn.py`
  (423 lines) + `tests/test_watch_learn_v8.py` (481 lines) +
  `TESTS_WATCH_LEARN_V8.md`. Sentin's design: the owner types
  each step in plain words ("click 400,300", "type hello"); the
  app verifies the screen really changed after the step (image
  hash); replay is throwaway test tasks ONLY, verified after each
  step, and stops at the first step it cannot verify. It does
  NOT read clicks/keys off the OS — "the PC has no Accessibility
  input hook built; that is Android-only today" (TESTS_WATCH_LEARN_V8.md §4).
- `~/workspace/neuro-sentin-pc/neuro_sentin/control.py`: the
  replay engine. Keyboard/mouse use pyautogui if installed,
  otherwise the step "reports honestly that the control engine
  is not installed instead of pretending". Opening a program
  uses `os.startfile` on Windows. Every action is gated by the
  control switch + Private Mode.
- `~/workspace/neuro-sentin-pc/neuro_sentin/vision_runner.py` and
  `TESTS_VISION_RUNNER.md` (read for the vision verdict below):
  the PC vision path is a real runner around a downloaded vision
  model, not bundled; each look on the T430 takes minutes.

Wren's version differs from Sentin's in one deliberate way:
Sentin replays test tasks only and never replays a real task.
Wren's brief asks for replay-on-demand of real procedures, so
Wren replays real procedures — but with a needs-you stop that
Sentin does not need (its replay never touches a real task):
any step that would buy, post, send, or log in stops the replay
and is never performed. That is the difference, and it is
enforced in `tools/watch_learn.py` (`classify_step` +
`replay_procedure`), not just documented.

### Observing a screen + input on Windows, free tools

Sources (web search, 2026-11-08):

- **Screenshots.** Pillow `ImageGrab.grab()` is the simplest
  (Windows, no extra install beyond Pillow);
  `mss` is the fast cross-platform choice (pure Python + ctypes,
  ~30–75 FPS where Pillow manages ~3–18 FPS for full-screen
  grabs). Sources:
  https://zyvop.com/how-to-take-screenshots-in-python-full-screen-full-page-and-custom-settings-x23fr
  https://copyprogramming.com/howto/python-how-to-take-a-screenshot-on-windows
  Pillow is already vendored for Wren (`wheels/linux/`,
  `wheels/win/` carry Pillow 12.2.0). `mss` is not vendored and
  is not needed: Wren only needs an occasional before/after
  hash, not a video feed.
- **Input observation.** `pynput` (current stable 1.8.1, March
  2025) gives global `keyboard.Listener` / `mouse.Listener`:
  key presses, clicks with screen coordinates, scrolls. It
  needs no admin on Windows and no Accessibility permission on
  Windows (macOS needs one; Linux needs an X session, and some
  reports say root for the uinput backend — X11 is the normal
  path). Sources:
  https://copyprogramming.com/howto/python-how-to-read-mouse-inputs-with-pynput
  https://copyprogramming.com/howto/how-to-get-mouse-up-down-moved-and-key-press-events-in-python
  https://kkemp.co.uk/writeups/keystroke-mouse-tracking.html
  `pynput` is NOT installed in this sandbox (checked:
  `import pynput` fails) and is NOT vendored. It is a plain
  `pip install pynput`. Note the honest catch in that last
  source: what `pynput` does is, mechanically, keylogging — it
  is only acceptable here because it runs only while the owner
  explicitly asked Wren to watch one named task, only on the
  owner's own machine, and the recording is stored as a plain
  file the owner can read and delete. Recording captures
  everything typed, including passwords — the module says so,
  and the docs say: do not record a login.
- **Semantic observation (what is on screen, as controls).**
  Microsoft UI Automation (UIA) + `pywinauto` (BSD, two
  backends: Win32 for legacy apps, UIA for WinForms/WPF/Qt/
  browsers) can find controls by name, class, or AutomationId
  and drive them without coordinates — `pywinauto-recorder`
  records UI actions into replayable scripts with no hard-coded
  coordinates. Sources:
  https://pypi.org/project/pywinauto-recorder/0.6.1/
  https://www.apriorit.com/qa-blog/615-qa-gui-testing-windows-python-pywinauto
  https://www.einfochips.com/blog/ui-automation-with-pywinauto-and-allure/
  This is the *better* long-term path (coordinate-free), but it
  is Windows-only, does not cover Tkinter/Java/GTK/custom-drawn
  apps, takes real learning per app, and was not built here:
  it is a second project on top of the macro recorder, and
  building it half-way would be a hollow feature. It is listed
  as future work in §6, not promised.

### Replaying steps on Windows, free tools

- **pyautogui** (0.9.54, May 2023, PyPI): `click(x, y)`,
  `typewrite`, `press`, `hotkey`, `scroll`, `screenshot`.
  Coordinates are absolute screen pixels from the top-left of
  the primary monitor. It has no idea what is at those
  coordinates, no semantic understanding, and no window
  awareness — "Hardcoded pixel coordinates break the moment a
  window moves, resizes, or someone runs the script on a
  different monitor" (codezup.com). Its `locateOnScreen`
  image-match is pixel matching unless OpenCV is installed for
  fuzzy confidence. It has a fail-safe (mouse to a corner
  aborts). Sources:
  https://pyautogui.readthedocs.io/ (via search results)
  http://codezup.com/automating-tasks-with-python-and-the-pyautogui-library/
  https://copyprogramming.com/howto/python-how-to-click-with-mouse-with-python
  `pyautogui` is NOT installed in this sandbox (checked:
  `import pyautogui` fails) and is NOT vendored. Plain
  `pip install pyautogui`. Some apps (games, elevated apps)
  ignore its simulated input; UAC-elevated windows need an
  elevated Python to drive. That is a stated limit, not a bug
  Wren can fix.

### "Learn the steps" — three different claims

(a) **Recording raw input events (a macro). Honest, works.**
    What was built. A click is a coordinate, typed text is typed
    text, a pause is a pause. It replays exactly what happened,
    on the same screen layout. It breaks when the window moves,
    the resolution changes, or a dialog appears that was not
    there during recording. The module mitigates the commonest
    break (window moved) by recording the window title per step
    and stopping the replay when the window in front is a
    different one — but it cannot know *why* a click missed.
(b) **Understanding what each step does. Much harder, not
    built.** It needs a vision model reading the screen and
    naming the control each click hits ("the Save button"), plus
    OCR to read what changed. See §2 for why that does not
    honestly work here yet.
(c) **Generalising to a new situation. Hardest, not promised.**
    Doing the same task in a different app, or with a dialog in
    a different place, needs (b) plus planning. Nothing in this
    feature claims it. A procedure learned on one screen does
    not adapt to another screen — the docs say so in plain
    words, in the module, in the GUI panel text, and in the
    replay summary.

## 2. The vision verdict: NOT built, and why

The brief asked for a vision-based step-understanding layer
*if* research shows it can honestly work. It does not, on this
hardware, for this job:

- **The smallest honest model is SmolVLM.** SmolVLM-256M needs
  under 1 GB GPU memory; SmolVLM-500M needs ~1.2 GB VRAM
  (~2 GB in fp32 on CPU); SmolVLM-2.2B needs ~4.9 GB VRAM.
  Source: Marafoti et al., "SmolVLM: Redefining small and
  efficient multimodal models", arXiv:2504.05299 —
  https://arxiv.org/pdf/2504.05299 — and
  https://pypi.org/project/pipecat-smolvlm/ (CPU RAM figures).
  The 500M scores 61.0% on OCRBench, 70.5% on DocVQA, 60.2% on
  TextVQA — decent at reading a document, not reliable at
  grounding "which button is at 400,300 and what does it do".
- **But the owner's machine has no usable GPU.** The T430-class
  Windows PC is CPU-only, and the sandbox here is CPU-only too.
  Sentin's own vision work (TESTS_VISION_RUNNER.md) already
  established the shape of this: a ~6 GB vision model takes
  1–3 minutes *per look* on the T430, and the vision model and
  the chat brain likely cannot both sit in memory at once.
  SmolVLM-500M is smaller, so a look would be faster than
  1–3 minutes — but still tens of seconds per step on a
  CPU-only machine of this class, and that figure is an
  *estimate*: no SmolVLM run was measured on the T430, and
  none was measured here (no vision model is downloaded in
  this sandbox, and downloading a ~1 GB model to "see if it
  works" would be the wrong kind of research-first).
  Watching a 10-step task at tens of seconds a step is not a
  usable watch-and-learn loop; it is a slideshow.
- **No runner exists in Wren.** Wren has a vision *slot* in the
  multi-model router (`tools/brain.py`: a vision model key
  routes to the vision slot, and a routed vision model without
  its mmproj file is refused rather than faked), but no vision
  runner, no model download, and no Models screen entry for
  one. Building the understanding layer would mean building the
  runner, the download, the switch, and the per-step look —
  a whole second feature — on top of an unmeasured speed
  claim. That is exactly the hollow feature the build law
  forbids.
- **What *is* honest for verification:** a screenshot hash
  before/after each replayed step (Pillow, already vendored).
  It proves the screen *changed*, not *what* changed — and
  the module says exactly that. It is implemented as an
  optional `capture` + `verify` path in `replay_procedure`,
  hash-only, nothing saved.

So: no vision code was written. The module's docstring, the
GUI panel text in PATCH_WATCH_LEARN.md, and this file all say
the same thing: Wren records what was done, it does not
understand what it means.

## 3. Honest scope for Wren on this hardware

| Piece | Verdict |
|---|---|
| Record clicks / keys / typed text / scrolls (pynput) | Works on Windows, no admin. `pip install pynput`. Unproven in this sandbox (not installed). |
| Record the app / window in front | Works on Windows via ctypes `GetForegroundWindow` (no install). Linux via `xdotool` when present. Best-effort; missing means "no window label", never a guess. |
| Replay clicks / keys / typing (pyautogui) | Works on Windows for normal apps. `pip install pyautogui`. Breaks if the window moved / resolution changed / target app is elevated or ignores simulated input. Unproven in this sandbox (not installed, no screen). |
| Window-mismatch guard | Built and tested (fake checker): replay stops when the window in front differs. |
| Screen-change check per replayed step | Built and tested (fake capture): hash before/after must differ, or the replay stops unverified. Real capture via Pillow `ImageGrab` — unproven here (headless). |
| Needs-you stop (buy/post/send/login) | Built and tested: the step is never performed; replay stops and tells the owner to do it by hand and resume after it. |
| Private Mode / master kill, mid-replay | Built and tested (switch flip mid-replay stops it). |
| Stop at any moment | Built and tested (stop event + `request_stop()` between steps). |
| Typed-steps fallback (no pynput) | Built and tested: the owner types/says each step in plain words. Works today, no install. |
| Vision step-understanding | NOT built — see §2. |
| UI Automation / coordinate-free replay (pywinauto) | NOT built — future work, §6. |
| Generalising to a new screen | NOT promised. |

## 4. What the sandbox actually proved (and did not)

Checked in this sandbox, 2026-11-08:
- `import pyautogui` fails, `import pynput` fails, `import mss`
  fails, `import PIL` works. Only Pillow is vendored
  (`wheels/*/pillow-12.2.0*`).
- The 44 tests in `tests/test_watch_learn.py` run headless and
  pass: event-stream recording (typing coalescing, modifier
  combos, backspace editing the buffer, scroll, delays),
  typed steps, file round-trips, the needs-you gate, window
  mismatch, stop mid-replay, Private Mode mid-replay, verified
  and unverified replay with a fake capture. What they prove
  is the *logic* — the state machine, the gates, the file
  format. What they do NOT prove is the live path: no real
  keystroke was ever observed here, no real click was ever
  replayed here, no real screen was ever hashed here. The
  tests say that in their own docstring, and the module says
  it in its docstring.
- The live path needs the owner's real Windows PC to prove:
  `pip install pynput pyautogui`, record one throwaway task
  (type into Notepad — never a real account), replay it, and
  watch the window-mismatch guard stop a replay after moving
  the window. That device test is the gate, like every other
  Wren feature.

## 5. Safety notes for the owner (plain words)

- A recording captures everything typed while watching,
  including passwords. Do not record a login. A procedure file
  holds typed text in plain words — anyone who can read the
  file can read what was typed.
- A learned procedure never runs on its own, never runs in the
  background, and never does a buy / post / send / login step.
  It stops at such a step and asks; the owner does that step by
  hand.
- Watching only ever starts when the owner asks for one named
  task. There is no always-on watcher. Private Mode stops
  watching and replaying immediately, even mid-replay.
- Procedures are plain files under `procedures/` — read them,
  edit them, delete them. Deleting the file deletes the
  procedure; nothing else remembers it.

## 6. Future work (not promised, not scheduled)

- **UI Automation replay (pywinauto / pywinauto-recorder):**
  record which *control* was clicked ("Save button") instead
  of which coordinate, so a moved window stops mattering.
  Windows-only, per-app learning curve, needs its own
  research + device proof. The macro recorder stays as the
  fallback for apps UIA cannot see.
- **Vision labelling (SmolVLM-500M, CPU):** *if* a measured run
  on the real PC shows a look takes seconds, not minutes, a
  second layer could label each recorded step with what the
  screen showed ("clicked the Save button") — as a label only,
  never as a claim the replay understands. Measure first, on
  the real machine, before promising anything.
- **Screen-region capture for verification:** Pillow `ImageGrab`
  with a region around the click, hashed, instead of the whole
  screen — cheaper and less noisy. Only after the whole-screen
  check is proven live.
