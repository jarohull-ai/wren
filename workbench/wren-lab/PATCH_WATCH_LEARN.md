# PATCH — wire learning by watching into Wren (V6 feature 5)

Delivered by the watch/learn worker, 2026-11-08. This file is
wiring instructions for the coordinator: exact code to paste,
with file + line anchors verified by reading the files in this
tree. **Nothing in this file has been applied yet** — `main.py`,
`gui/app.py`, `gui/switches_info.py`, and `self/switches.json`
were not touched, per the brief.

## What was delivered (already in the tree)

- `tools/watch_learn.py` — the whole feature. Stdlib only at
  import; `pynput` / `pyautogui` / Pillow are all lazy.
  Public API: `begin_watch`, `finish_watching`,
  `RecordingSession`, `note_step_text`, `parse_step_text`,
  `describe_step`, `classify_step`, `save_procedure`,
  `load_procedure`, `list_procedures`, `delete_procedure`,
  `render_procedure`, `replay_procedure`, `format_replay`,
  `switches_blocked`, `recorder_available`,
  `engine_available`, `foreground_window`, `screen_size`,
  `capture_screen_hash`, `state_text`, `current_state`,
  `request_stop`, `clear_stop`.
- `tests/test_watch_learn.py` — 44 tests, all passing headless.
- `RESEARCH_WATCH_LEARN.md` — what was read, what was
  concluded, what honestly works and what does not.

## 0. Install note (for the owner's PC, not the sandbox)

On Windows, in the same Python Wren runs under:

```
pip install pynput pyautogui
```

Both are free. Pillow is already vendored. Without them, the
module refuses plainly: recording falls back to typed steps,
replay refuses at the first click/type/key/scroll step. Nothing
is vendored here and nothing auto-installs.

## 1. Proposed switch (PROPOSED, not added — coordinator decides)

One new switch, default OFF:

- **Key:** `watch_learn`
- **Label:** "Watch and learn"
- **Plain explanation:** "Watches the owner do one named task
  and learns the steps, so it can do that task again when asked.
  Only ever watches when the owner asks for one exact task, by
  name. Never runs a learned task on its own, and never does a
  step that buys, posts, sends, or logs in — it stops at such a
  step and asks. Private Mode stops watching and replaying at
  once. Needs pynput to watch live input and pyautogui to replay
  it (both free, installed separately); without them, steps can
  still be typed in plain words."

The module already honours it: `tools/watch_learn.py`
`switches_blocked()` (near the top of the file) blocks watching
and replaying when `self/switches.json` contains
`"watch_learn": false`, and does not block when the key is
absent — so the feature works before the switch exists, gated
by the owner's explicit ask + master / Private Mode, and the
switch adds a second gate once wired.

To add it, three small edits (all in files this worker was
forbidden to touch):

1. `main.py`, `_DEFAULT_SWITCHES` (lines 67–80): add
   `"watch_learn": False,` after `"system_audio": False,`.
2. `gui/switches_info.py`, `_DEFAULTS` (near the top, same
   shape as `main.py`'s): add `"watch_learn": False,`.
   Then add one entry to the `SWITCHES` tuple (same file,
   after the `"system_audio"` entry) with the key, label, and
   explanation above. No special-case code is needed in
   `set_switch()` — `watch_learn` is a plain on/off switch, so
   the existing `if key in _DEFAULTS: return _write_generic(...)`
   branch handles it.
3. Nothing in `self/switches.json` — the file is read with
   defaults, so existing installs pick up OFF automatically.

## 2. CLI — `main.py`

### 2a. Import — after line 33

`main.py` line 33 reads:

```python
from tools import tasks as tasksmod
```

Add directly after it:

```python
from tools import watch_learn as watchmod
```

### 2b. Command function — after `cmd_tasks` (starts line 1190)

`cmd_tasks(a)` ends just before the next `def` after line 1190
(check the end of that function and paste after it). Add:

```python
def cmd_watch(a):
    """watch list | show | record | replay | delete | status.

    list / show / delete / status are read-only except delete.
    record and replay are blocked by master OFF / Private Mode /
    the watch_learn switch (tools/watch_learn.py
    switches_blocked), like every other writing command.
    record runs until Ctrl-C: with pynput installed it watches
    live input; without it, it reads typed steps from the
    terminal, one per line, and an empty line finishes. replay
    runs the saved steps in the open and stops at the first
    needs-you step, failed step, window mismatch, or stop."""
    if a.op == "list":
        rows = watchmod.list_procedures()
        if not rows:
            print("No learned procedures yet — ask me to watch you "
                  "do something first (watch record <name>).")
            return 0
        for r in rows:
            needs = (" — %d step(s) need you"
                     % len(r["needs_you_steps"])
                     if r["needs_you_steps"] else "")
            print("- %s (%d steps%s)%s"
                  % (r["name"], r["steps"],
                     (" — %s" % r["goal"]) if r["goal"] else "", needs))
        return 0
    if a.op == "status":
        ok, msg = watchmod.recorder_available()
        print("Watching live input: %s" % msg)
        ok, msg = watchmod.engine_available()
        print("Replaying: %s" % msg)
        print("Screen size: %s"
              % (watchmod.screen_size() or "could not be read here"))
        print("State: %s" % watchmod.state_text())
        return 0
    if a.op == "show":
        if not a.name:
            print("watch show needs a name: watch show <name>")
            return 1
        proc = watchmod.load_procedure(a.name)
        if proc is None:
            print("There is no procedure called %r." % a.name)
            return 1
        print(watchmod.render_procedure(proc))
        return 0
    if a.op == "delete":
        if not a.name:
            print("watch delete needs a name: watch delete <name>")
            return 1
        ok, msg = watchmod.delete_procedure(a.name)
        print(msg)
        return 0 if ok else 1
    if a.op == "record":
        if not a.name:
            print("watch record needs a name: "
                  "watch record <name> --goal <what it is for>")
            return 1
        if not a.goal:
            print("Tell me what the task is first — I only watch "
                  "one exact task you name (--goal <what it is for>).")
            return 1
        session, msg = watchmod.begin_watch(
            a.name, a.goal, window_fn=watchmod.foreground_window)
        if session is None:
            print(msg)
            return 1
        print(msg)
        ok, _msg = watchmod.recorder_available()
        if ok:
            # Live input: pynput listeners feed the session.
            # Clicks on Wren's own window are skipped — the Stop
            # click must never become a recorded step.
            from pynput import keyboard as _kb
            from pynput import mouse as _ms

            def _window_is_wren():
                return (watchmod.foreground_window()
                        == "Wren — Helper")

            def _on_click(x, y, button, pressed):
                if _window_is_wren():
                    return
                session.note_event(
                    {"kind": "click", "x": x, "y": y,
                     "button": str(button).split(".")[-1],
                     "pressed": pressed})

            def _on_press(key):
                if _window_is_wren():
                    return
                try:
                    text = key.char
                except AttributeError:
                    text = None
                session.note_event(
                    {"kind": "key",
                     "key": text if text is not None else str(key),
                     "pressed": True})

            def _on_release(key):
                session.note_event(
                    {"kind": "key", "key": str(key), "pressed": False})

            def _on_scroll(x, y, dx, dy):
                if _window_is_wren():
                    return
                session.note_event(
                    {"kind": "scroll", "dx": dx, "dy": dy})

            ml = _ms.Listener(on_click=_on_click,
                              on_scroll=_on_scroll)
            kl = _kb.Listener(on_press=_on_press,
                              on_release=_on_release)
            ml.start()
            kl.start()
            print("Watching live input — do it once, then press "
                  "Ctrl-C to stop and save.")
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                print("\nStopping — saving what was recorded.")
            finally:
                ml.stop()
                kl.stop()
        else:
            # No live recorder: typed steps, one per line.
            print("pynput is not installed, so I cannot watch live "
                  "input. Type each step in plain words — 'click "
                  "400,300', 'type hello', 'press enter', 'wait 3', "
                  "'open notepad' — one per line, empty line to "
                  "finish.")
            try:
                while True:
                    line = input("> ").strip()
                    if not line:
                        break
                    ok, msg = session.note_step_text(line)
                    print(msg)
            except KeyboardInterrupt:
                print("\nStopping — saving what was recorded.")
        ok, _proc, msg = watchmod.finish_watching(session)
        print(msg)
        return 0 if ok else 1
    if a.op == "replay":
        if not a.name:
            print("watch replay needs a name: watch replay <name>")
            return 1
        print("Replaying %r — say stop any time "
              "(Ctrl-C stops between steps)." % a.name)
        try:
            rep = watchmod.replay_procedure(
                a.name, start_index=max(0, (a.from_step or 1) - 1),
                window_checker=watchmod.foreground_window,
                capture=watchmod.capture_screen_hash
                if a.verify else None,
                verify=bool(a.verify))
        except KeyboardInterrupt:
            watchmod.request_stop()
            print("\nStopped — the rest was not done.")
            return 1
        print(watchmod.format_replay(rep))
        return 0 if rep["ok"] else 1
    print("unknown watch operation "
          "(list | show | record | replay | delete | status)")
    return 2
```

Notes on the code above (for the coordinator, not the user):
- `time` is already imported in `main.py` (line 11).
- The live `_on_press` passes `key.char` when it exists and
  the `str(key)` form ("Key.enter") otherwise — the session
  normalises both (`_normalise_key_name`).
- `watchmod.foreground_window` is passed as `window_checker`:
  it returns the title string, or None when it cannot be read,
  which the replay treats as "cannot check the window".
- `--verify` needs Pillow (`capture_screen_hash`); without
  Pillow it returns None per call and the replay stops
  unverified at the first step, plainly — that is the honest
  behaviour, not a bug.
- `a.from_step` resumes after a needs-you step the owner did
  by hand: `watch replay <name> --from 3` starts at step 3.

### 2c. Parser — after the `tasks` parser (lines 2184–2195)

`main.py` lines 2184–2195 read:

```python
    tk2 = sub.add_parser("tasks")
    tk2.add_argument("op", choices=["list", "add", "run", "report"])
    ...
    tk2.add_argument("--interval-min", type=float, default=None,
                     help="minutes between loop passes (default 30)")
```

Add directly after that block, before `a = p.parse_args()`:

```python
    wch = sub.add_parser("watch")
    wch.add_argument("op", choices=["list", "show", "record",
                                    "replay", "delete", "status"])
    wch.add_argument("name", nargs="?", default=None,
                     help="procedure name (show | record | replay | "
                          "delete)")
    wch.add_argument("--goal", default=None,
                     help="what the task is for (watch record)")
    wch.add_argument("--from-step", type=int, default=None,
                     help="step number to resume from, after doing "
                          "a needs-you step by hand (watch replay)")
    wch.add_argument("--verify", action="store_true",
                     help="check the screen changed after every "
                          "replayed step (watch replay)")
```

### 2d. Dispatch — after the `tasks` branch (lines 2262–2263)

`main.py` lines 2262–2263 read:

```python
    if a.cmd == "tasks":
        return cmd_tasks(a)
```

Add directly after it, before `return 2`:

```python
    if a.cmd == "watch":
        return cmd_watch(a)
```

## 3. GUI — `gui/app.py` (Tools tab)

### 3a. Import — after line 58

`gui/app.py` line 58 reads:

```python
from tools import tasks as tasksmod
```

Add directly after it:

```python
from tools import watch_learn as watchmod
```

### 3b. Panel — in `_build_tools` (lines 1142–1154)

`_build_tools` ends with:

```python
        self._build_tool_multimodel(inner)
        self._build_tool_soak(inner)
```

Add one line after the soak line:

```python
        self._build_tool_watch_learn(inner)
```

### 3c. Panel methods — after `_build_tool_soak` (starts line 1768)

`_build_tool_soak` (lines 1768–1786) builds its frame, row of
buttons, output box, and explanation label, then calls
`self._soak_status()`. Follow exactly that shape. Add after the
`_soak_status` method's end (before the next `_build_tool_*`
or helper method — check the method that follows it in the
file and paste between them):

```python
    def _build_tool_watch_learn(self, nb):
        f = self._tool_frame(nb, "Watch & learn")
        ttk.Label(f, text="Name the thing, then do it once while "
                  "Wren watches.").pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="Name:").pack(side="left")
        self.watch_name = ttk.Entry(row, width=30)
        self.watch_name.pack(side="left", padx=4)
        ttk.Label(row, text="What is it for?").pack(side="left")
        self.watch_goal = ttk.Entry(row, width=40)
        self.watch_goal.pack(side="left", padx=4)
        btns = ttk.Frame(f)
        btns.pack(fill="x")
        ttk.Button(btns, text="Watch me do this",
                   command=self._watch_start).pack(side="left")
        ttk.Button(btns, text="Stop watching",
                   command=self._watch_stop).pack(side="left", padx=4)
        ttk.Button(btns, text="Replay",
                   command=self._watch_replay).pack(side="left")
        ttk.Button(btns, text="List",
                   command=self._watch_list).pack(side="left", padx=4)
        ttk.Button(btns, text="Show",
                   command=self._watch_show).pack(side="left")
        ttk.Button(btns, text="Delete",
                   command=self._watch_delete).pack(side="left", padx=4)
        self.watch_out = self._tool_output(f)
        ttk.Label(f, text="Wren records clicks, typed text, keys "
                  "and scrolls, and the window in front — nothing "
                  "else. It does not understand what the steps "
                  "mean, and a replay breaks if the window moved. "
                  "A replay never buys, posts, sends or logs in: "
                  "it stops at such a step and asks. Private Mode "
                  "stops watching and replaying at once. Watching "
                  "live input needs pynput; replaying needs "
                  "pyautogui (both free, installed separately) — "
                  "without them, type each step in the Chat tab "
                  "instead. A recording captures everything typed, "
                  "so do not record a login.",
                  wraplength=900, justify="left").pack(fill="x")
        self._watch_status()
        # The visible indicator: refresh the WATCHING / REPLAYING
        # line twice a second while this panel exists.
        self._watch_tick()

    def _watch_tick(self):
        try:
            state = watchmod.state_text()
            if state != "Idle.":
                self._set_status(state)
            self.root.after(500, self._watch_tick)
        except Exception:
            pass

    def _watch_status(self):
        try:
            ok, msg = watchmod.recorder_available()
            ok2, msg2 = watchmod.engine_available()
            rows = watchmod.list_procedures()
            lines = ["Watch and learn: %s" % watchmod.state_text(),
                     "Watching live input: %s" % msg,
                     "Replaying: %s" % msg2,
                     "%d learned procedure(s): %s"
                     % (len(rows), ", ".join(r["name"] for r in rows)
                        or "none yet")]
            self._show_text(self.watch_out, "\n".join(lines))
        except Exception as e:
            self._show_text(self.watch_out, "I could not check "
                            "watch and learn (%s)."
                            % e.__class__.__name__)

    def _watch_start(self):
        if switches_info.blocked_reason():
            self._show_text(self.watch_out,
                            switches_info.blocked_reason())
            return
        name = self.watch_name.get().strip()
        goal = self.watch_goal.get().strip()
        session, msg = watchmod.begin_watch(
            name, goal, window_fn=watchmod.foreground_window)
        if session is None:
            self._show_text(self.watch_out, msg)
            return
        self._watch_session = session
        self._show_text(self.watch_out, msg + "\nDo it once, then "
                        "press Stop watching.")
        self._set_status(msg)
        # Live input only when pynput is here; otherwise the
        # owner types each step in the Chat tab and the chat
        # handler feeds session.note_step_text (see §3d).
        ok, _ = watchmod.recorder_available()
        if not ok:
            self._show_text(self.watch_out, msg + "\n pynput is "
                            "not installed, so I cannot watch live "
                            "input. Type each step in the Chat tab "
                            "— 'click 400,300', 'type hello', "
                            "'press enter' — and I will record it.")
            return
        from pynput import keyboard as _kb
        from pynput import mouse as _ms

        def _on_click(x, y, button, pressed):
            if watchmod.foreground_window() == "Wren — Helper":
                return
            session.note_event(
                {"kind": "click", "x": x, "y": y,
                 "button": str(button).split(".")[-1],
                 "pressed": pressed})

        def _on_press(key):
            if watchmod.foreground_window() == "Wren — Helper":
                return
            try:
                text = key.char
            except AttributeError:
                text = None
            session.note_event(
                {"kind": "key",
                 "key": text if text is not None else str(key),
                 "pressed": True})

        def _on_release(key):
            session.note_event(
                {"kind": "key", "key": str(key), "pressed": False})

        def _on_scroll(x, y, dx, dy):
            if watchmod.foreground_window() == "Wren — Helper":
                return
            session.note_event(
                {"kind": "scroll", "dx": dx, "dy": dy})

        self._watch_mouse = _ms.Listener(on_click=_on_click,
                                         on_scroll=_on_scroll)
        self._watch_keys = _kb.Listener(on_press=_on_press,
                                        on_release=_on_release)
        self._watch_mouse.start()
        self._watch_keys.start()

    def _watch_stop(self):
        session = getattr(self, "_watch_session", None)
        if session is None:
            self._show_text(self.watch_out,
                            "Nothing is being watched.")
            return
        for listener in (getattr(self, "_watch_mouse", None),
                         getattr(self, "_watch_keys", None)):
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
        self._watch_mouse = None
        self._watch_keys = None
        self._watch_session = None
        ok, _proc, msg = watchmod.finish_watching(session)
        self._show_text(self.watch_out, msg)
        self._set_status(msg)
        self._watch_status()

    def _watch_replay(self):
        if switches_info.blocked_reason():
            self._show_text(self.watch_out,
                            switches_info.blocked_reason())
            return
        name = self.watch_name.get().strip()
        if not name:
            self._set_status("Name the procedure to replay first.")
            return

        def _work():
            return watchmod.replay_procedure(
                name, window_checker=watchmod.foreground_window)

        def _done(ok, value):
            if not ok:
                self._show_text(self.watch_out, "Replay failed (%s)."
                                % value)
                return
            self._show_text(self.watch_out,
                            watchmod.format_replay(value))

        self._run_in_thread("Replaying %s" % name, _work, _done)

    def _watch_list(self):
        self._watch_status()

    def _watch_show(self):
        name = self.watch_name.get().strip()
        if not name:
            self._set_status("Name the procedure to show first.")
            return
        proc = watchmod.load_procedure(name)
        if proc is None:
            self._show_text(self.watch_out,
                            "There is no procedure called %r." % name)
            return
        self._show_text(self.watch_out,
                        watchmod.render_procedure(proc))

    def _watch_delete(self):
        name = self.watch_name.get().strip()
        if not name:
            self._set_status("Name the procedure to delete first.")
            return
        # Deleting is for good — ask first, like every delete.
        if not messagebox.askyesno(
                "Delete procedure",
                "Delete the learned procedure %r for good?" % name):
            return
        ok, msg = watchmod.delete_procedure(name)
        self._show_text(self.watch_out, msg)
        self._watch_status()
```

Notes on the GUI code above:
- `_run_in_thread` (lines 303–330) and `_show_text` (line 331)
  are the existing helpers; replay runs off the main thread
  exactly like `_sysaudio_listen` does.
- `_watch_tick` polls `watchmod.state_text()` every 500 ms and
  pushes WATCHING / REPLAYING into the status line
  (`_set_status`, line 300–301). It only overwrites the status
  while watching/replaying, so it never fights the chat.
  It needs `self.root.after` — `root` is `self.root`
  (`__init__`, line 254). The `try/except: pass` keeps a dead
  panel from breaking the window; the tick re-schedules itself
  only while it can run.
- `self._watch_session`, `self._watch_mouse`,
  `self._watch_keys` must start as None. Add three lines in
  `__init__` after line 267 (`self._tasks_stop_event = None`):
  `self._watch_session = None`, `self._watch_mouse = None`,
  `self._watch_keys = None`.
- `messagebox` is already used in `gui/app.py` (see `_flip`,
  line 1924) — check its import at the top of the file and reuse
  it; do not add a second import.
- The Stop button is the visible stop: `_watch_stop` stops the
  listeners AND finishes (saves) the session. A second stop
  path — Private Mode flipped while watching — is handled by
  the module: the next `note_event` is not the gate; the gate
  is that `begin_watch` / `replay_procedure` refuse, and the
  GUI's `_watch_stop` is the owner's way out mid-session. If
  Private Mode is turned on mid-watch, the owner should press
  Stop watching; the recorded steps are still saved as a
  procedure (they were recorded before Private Mode went on),
  and the coordinator may decide to discard instead — say so
  in the release notes if that choice is made.
- **The Wren-window filter matters:** without the
  `foreground_window() == "Wren — Helper"` check in the
  listeners, the owner's click on "Stop watching" would be
  recorded as a step in the procedure. Both the CLI and the GUI
  code above include it. The window title is `"Wren — Helper"`
  (`__init__`, line 256: `root.title("Wren — Helper")`).

### 3d. Typed steps while watching (no pynput) — Chat tab

When `pynput` is not installed, `_watch_start` tells the owner
to type steps in the Chat tab. For that to work, the chat send
handler (`_send_chat`, lines 724+) needs one branch, placed
where the text is received and before it is sent to the brain:
when `getattr(self, "_watch_session", None)` is not None, feed
the line to the session instead of chatting:

```python
        session = getattr(self, "_watch_session", None)
        if session is not None:
            ok, msg = session.note_step_text(text)
            self._append_chat("Wren", msg)
            return
```

Place it at the top of the send path, using the local variable
name the handler already uses for the typed text (check
`_send_chat` — the text variable there is the one to test).
This is optional if the coordinator prefers the CLI typed
fallback only; without it, the GUI's no-pynput path has
nowhere to type steps, and `_watch_start`'s message must be
changed to say so.

## 4. What the coordinator must NOT do

- Do not add the `watch_learn` switch anywhere except §1, and
  do not turn it on by default — default OFF, owner flips it.
- Do not wire recording to start on launch, on a timer, or on
  any trigger other than the owner pressing "Watch me do this"
  / running `watch record`. There is no background watcher.
- Do not wire replay to run on a schedule, on a trigger, or
  silently. Replay is always an explicit ask, in the open.
- Do not add a vision step-understanding layer on top of this
  without the research in RESEARCH_WATCH_LEARN.md §2 being
  re-done on the real PC with a measured look time.
- Do not store procedures anywhere except `procedures/`
  (one JSON file each). Do not copy them into memory or into
  the backup without the owner's say-so for that exact thing.

## 5. Tests to run after wiring

```
python3 -m pytest tests/test_watch_learn.py -q   # 44 tests (this worker)
python3 -m pytest tests/ -q                      # full suite
```

Also verify by hand on the real Windows PC (the device gate —
nothing here proves the live path):
1. `pip install pynput pyautogui`, then `watch status` shows
   both installed.
2. `watch record notepad-hello --goal "type hello in Notepad"`,
   open Notepad, type `hello`, press Ctrl-C. `watch show
   notepad-hello` lists the steps in plain words.
3. `watch replay notepad-hello` types `hello` into Notepad.
4. Move the Notepad window, replay again — it stops with the
   window-mismatch message.
5. Record a procedure whose typed text says "post this now";
   replay stops at that step and never performs it.
6. Flip Private Mode on mid-replay — the replay stops.
7. In the GUI: Tools → Watch & learn shows the panel, the
   status line reads WATCHING while recording and REPLAYING
   while replaying, and Stop watching saves the procedure.
