# TESTS — Wren V4 system sound (WASAPI loopback)

## What was built

- `tools/system_audio.py` — the loopback listener, adapted from the
  PC V10 implementation to Wren (no app store object here; the
  module reads `self/switches.json` itself, with dict injection
  for tests): full system output mix via PyAudioWPatch WASAPI
  loopback (Windows only), stdlib-only resampler (float32 stereo
  @ device rate → 16 kHz mono int16 for Vosk, no numpy anywhere),
  RMS silence detection, one-phrase listen, failure tracker
  (3 real failures disable with a plain message; silence resets
  the streak), thread loop that re-checks `allowed()` every block
  so Private Mode kills mid-capture. Heard speech is printed and
  saved as a heard note via `record_heard` / `handle_heard` —
  never as if the owner said it.
- Heard-note ingestion in `tools/soak.py`: `append_heard()` adds
  type-`"heard"` entries (speaker `system_audio`, deduped);
  `buffer_chars()` counts heard text; the digest stores each heard
  note as an episodic row whose text starts
  "Heard in the PC's sound: " with source "system audio (heard)"
  and topic "heard system audio" — never through `learn_turn` as
  an owner turn. A heard note is a complete event: it always
  settles, breaks a thought chain, counts toward
  `something_stored`, and is named in the digest summary row
  ("N heard note(s)"). A heard note reaches forever memory at the
  next digest; when soak is on and the buffer fills, `record_heard`
  digests straight away, otherwise the note waits in the buffer
  (soak on, or `soak digest --force`).
- Wiring: `system_audio` switch in `self/switches.json` (default
  OFF) and in `main.py`'s defaults; `status` shows it; CLI
  `sysaudio on/off/status/listen/watch`. `sysaudio on` refuses
  plainly when the listener could not run (wrong platform, missing
  library/model, no output device, Private Mode) and the switch
  stays OFF. `listen` hears one phrase; `watch` keeps listening
  until stopped (Ctrl-C), the switch goes off, or Private Mode
  comes on. Wren is a CLI, not a daemon: listening advances when
  Wren is invoked. The Vosk model is looked for in
  `models/vosk-model-small-en-us-0.15`, overridable with
  `WREN_VOSK_MODEL`; this tree's `models/` (a symlink to the V3
  models) has no Vosk model in it, so on a machine without one the
  status names the missing model plainly instead of faking it.
- Version NOT bumped (still `WREN V3 pc`) and no zip packaged —
  the coordinator handles packaging.

## Unit suite

Command:

```
python3 -m pytest tests/ -q -p no:cacheprovider
```

Result: **307 passed, 1 skipped in 165.02s.** Baseline before
this work was 262 passed, 1 skipped; the 45 new tests are all in
`tests/test_system_audio.py` and the suite stays green.

New tests (45): resampler exactness at 48 kHz stereo / 48 kHz
mono / 44.1 kHz / 16 kHz passthrough / clipping / empty and bad
input; RMS silence levels; silent tap is not an error (fake and
real recogniser); fake-recogniser final text is heard; switch
defaults and round-trip (other keys kept); `allowed()` needs
master + switch + no Private Mode; status gating (switch off,
Private Mode first, Windows-only off Windows, library / Vosk /
model missing named on a faked Windows); fake-stream capture
through the REAL offline Vosk recogniser; missing Vosk named
plainly; failure tracker (silence and success reset the streak,
3rd failure disables); listener start-refusal (off Windows,
switch off), heard callback, Private Mode kill mid-capture,
3-failure disable, safe double-stop; heard routing
(`append_heard` shape and dedupe, buffer chars, heard breaks a
thought chain, digest stores heard labelled and never as an
owner turn, summary names the heard notes, `record_heard`
buffering, full-buffer auto-digest when soak is on,
`handle_heard` prints and saves); CLI on copied trees
(`status` OFF + Windows-only, `on` refuses and the switch stays
OFF, `off` plain, `listen` with the switch forced on still
refuses on Linux, `status` in Private Mode, `status` line shows
`system_audio=False`).

### Two things found while testing — and fixed (not waived)

1. Patching `os.name` to `"nt"` breaks the real `vosk` import
   itself (`ModuleNotFoundError: No module named 'nt'`), which
   masked the model-missing branch as "Vosk is not installed".
   Fix: the test stubs the `vosk` module and mocks
   `_model_files_present` to False, so the branch under test is
   what is actually exercised.
2. The same patch showed `Path` becoming `WindowsPath` under
   `os.name == "nt"`, which raised out of `_status_reason`
   instead of naming a reason. Fix: the platform-dependent half
   of the status check is now `_platform_reason()`, wrapped so
   any weird failure while checking is a plain "cannot be
   checked" reason, never a crash.
3. (Ordering race, found by the live script) The listener's
   "Listening..." announcement was sent after the thread started,
   so a tap that failed at once could report its failure before
   the announcement. Fix: announce before starting the thread.

## Live proof — `live-test/drive_system_audio_v4.py` (9/9 PASS)

Run:

```
python3 live-test/drive_system_audio_v4.py
```

- Fake loopback stream (Harvard fixture upsampled to 48 kHz stereo
  float32) transcribes through the REAL offline Vosk recogniser:
  "the birds canoes lid on the smooth plank".
- Silent tap returns silence, not an error.
- Status names "Windows only" plainly on this Linux box.
- Resampler 48 kHz stereo → 16 kHz mono exact (16383 per sample).
- Private Mode kills the listener mid-capture.
- Three real failures disable with a plain message.
- Heard note soaks and digests labelled as heard, never as an
  owner turn (0 owner-turn rows from the heard text).
- CLI on a copied tree: `sysaudio on` refuses plainly off Windows
  and the switch stays OFF; `sysaudio status` reports OFF and
  Windows-only.

Report: `live-test/LIVE-REPORT-system-audio-v4.txt`.

## Honestly unproven (device gate)

- No Windows run: no real WASAPI loopback capture on real
  hardware, no real speaker/headphone audio heard, no real
  default-device switch, no real exclusive-mode app. The live tap
  is represented by the injected fake stream; the non-Windows
  status path is asserted instead of faked. The T430/Windows
  check for this is: on real Windows hardware, `sysaudio on`
  then `sysaudio listen` while something with speech is playing
  should print `Heard in the PC's sound: "..."` and save a heard
  note; `sysaudio watch` should keep hearing phrases until
  stopped.
- No Vosk model is bundled in this tree's `models/` (it is a
  symlink to the V3 models, which have no Vosk model). The
  Windows installer / packaging step needs to place
  `vosk-model-small-en-us-0.15` in `models/` — until then, on
  Windows the status names the missing model plainly. The model
  was NOT copied here, per the order.
- The PyAudioWPatch wheel is not bundled in this tree either;
  the Windows installer needs to install it from the PC V10
  `wheels/win/` reference (cp310–cp313) or an equivalent source.
  Until then, on Windows the status names the missing library
  plainly.

## No-names check

Grep of the new and changed files for personal names and the
distribution handle is clean except for 4 pre-existing lines
that were not touched by this work (`main.py` header docstring
and version comment; `tools/soak.py` docstring, two lines).
No new code, test, doc, or live script adds a name.
