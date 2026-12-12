# Wren V4 voice — what changed and how it was proven (2026-11-08)

Order 2026-11-08: Wren gets voice — it had none (CLI only, no Vosk,
no TTS, no mic). New module `tools/voice.py`, importable by the GUI
later (the CLI in `main.py` calls the same classes and functions,
nothing is CLI-only). Switches `voice` and `duplex_listening` added
to `self/switches.json`, both default OFF. VERSION NOT bumped and no
zip packaged — the coordinator handles packaging.

## 1. Research first (TTS decision, 2026-11-08)

Read before building: `main.py` (cmd_talk, cmd_status, switch
handling), `tools/brain.py` + `tools/runner.py` (generation),
`self/switches.json`, and the PC V10 references
`neuro-sentin/handsfree.py` (Vosk capture + `transcribe_pcm`),
`neuro-sentin/duplex.py` (duplex design + echo detection),
`neuro-sentin/voice.py` (Speaker/TTS). The Vosk + duplex patterns
here follow those references; nothing was copied blindly — Wren is
standalone and imports nothing from the other project.

Offline TTS options, from the projects' own docs and current
comparisons (web, 2026-11-08):

- **pyttsx3**: free, offline, wraps the OS engine — SAPI5, built
  into Windows since Windows 2000 (zero extra download on Windows);
  espeak-ng on Linux (needs the system package). Robotic voice, not
  thread-safe, hangs or raises on headless Linux with no audio
  device. Version 2.99 (July 2025) has a reported `save_to_file`
  bug on Linux (2.98 works).
- **Piper**: free and open (GPL-3.0 engine; each voice under its own
  licence), neural, natural-sounding, CPU-fast (about 40x real time
  in published tests). The `piper-tts` wheel ships its own
  espeak-ng phonemiser data, so nothing else is installed. Needs a
  voice model downloaded once (medium about 63 MB, low about 15 MB)
  plus onnxruntime, and it synthesises audio only — playback is
  through sounddevice. The original rhasspy/piper project was
  archived 2026-10-06; development moved to OHF-Voice/piper1-gpl.

**Decision: Piper first, but ONLY when a voice model file is
actually present** (best voice, identical on every platform), then
pyttsx3, then Windows SAPI through PowerShell, then an honest
refusal naming what is missing. No cloud TTS anywhere, ever.
Wheels needed (same as PC V10, not copied): `vosk`, `sounddevice`
for listening; `pyttsx3` for the Windows fallback; `piper-tts` +
`onnxruntime` for Piper. None are bundled in this copy.

## 2. What was built (tools/voice.py)

- **Mic capture + STT**: sounddevice `InputStream`, 16 kHz mono
  int16, 4000-frame blocks, offline Vosk transcription. The mic is
  opened fresh per phrase and closed in a `finally` — never left
  open. Silence is not an error. A heard phrase is transcribed and
  the audio is dropped at once; no recording is ever kept or
  written. Vosk model folder: `models/vosk-model-small-en-us-0.15`
  (override `WREN_VOSK_MODEL`).
- **TTS (`Speaker`)**: sentence-chunked, `speak_all()` never raises
  — a failure returns False with a plain `last_error`, and the text
  reply is still delivered. `stop()` ends speaking between
  sentences (and kills a running PowerShell SAPI process). Piper
  playback is through a sounddevice output stream at the voice's
  own sample rate.
- **Resampling**: `resample_pcm()` (any rate to 16 kHz, linear
  interpolation) with a numpy fast path and a plain-Python fallback
  giving the same result, so resampling never depends on numpy.
  `decode_wav_pcm()` accepts any-rate mono/stereo 8/16-bit WAVs and
  resamples/downmixes them for the recogniser.
- **Voice loop (`VoiceLoop`)**: listen → transcribe → brain reply
  (`brain.generate("chat", ...)`, refusal gate first) → speak →
  repeat. Re-checks the switches before every turn, so Private Mode
  flipping on mid-loop stops it at once. Three real mic failures in
  a row stop the loop with a plain message (silence never counts).
  `run()` returns a summary dict and never raises for a missing
  mic, a dead TTS engine, or a failed brain. Injectable
  `listen_fn` / `reply_fn` / `speak_fn` so the whole loop is
  testable with no microphone or speakers.
- **Duplex (`DuplexSession`, `run_duplex`, `live_capture_speak`)**:
  capture runs in a thread while the speaker runs to completion —
  it finishes what it is saying, then answers what was heard, never
  stopping mid-sentence. Echo detection (same rule as PC V10):
  content words only, at least 3 shared content words making up at
  least half of what was heard — that is the speaker feeding back
  into the mic, labelled plainly and never answered as if the owner
  said it. Headphones guidance is stated in-app: headphones are
  safe; speakers may hear the reply back. Clean speaker duplex is
  NOT claimed until a real-machine test shows it.
- **Switches**: `voice` (default OFF), `duplex_listening` (default
  OFF). Private Mode kills both, including mid-loop; master OFF
  blocks both. `voice_blocked_reason()` / `duplex_status()` name
  the missing piece plainly, never silently.
- **CLI (`main.py voice`)**: `on` / `off` / `status` / `listen`
  (plus `duplex-on` / `duplex-off` for the duplex switch),
  `--turns N`, `--headphones` / `--speakers` for the duplex echo
  label. `voice listen` prints each heard phrase and each reply,
  stops on Ctrl-C, and always reports that the microphone is
  closed. `status` also shows the voice switches now. All switch
  flips are gated by the same master / Private Mode block as the
  other commands.

Genderless language throughout: the owner is "the owner" / "them",
never gendered. No personal names in any new code, tests, or docs
(grep-verified, see §5).

## 3. Tests (tests/test_voice.py — 70 new tests)

Run: `python3 -m unittest discover -s tests` — **333 tests OK,
10 skipped** (baseline was 263 OK, 1 skipped; +70 voice tests, all
green). The voice file alone:

- No env vars (plain sandbox run): `python3 -m unittest
  tests.test_voice` — **70 tests OK, 9 skipped**.
- With real models visible (`WREN_VOSK_MODEL` = the PC V10 Vosk
  model folder, `WREN_VOICE_FIXTURE_DIR` = the voice-bench lessac
  fixtures, `WREN_PIPER_VOICE` = the lessac-medium voice model —
  all read-only references outside this copy, nothing copied):
  **70 tests OK, 2 skipped** (only the two "no engine" refusal
  tests skip, because Piper is visible then).

Coverage: stub-recogniser listen (phrase, silence), missing-model /
missing-Vosk / missing-sounddevice plain refusals, real-stream
close (fake sounddevice stream is stopped and closed), mic-failure
tracker (silence is not a failure, 3 real failures disable),
silence timer, resampling (length ratio, 440 Hz tone kept,
numpy vs plain-Python fallback within 2 LSB, WAV decode incl.
stereo downmix and rejected widths), echo detection (exact,
near, different sentence, two shared words, short phrase, empty),
`finish_turn` (genuine answer, echo labelled never answered,
nothing captured, silence, transcribe failure), duplex session
(speaker finishes, capture failure, speak failure, switch-off
refusal), voice loop (one turn, silence turns, Private Mode kill
mid-loop, voice-off mid-loop, dead mic after 3 failures, voice off
at start, speak failure keeps listening, duplex answers what was
heard while speaking with one listen, duplex echo not answered),
TTS refusals (no engine → plain reason naming pyttsx3 and Piper;
speaker fails plainly), CLI in a temp copy (status, on/off,
duplex-on/off, Private Mode block, listen refused when voice off,
listen refused without a Vosk model).

## 4. Live proofs (this sandbox, 2026-11-08)

Proved live, with the REAL recogniser and REAL synthesis (no fakes):

- **Real Vosk on real speech**: all 6 lessac fixture WAVs
  transcribed to full sentences, e.g. fixture 0 "can you remind me
  what the weather looks like tomorrow morning", fixture 5 "i
  finished reading that book you lent me and i love the ending".
- **Piper → Vosk round trip**: Piper lessac-medium synthesised
  "Hello, this is a test of the voice." (22,050 Hz, loaded in
  2.38 s), resampled to 16 kHz, and the real Vosk recogniser heard
  back exactly "hello this is a test of the voice".
- **Silence and pure tone** through the real recogniser return ""
  with no error — the recogniser runs, it hears no words.
- **Dead mic, live**: `voice listen` on a temp copy with the real
  Vosk model visible and no microphone on this machine printed
  "Could not open the microphone (PortAudioError...)" three times,
  then "Voice loop stopped (Listening is stopping — the microphone
  kept failing (... 3 times in a row). Chat still works; turn voice
  back on when the mic is fixed.) — 0 turn(s). The microphone is
  closed." Exit code 0.
- **CLI, live** (temp copy, real files untouched): `voice status`
  reports voice OFF, duplex OFF, the missing Vosk model, "speech
  engine: none", and the headphones guidance; `voice on` /
  `duplex-on` flip the switches (visible in `status`); `voice off`
  flips back; `voice listen` with voice off refuses with exit 1.
  With `WREN_PIPER_VOICE` set, status reports "speech engine:
  Piper (en_US-lessac-medium)" and "listening: Vosk + microphone
  library ready".

## 5. No-names check

A grep for the guarded personal names (the same four the
no-names packaging test guards against, plus the distribution
handle) over `tools/voice.py`, `tests/test_voice.py`,
`self/switches.json`, and this file: **no hits**. `main.py` still has only its two pre-existing
mentions (module docstring and the VERSION comment) — the voice
edits added none. VERSION is still `WREN V3 pc` (not bumped, per
instructions). The `models/` symlink was not touched and nothing
was copied into it; the Vosk and Piper models used for live proof
were read-only references outside this copy.

## 6. Honest gaps — device-gated, NOT proven here

- **Real microphone and speakers**: this sandbox has no mic and
  no audio output. A real listen→reply→speak turn on a real
  machine is unproven until the owner runs `voice listen` there.
  The dead-mic path (above) is the only live mic behaviour shown.
- **Real TTS out loud**: Piper synthesis is proven (audio bytes
  produced, heard back by Vosk), but no sound was actually played
  through speakers here — playback goes through sounddevice, which
  needs a real audio device. pyttsx3 / Windows SAPI were not run
  at all here (pyttsx3 is not installed in this sandbox; SAPI is
  Windows-only). On Windows, SAPI is the zero-download fallback
  and is unproven until run there.
- **Speaker duplex (echo) on real hardware**: echo *detection* is
  proven with injected audio; whether speakers actually feed back,
  and how often genuine speech survives it, is unproven until a
  real-machine test with speakers. The in-app label stays "speaker
  mode — limited, headphones recommended" until then.
- **Vosk model not bundled**: `models/` in this copy holds only
  the brain GGUFs — there is no `vosk-model-small-en-us-0.15`
  folder here. Listening refuses plainly until the packaging step
  puts the model folder in `models/` (same as the brain files).
  Likewise no Piper voice model ships in `voices/` — the owner
  downloads one once (see §1) or uses pyttsx3/SAPI.
- **Windows loopback-adjacent behaviour** (hearing other apps'
  audio): not built and not claimed — that needs a Windows
  loopback capture path, which is a separate job.
- **Voice loop + brain**: the loop's default reply is the local
  brain, but no live voice turn ever reached a brain here (no mic,
  so no heard phrase). The brain path itself is the existing
  `brain.generate`, unchanged.

## 7. Files changed / added

- Added: `tools/voice.py` (listening, TTS, duplex, loop, switches).
- Added: `tests/test_voice.py` (70 tests).
- Added: `TESTS_VOICE_V4.md` (this file).
- Changed: `main.py` — `voice`/`duplex_listening` in
  `_DEFAULT_SWITCHES`, voice switches on the `status` line, new
  `cmd_voice` + `voice` subparser + dispatch. Nothing else.
- Changed: `self/switches.json` — `"voice": false`,
  `"duplex_listening": false` added.
- Not touched: `~/workspace/noor-helper-ai/` (V3),
  `~/workspace/your_files/`, `models/` (symlink, read-only
  reference), VERSION, anything uploaded or shared (nothing was).
