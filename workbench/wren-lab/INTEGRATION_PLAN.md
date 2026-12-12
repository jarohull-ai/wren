# Wren V5 base — Integration Plan (avatar + hands-free)

**Status:** STUDY + COPY + PLAN ONLY. No GUI avatar or hands-free
implementation has been written. The wiring workers execute this
plan; they do not re-decide anything in it without flagging the
change back to the coordinator.

**Build tree:** `~/workspace/wren-avatar-build/` — an exact copy of
V4 (`~/workspace/noor-helper-ai-v4/`). ALL V5-base work lands here.
**The V4 tree must NOT be edited.**

**Art dependency:** the GUI wiring consumes the FIXED pieces from
`~/workspace/wren-avatar-design/pieces/` (a separate art-fix worker
is repairing them in parallel). Do NOT copy the pieces into the
build tree until the art-fix worker confirms the reassembly check
passes (see §1.5). The pieces in that directory right now are
pre-fix and must not be shipped.

**Rules carried into this plan:** no personal names in any
user-visible string, doc, or default memory row (Wren keeps its own
name); no gendered language about the owner anywhere; offline-first;
graceful errors everywhere (never a crash, never lose the owner's
words); nothing is shared, uploaded, or packaged by this work.

---

## 0. Copy verification (Step 1 — done 2026-11-08)

- Command: `cp -a ~/workspace/noor-helper-ai-v4 ~/workspace/wren-avatar-build`
- `cp` printed "failed to preserve ownership" warnings for every
  top-level directory. These are non-fatal (the sandbox user cannot
  chown) and change no file contents.
- File counts match exactly: **174 files, 22 directories** in both
  trees. `diff -r --brief` between the two trees: **clean, exit 0**.
- Symlinks: exactly **1** in each tree — `models ->
  ../noor-helper-ai/models`. It still resolves from the build tree
  (`~/workspace/wren-avatar-build/models/` lists the same GGUF
  files); **0 broken symlinks**. Note the copy therefore SHARES the
  ~23 GB of model files with the original location — it does not
  duplicate them. Do not "fix" the symlink into a copy.
- `__pycache__` and `.pytest_cache` were copied too. Harmless;
  wiring workers may delete them, they regenerate.
- `main.py status` in the build tree runs cleanly, **exit 0**:

```
Wren — Helper (WREN V3 pc)
master=True tools=True security=True network=False private_mode=False soak_digest=False system_audio=False voice=False duplex_listening=False
hardware tier (from measured RAM): small (RAM 7.7 GB)
  brain: dolphin-8b (Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf), tier medium, context 8192, output reserve 768, prompt budget 7424
  ...
memory file: self/memories.json (forever store)
```

(The `WREN V3 pc` header is the V4 tree's own label; leave it as
is — relabelling is not part of this work.)

---

## 0.1 What V4 already is (ground truth the plan is built on)

Read, not skimmed: `gui/app.py`, `gui/chat.py`,
`gui/switches_info.py`, `self/switches.json`, `tools/voice.py`,
`main.py` (`cmd_voice`, `_DEFAULT_SWITCHES`, voice parser),
`wren_gui.py`, `~/workspace/neuro-sentin-pc/TESTS_AVATAR_PC.md`,
`neuro_sentin/avatar_pieces.py` (1014 lines),
`neuro_sentin/handsfree.py`, the PC `app.py` avatar/hands-free
sections, `~/workspace/avatar-demo-app/cut_pieces.py` +
`NOTES.md`, `~/workspace/wren-avatar-design/cut_pieces_wren.py` +
`solve_poses_wren.py` + `MEASUREMENTS.md`.

V4 facts that constrain the design:

- GUI is tkinter, stdlib only. One window, `ttk.Notebook`, 7 tabs
  (Chat, Memory, Tools, Switches, Models, Images, Projects).
  `WrenGui.__init__` (`gui/app.py:185`), window `980x720`
  (`app.py:188`). Every long job goes through `_run_in_thread`
  (`app.py:202`): queue + daemon thread + `root.after(100, _poll)`,
  `done(ok, value)` called back **on the main thread**. All widget
  writes from background work must go through that pattern or
  `root.after(0, ...)`.
- Chat tab (`_build_chat`, `app.py:284`): grid layout — `chat_log`
  `tk.Text` height=24 at row 0 cols 0–2 + scrollbar col 3; `Entry`
  row 1 col 0, `Send` col 1, `Listen` col 2; hint label row 2
  (`wraplength=900`); `columnconfigure(0, weight=1)`,
  `rowconfigure(0, weight=1)`.
- `_send_chat` (`app.py:313`): `switches_info.blocked_reason()`
  gate, `chatmod.chat_turn(text)` in a thread, `_speak(reply)` on
  success. `_listen_once` (`app.py:351`): `voice_blocked_reason()`
  gate, `stt_reason` gate, `voicemod.listen_once(timeout=8.0)` in
  a thread, then `voicemod._brain_reply(text)` + `_speak(reply)`.
- `_speak` (`app.py:242`): returns at once when the `voice` switch
  is off; otherwise builds a **new `Speaker()` per reply** and
  speaks in a thread. See §1.7 — this must change to one shared
  `Speaker` instance, or the lips sync has nothing to read.
- `gui/chat.py::chat_turn(text, paths=None)` runs one owner turn
  (refusal gate → learn → retrieve → brain → log → curiosity →
  soak), never raises. Hands-free auto-send MUST go through this
  same function (via `_send_chat`), never a shortcut.
- Switches (`gui/switches_info.py`): `_DEFAULTS` (line 30) and the
  `SWITCHES` tuple of `{key, label, explanation}` (line 37) are the
  single source of truth for the Switches tab. `read_switches()`
  merges the file over the defaults. `set_switch(key, value)` (line
  164) dispatches: `voice` → `voicemod.set_voice`,
  `duplex_listening` → `voicemod.set_duplex`,
  `system_audio` → `sysaudio_mod` (with a ready-gate refusal),
  `multimodel` → `brain.set_multimodel`, `soak_digest` →
  `soakmod.set_soak`, everything else → `_write_generic` (atomic
  write via `safe_io.atomic_write_json`). `_flip` (`app.py:1147`)
  reverts the checkbox and shows a message box when a flip fails.
  `_refresh_switches` (`app.py:1139`) re-reads the file.
  **Rule: flipping a switch in the GUI and in the CLI is the same
  act on the same file — never keep a GUI-side copy.**
- `main.py::_DEFAULT_SWITCHES` (line 65) is the CLI twin of
  `switches_info._DEFAULTS` (same keys, minus `multimodel`, which
  lives in `brain.py`). The two defaults dicts MUST be kept in
  sync by hand whenever a key is added — there is no shared
  import. This is an existing wart; do not "fix" it by
  restructuring, just update both places.
- `tools/voice.py` already contains `SilenceTimer` (line 403,
  default 5.0 s, pure, clock-injected, `reset()/cancel()/due()`)
  and `MicFailureTracker` (line 366, limit 3, silence resets the
  streak) — the same shapes as the PC's `handsfree.py`. The
  hands-free loop is built from `voice.py` alone (§2).
- Raster images already render in this GUI: `_show_raster`
  (`app.py`, Images tab) uses `PIL.Image` + `ImageTk.PhotoImage`
  with a plain-`PhotoImage` fallback. That is the precedent for
  the avatar canvas (§1.4). The SVG→Canvas renderer
  (`gui/svg_render.py`) is for schematic SVGs only — do NOT use
  it for the avatar.
- There is NO avatar and NO hands-free mode anywhere in V4.
  `gui/avatar.py` / `neuro_sentin/avatar.py` (robot eye) is a
  DIFFERENT avatar (header robot eye) and is NOT the model here;
  the model is `neuro_sentin/avatar_pieces.py` (pieced full body).

Environment checked 2026-11-08 on this machine (system python3):
PIL 10.2.0 present, `ImageTk` imports, tkinter present, `vosk`
imports, numpy 1.26.4 present. **`sounddevice` imports but raises
`OSError: PortAudio library not found`** — microphone capture
cannot run on this sandbox at all (see §5, open question Q1).
V4 has NO `voices/` directory and NO `requirements.txt`; no
`pip install` list was found in `install.py` / `INSTALL-README.md`
(see §5, Q2).

---

## 1. Avatar panel

### 1.1 Target behaviour (decisions, all grounded in the PC proof)

- **Layout: beside the chat at 50/50 (Half chat, Half avatar).
  Half is the DEFAULT size.** The PC companion proved this exact
  layout live (TESTS_AVATAR_PC.md, UI wave 2026-11-07): chat 1/2,
  avatar 1/2, whole avatar fits, entry + notes visible.
- **3-way size: Big (avatar 3/4, chat 1/4), Half (50/50), Off
  (avatar hidden, chat full screen).** Segmented row
  `[Big | Half | Off]` sits ABOVE the chat and OUTSIDE the avatar
  column, so the control stays visible in all three states
  (verified `winfo_viewable` in every state on PC).
- **The AVATAR switch IS the full-screen-chat switch:** OFF =
  avatar disappears, chat goes full screen; ON = the stored size
  applies. The switch and the stored size are always written
  together, so the two can never disagree (§1.3).
- **Defaults: avatar OFF, motion OFF** — exactly the PC defaults
  (`avatar_pieces: False`, `avatar_motion: False` in PC
  `store.py`). Fresh install is OFF / Half, i.e. full-screen chat
  until the owner turns the avatar on. (The task brief asked
  whether motion defaults ON — it does not: PC defaults motion
  OFF. See open question Q5 about motion OFF also killing lips.)
- **Motion OFF = one still rest frame, no tick loop, no poses, no
  lips — no motion at all.** That is the PC renderer's literal
  rule, kept as-is, and it is the scale-both-ways answer (weak
  machine = still avatar, strong machine = motion).
- **Face never moves while speaking — lips only** (§1.6).

### 1.2 Layout mechanism (exact, with the PC layout bugs NOT repeated)

The PC UI wave found three layout bugs by live proof; the Wren
wiring must build the fix in from the start, not rediscover them:

1. **Chat widgets' requested widths drive the grid columns.**
   PC first run: chat 1175 px vs avatar 103 px in Half, because
   an 80-char `Text` and 950 px wraplength labels forced the chat
   column wide. Fix (copy it): `pack_propagate(False)` on BOTH
   column frames (cell size comes from the weight alone) and
   `width=1` on BOTH `Text` widgets (chat log and any avatar-side
   text). Note wraplengths must follow the chat column's actual
   width — add `_update_chat_wraplengths()` (PC pattern: only
   re-set a label's wraplength when it moved by >10 px, to avoid
   Configure-loop churn), re-run from the debounced resize fit.
2. **A `uniform` grid group was tried and REVERTED on PC:** with a
   zero-weight column it hands the empty column a chunk equal to
   the other column's requested width (Off: chat 787 px, avatar
   column 491 px). Use **plain weights, no uniform group**.
3. **NEVER `grid_remove()` the avatar column.** Removing and
   re-gridding a propagate-off frame collapses BOTH columns to
   1 px until the next window resize (Tk quirk, reproduced in
   isolation on PC). Off is just weights (1, 0): the column keeps
   a 1 px sliver (a gridded widget is never 0 px wide), so in Off
   the avatar frame's background is set to the tab colour to make
   the sliver invisible.

**Insertion point — `gui/app.py::_build_chat` (`app.py:284`),
rewrite as follows (small change = edit, per the build rule):**

- Above the chat body, build the **size row** (full width, in the
  Chat tab frame, NOT inside either column): three buttons
  `Big | Half | Off` (`self.avatar_size_btns`), a label
  "Big = avatar 3/4, chat 1/4. Half = half and half. Off = chat
  full screen.", and — following the PC fix #4 — the voice /
  hands-free controls move here too (see §2.4), because in Big
  the chat column is 1/4 wide and four input-row buttons would
  not fit (the last one would clip off the edge).
- Below the size row, build the **body container** (`self._chat_body`,
  a `ttk.Frame`): column 0 = chat frame, column 1 = avatar frame.
  Both frames `pack_propagate(False)`. The existing chat widgets
  (log, entry, Send, Listen, hint) move INTO the chat frame
  unchanged in behaviour; their grid stays the same relative
  layout, except `chat_log` gets `width=1` and the hint label's
  wraplength is managed by `_update_chat_wraplengths()`.
- **Minimum chat width: 300 px.** Enforce it two ways: (a) the
  avatar panel width is height-bound (see §1.4) so a short window
  cannot squeeze the chat; (b) `root.minsize(900, 620)` in
  `WrenGui.__init__` (`app.py:185`, currently only
  `geometry("980x720")`). Do NOT change the default window size —
  980x720 stays; the height-bound avatar at that size is ~250 px
  wide, which is small but honest, and a bigger default is the
  owner's verdict to seek, not a silent change (see §5, Q6).
- **Pure layout helper** (copy the PC function, same contract,
  headless-testable) — new in `gui/app.py`, next to
  `format_voice_status`:

```python
def avatar_layout(size, avatar_on):
    """Returns (effective_size, chat_weight, avatar_weight).
    Switch OFF always wins -> ("off", 1, 0). "big" -> ("big", 1, 3).
    Anything else (incl. stale "off" with switch ON) -> ("half", 1, 1)."""
```

- `_apply_avatar_layout()` (new method, PC pattern): reads
  `avatar_layout(self._avatar_size(),
  switches_info.read_switches().get("avatar"))`, sets
  `grid_columnconfigure(0/1, weight=...)`, sets the avatar
  frame background (`#080709` when showing, tab colour when Off),
  sunken/raises the size buttons, calls
  `update_idletasks()` + `_update_chat_wraplengths()`, then
  `panel.set_avatar_on(size != "off")` and
  `panel.set_motion(motion switch)`, then `_fit_avatar_panel()`
  when showing.
- `_set_avatar_size(size)` (new method, PC pattern): writes the
  avatar switch AND the stored size together (see §1.3), then
  calls `_apply_avatar_layout()`. Invalid size falls back to
  `"half"`.
- `_fit_avatar_panel()` (new method, PC pattern, debounced
  250 ms on resize): panel width =
  `min(column_width - 12, int(avail_height * 1120 / 2240))`,
  clamped to [80, 600]. The puppet is tall (1120x2240, ~1:2), so
  **tab height binds, not column width** — in Big at 1280x900 the
  PC avatar was the same pixel size as in Half; a taller window
  is what makes it bigger. Rebuild the panel (new
  `PuppetRenderer` width) only when the fitting width moves by
  >12 px, re-applying speaking/listening state at once.
- Also copy the PC pre-existing-wart fix if it bites here: the
  chat box must take leftover space (`height=1` on the log
  `Text`, NOT height=24) so the entry row is never crushed when
  the tab is short. Verify at 1024x720 in the live proof.

### 1.3 Switches + stored size (exact write contract)

New switch keys (Wren names — the PC keys `avatar_pieces` /
`avatar_motion` are the PC companion's; Wren uses its own short
keys, registered in the same places):

| Key | Kind | Default | Meaning |
|---|---|---|---|
| `avatar` | boolean switch | `False` (OFF) | Full-body avatar beside the chat; OFF = chat full screen |
| `avatar_motion` | boolean switch | `False` (OFF) | Idle sway, expressions, wave, lips; OFF = one still rest frame, no motion at all |
| `avatar_size` | stored string, NOT a switch | `"half"` | `"big"` / `"half"` / `"off"` |

Registration — three places, all three, or the GUI and CLI
disagree:

1. `main.py::_DEFAULT_SWITCHES` (line 65): add
   `"avatar": False, "avatar_motion": False,` and
   `"avatar_size": "half",` — note `avatar_size` is a string in a
   dict otherwise full of booleans; `switches()` merges it
   through unchanged, same as PC's `store.data`.
2. `gui/switches_info.py::_DEFAULTS` (line 30): same three
   entries. `read_switches()` then returns them merged.
3. `gui/switches_info.py::SWITCHES` (line 37): two new entries
   (NOT `avatar_size` — the size is set by the segmented row,
   not a checkbox):
   - `{"key": "avatar", "label": "Avatar beside the chat",
     "explanation": "Shows the full-body avatar beside the chat
     window, drawn from the pieced art. Off means the chat takes
     the whole window. The avatar is a local picture — it reaches
     for no microphone, camera, screen or network."}`
   - `{"key": "avatar_motion", "label": "Avatar motion",
     "explanation": "Idle sway, expressions and the wave, and lips
     that move while speaking. Off means one still picture — no
     motion at all. Turn it off on a weak machine."}`
   Plain-language explanations, no personal names, no gendered
   language. (PC's exact labels are in TESTS_AVATAR_PC.md for
   reference; the Wren wording above is the proposal — keep the
   meaning, the wiring worker may tighten the words.)
4. `gui/switches_info.py::set_switch` (line 164): add a branch
   BEFORE the generic fall-through. The two avatar switches are
   plain on/off switches, so they can go through `_write_generic`
   — BUT the avatar switch must also keep the stored size in
   sync, exactly like PC's `_toggle` hook. Put the sync in the
   GUI (`WrenGui._flip` / a new `_on_avatar_toggle`, see below),
   NOT in `set_switch`, so the CLI flip stays a plain flip and
   the size rule lives in one place:
   - GUI toggle ON with stored size `"off"` → store `"half"`.
   - GUI toggle OFF → store `"off"`.
   - After either, call `_apply_avatar_layout()`.
   - The segmented row (`_set_avatar_size`) writes BOTH together:
     Big/Half → `set_switch("avatar", True)` + store
     `avatar_size = size`; Off → `set_switch("avatar", False)` +
     store `avatar_size = "off"`; then `_apply_avatar_layout()`.
     Use one atomic write of `switches.json` for the pair where
     possible (read-modify-write via `safe_io.atomic_write_json`,
     same helper `_write_generic` uses) so a crash between the two
     writes cannot strand them apart; the `avatar_layout()`
     fallback (stale `"off"` + switch ON → Half) is the belt.
   - `set_switch` must REJECT unknown keys already (it does:
     `"There is no switch called %r."`) — `avatar_size` is not a
     switch key and must never be flipped as one. Add a small
     helper in `switches_info.py`: `set_avatar_size(size,
     switches_path=None)` that validates against
     `("big", "half", "off")`, defaults unknown to `"half"`, and
     writes the string atomically. Both the GUI row and any CLI
     use go through it.
5. `self/switches.json` in the build tree: add the three keys to
   the shipped file so a fresh checkout reads them without
   relying on defaults (defaults still cover old files missing
   them — `read_switches` merges over `_DEFAULTS`).

**Private Mode note (copied from the PC decision, do not
re-litigate):** the avatar switches are display, not access.
Private Mode does NOT blank a picture already on screen — the
avatar reaches for nothing. `blocked_reason()` is unchanged.
The layout reads the switch directly, not through any
`allowed()` gate. Hands-free, by contrast, IS killed by Private
Mode (§2.5).

### 1.4 Where the pieces live + how the avatar is drawn

**Piece location (proposal):**

```
gui/avatar/                  # NEW package in the build tree
    __init__.py              # re-exports AvatarPanel, AVATAR_SWITCH, MOTION_SWITCH
    wren_avatar.py           # NEW — renderer + panel (port of PC avatar_pieces.py, §1.4.1)
    pieces/                  # NEW — the 11 FIXED PNGs, copied from
                             # ~/workspace/wren-avatar-design/pieces/ AFTER the
                             # art-fix worker confirms the reassembly check
        wren_legs.png        wren_torso.png
        wren_head.png        wren_mouth.png
        wren_arm_upper_l.png wren_arm_fore_l.png wren_hand_l.png
        wren_arm_upper_r.png wren_arm_fore_r.png wren_hand_r.png
        wren_hand_r_thumbup.png
```

- Piece filenames stay EXACTLY as the cutter writes them
  (`wren_*.png`). Do not rename — the solver, the cutter, and
  the renderer all agree on these names.
- The GUI wiring consumes the FIXED pieces from
  `~/workspace/wren-avatar-design/pieces/`. Copy them with
  `cp` (not a symlink — the build tree must stand alone) and
  record md5s in the wiring report. Re-run the cutter's
  reassembly check after copying: pieces composited in Z_ORDER
  must match the source transparent PNG (see
  `cut_pieces_wren.py` reassembly section). If the check fails,
  stop and report — do not ship mismatched pieces.
- The still-portrait option (`show_still` / `show_pieces` on PC)
  is OUT OF SCOPE for Wren V5 base: Wren has no approved still
  portrait file. The panel slot holds the pieced avatar only.
  Do not invent a portrait, do not reuse the PC companion's
  portrait. If a still option is wanted later, it needs its own
  art decision.

**Drawing mechanism: PIL images via ImageTk on a tkinter
Canvas — the PC `AvatarPanel` pattern, NOT the SVG renderer.**

- `wren_avatar.py` ports `neuro_sentin/avatar_pieces.py`
  (1014 lines) to Wren's rig. Port, do not import: the Wren
  tree must not depend on the PC companion's package (native
  platform law — each build stands alone; the PC code is the
  model, not a dependency). Copy the file, then adapt the
  constants (§1.4.1). Keep the PC module's structure
  (pure functions → `PuppetRenderer` → `AvatarPanel`) so the PC
  tests can be ported alongside it.
- `PuppetRenderer(assets_dir, width)`: loads the 11 PNGs, scales
  once per width (LANCZOS), pads each piece into a SQUARE frame
  (half-side = farthest pivot-to-corner distance + 2 px —
  rectangular frames CLIP when arms rotate ~180°, proven on PC),
  caches transforms quantised (angle 0.5°, scaleY 0.002, FIFO
  cap 256), composites with PIL, returns an RGBA image.
- `AvatarPanel(parent, width, assets_dir)`: owns a `tk.Canvas`
  (background `#080709`, `highlightthickness=0`, `bd=0`), shows
  each frame with a single `create_image` + `itemconfig`
  (keep the `PhotoImage` reference alive on `self._photo` —
  the classic Tk garbage-collection trap; the Images tab already
  does this with `self._photo`).
- **Resampling: BILINEAR, never BICUBIC.** Measured on PC:
  BICUBIC affine transforms cost ~190 ms each (11 pieces =
  2.2 s/frame — unusable for a 10 fps idle tick); BILINEAR is
  ~10x faster and the rest composite still matches the source
  well under 1%. BICUBIC also rings at sharp alpha edges and
  bled a faint halo onto the face next to the moving lips.
- **Weight shift is folded INTO the per-piece angles/pivots,
  never a whole-canvas rotation.** PC proved a canvas rotation
  bled the lips onto the face through resampling (up to 99
  summed channel diff on face pixels next to the lips).
- **Tick: 100 ms (10 fps) via `canvas.after`,** same as PC.
  Warm-cache idle frame measured ~5.6 ms isolated on PC
  (71.9 ms under heavy parallel load — the renderer is cheap,
  the load was not). Live Tk idle CPU 2.4% over 60 s on PC.
  Re-measure on the Wren rig in the live proof; do not quote
  the PC numbers as Wren numbers.
- **Panel sizing is HEIGHT-bound** (§1.2): puppet 1120x2240
  (~1:2). Canvas size = renderer `img_w` x `img_h` (width +
  margins). Include the PC shadow ellipse under the feet if the
  port carries it — check `SHADOW_RECT` in the PC module and
  re-derive it for Wren's feet from MEASUREMENTS.md, do not copy
  the PC numbers blindly.
- Import guard in `gui/app.py` (PC pattern): import
  `AvatarPanel` in a `try/except`; if Pillow is missing the
  avatar is unavailable and the chat still works (avatar switch
  then refuses plainly — see §5, Q2). The avatar must never be
  able to break the chat tab.

#### 1.4.1 Wren rig constants (the port's edit list — everything else stays PC)

Source art: `signal-wren-full-body-transparent.png`,
**puppet 1120 x 2240** (NOT 1136 wide like the PC rig).
All coordinates from `~/workspace/wren-avatar-design/
MEASUREMENTS.md` and `solve_poses_wren.py` — nothing here is
guessed. The wiring worker copies these verbatim and verifies
them against `solve_poses_wren.py` SPECS before rendering:

```python
PUPPET_W, PUPPET_H = 1120, 2240
# PieceSpec: (srcX, srcY, srcW, srcH, pivotSrcX, pivotSrcY)
SPECS = {
    "legs":      (280, 1450, 560, 790, 560, 2190),
    "torso":     (311,  600, 500, 850, 560, 1180),
    "armUpperL": (280,  560, 220, 440, 395,  665),
    "armForeL":  (270,  910, 170, 390, 353,  977),
    "handL":     (265, 1280,  85, 150, 312, 1290),
    "armUpperR": (620,  560, 220, 440, 725,  665),
    "armForeR":  (680,  910, 170, 390, 767,  977),
    "handR":     (770, 1280,  90, 150, 808, 1290),
    "head":      (360,   20, 410, 630, 560,  635),
    "mouth":     (524,  495,  80,  28, 563,  495),
}
# handRThumbup: same rect/pivot as handR.
Z_ORDER = ["legs", "torso", "armUpperL", "armForeL", "handL",
           "armUpperR", "armForeR", "handR", "head", "mouth"]
# Joints: shoulders (395,665)/(725,665); elbows (353,977)/(767,977);
# wrists (312,1290)/(808,1290); neck pivot (560,635);
# mouth centre (563,504).
```

- **POSES: use Wren's own solved angles from
  `solve_poses_wren.py::POSES` + `WAVE_FINAL` — NOT the PC
  `POSES` dict.** Same nine names + wave
  (`shrug, folded, hips, thumbs, point, clap, think, open,
  heart, wave`), same tuple shape
  `(shoulderL, bendL, wristL, shoulderR, bendR, wristR,
  head_tilt, clap_flag)`, but Wren's numbers: think is the
  re-solved v2a (wrist (745,540), elbow across the chest,
  fingers DOWN, head tilt +7° — fingers-up hides behind the
  hair and is a known failure, not shipped); point is ACROSS
  the body (straight outward is impossible, wrist would land
  off-frame); shrug and open are PARTIAL (shoulder caps are
  part of the torso and cannot rise / straight T-spread is
  impossible); thumbs is classic (shoulder −30, bend −141.9,
  wrist +90 in FK terms).
- **Sign convention — READ THIS BEFORE PORTING THE FK:**
  Wren's FK uses positive = visually clockwise; PIL
  `Image.rotate()` uses positive = counter-clockwise.
  Worker B's "−90" in PIL terms IS +90 in FK terms (proven by
  the render in `solve_poses_wren.py` comments). The port must
  carry the PC `_rotate_about` sign handling and verify it with
  the wrist-on-target test (§1.8) — a flipped sign detaches
  hands, exactly like the PC v2 FK bug (293 px off).
- **FK rule (PC rule 3, unchanged):** the wrist is the elbow
  PLUS the rest forearm vector rotated by the total angle
  (shoulder + bend). Never rotate the OLD wrist point about the
  NEW elbow.
- **Wave:** corrected staged raise OUT to the side (right wrist
  (870,445), elbow out (1036,714), fingers UP), never inward
  across the chest. 2.6 s (`WAVE_MS = 2600`). Port
  `wave_angles(p)` from PC and re-derive the staged envelope
  from `solve_poses_wren.py` / the demo's `wave_angles`.
- **Idle:** breathing torso + head tilt + weight shift about
  the feet + small arm sway. Feet planted, no whole-body bob.
  Port `idle_*` pure functions and re-derive amplitudes from
  the Wren solver's render checks if the PC numbers look wrong
  at Wren's scale — the numbers are time-functions, verify by
  looking at the renders, not by assuming.
- **Thumbs-up hand swap:** `handRThumbup` shows ONLY while the
  THUMBS pose is the current pose; every restore path gives the
  normal hand back (port `hand_piece_for` verbatim).
- **No jaw anywhere:** no file, no piece, no code reference.
  The old jaw caused a black line across the face (demo v3);
  lips-only replaced it (demo v4).

### 1.5 Expression wiring (which module picks, the ~1/8 roll)

Port the PC picker verbatim into `wren_avatar.py`
(`strong_match`, `pick_expression`, `RANDOM_CHANCE = 1/8`,
`MIN_GAP_MS = 4000`, `EXPRESSIONS` in the same order —
the random path indexes into this order, keep it stable):

- `strong_match(reply_text)`: first match wins; reads ONLY
  the companion's own reply text, never the owner's message.
  Keep the PC match table (shrug "I don't know…", think "let
  me think…", thumbs agreement — "not exactly" is NOT
  agreement, wave short greeting <100 chars only, clap
  celebration, heart "I promise…", point "look at…", folded
  refusal, hips "all done…", open welcome — plain "welcome" is
  NOT enough, "you're welcome" must not open arms on every
  thank-you).
- `pick_expression(reply_text, roll, pick, now_ms,
  last_played_ms, last_expression)`: strong matches win but
  never sooner than 4 s after the last expression (a pose takes
  3.2 s); otherwise the 1/8 roll decides; the random path never
  repeats the last expression twice in a row.
- `AvatarPanel` API (same names as PC — the wiring worker uses
  them, the tests target them):
  `show_pieces()`, `set_expression(name)`, `set_speaking(bool)`,
  `set_motion(bool)`, `set_avatar_on(bool)`,
  `set_listening(bool)`, `pick_for_reply(text)`,
  `request_expression_for_reply(text)`, `stop()`.
  (`show_still()` is NOT ported — no still portrait, §1.4.)
- **Call site — exactly one place per reply path.** In
  `gui/app.py::_send_chat`'s `_done` (after the final reply
  text is appended, before/after `_speak` — order: append,
  request expression, speak), add:

```python
if hasattr(self, "_avatar_panel") and self._avatar_panel is not None:
    self._avatar_panel.request_expression_for_reply(result.get("reply") or "")
```

  Same single call in `_listen_once`'s `_done` (after the heard
  reply is appended) and in the hands-free reply path (§2.4).
  Call it **once per final reply**, with the reply text only.
  Never call it with the owner's message, never per sentence,
  never per partial. A pose never starts while another pose/wave
  is playing, while motion is off, while the avatar is off —
  `set_expression` refuses those and returns False; that is
  correct, not a bug.
- Pose timing: 3.2 s (`POSE_MS = 3200`: ease in ~0.6 s, hold
  ~2 s, ease out ~0.6 s); wave 2.6 s. While a pose runs, the
  idle animator leaves BOTH arms alone; head and torso keep
  their idle motion.

### 1.6 Lips animation (mouth piece overlay, scaleY, pivot top edge)

- **Mouth piece:** `wren_mouth.png` (80x28, lips only), drawn
  ABOVE the head at exactly its cut position (source box
  x 524–603, y 495–522; centre (563,504); pivot top-centre
  (563,495)). The head piece has the mouth erased and inpainted
  with the face's own porcelain tone (per-column vertical
  interpolation between rows y=494 and y=520), so at rest the
  composite matches the source. **The face, chin and head never
  move while speaking — only the lips.**
- **Motion:** lips stretch open vertically, `scaleY = 1.0 +
  open01 * 0.65` (1.0 → 1.65), pivot at the TOP edge of the
  lips, so they stretch open downward. `open01` cycles
  ~190 ms (`MOUTH_CYCLE_MS = 190`, `mouth_open01(t_ms)` pure
  function of time). Port `mouth_open01`, `mouth_scale_y`,
  `estimate_speak_ms` (~15 chars/sec, minimum 1.5 s) from PC.
- **The lips follow the head's gentle idle tilt:** their centre
  is rotated about the neck pivot (560,635) by the same head
  tilt angle, applied as a translation each frame, so they stay
  glued to the face (demo v4 rule; the Wren solver already does
  this in `render()` — `mouth_tr` from `rot_point(NECK,
  MOUTH_C0, head_tilt)`).
- **Drive:** `panel.set_speaking(True/False)`. Source of truth
  is the real TTS state. Two mechanisms, both required:
  1. **Direct:** `_speak` sets speaking True when speaking
     starts and False in its `_done` (see §1.7 — this needs the
     shared `Speaker` instance). The estimated-duration
     fallback (`estimate_speak_ms`) stops the lips if a done
     callback is ever lost, so lips can never cycle forever.
  2. **Sync tick:** a 200 ms GUI tick (`_avatar_sync_tick`,
     `root.after(200, ...)` self-rescheduling, change-gated —
     `set_speaking` renders a frame, so calling it every tick
     while speaking would recompose for no reason) pushes
     `self._speaker.speaking` into the panel. PC pattern;
     `_toggle_handsfree` also syncs at once, not only on the
     next tick.
  - `set_speaking` is a no-op while motion is off or while
    listening (the listening pause owns the frame then).
- **Honest label:** the demo/app copy says plainly the mouth
  moves with speech as simple open/close, not true lip-sync
  (demo v4 label: "Mouth moves with speech — simple
  open/close, not true lip-sync"). Do not claim visemes.

### 1.7 Speaker instance (prerequisite for lips + hands-free pause)

`WrenGui._speak` (`app.py:242`) currently builds a new
`Speaker()` per reply, so nothing persists to read
`.speaking` from. Change (edit, in `__init__` + `_speak`):

- `__init__`: `self._speaker = voicemod.Speaker()` once.
  Add `self._avatar_last_speaking = False`,
  `self._avatar_last_listening = False`,
  `self._avatar_panel = None`, `self._handsfree_on = False`,
  `self._avatar_fit_after_id = None`.
- `_speak(text)`: use `self._speaker` (same
  `speak_all` call, same background-thread shape via
  `_run_in_thread`). Set the panel speaking True at start and
  False in `_done` (belt), with the 200 ms sync tick as
  braces. Start the sync tick once in `__init__`
  (`self.root.after(200, self._avatar_sync_tick)`).
- `Speaker.stop()` exists (ends speaking between sentences);
  duplex never calls it (it finishes what it is saying, by
  design). The hands-free pause (§2.5) does NOT stop the
  speaker — it waits for it to finish.

### 1.8 Avatar tests (wiring workers write these; the plan states what must pass)

New file `tests/test_wren_avatar.py` (headless where possible —
port `neuro_sentin-pc/tests/test_avatar_pieces.py`, 32 tests,
and `test_avatar_ui.py`, 13 tests; adapt constants to Wren):

- FK: wrist on solved target within 1 px for every pose at hold;
  segment lengths within 1 px at 5 keyframes x 9 poses; wave
  full-raise elbow/wrist on target; old v2 FK-bug regression
  guard (buggy formula >100 px off).
- Frame check (numpy): every opaque pixel of every arm piece
  stays inside the 1120x2240 puppet for all 9 poses at hold and
  for the wave over its steps, wag extremes included.
- Picker: all strong matches (incl. the negative guards:
  "not exactly" is not agreement; long greeting does not wave;
  "you're welcome" does not open arms); 4 s gap blocks even
  strong matches; roll ≥ 1/8 blocks; roll < 1/8 picks; random
  path never repeats the last expression.
- Render: rest composite vs source — fully-opaque pixels
  differing >30 summed must be well under 1% (PC measured
  0.118%); mouth band has no near-black line and matches the
  source within 2%; face still while speaking (same instant,
  lips closed vs fully open — nothing outside the lips' swayed
  footprint changes); thumbs-up render uses the thumbup hand,
  rest uses the normal hand; no jaw anywhere (no file, no
  piece, no code reference).
- Motion-off frame is pure rest (all angles 0, torso 1.0, lips
  shut).
- Layout (headless): `avatar_layout()` — OFF wins for any size,
  Big is 1:3, Half is 1:1, stale "off" size with switch ON falls
  back to Half, unknown size falls back to Half; fresh switches
  are OFF / Half; `avatar_size` survives a restart.
- Live proof (Xvfb, new driver
  `live-test/drive_avatar_wren.py`, adapted from PC
  `live-test/drive_avatar_ui.py` + `drive_avatar_pieces.py`):
  off-fresh (chat full screen, size row visible), half-rest
  (whole avatar fits, entry + notes visible), idle, shrug
  through the real reply path, speaking (lips live),
  listening-paused (tick stopped — asserted), motion-off-still,
  big-rest, off-full-chat (size row STILL visible), switches-tab
  ON from Off → Half, 1024x720. Every render LOOKED at by the
  worker; screenshots kept under `live-test/avatar-wren/`.
  PC's live numbers (42 PASS, 0 FAIL) are the bar, not a
  guarantee — Wren's run must pass on its own rig.

---

## 2. Hands-free modes (CLI + GUI)

Two modes, side by side, same loop otherwise. **Mode 1
auto-sends after FIVE seconds of silence; Mode 2 after SEVEN.**
Default mode is **5s**. Hands-free is OFF by default (no switch
is on until the owner starts it — it is a session state, not a
persisted ON).

### 2.1 What already exists (reuse — do not rewrite)

From `tools/voice.py` (all staying exactly as-is unless §2.2
says otherwise):

| Piece | Location | Reuse as |
|---|---|---|
| `listen_once(timeout=5.0, ...)` → `(ok, text, reason)` | `voice.py:444` | The per-phrase listener. Mic opened fresh per phrase, closed in `finally` — never left open. Silence = `(False, "", "")`, not an error. A started phrase gets the full `PHRASE_TIME_LIMIT` (30 s) — the timeout only bounds waiting for speech to START. |
| `SilenceTimer(seconds, clock)` | `voice.py:403` | The auto-send timer. Instantiate with **5.0** (mode 5s) or **7.0** (mode 7s). Pure + clock-injected, already unit-tested. |
| `MicFailureTracker(limit=3)` | `voice.py:366` | Dead-mic guard. Silence resets the streak; 3 real failures in a row → plain disable message, loop stops itself. |
| `Speaker` / `speak_all` | `voice.py:602` | Spoken replies when Voice is on. Never raises; failure is `last_error` + text still shown. |
| `_brain_reply(text)` | `voice.py:1027` | Reply for a heard phrase (refusal check, then brain, plain failure sentence). The GUI hands-free path should use `chatmod.chat_turn` instead (§2.4) so turns are learned/logged like typed turns; the CLI path keeps `_brain_reply` like `voice listen` does today. |
| `VoiceLoop` | `voice.py:1068` | The listen → reply → speak → repeat loop, switch re-check before every turn, duplex branch with `pending_input`. **Study it; do not subclass it blindly** — see §2.2 for why a dedicated loop is cleaner. |
| `DuplexSession` / `live_capture_speak` / `run_duplex` / `echo_detected` / `finish_turn` | `voice.py:909–1027` | Listen-while-speaking in duplex mode only (§2.5). Echo rule: ≥3 shared content words making up ≥half of what was heard → labelled echo, never answered. |
| `voice_blocked_reason()` | `voice.py:138` | Master OFF / Private Mode / Voice OFF. The loop re-checks it before every turn — that is what kills hands-free mid-session when Private Mode flips on. |
| `voice_status()` / `stt_status()` | `voice.py:1050/195` | Gates + status text. Hands-free refuses plainly (never fakes) when Vosk / model / mic library is missing. |

From the PC companion (`neuro_sentin/handsfree.py` +
`app.py::_toggle_handsfree` / `_handsfree_loop` /
`_handsfree_tick`): the LOOP SHAPE only — per-iteration
mic/Private-Mode re-check, pause-while-speaking
(`timer.cancel()` + sleep 0.5), heard phrase → insert into
entry + `timer.reset()`, no new phrase + non-blank entry +
`timer.due()` → auto-send + `timer.cancel()`, failures counted
by `MicFailureTracker`, disable message shown via
`root.after(0, ...)`. **Do NOT import or copy
`handsfree.py` itself:** it duplicates `SilenceTimer` /
`MicFailureTracker` / `listen_once` that Wren already has in
`voice.py`, and its `listen_once_with_audio` retains waveforms
in RAM for voice sessions — Wren's rule is the opposite (audio
is transcribed and dropped at once; `voice.py` docstring).
Wren's loop is built from `voice.py` primitives.

### 2.2 What must be ADDED in `tools/voice.py`

1. **Live partials — the one gap in `listen_once`.**
   `listen_once` ALREADY computes partial text every chunk
   (`_recognizer.PartialResult()` in the `else` branch) but
   uses it only to detect that a phrase started, then throws
   it away. Add an optional callback parameter — signature:
   `listen_once(timeout=5.0, _stream=None, _recognizer=None,
   _model_dir=None, _clock=None, on_partial=None)`.
   - Whenever a non-empty partial arrives, call
     `on_partial(partial_text)` (in the listening thread; the
     GUI wraps it in `root.after(0, ...)` — see §2.4).
   - The callback MUST NOT change any return value, timeout,
     or mic handling. Existing callers (GUI `_listen_once`,
     CLI `voice listen`, `VoiceLoop`) pass nothing and behave
     exactly as today. `test_voice.py` must pass unmodified.
   - Honesty note for the wiring worker: Vosk `PartialResult`
     is an evolving hypothesis, not word-by-word final text —
     the PC doc says "Vosk gives FINAL phrases, not
     word-by-word partials". The partial display is a live
     hypothesis that gets replaced, never a transcript. The
     GUI shows it as such (it fills the entry box; the final
     phrase is what sends).
2. **A dedicated hands-free loop — new class `HandsFreeLoop`
   in `tools/voice.py`, after `VoiceLoop`.** Do NOT bolt this
   onto `VoiceLoop.run()`: that loop has no partial channel,
   no silence timer, and no entry-box/auto-send concept, and
   its duplex `pending_input` flow would tangle with the
   timer. `HandsFreeLoop` is small and explicit:
   - `__init__(self, mode="5s", listen_fn=None,
     reply_fn=None, speak_fn=None, on_partial=None,
     on_phrase=None, on_auto_send=None, switches_path=None,
     headphones=None, duplex=None, stop_event=None,
     listen_timeout=5.0)` — all listen/reply/speak functions
     injectable exactly like `VoiceLoop`, so the loop is
     testable with no microphone or speakers.
     `mode` must be `"5s"` or `"7s"` (anything else → `"5s"`).
     `silence_seconds` is 5.0 or 7.0 from the mode.
     `duplex` defaults to `duplex_enabled(switches_path)`
     (same as `VoiceLoop`).
   - `stop()` — sets the stop event. `running` property.
   - `run()` — the loop (see §2.3). Returns a summary dict
     like `VoiceLoop.run`: `{turns, heard, spoken,
     stopped_reason}`. Never raises for a missing mic, dead
     TTS, or failed brain — those are reported in the summary.
   - The silence timer is owned by the loop
     (`SilenceTimer(self.silence_seconds)`). It resets on
     every partial AND every final phrase (any speech activity
     means the owner is still talking); it fires only after
     N seconds with no activity AND the entry/buffer is
     non-blank (blank guard — never auto-send an empty
     message).
   - The loop re-checks `voice_blocked_reason()` before every
     listen iteration (Private Mode kill, §2.5) AND checks the
     stop event after every `listen_once` return (a listen
     blocks at most one phrase — up to 30 s once speech has
     started — so the kill bites within one phrase; that bound
     is honest and must be stated in the UI copy, not hidden).
3. **Mode persistence — one string + one boolean in
   `switches.json`** (see §3). Helpers in `voice.py`:
   `handsfree_mode(switches_path=None) -> "5s" | "7s"` (reads
   the stored string, defaults `"5s"`) and
   `set_handsfree_mode(mode, switches_path=None)` (validates,
   atomic write). The GUI radiobuttons and the CLI `--mode`
   both go through these — one write path, like the voice
   switch setters.
4. **No new dependencies.** No new imports in `voice.py`
   beyond what is there (`threading`, `time` already
   imported). No network, no cloud STT, ever (PC removed its
   Google path 2026-11-05; Wren never had one).

### 2.3 The loop, step by step (both modes — only the timer differs)

```
timer = SilenceTimer(silence_seconds)   # 5.0 or 7.0
failures = MicFailureTracker()          # limit 3
buffer = ""                             # current un-sent text (mirrors the GUI entry)
while not stop_event.is_set():
    reason = voice_blocked_reason()     # master / Private Mode / Voice — re-checked EVERY turn
    if reason: stopped_reason = reason; break
    if duplex: (same gate as VoiceLoop — duplex_status() must be clear,
                else stopped_reason = that reason; break)
    if speaker is speaking (non-duplex):     # pause while speaking
        timer.cancel()
        sleep(0.5)
        continue
    ok, text, listen_reason = listen_fn(listen_timeout, on_partial=...)
        # on_partial(partial): timer.reset(); on_partial callback out
        #   (GUI: replace entry content with the partial hypothesis)
    if stop_event.is_set(): break
    if not ok:
        if listen_reason:                   # REAL failure, not silence
            msg = failures.note(False, listen_reason)
            if msg: stopped_reason = msg; break
            continue
        failures.note(False, "")            # silence — resets streak
        # no new phrase: maybe auto-send
        if buffer.strip() and timer.due():
            on_auto_send(buffer)            # GUI: _send_chat path; CLI: _brain_reply + print
            buffer = ""
            timer.cancel()
        continue
    failures.note(True)
    text = text.strip()
    if not text: continue
    buffer = (buffer + " " + text).strip() if buffer else text
    on_phrase(text)                         # GUI: append final phrase to entry + chat log "Heard:"
    timer.reset()
    # NOTE: a final phrase does NOT send by itself. Sending happens
    # only via the silence timer (or the owner pressing Send / typing).
    # Nothing sends silently: every auto-send is announced in the chat
    # log ("Heard: ..." then the reply) and goes through chat_turn.
    # --- duplex branch (duplex switch ON) ---
    # After each reply is spoken, the duplex path (live_capture_speak /
    # DuplexSession, as in VoiceLoop._duplex_turn) captures while
    # speaking; anything heard during it becomes pending_input and is
    # answered next WITHOUT listening again; echo is labelled, never
    # answered (finish_turn / echo_detected).
```

- **Spoken replies when Voice is on:** after an auto-send (or a
  manual Send during hands-free), the reply is spoken exactly
  like a typed reply (`_speak` in the GUI; `speak_fn` in the
  CLI). If Voice is off, hands-free cannot start at all —
  `voice_blocked_reason()` refuses ("Voice is OFF — turn it on
  before listening or speaking."). Text replies still appear on
  screen either way.
- **No mic left open after the session:** the mic is opened
  fresh inside each `listen_once` and closed in its `finally`.
  Stopping (Stop button, Ctrl-C, Private Mode, dead mic) ends
  the loop; the current listen finishes at most at its phrase
  bound and the mic is closed by the listener itself. The GUI
  Stop handler also calls `panel.set_listening(False)` (§1.6
  pause release) and the CLI prints "The microphone is closed."
  (same wording as `voice listen` today).
- **Session end forgets nothing it should keep and keeps
  nothing it should forget:** heard text that was sent becomes
  a normal chat turn (learned + logged via `chat_turn`); a
  partial that never became a phrase is discarded; no audio is
  kept anywhere, ever.

### 2.4 GUI wiring (exact control + insertion points)

**The control — in the size row, NOT the input row** (PC fix
#4: in Big the chat column is 1/4 wide and the input-row
buttons would not fit). In `_build_chat` (`app.py:284`), in
the size row built in §1.2, add after the size buttons:

- A mode choice: two `ttk.Radiobutton`s, text `"5s"` and
  `"7s"`, bound to `self.handsfree_mode_var`
  (`tk.StringVar(value="5s")`, initialised from
  `voicemod.handsfree_mode()` in `__init__`). Label before
  them: `"Hands-free silence:"`. Each radiobutton's command
  calls `voicemod.set_handsfree_mode(value)` (persist the
  pick at once, so CLI and GUI agree) and updates the status
  line. The radios stay enabled while hands-free is OFF;
  while it is ON they are disabled (changing mode mid-session
  would strand the running loop's timer — stop first, then
  change; the status line says so if the owner tries).
- A Start/Stop toggle button: `self.handsfree_btn`,
  `ttk.Button`, text `"Hands-free"` / `"Stop hands-free"`,
  command `self._toggle_handsfree`. Next to it, the existing
  `Listen` button stays where it is (input row) for one-shot
  listening — the two do not replace each other.

**New methods on `WrenGui` (`gui/app.py`):**

- `_toggle_handsfree()` — mirrors PC `_toggle_handsfree`:
  - If ON → turn OFF: `self._handsfree_on = False`,
    `self._handsfree_loop.stop()`, button text back to
    `"Hands-free"`, mode radios re-enabled,
    `panel.set_listening(False)` (resume idle at once via
    `_avatar_sync_now()`), status "Hands-free off — the
    microphone is closed."
  - If OFF → gates, in order, each with a plain message in the
    chat log (never a silent refusal): `voice_blocked_reason()`
    (Voice off / master off / Private Mode); `stt_status()`
    (Vosk/model missing); `mic_available()` false (no capture
    library). Then `self._handsfree_on = True`,
    `panel.set_listening(True)` at once (D2 mitigation — the
    idle tick stops the moment the mic goes hot, not on the
    next 200 ms tick), button text `"Stop hands-free"`,
    radios disabled, and start a daemon thread
    (`threading.Thread(target=self._handsfree_loop_thread,
    daemon=True)`) — NOT `_run_in_thread` (that pattern is
    one-shot fn→done; a session loop needs its own long-lived
    thread that posts back with `root.after(0, ...)`).
- `_handsfree_loop_thread()` — builds a `HandsFreeLoop` with
  GUI callbacks and runs it:
  - `listen_fn`: `lambda timeout: voicemod.listen_once(timeout,
    on_partial=self._handsfree_partial)` — partials arrive in
    this thread.
  - `on_partial(partial)`: `self.root.after(0, lambda:
    self._handsfree_show_partial(partial))`.
  - `on_phrase(text)`: `self.root.after(0, lambda:
    self._handsfree_show_phrase(text))`.
  - `reply_fn`: NOT `_brain_reply` — the GUI path must learn
    and log the turn, so the auto-send callback calls
    `self._send_chat()` machinery with the entry text (see
    below). The loop's `on_auto_send` is
    `lambda text: self.root.after(0, self._handsfree_send)`.
  - `speak_fn`: `self._speak` (shared `Speaker`, §1.7) — but
    note the loop thread must not call `_speak` directly
    (it touches widgets via `_run_in_thread`); route through
    `root.after(0, ...)` as well. The pause-while-speaking
    check reads `self._speaker.speaking` (thread-safe flag on
    the `Speaker` object).
  - On loop return: `root.after(0, ...)` restores the button /
    radios / `panel.set_listening(False)` and, if
    `stopped_reason` names a dead mic, appends it to the chat
    log in plain words.
- `_handsfree_show_partial(partial)` — **main-thread only**:
  replaces the entry content with the latest partial
  hypothesis (`self.chat_entry.delete(0, "end")`,
  `self.chat_entry.insert(0, partial)`). The entry is a
  single-line `ttk.Entry`, so "fill the text box" means the
  current hypothesis is visible and editable while speaking.
  Also `timer` reset happens in the loop thread (the
  `on_partial` hook in `HandsFreeLoop.run`), not here.
- `_handsfree_show_phrase(text)` — **main-thread only**:
  appends `"Heard"` to the chat log
  (`self._append_chat("Heard", text)`) and leaves the final
  text in the entry (PC pattern: `entry.insert("end",
  text + " ")` — for the single-line entry, set the entry to
  the accumulated buffer). This is what the silence timer
  watches.
- `_handsfree_send()` — **main-thread only**: reads the entry;
  blank → nothing (blank guard, second layer); non-blank →
  calls the existing `self._send_chat()` (same path as typing
  + Send: blocked gate, `chat_turn` in a thread, reply
  appended, expression requested, `_speak` when Voice is on).
  After sending, the entry is cleared by `_send_chat` itself.
  This is the whole "nothing sends silently" guarantee: the
  auto-send is just `_send_chat` firing on a timer, and the
  chat log already shows "Heard: …" above the reply.
- `_avatar_sync_tick` (200 ms, §1.6) reads
  `self._handsfree_on` into `panel.set_listening(...)` as well
  as the speaker state — change-gated, same as PC.

**GUI thread stays responsive — confirm the pattern:** the
existing `_run_in_thread` (queue + daemon thread +
`root.after(100)` poll) is one-shot and is NOT used for the
session loop; the session loop is a daemon thread that never
touches a widget directly and posts every UI effect with
`root.after(0, ...)`. The 10 fps avatar tick is also
`after()`-driven on the main thread. The voice loop thread
blocks in `listen_once` (sounddevice read) and therefore
never spins the GUI. This matches the PC `_handsfree_loop`
shape exactly. Open question Q3 (below) is whether the
avatar tick + voice thread interact on a weak machine — the
D2 pause (`set_listening(True)` stops the tick) is the
mitigation, and it must be wired, not optional.

### 2.5 Kill rules (Private Mode, Stop, dead mic)

- **Private Mode ON (or master OFF, or Voice OFF) mid-session:**
  `HandsFreeLoop.run` re-checks `voice_blocked_reason()` before
  every listen iteration, so the loop stops at the next
  iteration boundary. The in-flight `listen_once` finishes at
  most at its phrase bound (30 s once speech started — state
  this bound in the UI copy; do not promise instant). The GUI
  also re-checks on Stop. The mic is closed by the listener's
  `finally` in all cases.
- **Stop button / Ctrl-C:** sets the stop event; loop exits
  after the current listen; mic closed; avatar idle resumes;
  status line confirms. CLI: same `KeyboardInterrupt` shape as
  `voice listen` today (`loop.stop()`, summary print, "The
  microphone is closed.").
- **Dead mic:** `MicFailureTracker` (3 real failures) → plain
  disable message in the chat log / CLI output, loop stops
  itself, everything else keeps working. Silence is never
  counted as a failure.
- **Duplex mode:** when the `duplex_listening` switch is ON,
  hands-free listens WHILE speaking (existing `DuplexSession` /
  `live_capture_speak` path via `VoiceLoop`'s duplex branch —
  the `HandsFreeLoop` duplex branch in §2.3). Otherwise it
  PAUSES while speaking (`timer.cancel()` + 0.5 s sleep, PC
  pattern) so the reply is never transcribed as input. Echo
  heard during duplex is labelled, never answered
  (`echo_detected`). Headphones guidance stays in the UI copy
  ("Headphones recommended — through speakers the reply may
  feed back into the microphone").

### 2.6 CLI wiring (exact command)

In `main.py`, extend the `voice` sub-parser (currently
`op` choices `on | off | status | listen | duplex-on |
duplex-off`, ~line 1812) and `cmd_voice` (`main.py:807`):

```
python3 main.py voice handsfree --mode 5s|7s [--headphones | --speakers] [--turns N]
```

- Add `"handsfree"` to the `op` choices; add `--mode`
  (choices `5s`, `7s`, default `5s`).
- `cmd_voice` new branch (after the `listen` branch, same
  shape): gates in order — `blocked()` (master/Private Mode),
  `voice_blocked_reason()`, `stt_status()`, `tts_status()`
  (speaking a reply needs an engine — same gate as `listen`),
  duplex gate if duplex is on. Persist the mode first:
  `voicemod.set_handsfree_mode(a.mode)`. Print
  `"Hands-free listening (5-second silence) — speak, and I
  will send after 5 seconds of silence and answer out loud.
  Stop any time with Ctrl-C; the microphone closes when the
  loop stops."` (7 for mode 7s). Build `HandsFreeLoop` with
  `listen_fn` printing `Heard: <text>` (same as `listen`
  today), `reply_fn` = `_brain_reply` + print, `headphones`
  from the flags, `listen_timeout=5.0`. `Ctrl-C` → `loop.stop()`
  → summary print identical in shape to `listen`'s
  (`"Hands-free stopped (<reason>) — N turn(s). The
  microphone is closed."`).
- `voice status` gains one line (in the existing status
  branch): hands-free mode, e.g.
  `hands-free mode: 5s (off — start it from the Chat tab or
  with: voice handsfree)`. It reports the STORED mode, not a
  running state — the CLI cannot see a GUI session. Do not
  invent a "running" indicator the CLI cannot know.
- No new top-level command. `voice handsfree` is the command;
  do not add `handsfree` as a separate sub-parser.

### 2.7 Hands-free tests (wiring workers write these)

New file `tests/test_handsfree.py` (headless, injected
listen/reply/speak fns — same style as `tests/test_voice.py`):

- `SilenceTimer` at 5.0 and 7.0: fires only after the interval,
  reset on activity, cancel prevents firing, never fires on a
  blank buffer (blank guard at the call site — test the guard).
- Partial callback: injected recogniser/stream yields partials;
  `on_partial` receives each non-empty partial in order;
  return values and mic handling unchanged when no callback
  is passed (existing `test_voice.py` listen tests still pass).
- Loop: injected phrases → buffer accumulates → timer expiry
  with non-blank buffer → exactly one auto-send through the
  reply path; silence with blank buffer → no send; mode 7s
  waits strictly longer than mode 5s (clock-injected).
- Pause-while-speaking: speaker speaking → no listen call is
  made and the timer is cancelled (injected clock + speaking
  flag); duplex ON → capture-while-speaking path is used and
  `pending_input` is answered without listening again.
- Kill: Private Mode flipped mid-run (injected switches file)
  → loop stops at the next iteration with the plain reason;
  stop event → loop exits; 3 injected real failures → disable
  message + stop; silence streaks never count.
- Echo: heard-during-duplex equal to the spoken reply →
  labelled echo, never answered (reuse `echo_detected`).
- CLI: `voice handsfree --mode 7s` parses; invalid mode
  rejected by argparse; `voice status` prints the mode line.
- GUI tests (extend `tests/test_gui.py` if it has the harness,
  else headless layout tests in `tests/test_wren_avatar.py`):
  size row visible in all three states; radiobuttons write
  the stored mode; Start enables the loop thread and disables
  the radios; Stop restores them; partials replace entry
  content on the main thread only (assert via `root.after`
  processing, never by calling widget methods from the loop
  thread in a test).

---

## 3. Switches (complete list — what is added / changed)

| Key | Kind | Default | Where registered | Switches-tab entry |
|---|---|---|---|---|
| `avatar` | boolean | `False` (OFF) | `main.py::_DEFAULT_SWITCHES`, `switches_info._DEFAULTS`, `switches_info.SWITCHES`, `self/switches.json` | "Avatar beside the chat" — §1.3 wording |
| `avatar_motion` | boolean | `False` (OFF) | same four places | "Avatar motion" — §1.3 wording |
| `avatar_size` | stored string | `"half"` | `main.py::_DEFAULT_SWITCHES`, `switches_info._DEFAULTS`, `self/switches.json` (NOT in `SWITCHES` — no checkbox) | No checkbox; set by the segmented row; `switches_info.set_avatar_size()` is its write path |
| `handsfree` | boolean | `False` (OFF) | `main.py::_DEFAULT_SWITCHES`, `switches_info._DEFAULTS`, `switches_info.SWITCHES`, `self/switches.json` | "Hands-free listening" — "Listens continuously and sends what was heard after a few seconds of silence. Off means only the Listen button hears anything. Needs Voice on, a microphone, and the offline voice model. Stop any time from the Chat tab." |
| `handsfree_mode` | stored string | `"5s"` | `main.py::_DEFAULT_SWITCHES`, `switches_info._DEFAULTS`, `self/switches.json` (NOT in `SWITCHES` — no checkbox) | No checkbox; set by the 5s/7s radiobuttons; `voice.set_handsfree_mode()` is its write path |

Notes:

- **The `handsfree` boolean is session state mirrored in the
  file.** The GUI Start/Stop flips it (via `set_switch`, so the
  CLI can see it); the loop itself is what runs. If the app
  quits while hands-free is on, the next start reads `True`
  but does NOT auto-start listening — a fresh launch always
  starts hands-free OFF in the UI (listening needs a live
  session + an explicit start; auto-starting a mic on launch
  is never acceptable). The wiring worker must implement that:
  on `WrenGui.__init__`, if the stored `handsfree` is True,
  write it False (or treat it as False for the session) and
  say so in the status line. Same rule as the PC companion's
  Alive consent (per session, forced OFF at startup).
- **All other switches unchanged.** `voice` stays the master
  gate for speaking/listening (hands-free refuses without it);
  `duplex_listening` keeps its existing meaning (finish what
  is being said while listening, then answer); `private_mode`
  keeps overriding everything; `multimodel` / `soak_digest` /
  `system_audio` / `network` / `security` / `tools` /
  `master` untouched.
- **Defaults files:** `self/switches.json` in the build tree
  gets the five new keys added (booleans False/False/False,
  strings `"half"` / `"5s"`). Old files missing them still
  read correctly via the defaults merge — that is the point of
  the merge, and the tests must cover a pre-V5 file.
- **Switches-tab rendering needs no structural change:**
  `_build_switches` (`app.py:1121`) already builds one
  `LabelFrame` per `SWITCHES` entry with a checkbox +
  explanation + Refresh. Adding entries to `SWITCHES` is the
  whole change. The avatar toggle's size-sync hook lives in
  `_flip` (extend it: after a successful `avatar` flip, apply
  the §1.3 size rule + `_apply_avatar_layout()`), mirroring
  PC's `_toggle` avatar branch.
- **Tools tab:** the Voice panel (`_build_tool_voice`) gains
  nothing new except that its status text (`format_voice_status`,
  `app.py:155`) should include the hands-free mode line when
  the wiring worker touches it — optional, and only via
  `voicemod.voice_status()` extended with the mode, not a
  second read. Keep it minimal: one line.

---

## 4. Runnable demo

**Location:** `~/workspace/wren-avatar-build/demo_avatar.py`
(top level of the build tree, runnable as
`python3 demo_avatar.py` from the build tree — same
convention as `wren_gui.py`).

**Pattern:** the Avatar Demo app (`~/workspace/avatar-demo-app`,
`NOTES.md`): one window, the pieced avatar, one button per
expression, a wave button, a lips test, a status line naming
what is showing, honest labels. The demo reuses the SAME
`gui/avatar/wren_avatar.py` module as the app — it must not
contain a second renderer, second FK, or second pose table.
If the demo and the app disagree, the demo is wrong.

**What it runs, in order (the "Run all" sequence):**

1. Rest / idle (motion on) — label "Rest — idle sway".
2. Each of the nine expressions, one at a time, in
   `EXPRESSIONS` order minus wave: shrug, folded, hips,
   thumbs, point, clap, think, open, heart — 3.2 s each,
   with a large visible label naming the expression
   (e.g. "Shrug — 'I don't know'") and the status line
   stating the trigger phrase that would pick it.
3. Wave — 2.6 s, label "Wave — short greeting".
4. Lips test — label "Lips — moving with speech (simple
   open/close, not true lip-sync)": `set_speaking(True)` for
   ~3 s while a sample line is shown ("This is a test of the
   moving lips."), then off. Face must visibly not move.
5. Motion OFF — label "Motion off — one still frame": the
   tick stops, a pose request is refused, lips do not move.
   Motion ON resumes.
6. End state: rest, label "Done — all nine expressions +
   wave + lips shown".

**Controls:** buttons for each expression + Wave + "Talk
test (lips 3s)" + "Run all" + a Motion ON/OFF toggle + an
avatar ON/OFF toggle (proving the blank + full-screen
behaviour at the panel level). A `tk.Label` above the avatar
always names what is currently showing; the status bar
mirrors it. Dark background `#080709` like the app.

**Acceptance for the demo:** every pose/wave/lips state is
LOOKED at (screenshots or a live run under Xvfb with the
frames saved). A pose that cannot be told apart from rest at
panel size is reported as such (the PC proof flagged the
think hand as subtle dark-on-dark and left the geometry as
proven — same honesty here; the think pose is the known
risk, §5 Q4).

---

## 5. Risks / open questions (for the wiring workers — NOT guesses)

**Q1 — Microphone capture cannot run on this sandbox.**
`sounddevice` imports but PortAudio is missing
(`OSError: PortAudio library not found`), so `listen_once`,
the voice loop, and hands-free cannot be exercised here at
all. The wiring workers must prove the loop headless (injected
listen/reply/speak, §2.7) and flag the real-mic run as
Windows/T430-gated (or install `libportaudio2` on Linux).
Do not claim hands-free works until a real mic run shows it.

**Q2 — Is Pillow guaranteed on the target machine?**
Pillow 10.2.0 is present in this sandbox's system python, and
`gui/app.py::_show_raster` already imports it — but V4 has no
`requirements.txt` and no `pip install` list was found in
`install.py` / `INSTALL-README.md`, so it is NOT established
that Pillow ships with the Wren install on Windows (tkinter is
stdlib; Pillow is not). The wiring workers must check
`install.py` / the Windows install path and add Pillow to the
install if it is not there. The GUI import guard (§1.4) means
a missing Pillow degrades to "avatar unavailable, chat still
works" — but that must be a deliberate fallback, not a
surprise. Same question, smaller: `vosk` + `sounddevice` are
already required by V4 voice, so hands-free adds no new
runtime dependency; the avatar adds exactly one (Pillow).

**Q3 — GUI thread + voice loop + avatar tick interaction is
unproven in V4.** V4 has `tests/test_gui.py` and
`tests/test_voice.py` but no combined run of a live voice
session beside a live avatar tick. The D2 mitigation
(`set_listening(True)` pauses the tick) is copied from PC,
where the Android demo ANR'd ~13 min after hands-free ON with
the avatar ticking — the PC mitigation is itself only proven
under Xvfb, never on a real weak machine. The wiring workers
must run a soak: hands-free (injected audio) + avatar ticking
for well past 13 minutes headless/Xvfb, watching for tick
starvation or growth, and report the numbers honestly.

**Q4 — Wren pose readability is unproven at panel size.**
The poses are solved and frame-checked in
`solve_poses_wren.py`, but only the solver's own renders have
been looked at. Two known risks from the solver comments:
(a) think v2a puts the hand beside the jaw with fingers DOWN
because fingers-up hides behind the hair — whether it reads
as "thinking" on a real screen is unverified; (b) shrug/open
are PARTIAL poses (shoulder caps are torso). The live proof
(§1.8) must LOOK at every pose at the real panel size and say
plainly which ones read and which do not. Geometry being
correct is not the same as the gesture reading.

**Q5 — Motion OFF kills lips and expressions too (PC rule).**
On PC this was left as an explicit QUESTION FOR BUNNY, not
changed silently: "on a weak machine with motion OFF she gets
a still avatar with no expressions and no lips — if she wants
expressions/lips without idle sway, that is a one-line
renderer change to allow `set_expression` with motion off."
Wren inherits the question. Default per this plan: follow PC
(motion OFF = no motion at all). Do NOT make the one-line
change without the owner's say-so; flag it in the wiring
report as awaiting her verdict.

**Q6 — Avatar will look small at the default window size.**
980x720 with the height-bound fit gives an avatar roughly
250 px wide in Half. The PC proof used 1024x720 and 1280x900
and noted Big buys a wider box, not a taller avatar. This
plan keeps 980x720 (no silent window change). If it reads too
small in the live proof, the wiring worker reports it with a
screenshot and proposes a bigger default — the owner decides.

**Q7 — Vosk partial quality is unverified.**
`PartialResult()` exists in the Vosk API and `listen_once`
already reads it, but no run in this tree has ever displayed
partials live, so stability (flicker, late corrections, empty
partials mid-phrase) is unknown. The wiring worker should log
partial streams during the first real-mic run and, if partials
flicker badly, throttle the entry update (e.g. only replace
when the text changed) rather than removing the feature.
The final phrase is always the authority; a partial never
sends anything.

**Q8 — The Wren renderer port does not exist yet.**
`solve_poses_wren.py` is a solver + proof renderer, not the
app renderer. Porting PC `avatar_pieces.py` means re-deriving
`frame_state`, idle functions, `wave_angles`, and the shadow
for Wren's 1120-wide rig and Wren's joints — the PC numbers
for idle amplitudes, shadow rect, and canvas margins must NOT
be copied blindly. The wrist-on-target + frame-check + rest
composite tests (§1.8) are the gate: if they fail, the port
is wrong, not the tests.

**Q9 — `main.py` status header says "WREN V3 pc".**
Noted in §0. It is V4's own label and this plan does not
change it. If the version labelling is wrong it is a
separate decision, not part of the avatar/hands-free work.

**Q10 — Hands-free + typed input racing.**
If the owner types in the entry while a partial is being
shown, the partial replace (`delete` + `insert`) would wipe
typed text. The wiring worker must decide the guard and
state it: recommended — a partial only replaces the entry
when the entry content is empty or equals the previous
partial (i.e. the owner has not typed since the last
partial); a final phrase appends instead of replacing when
the owner has typed. This is a design decision the plan
flags, not one it pretends is already solved. The same
applies to auto-send while the owner is mid-keystroke: the
silence timer firing while typing should be treated as
activity (PC's `_on_entry_keypress` / typing guard is the
model — hands-free must not send over the owner's typing).

---

## 6. Work order for the wiring workers (suggested, not mandated)

1. Copy the FIXED pieces in (after the art-fix confirmation)
   + write `gui/avatar/wren_avatar.py` (port) +
   `tests/test_wren_avatar.py` headless tests. Gate: FK +
   frame check + rest composite + picker tests pass.
2. Chat-tab layout (`_build_chat` rewrite, size row,
   `avatar_layout`, `_apply_avatar_layout`,
   `_fit_avatar_panel`) + switches (§3) + expression call
   site + lips sync (`_speak` shared `Speaker`, 200 ms tick).
   Gate: live proof §1.8 under Xvfb, all screenshots looked at.
3. `listen_once` `on_partial` + `HandsFreeLoop` +
   `tests/test_handsfree.py` headless. Gate: all loop/kill/
   blank-guard tests pass; `test_voice.py` unmodified passing.
4. GUI hands-free controls (§2.4) + CLI `voice handsfree`
   (§2.6). Gate: injected-audio end-to-end (phrase → entry →
   auto-send → reply → spoken) under Xvfb; real-mic run
   flagged as gated (Q1).
5. `demo_avatar.py` (§4). Gate: "Run all" looked at, every
   state labelled, screenshots kept.
6. Full regression: `python -m unittest discover tests`
   (or the V4 test command) + `main.py status` in the build
   tree, still clean. Report back with the open questions
   Q1–Q10 marked resolved / still open, with evidence.

## 7. Files touched (complete list — nothing else)

| File | Change |
|---|---|
| `gui/avatar/__init__.py` | NEW — re-exports |
| `gui/avatar/wren_avatar.py` | NEW — renderer + `AvatarPanel` (port of PC `avatar_pieces.py`) |
| `gui/avatar/pieces/*.png` (11) | NEW — FIXED pieces copied from `~/workspace/wren-avatar-design/pieces/` after art-fix confirmation, md5s recorded |
| `gui/app.py` | EDIT — `_build_chat` rewrite (size row + two-column body), `_set_avatar_size`, `_apply_avatar_layout`, `_fit_avatar_panel`, `_update_chat_wraplengths`, `_avatar_sync_tick`, `_toggle_handsfree` + loop thread + partial/phrase/send helpers, shared `self._speaker`, `_flip` avatar size-sync, `avatar_layout()` helper, `__init__` state |
| `gui/switches_info.py` | EDIT — `_DEFAULTS` + `SWITCHES` + `set_avatar_size()` helper |
| `self/switches.json` | EDIT — add `avatar`, `avatar_motion`, `avatar_size`, `handsfree`, `handsfree_mode` |
| `tools/voice.py` | EDIT — `listen_once(..., on_partial=None)`, new `HandsFreeLoop`, `handsfree_mode()` / `set_handsfree_mode()` |
| `main.py` | EDIT — `_DEFAULT_SWITCHES` (5 keys), voice parser (`handsfree` op + `--mode`), `cmd_voice` hands-free branch + status line |
| `tests/test_wren_avatar.py` | NEW — §1.8 |
| `tests/test_handsfree.py` | NEW — §2.7 |
| `demo_avatar.py` | NEW — §4 |
| `live-test/drive_avatar_wren.py` | NEW — Xvfb live proof driver (§1.8) |

**NOT touched:** `~/workspace/noor-helper-ai-v4/` (anything),
`neuro_sentin-pc` (read-only reference), `avatar-demo-app`
(read-only reference), `~/workspace/wren-avatar-design/`
(the art-fix worker owns it). No uploads, no shares, no
packaging, no versioning in this work.

---

*Plan written 2026-11-08 from a read of the V4 tree, the PC
companion's avatar + hands-free code and proofs, the Avatar
Demo app, and Wren's own cutter/solver/measurements. All
file:line references are to the trees as read on 2026-11-08;
if a wiring worker finds a line has moved, the function name
is the anchor, not the number.*
