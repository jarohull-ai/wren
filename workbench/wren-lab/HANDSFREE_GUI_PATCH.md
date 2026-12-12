# Hands-free GUI controls — ready-to-apply patch for `gui/app.py`

**Applies to:** `~/workspace/wren-avatar-build/gui/app.py` — the avatar
worker's rewritten Chat tab (size row in `self.avatar_size_row`, shared
`self._speaker`, `self._handsfree_on`, `_avatar_sync_now()` /
`_avatar_sync_push()` all already present; this patch does not create any
of them).

**Do NOT apply until the avatar worker's `_build_chat` rewrite is in.**
Every hunk below is anchored on lines that exist in that rewrite (function
name + surrounding lines quoted verbatim). No placeholders: copy each
`NEW CODE` block exactly as written, at the anchor given. Nothing in this
patch touches any other file — the loop, the switches, and the CLI are
already in `tools/voice.py`, `gui/switches_info.py`, `self/switches.json`
and `main.py` (hands-free worker's part).

**Prerequisites already in `gui/app.py` (verify before applying):**
`import threading` and `from tools import voice as voicemod` (top of file);
`self._speaker = voicemod.Speaker()` and `self._handsfree_on = False` in
`__init__`; `self.avatar_size_row` in `_build_chat` with the comment
"the hands-free controls join later"; `_avatar_sync_now()` and
`_avatar_sync_push()` reading `self._handsfree_on` (so no sync-tick change
is needed — starting/stopping hands-free already pauses/resumes the
avatar idle tick through the existing push).

**CORRECTION (coordinator, after applying — 2026-11-08):** Hunk A as
written put the controls in `self.avatar_size_row`, but at the
default 980 px window the row is already full and the Hands-free
button was squeezed to 1 px wide (not viewable, not clickable).
The controls were moved to their OWN row, `self.handsfree_row`,
packed directly below the size row (same widgets, same callbacks,
same behaviour). Hunk A's anchor and code below are therefore
superseded by the `handsfree_row` version actually in `gui/app.py`;
everything else in this patch applied exactly as written.

**What the controls do:** two `5s` / `7s` radiobuttons + a
`Hands-free` / `Stop hands-free` toggle, in the size row (NOT the input
row — in Big the chat column is 1/4 wide and four input-row buttons would
not fit). The radios persist the mode at once
(`voice.set_handsfree_mode`) and are disabled while hands-free is on
(changing mode mid-session would strand the running loop's timer — stop
first, then change). Live partials fill the entry box; final phrases are
logged as `Heard:` and appended; the silence timer auto-sends through the
existing `_send_chat()` path only — nothing sends silently, and a blank
entry never sends. The loop thread never touches a widget directly; every
UI effect is posted with `root.after(0, ...)`.

**Honest limits baked into the copy:** if Private Mode turns on mid-
session, listening stops at the next phrase (at most 30 seconds once
speech has started) — the start message says so. With duplex on, the loop
does not pause while speaking and the GUI's `_send_chat` speaks through
the shared speaker while the loop keeps listening; echo heard during
duplex in the GUI path is NOT labelled by the loop (the loop's echo
labelling lives in the CLI / duplex-session path) — the start message
recommends headphones for that reason.

---

## Hunk A — size-row controls (in `_build_chat`)

**Anchor — immediately AFTER these lines** (the size-label pack at the
end of the size row, before the `# -- Body:` comment):

```python
        ttk.Label(
            self.avatar_size_row,
            text="Big = avatar 3/4, chat 1/4. Half = half and half. "
                 "Off = chat full screen.").pack(side="left", padx=6)
```

**NEW CODE:**

```python
        # -- Hands-free controls (V5 base): in the size row, NOT the
        # input row — in Big the chat column is 1/4 wide and four
        # input-row buttons would not fit. --
        ttk.Label(self.avatar_size_row,
                  text="Hands-free silence:").pack(side="left",
                                                   padx=(12, 2))
        self.handsfree_mode_var = tk.StringVar(
            value=voicemod.handsfree_mode())
        self._handsfree_radios = []
        for mode in ("5s", "7s"):
            rb = ttk.Radiobutton(
                self.avatar_size_row, text=mode,
                variable=self.handsfree_mode_var, value=mode,
                command=self._on_handsfree_mode_change)
            rb.pack(side="left")
            self._handsfree_radios.append(rb)
        self.handsfree_btn = ttk.Button(
            self.avatar_size_row, text="Hands-free",
            command=self._toggle_handsfree)
        self.handsfree_btn.pack(side="left", padx=6)
```

## Hunk A2 — typing-guard key binding (in `_build_chat`, chat frame)

**Anchor — immediately AFTER this line:**

```python
        self.chat_entry.bind("<Return>", lambda _e: self._send_chat())
```

**NEW CODE:**

```python
        # Hands-free typing guard (Q10): any keypress in the entry
        # tells the loop the owner is typing, so a live partial
        # never wipes typed text and the silence timer restarts.
        # add="+" keeps the <Return> binding above intact.
        self.chat_entry.bind("<Key>", self._handsfree_entry_typed,
                             add="+")
```

## Hunk B — loop state (in `__init__`)

**Anchor — immediately AFTER this line:**

```python
        self._handsfree_on = False
```

(`self._speaker` and `self._handsfree_on` already exist here from the
avatar worker's shared-Speaker change; only the two loop fields are new.)

**NEW CODE:**

```python
        self._handsfree_loop = None
        self._handsfree_last_partial = ""
        self._handsfree_committed = ""
```

## Hunk B2 — fresh launch always starts hands-free OFF (in `__init__`)

**Anchor — immediately AFTER these lines:**

```python
        self._build()
        self._refresh_switches()
```

**NEW CODE:**

```python
        # A stored hands-free ON never auto-starts listening: a
        # fresh launch always starts hands-free OFF (listening
        # needs a live session + an explicit start).
        if switches_info.read_switches().get("handsfree"):
            switches_info.set_switch("handsfree", False)
```

## Hunk C — manual send clears the loop buffer (in `_send_chat`)

**Anchor — immediately AFTER this line, BEFORE the `Owner` append:**

```python
        self.chat_entry.delete(0, "end")
        self._append_chat("Owner", text)
```

**NEW CODE** (inserted between those two lines):

```python
        # Hands-free: a manual send clears the loop's buffer, so a
        # phrase heard earlier is never auto-sent afterwards.
        if getattr(self, "_handsfree_loop", None) is not None:
            self._handsfree_loop.note_entry_sent()
```

## Hunk D — the hands-free methods (new methods on `WrenGui`)

**Anchor — immediately AFTER the end of `_listen_once`, BEFORE this line:**

```python
    # -- Memory -------------------------------------------------------
```

i.e. after:

```python
        self._run_in_thread("Listening", _work, _done)
```

**NEW CODE:**

```python
    def _toggle_handsfree(self):
        """Start / stop hands-free listening. A session loop, so it
        runs in its own long-lived daemon thread (NOT _run_in_thread,
        which is one-shot) and posts every UI effect with
        root.after(0, ...)."""
        if self._handsfree_on:
            self._handsfree_on = False
            loop = self._handsfree_loop
            if loop is not None:
                loop.stop()
            self._handsfree_loop = None
            switches_info.set_switch("handsfree", False)
            self.handsfree_btn.configure(text="Hands-free")
            for rb in self._handsfree_radios:
                rb.configure(state="normal")
            self._avatar_sync_now()
            self._set_status("Hands-free off — the microphone is closed.")
            return
        reason = voicemod.voice_blocked_reason()
        if reason:
            self._append_chat("Wren", reason)
            return
        st = voicemod.voice_status()
        if st.get("stt_reason"):
            self._append_chat("Wren", st["stt_reason"])
            return
        if not voicemod.mic_available():
            self._append_chat(
                "Wren", "No microphone capture library is installed — "
                        "hands-free cannot open the microphone.")
            return
        mode = self.handsfree_mode_var.get()
        seconds = "5" if mode == "5s" else "7"
        self._handsfree_on = True
        switches_info.set_switch("handsfree", True)
        self.handsfree_btn.configure(text="Stop hands-free")
        for rb in self._handsfree_radios:
            rb.configure(state="disabled")
        self._avatar_sync_now()
        self._append_chat(
            "Wren",
            "Hands-free listening — speak, and I will send after %s "
            "seconds of silence and answer out loud. Stop any time "
            "with Stop hands-free; the microphone closes when it "
            "stops. If Private Mode turns on, listening stops at "
            "the next phrase (at most 30 seconds once speech has "
            "started). Headphones recommended — through speakers "
            "the reply may feed back into the microphone."
            % seconds)
        self._handsfree_loop = voicemod.HandsFreeLoop(
            mode=mode,
            listen_fn=lambda timeout, on_partial=None:
                voicemod.listen_once(timeout, on_partial=on_partial),
            on_partial=self._handsfree_partial,
            on_phrase=self._handsfree_phrase,
            on_auto_send=lambda text: self.root.after(
                0, self._handsfree_send),
            speaker=self._speaker,
            listen_timeout=5.0)
        threading.Thread(target=self._handsfree_loop_thread,
                         daemon=True).start()

    def _handsfree_loop_thread(self):
        loop = self._handsfree_loop
        if loop is None:
            return
        summary = loop.run()

        def _finish():
            # The owner may have pressed Stop already (which reset
            # the UI and cleared _handsfree_loop): only the live
            # loop restores the UI, so a finished thread can never
            # clear a newer session.
            if self._handsfree_loop is not loop:
                return
            self._handsfree_on = False
            self._handsfree_loop = None
            self.handsfree_btn.configure(text="Hands-free")
            for rb in self._handsfree_radios:
                rb.configure(state="normal")
            self._avatar_sync_now()
            switches_info.set_switch("handsfree", False)
            reason = summary.get("stopped_reason") or ""
            if reason and reason != "stopped":
                self._append_chat("Wren", reason)
            self._set_status(
                "Hands-free off — the microphone is closed.")

        self.root.after(0, _finish)

    def _on_handsfree_mode_change(self):
        mode = self.handsfree_mode_var.get()
        voicemod.set_handsfree_mode(mode)
        seconds = "5" if mode == "5s" else "7"
        self._set_status(
            "Hands-free will send after %s seconds of silence."
            % seconds)

    def _handsfree_entry_typed(self, _event=None):
        loop = getattr(self, "_handsfree_loop", None)
        if loop is not None:
            loop.note_owner_edit()

    def _handsfree_partial(self, partial):
        # Called in the loop thread: never touch a widget here.
        self.root.after(
            0, lambda p=partial: self._handsfree_show_partial(p))

    def _handsfree_phrase(self, text):
        self.root.after(
            0, lambda t=text: self._handsfree_show_phrase(t))

    def _handsfree_show_partial(self, partial):
        """Main thread only: show the live partial hypothesis in
        the entry. A partial is an evolving hypothesis for the
        phrase in progress, never a transcript — the final phrase
        is what sends. The entry shows the committed text (final
        phrases heard so far) plus the current hypothesis. A
        partial only replaces the hypothesis part when the owner
        has not typed since the last partial (the entry still
        equals committed text + previous hypothesis, or is empty);
        typed text is never wiped."""
        expected = ((self._handsfree_committed + " "
                     + self._handsfree_last_partial).strip()
                    if self._handsfree_last_partial
                    else self._handsfree_committed)
        current = self.chat_entry.get()
        if current and current != expected:
            return
        if not current:
            self._handsfree_committed = ""
        shown = ((self._handsfree_committed + " " + partial).strip()
                 if self._handsfree_committed else partial)
        self.chat_entry.delete(0, "end")
        self.chat_entry.insert(0, shown)
        self._handsfree_last_partial = partial

    def _handsfree_show_phrase(self, text):
        """Main thread only: a final phrase is heard. It is logged
        as Heard, and becomes committed text: the entry becomes
        the committed phrases so far, and the in-progress
        hypothesis is consumed. When the owner has typed, the
        phrase is appended after the typed text instead of
        replacing it. This committed text is what the silence
        timer watches."""
        self._append_chat("Heard", text)
        base = self.chat_entry.get()
        expected = ((self._handsfree_committed + " "
                     + self._handsfree_last_partial).strip()
                    if self._handsfree_last_partial
                    else self._handsfree_committed)
        if base == expected:
            new = ((self._handsfree_committed + " " + text).strip()
                   if self._handsfree_committed else text)
        else:
            new = (base + " " + text).strip() if base else text
        self._handsfree_committed = new
        self._handsfree_last_partial = ""
        self.chat_entry.delete(0, "end")
        self.chat_entry.insert(0, new)

    def _handsfree_send(self):
        """Main thread only: the silence timer fired. Blank means
        nothing (blank guard, second layer — the loop already
        guards). Otherwise this is just _send_chat firing on a
        timer: same blocked gate, same chat_turn, same reply,
        same speaking. Nothing sends silently — the chat log
        already shows "Heard: ..." above the reply."""
        if not self.chat_entry.get().strip():
            return
        self._handsfree_committed = ""
        self._handsfree_last_partial = ""
        self._send_chat()
```

## Hunk E (optional) — Tools-tab voice status gains the mode line

**Anchor — in module-level `format_voice_status`, immediately AFTER
these lines:**

```python
    lines.append("  listening: %s"
                 % (st["stt_reason"]
                    or "Vosk + microphone library ready"))
```

**NEW CODE:**

```python
    lines.append("  hands-free mode: %s"
                 % st.get("handsfree_mode", "5s"))
```

Skip this hunk if the Tools tab must stay untouched — nothing else
depends on it (`voice_status()` already carries `handsfree_mode`).

---

## How this patch was proven (before it is applied)

The loop behind these callbacks is proven headless in
`tests/test_handsfree.py` (35 tests: both timers, blank guard, kill
rules, pause-while-speaking, duplex pending input + echo, Q10 typing
guard). The GUI path was proven end to end under Xvfb on a scratch
copy in `/tmp` (NOT in the build tree): the hunks above were applied
mechanically to the copy, then a driver with an injected fake audio
source (scripted phrases + partials, no mic) ran phrase → entry →
auto-send → reply → spoken, and typed text survived a partial. Real
microphone and real out-loud TTS are Windows/T430-gated (PortAudio is
missing on this sandbox) and are NOT proven by this patch.
