# Patch: Wren V6 voice notes + finance — wiring instructions

**For the coordinator — apply by hand. Do NOT auto-apply blindly:
verify each anchor line still says what is quoted here before
editing.**

## What is already built (no wiring needed in these files)

- `tools/voice_notes.py` — quick voice notes. New, complete, tested.
  `add_note(store, text)`, `list_notes(store)`, `format_notes(store)`,
  `is_notes_question(text)`, `recall_notes_for(store, text)`,
  `notes_for_reply(store, text)`, `handle_turn(store, text)` (the one
  entry point: returns `{"action": "stored"|"listed"|"none",
  "reply": str, "row": row|None}`), plus `add_note_to_file` /
  `list_notes_from_file` file conveniences. Stores kind
  `"voice_note"` rows in the forever store via
  `tools.forever_memory.store_row` — same no-fade rule as all
  memory. **No audio is recorded or kept anywhere: the text is the
  note.**
- `tools/finance.py` — general money maths. New, complete, tested.
  `compound_interest`, `loan_payment`, `savings_goal`,
  `savings_monthly_needed`, `parse_budget_text` / `load_budget` /
  `budget_check`, `convert_money` (owner-supplied rate only),
  `parse_finance_command` (plain-language commands) and
  `format_result` (the one formatter the CLI/GUI call). Every
  projection is labelled ESTIMATE. **No income/outgo tracking, no
  transaction log, no business money tracker — explicitly declined,
  not built in any form. No bank connections, no live prices.**
- `tests/test_voice_notes.py` (35 tests) and
  `tests/test_finance.py` (44 tests) — 79 new tests, all passing.
  Temp dirs only; the real `self/` dir is never touched.

## Switches

**None needed.** Voice notes use the existing `voice` switch (the
hands-free loop is already gated by it). Finance needs no switch.
Do not add one.

## Files the coordinator must NOT touch (other workers' scope)

Do not edit `tools/voice.py` or `tools/forever_memory.py` beyond
the single insertion described in §3 (which is a call-site edit,
not a behaviour change to those modules). Do not edit
`gui/switches_info.py`, `self/switches.json`, or the shipped V5
tree. The edits below are to `main.py` and `gui/app.py` only.

---

## 1. CLI — `main.py`

### 1a. New parsers — in `main()`, line 1956

Anchor: the voice parser block, lines 2143–2155:

```python
    v = sub.add_parser("voice")
    v.add_argument("op", choices=["on", "off", "status", "listen",
                                  "duplex-on", "duplex-off", "handsfree"])
```

Insert the two new parsers **immediately after that block and
before** line 2156, `sc = sub.add_parser("schematic")`:

```python
    nt = sub.add_parser("notes")
    nt.add_argument("op", choices=["add", "list", "search"],
                    help="voice notes: add | list | search")
    nt.add_argument("text", nargs="*", default=None,
                    help="note text (notes add) or search words "
                         "(notes search)")
    fn = sub.add_parser("finance")
    fn.add_argument("text", nargs="*", default=None,
                    help="what to work out, for example: compound "
                         "1000 at 5% for 10 years | loan 20000 at 6% "
                         "for 5 years | save 200 a month toward 5000 "
                         "| save 5000 in 12 months | budget "
                         "<path to a budget file> | convert 100 at 1.08")
```

### 1b. New command functions — before `def main():`, line 1956

Anchor: `cmd_voice` ends just before line 1019,
`def cmd_curiosity(a):`. Insert `cmd_notes` and `cmd_finance`
there (anywhere before `def main():` works; this spot keeps them
next to the other `cmd_*` functions). Both use local imports, the
same pattern `cmd_voice` uses at line 848
(`from tools import voice as voicemod`).

```python
def cmd_notes(a):
    from tools import voice_notes as notesmod
    if a.op == "list":
        print(notesmod.list_notes_from_file())
        return 0
    if a.op == "search":
        if not a.text:
            print("notes search needs words to look for — for "
                  "example: notes search tea")
            return 2
        store = fm.load_memories()
        _heal_legacy(store)
        hits = notesmod.recall_notes_for(store, " ".join(a.text))
        if not hits:
            print("No voice note matches that.")
            return 0
        for hit in hits:
            print(notesmod.format_recall(hit))
        return 0
    # "add" — a write, so master / Private Mode gate it.
    b = blocked()
    if b:
        print(b)
        return 1
    if not a.text:
        print("notes add needs the note itself — for example: "
              "notes add remember this: buy more tea")
        return 2
    result = notesmod.add_note_to_file(" ".join(a.text))
    print(result["reply"])
    return 0 if result["row"] is not None else 1


def cmd_finance(a):
    from tools import finance as financemod
    # Finance is read-only maths over numbers the owner types in:
    # no writes, no accounts, so no blocked() gate — but a refused
    # turn never reaches a calculator either.
    if not a.text:
        print(financemod.command_help())
        return 0
    text = " ".join(a.text)
    refused = brain.refusal_check(text)
    if refused:
        print(refused)
        return 1
    print(financemod.format_result(
        financemod.parse_finance_command(text)))
    return 0
```

Notes on the code above (do not "fix" these):

- `notes add` accepts the text with or without the "remember
  this:" trigger — `add_note_to_file` runs it through
  `handle_turn`, which strips the trigger when present and stores
  the bare note either way.
- `notes list` / `notes search` are reads, so they run before the
  `blocked()` gate on purpose, matching `memory list` / `memory
  search` in `cmd_memory` (line 489).
- `finance` takes free text, not an `op` argument, because the
  command itself names the sum (`compound ...`, `loan ...`).
  `finance` with no text prints the help, exit 0.
- `budget <path>` inside the finance text goes through
  `load_budget`, which reports a missing/unreadable file plainly
  and never invents a budget.

### 1c. Dispatch — in `_dispatch`, line 2210

Anchor: lines 2251–2252:

```python
    if a.cmd == "voice":
        return cmd_voice(a)
```

Insert immediately after those two lines, before lines 2253–2254
(`if a.cmd == "schematic":`):

```python
    if a.cmd == "notes":
        return cmd_notes(a)
    if a.cmd == "finance":
        return cmd_finance(a)
```

### 1d. Typed path — `cmd_talk`, line 682 (voice notes in chat)

This is what makes a typed "remember this: ..." work in chat,
and what makes a later conversation recall a note's topic. In
the current `cmd_talk`, the store is loaded in the `try:
store = fm.load_memories()` block, and the correction call
`corr = fm.correct(...)` comes after it. Insert the check
**immediately after the store/load block and before the
`corr = fm.correct(...)` call** — a note request must be stored
as a note, never re-shaped by the correction parser or the
learning judge:

```python
    # Quick voice notes: a "remember this: ..." turn is stored as
    # a voice note, and "what did I note?" lists them — before any
    # correction or learning runs on the turn.
    from tools import voice_notes as notesmod
    note_result = notesmod.handle_turn(store, a.text, date=day)
    if note_result["action"] in ("stored", "listed"):
        _log_chat("owner", a.text)
        if note_result["action"] == "stored":
            _try_save(lambda: fm.save_memories(store), "memories")
        print(note_result["reply"])
        return 0
```

(`store` and `day` already exist at that point — `day =
_today()` is set before the load block. Do not move the load
block.)

Then, for surfacing (b) — a later conversation recalling a note's
topic — in the same function, where the live-memory context is
built (the `hits = fm.retrieve(store, a.text, top_k=3)` block):
add the note lines to the prompt alongside the retrieved rows:

```python
        note_lines = notesmod.notes_for_reply(store, a.text,
                                              date=day)
        if note_lines:
            lines = lines + note_lines
```

`notes_for_reply` returns lines already worded as "From a voice
note on <date>: <words>", so the brain sees the provenance and
the date, and the reply can say so plainly. Pass the loaded
`profile` too when it is in scope
(`notes_for_reply(store, a.text, profile=profile, date=day)`) so
recalling a note counts as using it, like other memory recall.

---

## 2. GUI — `gui/app.py`

### 2a. Imports — top of file, lines 41–59

Anchor: line 59, `from tools import voice as voicemod`. Add
immediately after it:

```python
from tools import finance as financemod
from tools import voice_notes as notesmod
```

### 2b. Memory tab — voice-notes list

Anchor: `_build_memory`, lines 981–1017. The button row is lines
988–996 (`Search` / `List all` / `People` / `Curiosities`). Add a
fifth button after the `Curiosities` button (lines 994–996),
before line 997 (`self.mem_out = tk.Text(...)`):

```python
        ttk.Button(top, text="Voice notes",
                   command=self._memory_notes).pack(side="left",
                                                    padx=4)
```

Add the handler immediately after `_memory_list`, lines
1044–1060 (before `_memory_people`, line 1061), following the
`_memory_list` pattern exactly:

```python
    def _memory_notes(self):
        try:
            store = fm.load_memories()
            text = notesmod.format_notes(store)
        except Exception as e:
            self._show_text(self.mem_out, "I could not read the "
                            "voice notes (%s)." % e.__class__.__name__)
            return
        self._show_text(self.mem_out, text)
```

This reuses the existing `mem_out` text area — no new widget, no
new layout. The footer label at the end of `_build_memory`
("Memory never fades here...") already covers voice notes: they
are rows in the same store, hidden or superseded, never
hard-deleted. No label change needed.

### 2c. Tools tab — finance panel

Anchor: `_build_tools`, lines 1142–1154. The last call in it is
`self._build_tool_soak(inner)` (line 1154). Add after that line:

```python
        self._build_tool_finance(inner)
```

Add the two methods after `_generate_needs`, which ends just
before `_build_tool_sdr` (line ~1396; `_build_tool_needs` is lines
1348–1361, `_generate_needs` lines 1363–1390). Follow the Needs
pattern exactly (entry + button + `self._tool_output(f)` + footer
label; work in `_run_in_thread` so the window never freezes):

```python
    def _build_tool_finance(self, nb):
        f = self._tool_frame(nb, "Finance")
        ttk.Label(f, text="Work out a money sum — for example "
                  "'loan 20000 at 6% for 5 years', or 'budget "
                  "<path to a budget file>'.").pack(anchor="w")
        self.finance_cmd = ttk.Entry(f, width=80)
        self.finance_cmd.pack(fill="x", pady=4)
        ttk.Button(f, text="Work it out",
                   command=self._run_finance).pack(anchor="w")
        self.finance_out = self._tool_output(f)
        ttk.Label(f, text="Plain arithmetic only, offline. Every "
                  "result is an ESTIMATE from the numbers given. "
                  "No live prices, no accounts, no spending "
                  "tracking.", wraplength=900,
                  justify="left").pack(fill="x")

    def _run_finance(self):
        text = self.finance_cmd.get().strip()
        if not text:
            self._set_status("Write a sum to work out first.")
            return

        def _work():
            return financemod.format_result(
                financemod.parse_finance_command(text))

        def _done(ok, value):
            if not ok:
                self._show_text(self.finance_out, "That sum could "
                                "not be worked out (%s)." % value)
                return
            self._show_text(self.finance_out, value)

        self._run_in_thread("Working it out", _work, _done)
```

Note: no `blocked()` / Tools-switch gate in `_run_finance` — the
panel does read-only maths on typed numbers, like the Voice
status panel. If the coordinator disagrees, add the same
`switches_info.blocked_reason()` guard `_generate_needs` uses
(lines 1369–1372) and say so in the handover.

---

## 3. Hands-free "remember this" — `tools/voice.py` (one insertion)

**Exact function: `HandsFreeLoop._auto_send`, line 1492.** That is
where a heard phrase, buffered until the silence timer fires, is
sent — exactly once. It is the only place a spoken "remember
this: ..." can be caught for the CLI hands-free loop, and it is
where the spoken "Noted." reply belongs.

Anchor (lines 1492–1511):

```python
    def _auto_send(self, summary):
        ...
        text = self._buffer.strip()
        self._buffer = ""
        self._timer.cancel()
        self._owner_typed = False
        if not text:
            return None
        if self.on_auto_send is not None:
```

Insert **after** the `if not text: return None` block and
**before** the `if self.on_auto_send is not None:` branch:

```python
        # Quick voice note, spoken aloud: store it and say so,
        # instead of sending it to the brain as a question.
        # The store is loaded here, saved here, and never kept
        # open between turns.
        from tools import forever_memory as fm
        from tools import voice_notes as notesmod
        _store = fm.load_memories()
        _note = notesmod.handle_turn(_store, text)
        if _note["action"] in ("stored", "listed"):
            if _note["action"] == "stored":
                try:
                    fm.save_memories(_store)
                except OSError:
                    self._speak("I could not save that note — it "
                                "is not stored. Try again.")
                    self.turns += 1
                    summary["turns"] = self.turns
                    return None
            self._speak(_note["reply"])
            self.spoken.append(_note["reply"])
            self.turns += 1
            summary["turns"] = self.turns
            return None
```

Why this spot and not the others:

- `HandsFreeLoop._answer` (line 1468) is the CLI reply path the
  buffer falls through to — a note caught in `_auto_send` never
  reaches it, which is correct: a note is not a brain question.
- `HandsFreeLoop.run` (line 1513) only loops and listens; the
  phrase check does not belong there.
- `VoiceLoop.run` (line 1185, the non-hands-free `voice listen`
  loop) is the second place: insert the same check right after
  `heard_text = (heard_text or "").strip()` / `if not heard_text:
  continue`, before `self.heard.append(heard_text)` — same shape:
  load store, `handle_turn`, on stored/listed speak the reply,
  count the turn, `continue` (do not call `reply_fn`). The
  hands-free path above is the priority; the `VoiceLoop` one is
  the same behaviour for the plain listen loop.
- The GUI hands-free path needs **no** edit here: its
  `on_auto_send` goes through the GUI's normal `_send_chat` path,
  which is the typed-turn path — §1d covers it once the GUI's
  send path applies the same `handle_turn` check. If the GUI's
  `_send_chat` (gui/app.py, line 724) does not run the
  `cmd_talk` logic, add the §1d snippet there instead, before
  the brain call.

Caveats for the coordinator:

- `tools/voice.py` does not import `forever_memory` today. The
  local imports inside the inserted block (as written above)
  avoid a module-level import cycle — `forever_memory` imports
  nothing from `voice`, so a top-level import would also be
  safe, but local keeps the diff minimal.
- The spoken reply for a stored note is exactly "Noted." — short
  on purpose, so it is quick to hear. The listed-notes reply
  speaks the full list; on a long list that is long out loud,
  which is honest (the owner asked for them) — do not truncate
  it silently.
- The `self._speak(...)` call in the snippet is the loop's own
  speak helper (`HandsFreeLoop._speak`, line 1452); in
  `VoiceLoop.run` the equivalent is `self.speak_fn(reply)`.

---

## 4. What to verify after wiring (coordinator's checks)

1. `python3 main.py notes add remember this: buy more tea`
   prints `Noted.`; `python3 main.py notes list` shows it with
   today's date; `python3 main.py notes search tea` finds it.
2. `python3 main.py talk "remember this: buy more tea"` prints
   `Noted.`; `python3 main.py talk "what did I note?"` lists it.
3. `python3 main.py finance "loan 20000 at 6% for 5 years"` prints
   about `$386.66` a month, labelled ESTIMATE.
4. `python3 main.py finance "budget <a real budget file>"` totals
   it; a missing file says so plainly.
5. `python3 -m pytest tests/ -q` — full suite still green
   (79 new tests already pass; see §5).
6. No personal names in any new user-visible string: the new
   modules and tests contain none (checked by hand; the
   `test_no_names.py` packaging gate is the final check at
   packaging time).

## 5. Test results (this worker, before wiring)

- New tests: `python3 -m pytest tests/test_voice_notes.py
  tests/test_finance.py -q` → **79 passed** (35 voice notes, 44
  finance).
- Full suite: `python3 -m pytest tests/ -q` → run at the end of
  this worker's run; counts in the handover report. (If another
  worker's in-flight change breaks it, re-run once at the very
  end before reporting.)

## 6. Honestly unproven / limits

- **Hands-free spoken "remember this" is NOT proven end to end.**
  The note logic is tested with text phrases; the wiring in §3 is
  for the coordinator to apply and the owner to prove on a real
  mic (Vosk transcription of "remember this" is the unproven
  link — the existing voice tests prove the loop hears phrases,
  not this phrase). Do not claim it works spoken until a live
  hands-free run stores a note and speaks "Noted.".
- **GUI panels are NOT built** — §2 is wiring instructions only;
  the coordinator builds them, and they need a GUI run to prove.
- **CLI commands are NOT wired yet** — §1 is instructions only.
  Until the coordinator applies them, the features are only
  callable as library functions (`tools.voice_notes.*`,
  `tools.finance.*`) and from the new tests.
- Finance maths is Decimal arithmetic checked against
  hand-computed figures in the tests (compound 1000 @ 5% / 10y =
  $1,647.01; loan 20000 @ 6% / 5y = $386.66/month). It is not
  audited by an accountant, and every result says ESTIMATE for
  that reason. The 100-year cap in `savings_goal` means a goal
  that would take over 100 years reports as out of reach rather
  than looping — that is deliberate.
- A budget file the owner writes is trusted as written: wrong
  numbers in give wrong totals out. The module never corrects or
  second-guesses the owner's numbers.
- Voice-note recall (`recall_notes_for`) is keyword overlap, not
  the full forever-store retrieval — a note worded very
  differently from the later conversation may not surface. The
  full `fm.retrieve` path surfaces notes too (they are live rows),
  but without the "from a voice note" wording; `notes_for_reply`
  is the path that carries the wording.
