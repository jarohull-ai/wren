"""Voice: offline listening + speaking for the Helper.

Mic capture is sounddevice + offline Vosk transcription (16 kHz mono
PCM). Nothing is ever sent anywhere: audio never leaves the machine,
and no recording is kept — a heard phrase is transcribed and the
audio is dropped at once.

TTS research (done 2026-11-08, before building, from the projects'
own docs and current comparisons):
- pyttsx3: free, offline, wraps the operating system's own engine —
  SAPI5, built into Windows since Windows 2000, so zero extra
  download on Windows; espeak-ng on Linux, which needs the system
  package installed. Robotic voice, not thread-safe, and it hangs
  or raises on headless Linux with no audio device.
- Piper: free and open (GPL-3.0 engine, each voice under its own
  licence), neural, natural-sounding, CPU-fast (about 40x real time
  in published tests), and the piper-tts wheel ships its own
  espeak-ng phonemiser data, so there is nothing else to install.
  It needs a voice model downloaded once (medium about 63 MB, low
  about 15 MB) plus onnxruntime, and it synthesises audio only — it
  does not play it, so this module plays its PCM through
  sounddevice. The original rhasspy/piper project was archived
  2026-10-06 and development moved to OHF-Voice/piper1-gpl.
Decision: Piper first, but ONLY when a voice model file is actually
present — best voice, identical on every platform. Then pyttsx3,
then Windows SAPI through PowerShell, then an honest refusal that
names what is missing. No cloud TTS anywhere, ever.

Duplex listening (finish what is being said while listening, then
answer what was heard — never stop mid-sentence): capture runs in a
thread while the speaker runs to completion, and the captured audio
is transcribed only after speaking finishes. Echo detection: if the
transcription is (nearly) the words just spoken back, that is the
speaker feeding into the mic, and it is labelled plainly and never
answered as if the owner said it. Headphones guidance is stated
in-app: headphones are safe; speakers may hear the reply back, and
clean speaker duplex is NOT claimed until a real-machine test
shows it.

Switches (self/switches.json, both default OFF):
- "voice": the voice loop may run at all.
- "duplex_listening": the loop speaks while listening (duplex mode).
The Master switch stops both, including mid-loop — the loop re-checks
the switches before every turn, and the microphone is opened fresh
per turn and closed in a finally, so stopping never leaves a mic
open. Genderless throughout: the owner is "the owner" / "them",
never gendered.

This module is importable by the GUI later: the CLI in main.py
calls the same classes and functions, nothing here is CLI-only.
Injectable functions (listen_fn, speak_fn, capture_fn, recogniser)
exist so the whole loop is testable with no microphone or speakers.
"""
import datetime
import io
import inspect
import json
import os
import queue
import re
import subprocess
import threading
import time
import wave
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
SWITCHES_FILE = SELF_DIR / "switches.json"
VOICES_DIR = BASE / "voices"

SAMPLE_RATE = 16000
BLOCK_FRAMES = 4000
MODEL_DIR_NAME = "vosk-model-small-en-us-0.15"
PHRASE_TIME_LIMIT = 30.0
# How many real listen failures in a row (not silence — silence is
# normal) before the loop stops itself with a plain message instead
# of looping forever on a dead mic. Three: one glitch is forgiven,
# a dead mic is not retried endlessly.
MIC_FAILURE_LIMIT = 3
# Default Piper voice to look for in voices/. A suggestion only —
# no voice model ships with this build; the owner downloads one
# once (see the module docstring) and puts the .onnx + .onnx.json
# pair in voices/ (or sets WREN_PIPER_VOICE to its full path).
DEFAULT_PIPER_VOICE = "en_US-lessac-medium"

VOICE_SWITCH = "voice"
DUPLEX_SWITCH = "duplex_listening"
VOICE_SESSION_SWITCH = "voice_session"
HANDSFREE_SWITCH = "handsfree"
HANDSFREE_MODE_KEY = "handsfree_mode"
# Hands-free modes: auto-send after this many seconds of silence.
HANDSFREE_MODES = ("5s", "7s")
HANDSFREE_SILENCE = {"5s": 5.0, "7s": 7.0}
HANDSFREE_MODE_DEFAULT = "5s"

_MODEL_CACHE = {}
_PIPER_CACHE = {}


# ---------------------------------------------------------------- switches

def _read_switches(switches_path=None):
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def voice_enabled(switches_path=None):
    """True only when the voice switch is on."""
    return bool(_read_switches(switches_path).get(VOICE_SWITCH, False))


def duplex_enabled(switches_path=None):
    """True only when the duplex-listening switch is on."""
    return bool(_read_switches(switches_path).get(DUPLEX_SWITCH, False))


def _set_switch(key, enabled, switches_path=None):
    """Flip one switch, keeping every other switch as it is.
    Returns the new value. A failed write leaves the old switches
    intact, says so plainly, and re-raises."""
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    data = _read_switches(path)
    data[key] = bool(enabled)
    # Never overwrite the switches file from empty (Bunny,
    # Nov 21 ~22:40 CST — audit decision 1): a damaged file
    # still reads fail-open, but no flip may destroy it.
    from tools import switches as _switches_mod

    reason = _switches_mod.write_guard_reason(path, data)
    if reason:
        print(reason)
        raise OSError(reason)
    try:
        from tools import safe_io

        safe_io.atomic_write_json(path, data)
    except OSError as e:
        print("I could not save the switches file %s (%s) — the "
              "%s switch is unchanged." % (path, e, key))
        raise
    return bool(enabled)


def set_voice(enabled, switches_path=None):
    return _set_switch(VOICE_SWITCH, enabled, switches_path)


def set_duplex(enabled, switches_path=None):
    return _set_switch(DUPLEX_SWITCH, enabled, switches_path)


def handsfree_enabled(switches_path=None):
    """True only when the hands-free session switch is on. This
    mirrors a live session in the file; it never auto-starts
    listening — a fresh launch always starts hands-free OFF."""
    return bool(_read_switches(switches_path).get(HANDSFREE_SWITCH, False))


def set_handsfree(enabled, switches_path=None):
    return _set_switch(HANDSFREE_SWITCH, enabled, switches_path)


def handsfree_mode(switches_path=None):
    """Stored hands-free mode, "5s" or "7s". Anything missing or
    unknown reads as "5s" — the default."""
    mode = _read_switches(switches_path).get(HANDSFREE_MODE_KEY,
                                            HANDSFREE_MODE_DEFAULT)
    return mode if mode in HANDSFREE_MODES else HANDSFREE_MODE_DEFAULT


def set_handsfree_mode(mode, switches_path=None):
    """Store the hands-free mode ("5s" or "7s"). Anything else
    stores as "5s". Returns the stored mode. A failed write
    leaves the old switches intact, says so plainly, and
    re-raises — same contract as _set_switch."""
    mode = mode if mode in HANDSFREE_MODES else HANDSFREE_MODE_DEFAULT
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    data = _read_switches(path)
    data[HANDSFREE_MODE_KEY] = mode
    # Never overwrite the switches file from empty (Bunny,
    # Nov 21 ~22:40 CST — audit decision 1): a damaged file
    # still reads fail-open, but no flip may destroy it.
    from tools import switches as _switches_mod

    reason = _switches_mod.write_guard_reason(path, data)
    if reason:
        print(reason)
        raise OSError(reason)
    try:
        from tools import safe_io

        safe_io.atomic_write_json(path, data)
    except OSError as e:
        print("I could not save the switches file %s (%s) — the "
              "hands-free mode is unchanged." % (path, e))
        raise
    return mode


def voice_session_enabled(switches_path=None):
    """True only when the voice-separation switch is on."""
    return bool(_read_switches(switches_path).get(VOICE_SESSION_SWITCH, False))


def set_voice_session(enabled, switches_path=None):
    return _set_switch(VOICE_SESSION_SWITCH, enabled, switches_path)


def voice_session_ready(switches_path=None, app_root=None):
    """\"\" when a voice-separation session could start right now,
    else the plain reason it cannot (switch off, sherpa-onnx
    missing, or the TitaNet-small model file missing). Read-only:
    it never starts a session."""
    if not voice_session_enabled(switches_path):
        return ("Voice separation is off — turn it on with: "
                "voice session-on.")
    try:
        from tools.voice_embedding import (default_model_paths,
                                           sherpa_available)
    except Exception as exc:
        return ("Voice separation cannot start "
                f"({exc.__class__.__name__}).")
    ok, why = sherpa_available()
    if not ok:
        return (f"Voice separation cannot start — {why}. "
                "Install sherpa-onnx and put the TitaNet-small "
                "model file in models/ first.")
    model_path = next((p for p in default_model_paths(app_root)
                       if p.is_file()), None)
    if model_path is None:
        return ("Voice separation cannot start — the "
                "TitaNet-small model file "
                "(nemo_en_titanet_small.onnx) is missing from "
                "models/. Download it once into models/ first.")
    return ""


def start_voice_session(switches_path=None, app_root=None):
    """Start an anonymous voice-separation session, or say plainly why
    it cannot start. Returns (separator, embed_fn, reason): reason is
    "" when the session started, otherwise the plain reason and both
    values are None. The backend is OPTIONAL and never faked: without
    sherpa-onnx or the TitaNet-small model file in models/, there is
    no session and nothing is labelled. The separator lives in RAM
    only; end it with separator.end_session() when the loop stops.
    Never raises."""
    reason = voice_session_ready(switches_path, app_root)
    if reason:
        return None, None, reason
    try:
        from tools.voice_embedding import (EmbeddingVoiceSeparator,
                                           default_model_paths,
                                           sherpa_embed_fn)
    except Exception as exc:
        return None, None, ("Voice separation cannot start "
                            f"({exc.__class__.__name__}).")
    model_path = next((p for p in default_model_paths(app_root)
                       if p.is_file()), None)
    try:
        embed_fn = sherpa_embed_fn(model_path)
    except Exception as exc:
        return None, None, (f"Voice separation cannot start — the model "
                            f"file could not be loaded ({exc}).")
    separator = EmbeddingVoiceSeparator()
    separator.start()
    return separator, embed_fn, ""


def label_heard_phrase(separator, embed_fn, wav_bytes):
    """Label one heard phrase: (label, detail). Label is "Guest Voice
    N" or "uncertain". Never raises and never labels when the session
    is not running — a missing session, backend, or audio is
    "uncertain" with the reason named. The label is for the live
    display only; the caller must never write it into chat history
    or memory."""
    if separator is None or embed_fn is None or wav_bytes is None:
        return "uncertain", {"reason": "no voice session active"}
    try:
        from tools.voice_embedding import wav_to_samples

        rate, samples, reason = wav_to_samples(wav_bytes)
        if samples is None:
            return "uncertain", {"reason": reason}
        return separator.label_samples(samples, rate, embed_fn)
    except Exception as exc:
        return "uncertain", {"reason": f"labelling failed ({exc.__class__.__name__})"}


def voice_blocked_reason(switches_path=None):
    """Plain one-line reason the voice loop cannot run, or "" when
    it can. Never silent: every missing piece is named. Master
    OFF is checked here, so a loop that re-checks
    this before every turn stops the moment either flips."""
    s = _read_switches(switches_path)
    if not s.get("master", True):
        return "Master switch is OFF — voice is off. Turn the Master switch on in the Switches tab."
    if not s.get(VOICE_SWITCH, False):
        return "Voice is OFF — turn it on before listening or speaking."
    return ""


# ------------------------------------------------------------------- Vosk

def model_dir():
    """Bundled Vosk model folder. WREN_VOSK_MODEL overrides it
    (tests / an owner-supplied model); otherwise models/ next to
    this package. The model is NOT in this copy yet — it is a
    packaging step to put the folder in models/, exactly like the
    brain model files. Until then, listening refuses plainly."""
    override = os.environ.get("WREN_VOSK_MODEL")
    if override:
        return Path(override)
    return BASE / "models" / MODEL_DIR_NAME


def _model_files_present(path):
    p = Path(path)
    return ((p / "am" / "final.mdl").is_file()
            and (p / "graph" / "Gr.fst").is_file()
            and (p / "conf" / "model.conf").is_file())


def vosk_available():
    """True when the Vosk library imports AND the model is in place."""
    try:
        import vosk  # noqa
    except Exception:
        return False
    return _model_files_present(model_dir())


def mic_available():
    """True when a microphone capture library (sounddevice) imports.
    Import alone does not prove a mic is plugged in — opening the
    stream is what proves that, and it reports plainly when it fails."""
    try:
        import sounddevice  # noqa
        return True
    except Exception:
        return False


def stt_status():
    """Plain one-line reason listening cannot run, or "" when it can.
    Never silent: every missing piece is named."""
    try:
        import vosk  # noqa
    except Exception:
        return "Vosk is not installed — listening cannot run on this machine yet."
    if not _model_files_present(model_dir()):
        return (f"Vosk model is missing ({model_dir()}) — listening "
                "cannot run until the model folder is in place.")
    if not mic_available():
        return ("Vosk is ready but no microphone capture library "
                "(sounddevice) is installed — listening cannot open "
                "the mic.")
    return ""


def _load_model(path):
    from vosk import Model

    key = str(Path(path))
    if key not in _MODEL_CACHE:
        _MODEL_CACHE[key] = Model(key)
    return _MODEL_CACHE[key]


def _new_recognizer(path):
    from vosk import KaldiRecognizer

    return KaldiRecognizer(_load_model(path), SAMPLE_RATE)


def _result_text(result_json):
    try:
        return normalize_heard_name(
            json.loads(result_json).get("text", "").strip())
    except Exception:
        return ""


# The small Vosk model (vosk-model-small-en-us-0.15) does not
# know the name "Wren" — it hears it as "rin" every time, and
# there was no correction anywhere, so the misheard name went
# straight to the brain. This maps the standalone word "rin"
# to "Wren" in transcribed speech. Word-boundary only: words
# that merely contain "rin" ("ring", "during", "rinse") are
# untouched. Narrow on purpose — no general homophone fixer.
_RIN_RE = re.compile(r"\brin\b", re.IGNORECASE)


def normalize_heard_name(text):
    """Map the standalone word "rin" to "Wren" in transcribed
    speech (the small Vosk model hears the name that way).
    Case-insensitive; only the whole word, never inside another
    word. Empty input stays empty."""
    if not text:
        return ""
    return _RIN_RE.sub("Wren", text)


def _partial_text(result_json):
    """Live hypothesis from a Vosk PartialResult. This reads the
    "partial" key — NOT "text": Vosk final results carry "text",
    partial results carry "partial", and reading the wrong key
    made every partial come back empty (so a started phrase never
    got its full phrase time limit, and no partial was ever
    shown). A partial is an evolving hypothesis, never a
    transcript, and it never sends anything by itself."""
    try:
        return json.loads(result_json).get("partial", "").strip()
    except Exception:
        return ""


def transcribe_pcm(pcm_bytes, _model_dir=None, _recognizer=None):
    """Recognise raw 16 kHz mono 16-bit PCM, fully offline.
    Returns (text, reason): text is "" with a plain reason when the
    recogniser cannot run; "" with reason "" means silence / no words."""
    if _recognizer is None:
        try:
            import vosk  # noqa
        except Exception:
            return "", "Vosk is not installed — listening cannot run on this machine yet."
        mdir = Path(_model_dir) if _model_dir is not None else model_dir()
        if not _model_files_present(mdir):
            return "", (f"Vosk model is missing ({mdir}) — listening "
                       "cannot run until the model folder is in place.")
        try:
            _recognizer = _new_recognizer(mdir)
        except Exception as exc:
            return "", (f"Could not start offline recognition "
                       f"({exc.__class__.__name__}: {exc}).")
    text = ""
    chunk = 2 * BLOCK_FRAMES
    try:
        for i in range(0, len(pcm_bytes), chunk):
            if _recognizer.AcceptWaveform(pcm_bytes[i:i + chunk]):
                text = _result_text(_recognizer.Result()) or text
        final = _result_text(_recognizer.FinalResult())
    except Exception as exc:
        return "", ("offline recognition failed while listening (%s) — "
                    "nothing was transcribed from that phrase."
                    % (exc.__class__.__name__,))
    return (final or text).strip(), ""


# --------------------------------------------------------------- resampling

def resample_pcm(pcm_bytes, from_rate, to_rate=SAMPLE_RATE):
    """Resample 16-bit mono PCM from one rate to another (linear
    interpolation). Same rate returns the input unchanged. A numpy
    fast path is used when numpy is there; otherwise a plain
    Python loop does the same maths, so resampling never depends
    on numpy being installed. Empty input returns empty output."""
    if not pcm_bytes:
        return b""
    if int(from_rate) == int(to_rate):
        return bytes(pcm_bytes)
    if int(from_rate) <= 0 or int(to_rate) <= 0:
        raise ValueError("sample rates must be positive")
    try:
        import numpy as np

        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
        n_out = max(1, int(round(len(samples) * to_rate / from_rate)))
        if len(samples) == 1:
            return (np.full(n_out, samples[0], dtype=np.int16).tobytes())
        idx = np.linspace(0, len(samples) - 1, n_out)
        out = np.interp(idx, np.arange(len(samples)), samples)
        return np.clip(out, -32768, 32767).astype(np.int16).tobytes()
    except ImportError:
        import struct

        n_in = len(pcm_bytes) // 2
        samples = struct.unpack("<%dh" % n_in, pcm_bytes[:n_in * 2])
        n_out = max(1, int(round(n_in * to_rate / from_rate)))
        if n_in == 1:
            return struct.pack("<%dh" % n_out, *([samples[0]] * n_out))
        out = []
        for i in range(n_out):
            pos = i * (n_in - 1) / (n_out - 1) if n_out > 1 else 0
            lo = int(pos)
            frac = pos - lo
            hi = min(lo + 1, n_in - 1)
            val = samples[lo] * (1 - frac) + samples[hi] * frac
            out.append(max(-32768, min(32767, int(round(val)))))
        return struct.pack("<%dh" % n_out, *out)


def decode_wav_pcm(wav_bytes):
    """Decode a WAV to 16 kHz mono 16-bit PCM for the recogniser.
    Any sample rate is resampled; stereo is downmixed by averaging;
    8-bit and 16-bit samples are accepted. Returns (pcm_bytes, "") on
    success, or ("", reason) naming the problem plainly."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as w:
            rate, channels, width = (w.getframerate(), w.getnchannels(),
                                     w.getsampwidth())
            frames = w.readframes(w.getnframes())
    except Exception as exc:
        return "", f"Could not read WAV audio ({exc.__class__.__name__})."
    if width not in (1, 2):
        return "", (f"WAV sample width {width} bytes is not supported — "
                    "use 8-bit or 16-bit WAV audio.")
    if channels < 1:
        return "", "WAV has no audio channels."
    if width == 1:
        # 8-bit WAV is unsigned, centred on 128.
        import struct

        raw = struct.unpack("<%dB" % len(frames), frames)
        samples = [ (v - 128) * 256 for v in raw ]
    else:
        import struct

        samples = list(struct.unpack("<%dh" % (len(frames) // 2),
                                     frames[:len(frames) // 2 * 2]))
    if channels > 1:
        mono = []
        for i in range(0, len(samples) - channels + 1, channels):
            mono.append(sum(samples[i:i + channels]) // channels)
        samples = mono
    import struct

    pcm = struct.pack("<%dh" % len(samples), *samples) if samples else b""
    if rate != SAMPLE_RATE:
        pcm = resample_pcm(pcm, rate, SAMPLE_RATE)
    return pcm, ""


def transcribe_wav_bytes(wav_bytes, _model_dir=None, _recognizer=None):
    """Decode a WAV (any rate, mono/stereo, 8/16-bit) and recognise
    it offline. Returns (ok, text, reason): ok False names the
    problem plainly, never silent."""
    pcm, reason = decode_wav_pcm(wav_bytes)
    if reason:
        return False, "", reason
    text, reason = transcribe_pcm(pcm, _model_dir=_model_dir,
                                  _recognizer=_recognizer)
    if reason:
        return False, "", reason
    return True, text, ""


# -------------------------------------------------------------- mic capture

class MicFailureTracker:
    """Counts consecutive REAL listen failures (a reason was given —
    dead mic, missing library, recogniser crash). Silence resets
    it: nothing heard is not a failure. When the count reaches the
    limit, ``note`` returns the plain disable message, and the
    loop stops itself instead of looping forever on a dead mic."""

    def __init__(self, limit=MIC_FAILURE_LIMIT):
        self.limit = limit
        self.consecutive = 0
        self.last_reason = ""

    def note(self, ok, reason=""):
        """Record one listen outcome. Returns the plain stop message
        when this failure hits the limit, else None."""
        if ok:
            self.consecutive = 0
            self.last_reason = ""
            return None
        if not (reason or "").strip():
            self.consecutive = 0
            self.last_reason = ""
            return None
        self.consecutive += 1
        self.last_reason = reason
        if self.consecutive >= self.limit:
            return ("Listening is stopping — the microphone kept "
                    "failing (%s, %d times in a row). Chat still "
                    "works; turn voice back on when the mic is fixed."
                    % (reason, self.consecutive))
        return None

    def reset(self):
        self.consecutive = 0
        self.last_reason = ""


class SilenceTimer:
    """Fires once after `seconds` of no activity. reset() on every
    phrase. cancel() prevents firing. Pure and clock-injected, so
    it is testable without a microphone."""

    def __init__(self, seconds=5.0, clock=None):
        self.seconds = seconds
        self.clock = clock or time.monotonic
        self._deadline = None
        self._fired = False

    def reset(self):
        self._deadline = self.clock() + self.seconds
        self._fired = False

    def cancel(self):
        self._deadline = None
        self._fired = False

    def due(self):
        if self._deadline is None or self._fired:
            return False
        if self.clock() >= self._deadline:
            self._fired = True
            return True
        return False


def _live_chunks(stream, deadline_box):
    """Yield 4000-frame blocks from a sounddevice stream until the
    deadline in `deadline_box[0]` (seconds, monotonic). Each block
    is ~0.25 s of audio, so the deadline is checked between blocks
    and never overshot by much."""
    while time.monotonic() < deadline_box[0]:
        try:
            data, _overflowed = stream.read(BLOCK_FRAMES)
        except Exception:
            return
        yield bytes(data)


def _phrase_wav(audio):
    """WAV bytes for 16-bit mono 16 kHz PCM, or None when empty.
    Stdlib only. The caller labels the phrase from these bytes and
    discards them at once — they are never saved by this module."""
    if not audio:
        return None
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(bytes(audio))
    return buf.getvalue()


def _listen_once_impl(timeout=5.0, _stream=None, _recognizer=None,
                      _model_dir=None, _clock=None, on_partial=None,
                      want_audio=False):
    """One phrase via offline Vosk. Returns (ok, text, reason, wav).
    Silence is NOT an error: nothing heard within `timeout`
    returns (False, "", "", None) so the caller's loop treats it as
    "no phrase yet". A real failure names itself in `reason`. The
    microphone is opened fresh for this one phrase and closed in a
    finally — it is never left open. `on_partial`, when given, is
    called with each non-empty live partial hypothesis, in order,
    as it arrives; it changes no return value, timeout, or mic
    handling, and a callback failure never kills the listen.
    `wav` is the phrase's audio as 16-bit mono 16 kHz WAV bytes,
    only when want_audio and a phrase was heard; otherwise None.
    `_stream` / `_recognizer` / `_model_dir` are test injection
    only: `_stream` is an iterable of 16 kHz mono 16-bit PCM byte
    chunks standing in for the microphone. Production passes none
    of them."""
    clock = _clock or time.monotonic
    mdir = Path(_model_dir) if _model_dir is not None else model_dir()
    if _recognizer is None:
        try:
            import vosk  # noqa
        except Exception:
            return False, "", "Vosk is not installed — listening cannot run on this machine yet.", None
        if not _model_files_present(mdir):
            return False, "", (f"Vosk model is missing ({mdir}) — listening "
                               "cannot run until the model folder is in place."), None
        try:
            _recognizer = _new_recognizer(mdir)
        except Exception as exc:
            return False, "", (f"Could not start offline recognition "
                               f"({exc.__class__.__name__}: {exc})."), None
    stream = None
    start = clock()
    deadline_box = [start + timeout]
    if _stream is None:
        try:
            import sounddevice as sd
        except Exception:
            return False, "", ("sounddevice is not installed — listening "
                               "cannot open the microphone."), None
        try:
            stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                                    dtype="int16", blocksize=BLOCK_FRAMES)
            stream.start()
        except Exception as exc:
            # If the stream was created but start() failed, close
            # it — an unstarted stream left open here is a leak on
            # the failure path (V40.9).
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            return False, "", (f"Could not open the microphone "
                               f"({exc.__class__.__name__}: {exc})."), None
        chunks = _live_chunks(stream, deadline_box)
    else:
        chunks = iter(_stream)
    heard = False
    phrase_start = None
    audio = bytearray()
    try:
        for chunk in chunks:
            if not chunk:
                continue
            audio += chunk
            if _recognizer.AcceptWaveform(chunk):
                text = _result_text(_recognizer.Result())
                if text:
                    return True, text, "", (_phrase_wav(audio) if want_audio else None)
            else:
                partial = _partial_text(_recognizer.PartialResult())
                if partial:
                    if on_partial is not None:
                        try:
                            on_partial(partial)
                        except Exception:
                            # A display callback must never kill a
                            # listen in progress.
                            pass
                    if not heard:
                        heard = True
                        phrase_start = clock()
                    # A started phrase gets the full phrase time
                    # limit — the timeout only bounds waiting for
                    # speech to START.
                    deadline_box[0] = phrase_start + PHRASE_TIME_LIMIT
            if heard and phrase_start is not None and clock() - phrase_start > PHRASE_TIME_LIMIT:
                break
        final = _result_text(_recognizer.FinalResult())
        if final:
            return True, final, "", (_phrase_wav(audio) if want_audio else None)
    except Exception as exc:
        return False, "", f"listening failed ({exc.__class__.__name__})", None
    finally:
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
    return False, "", "", None


def listen_once(timeout=5.0, _stream=None, _recognizer=None,
                _model_dir=None, _clock=None, on_partial=None):
    """One phrase via offline Vosk. Returns (ok, text, reason).
    Same contract as before — see _listen_once_impl. The phrase's
    audio is discarded; use listen_once_with_audio when the caller
    needs it (voice separation)."""
    ok, text, reason, _wav = _listen_once_impl(
        timeout, _stream, _recognizer, _model_dir, _clock, on_partial)
    return ok, text, reason


def listen_once_with_audio(timeout=5.0, _stream=None, _recognizer=None,
                           _model_dir=None, _clock=None, on_partial=None):
    """One phrase via offline Vosk, with the phrase's audio.
    Returns (ok, text, reason, wav_bytes_or_None). The audio is for
    the caller to label (voice separation) and discard at once — it
    is never saved by this module. Same contract as listen_once
    otherwise."""
    return _listen_once_impl(timeout, _stream, _recognizer, _model_dir,
                             _clock, on_partial, want_audio=True)


# --------------------------------------------------------------------- TTS

def split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    return [p for p in parts if p]


def piper_voice_path():
    """Piper voice model (.onnx) to use, or None when no voice is
    installed. WREN_PIPER_VOICE names a full path; otherwise
    voices/<default>.onnx, else the first .onnx in voices/. The
    matching .onnx.json config must sit beside it — Piper will not
    start without both, so a model without its config does not
    count as installed."""
    override = os.environ.get("WREN_PIPER_VOICE")
    candidates = []
    if override:
        candidates.append(Path(override))
    candidates.append(VOICES_DIR / (DEFAULT_PIPER_VOICE + ".onnx"))
    try:
        if VOICES_DIR.is_dir():
            candidates.extend(sorted(VOICES_DIR.glob("*.onnx")))
    except OSError:
        pass
    for cand in candidates:
        if cand.is_file() and Path(str(cand) + ".json").is_file():
            return cand
    return None


def _piper_available():
    try:
        import piper  # noqa
    except Exception:
        return False
    return piper_voice_path() is not None


def tts_engine_name():
    """Best TTS engine available right now, in the order speak_all
    tries them: Piper (voice model present), pyttsx3, Windows SAPI
    via PowerShell, or none. The name is the plain truth for the
    status screen — it never claims an engine that is not there."""
    if _piper_available():
        return "Piper (%s)" % piper_voice_path().stem
    try:
        import pyttsx3  # noqa
        return "pyttsx3"
    except Exception:
        pass
    if os.name == "nt":
        return "Windows SAPI (PowerShell System.Speech)"
    return "none"


def tts_status():
    """Plain one-line reason speaking cannot run, or "" when it can.
    Never silent: every missing piece is named."""
    if tts_engine_name() == "none":
        return ("No speech engine on this machine — install pyttsx3 "
                "(Windows: nothing else needed, it uses the built-in "
                "voice; Linux: also install espeak-ng), or put a "
                "Piper voice model (.onnx + .onnx.json) in voices/ "
                "with piper-tts installed. Until then I can listen "
                "and reply in text, but I cannot speak out loud.")
    return ""


def _load_piper_voice(path):
    from piper import PiperVoice

    key = str(Path(path))
    if key not in _PIPER_CACHE:
        _PIPER_CACHE[key] = PiperVoice.load(key)
    return _PIPER_CACHE[key]


class Speaker:
    """Speaks text out loud, offline, sentence by sentence.

    Engine order (see the module docstring): Piper when a voice
    model is present, then pyttsx3, then Windows SAPI. speak_all()
    never raises — a TTS failure returns False with last_error set
    in plain words, and the text reply is still delivered. stop()
    ends speaking between sentences (and kills a running
    PowerShell SAPI process); duplex never calls stop() — it
    finishes what it is saying, by design."""

    def __init__(self):
        self.stop_event = threading.Event()
        self._proc = None
        self.speaking = False
        self.last_error = ""
        # _speak_fn / _play_fn are test injection only: _speak_fn
        # speaks one sentence and returns True/False; _play_fn
        # plays Piper PCM bytes at a sample rate. Production
        # passes neither.
        self._speak_fn = None
        self._play_fn = None

    def stop(self):
        self.stop_event.set()
        self.speaking = False
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass
            self._proc = None

    def engine_name(self):
        return tts_engine_name()

    def speak_all(self, text):
        self.stop_event.clear()
        self.speaking = True
        try:
            ok = self._speak_all_inner(text)
            if not ok and not self.last_error and not self.stop_event.is_set():
                # Stopping on purpose is not a failure — no error
                # is recorded for it.
                self.last_error = (
                    "I tried to speak this reply out loud but no voice "
                    "engine is available on this machine — the text "
                    "reply is still shown.")
            elif ok:
                self.last_error = ""
            return ok
        except Exception as exc:
            self.last_error = (
                "I tried to speak this reply out loud but the voice "
                "engine failed (%s) — the text reply is still shown."
                % exc.__class__.__name__)
            return False
        finally:
            self.speaking = False

    def speak_stream(self, sentence_queue, job_id=None,
                     job_is_current=None):
        """Speak sentences from a queue as they arrive (V40.10
        streaming). sentence_queue yields (sentence, job_id)
        pairs; a None item ends the stream. A sentence whose
        job_id is not the job this stream speaks for is dropped
        — a cancelled job's words never reach the speaker. The
        speaker waits in silence when the brain is slow; it
        never fills the gap with filler. job_is_current, when
        given, is called with this stream's job_id: when it
        says the job is no longer current (a newer job took
        over), the stream ends at once. Returns True when the
        stream ended cleanly (the queue closed), False when it
        was stopped, superseded, or a TTS failure occurred
        (last_error set). Never raises."""
        self.stop_event.clear()
        self.speaking = True
        try:
            while True:
                if self.stop_event.is_set():
                    return False
                if job_is_current is not None:
                    try:
                        if not job_is_current(job_id):
                            return False
                    except Exception:
                        pass
                try:
                    item = sentence_queue.get(timeout=0.25)
                except queue.Empty:
                    # No sentence yet — wait in silence, keep
                    # checking the stop and the job.
                    continue
                if item is None:
                    return True
                try:
                    sentence, sent_job = item
                except Exception:
                    continue
                if sent_job is not None and job_id is not None \
                        and sent_job != job_id:
                    continue
                if not (sentence or "").strip():
                    continue
                if not self._speak_one(sentence):
                    return False
        except Exception as exc:
            self.last_error = (
                "I tried to speak this reply out loud but the voice "
                "engine failed (%s) — the text reply is still shown."
                % exc.__class__.__name__)
            return False
        finally:
            self.speaking = False

    def _speak_one(self, sentence):
        """Speak one sentence through the engine chain (Piper,
        then pyttsx3, then Windows SAPI), the same order as
        _speak_all_inner. The _speak_fn test hook, when set,
        speaks the sentence directly — it is the one-sentence
        hook, and the streaming path is its caller. Returns
        True when the sentence was spoken, False on failure or
        stop (last_error set on a real failure)."""
        if self._speak_fn is not None:
            try:
                return bool(self._speak_fn(sentence))
            except Exception as exc:
                self.last_error = (
                    "the voice engine failed (%s)"
                    % exc.__class__.__name__)
                return False
        errors = []
        if _piper_available():
            if self._speak_piper([sentence], errors):
                return True
        try:
            import pyttsx3
        except Exception:
            pyttsx3 = None
        if pyttsx3 is not None:
            if self._speak_pyttsx3(pyttsx3, [sentence], errors):
                return True
        if os.name == "nt":
            if self._speak_sapi([sentence], errors):
                return True
        if errors and not self.stop_event.is_set():
            self.last_error = errors[-1]
        return False

    def _speak_all_inner(self, text):
        sentences = split_sentences(text)
        if not sentences:
            return True
        errors = []
        # Piper first, when a voice model is actually present.
        if _piper_available():
            if self._speak_piper(sentences, errors):
                return True
        # pyttsx3 next (Windows SAPI built in; Linux espeak-ng).
        try:
            import pyttsx3
        except Exception:
            pyttsx3 = None
        if pyttsx3 is not None:
            if self._speak_pyttsx3(pyttsx3, sentences, errors):
                return True
        # Windows SAPI through PowerShell, last resort on Windows.
        if os.name == "nt":
            if self._speak_sapi(sentences, errors):
                return True
        if errors:
            self.last_error = errors[-1]
        return False

    def _speak_piper(self, sentences, errors):
        try:
            voice_path = piper_voice_path()
            voice = _load_piper_voice(voice_path)
        except Exception as exc:
            errors.append(
                "the Piper voice failed to load (%s) — no speech "
                "was played" % exc.__class__.__name__)
            return False
        for sentence in sentences:
            if self.stop_event.is_set():
                return False
            try:
                chunks = list(voice.synthesize(sentence))
            except Exception as exc:
                errors.append(
                    "the Piper voice failed while speaking (%s)"
                    % exc.__class__.__name__)
                return False
            for chunk in chunks:
                if self.stop_event.is_set():
                    return False
                pcm = chunk.audio_int16_bytes
                rate = chunk.sample_rate
                if not pcm:
                    continue
                if not self._play_pcm(pcm, rate, errors):
                    return False
        return not self.stop_event.is_set()

    def _play_pcm(self, pcm, rate, errors):
        """Play Piper PCM bytes aloud through sounddevice."""
        if self._play_fn is not None:
            try:
                return bool(self._play_fn(pcm, rate))
            except Exception as exc:
                errors.append("playing the spoken audio failed (%s)"
                              % exc.__class__.__name__)
                return False
        try:
            import sounddevice as sd
            import numpy as np
        except Exception:
            errors.append(
                "the Piper voice made audio but sounddevice is not "
                "installed, so it cannot be played aloud")
            return False
        try:
            samples = np.frombuffer(pcm, dtype=np.int16)
            with sd.OutputStream(samplerate=rate, channels=1,
                                 dtype="int16") as stream:
                block = 4096
                for i in range(0, len(samples), block):
                    if self.stop_event.is_set():
                        return False
                    stream.write(samples[i:i + block])
            return True
        except Exception as exc:
            errors.append("playing the spoken audio failed (%s)"
                          % exc.__class__.__name__)
            return False

    def _speak_pyttsx3(self, pyttsx3, sentences, errors):
        if self._speak_fn is not None:
            try:
                return bool(self._speak_fn(" ".join(sentences)))
            except Exception as exc:
                errors.append("the offline voice engine failed (%s)"
                              % exc.__class__.__name__)
                return False
        try:
            engine = pyttsx3.init()
            for sentence in sentences:
                if self.stop_event.is_set():
                    return False
                engine.say(sentence)
                engine.runAndWait()
            return not self.stop_event.is_set()
        except Exception as exc:
            errors.append(
                "the offline voice engine (pyttsx3) failed (%s)"
                % exc.__class__.__name__)
            return False

    def _speak_sapi(self, sentences, errors):
        if self._speak_fn is not None:
            try:
                return bool(self._speak_fn(" ".join(sentences)))
            except Exception as exc:
                errors.append("the Windows voice engine failed (%s)"
                              % exc.__class__.__name__)
                return False
        for sentence in sentences:
            if self.stop_event.is_set():
                return False
            safe = sentence.replace("'", "''")
            cmd = (f"Add-Type -AssemblyName System.Speech; "
                   f"$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                   f"$s.Speak('{safe}')")
            try:
                self._proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-Command", cmd],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._proc.wait()
            except Exception as exc:
                errors.append(
                    "the Windows voice engine failed (%s)"
                    % exc.__class__.__name__)
                self._proc = None
                return False
        self._proc = None
        return not self.stop_event.is_set()


# ------------------------------------------------------------ echo + duplex

def assess_echo_risk(headphones):
    """headphones True -> low risk; False -> echo risk, speakers;
    None (unknown) -> assume speakers. Returns (risk, label) where
    risk is "low" / "high" / "unknown" and label is the plain words
    for the screen."""
    if headphones is True:
        return "low", "headphones — duplex should hear you clearly"
    if headphones is False:
        return "high", ("speakers — echo risk: my own voice feeds back into "
                        "the microphone, so I may hear myself instead of you. "
                        "Headphones recommended; speaker mode is limited.")
    return "unknown", ("headphones unknown — assuming speakers: echo risk, "
                       "headphones recommended; speaker mode is limited.")


def _words(text):
    return re.findall(r"[a-z0-9']+", (text or "").lower())


_STOPWORDS = frozenset(
    "a an the and or but of on in at to for is are was were be been it its "
    "this that these those i you he she we they me him her us them my your "
    "his their our yes no please".split())


def echo_detected(spoken_text, heard_text):
    """True when what was heard is (nearly) the words just spoken
    back — the speaker feeding into the mic. Compares CONTENT words
    only (little words like "the" and "on" are shared by almost any
    two English sentences and must not count): at least three shared
    content words, making up at least half of what was heard. A
    phrase that only shares a word or two does not count."""
    spoken = [w for w in _words(spoken_text) if w not in _STOPWORDS]
    heard = [w for w in _words(heard_text) if w not in _STOPWORDS]
    if not spoken or len(heard) < 3:
        return False
    shared = sum(1 for w in heard if w in spoken)
    return shared >= 3 and shared / len(heard) >= 0.5


def duplex_status(switches_path=None):
    """Plain one-line reason duplex cannot run, or "" when it can.
    Never silent: every missing piece is named."""
    s = _read_switches(switches_path)
    if not s.get("master", True):
        return "Master switch is OFF — duplex listening is off. Turn the Master switch on in the Switches tab."
    if not s.get(DUPLEX_SWITCH, False):
        return "Duplex listening is OFF — turn it on before I listen while I speak."
    if not s.get(VOICE_SWITCH, False):
        return "Voice is OFF — duplex listening needs voice on."
    reason = stt_status()
    if reason:
        return reason
    if tts_engine_name() == "none":
        return "No speech engine on this machine — I cannot speak, so duplex listening cannot run."
    return ""


def finish_turn(text, spoken_fully, pcm, headphones, transcribe_fn=None):
    """The post-utterance answer pass, shared by the injected and
    the real path: transcribe what was captured while speaking,
    flag echo, and hand back the result dict. ``pcm`` empty means
    nothing was captured — reported, never faked."""
    risk, risk_label = assess_echo_risk(headphones)
    result = {"spoken_text": text, "spoken_fully": bool(spoken_fully),
              "heard_text": "", "heard_reason": "",
              "echo_detected": False, "echo_risk": risk,
              "risk_label": risk_label,
              "mode_label": ("headphones" if headphones is True else
                             "speaker mode — limited: echo may garble what "
                             "you said; headphones recommended"),
              "answer_prompt": ""}
    if not pcm:
        result["heard_reason"] = ("nothing was captured while I was speaking "
                                  "— I heard nothing to answer")
        return result
    try:
        heard, reason = (transcribe_fn or
                         (lambda p: transcribe_pcm(p)))(pcm)
    except Exception as exc:
        result["heard_reason"] = (f"transcription failed "
                                  f"({exc.__class__.__name__}: {exc})")
        return result
    if reason:
        result["heard_reason"] = reason
        return result
    result["heard_text"] = (heard or "").strip()
    if not result["heard_text"]:
        result["heard_reason"] = ("silence while I was speaking — "
                                  "nothing to answer")
        return result
    if echo_detected(text, result["heard_text"]):
        result["echo_detected"] = True
        result["heard_reason"] = ("what I heard was mostly my own voice "
                                  "feeding back through the speakers "
                                  "(echo) — I am not treating it as "
                                  "something you said. Headphones would "
                                  "fix this.")
        result["heard_text"] = ""
        return result
    result["answer_prompt"] = result["heard_text"]
    return result


class DuplexSession:
    """One duplex turn: speak ``text`` to completion while capturing,
    then transcribe what was captured and hand it back.

    ``speaker_fn(text) -> bool`` speaks to completion (must NOT stop
    early — callers pass a function that runs to the end; the real
    default is ``Speaker().speak_all``). ``capture_fn() -> bytes``
    returns the raw 16 kHz mono 16-bit PCM captured while speaking.
    ``transcribe_fn(pcm) -> (text, reason)`` defaults to the real
    offline Vosk path. All three are injectable so the whole turn is
    testable without a microphone or speakers."""

    def __init__(self, speaker_fn=None, capture_fn=None, transcribe_fn=None,
                 headphones=None):
        self.speaker_fn = speaker_fn
        self.capture_fn = capture_fn
        self.transcribe_fn = transcribe_fn or (lambda pcm: transcribe_pcm(pcm))
        self.headphones = headphones
        self.risk, self.risk_label = assess_echo_risk(headphones)

    def run(self, text):
        """Speak ``text`` fully while capturing, then answer-pass the
        captured speech. Returns a result dict — never raises for a
        missing mic or a failed capture; those are reported in it."""
        captured = {}

        def _capture():
            try:
                captured["pcm"] = self.capture_fn() if self.capture_fn else b""
            except Exception as exc:
                captured["error"] = (f"capture failed "
                                     f"({exc.__class__.__name__}: {exc})")

        capture_thread = threading.Thread(target=_capture, daemon=True)
        capture_thread.start()
        spoken_fully = False
        speak_error = ""
        try:
            if self.speaker_fn is not None:
                spoken_fully = bool(self.speaker_fn(text))
            else:
                spoken_fully = Speaker().speak_all(text)
        except Exception as exc:
            speak_error = (f"speaking failed ({exc.__class__.__name__}: {exc})")
        capture_thread.join(timeout=5)
        if speak_error:
            result = finish_turn(text, False, b"", self.headphones,
                                 self.transcribe_fn)
            result["heard_reason"] = speak_error
            return result
        if "error" in captured:
            result = finish_turn(text, spoken_fully, b"", self.headphones,
                                 self.transcribe_fn)
            result["heard_reason"] = captured["error"]
            return result
        return finish_turn(text, spoken_fully, captured.get("pcm") or b"",
                           self.headphones, self.transcribe_fn)


def run_duplex(text, headphones=None, switches_path=None, _session=None):
    """Gated duplex turn. Refuses plainly when the switch, Vosk, or
    TTS is missing; otherwise speaks to completion while listening
    and returns the DuplexSession result. ``_session`` is test
    injection only."""
    reason = duplex_status(switches_path)
    if reason:
        return {"spoken_text": text, "spoken_fully": False, "heard_text": "",
                "heard_reason": reason, "echo_detected": False,
                "echo_risk": assess_echo_risk(headphones)[0],
                "risk_label": assess_echo_risk(headphones)[1],
                "mode_label": "", "answer_prompt": ""}
    session = _session or DuplexSession(headphones=headphones)
    return session.run(text)


def live_capture_speak(text, headphones=None, timeout=30.0):
    """The real hardware path: speak with the real Speaker while a
    sounddevice stream captures in a thread, then transcribe with
    real Vosk. Returns the DuplexSession result. The mic + speaker
    running at once is the part that needs real hardware to prove —
    on a machine with no mic, or with speakers feeding back, the
    result says so plainly instead of pretending."""
    captured = []
    capture_error = []
    stop = threading.Event()

    def _capture():
        try:
            import sounddevice as sd
            with sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                                dtype="int16",
                                blocksize=BLOCK_FRAMES) as stream:
                while not stop.is_set():
                    try:
                        data, _overflowed = stream.read(BLOCK_FRAMES)
                    except Exception:
                        break
                    captured.append(bytes(data))
        except Exception as exc:
            capture_error.append(
                f"could not open the microphone ({exc.__class__.__name__}: {exc})")

    capture_thread = threading.Thread(target=_capture, daemon=True)
    capture_thread.start()
    try:
        spoken_fully = Speaker().speak_all(text)
    finally:
        stop.set()
    capture_thread.join(timeout=5)
    if capture_error:
        result = finish_turn(text, spoken_fully, b"", headphones)
        result["heard_reason"] = capture_error[0]
        return result
    return finish_turn(text, spoken_fully, b"".join(captured), headphones)


# -------------------------------------------------------------- voice loop

def _brain_reply_stream(prompt, on_sentence, job_id=None):
    """Streaming twin of _brain_reply for a heard phrase:
    sentences reach the caller through on_sentence(sentence,
    job_id) as they finish, while the brain is still
    generating the next one. Same persona kernel (current
    given name + nickname) as _brain_reply, same local brain,
    same honest failure when it cannot answer — never a fake
    reply. Returns the generate_stream result dict (ok/text/
    streamed/sentences_spoken), not a bare string, because the
    loop reads the merged text from it for the record.
    Per-sentence guard (brief option A): the identity guard
    runs on EACH sentence before it is handed over, so a
    sentence that claims the owner's name as Wren's own is
    corrected before it is spoken — the whole-reply guard in
    _brain_reply cannot run here, because the sentences leave
    before the reply is whole. The merged text is guarded
    again on return, the same as _brain_reply does. A failing
    guard leaves the sentence exactly as the brain wrote it.
    Reflection is skipped in stream mode (it lives in the
    typed chat/CLI paths, never in the voice loop)."""
    from tools import brain

    try:
        from tools import forever_memory as _fm
        from tools import persona as _personamod
        _store = _fm.load_memories()
        prompt = _personamod.prompt_with_persona(
            prompt, app_name=_fm.app_name(_store),
            nickname=_fm.app_nickname(_store))
    except Exception:
        pass
    # The identity guard's ground, read once here and reused
    # for every sentence (best-effort: a failure leaves the
    # guard inactive, never a broken reply).
    _owner = ""
    _app_name = None
    _app_names = None
    try:
        from tools import forever_memory as _fm
        _store = _fm.load_memories()
        _owner = _fm.owner_name(_fm.load_people(), _store)
        _app_name = _fm.app_name(_store)
        _app_names = _fm.app_names(_store)
    except Exception:
        pass

    def _guarded_sentence(sentence, sent_job):
        try:
            from tools import identity_guard as _idguard
            _guarded, _fired = _idguard.guard_reply(
                sentence, _owner, app_name=_app_name,
                app_names=_app_names)
            sentence = _guarded
        except Exception:
            pass
        try:
            on_sentence(sentence, sent_job)
        except Exception:
            pass

    try:
        g = brain.generate_stream(
            "chat", prompt, _guarded_sentence, job_id=job_id,
            max_tokens=200)
    except Exception as e:
        return {"ok": False,
                "error": ("The brain could not answer that — the brain "
                          "call itself failed (%s). Nothing was lost; "
                          "say it again if you want me to try again." % e),
                "streamed": True, "sentences_spoken": 0}
    if isinstance(g, dict) and g.get("ok") and g.get("text"):
        try:
            from tools import identity_guard as _idguard
            _guarded, _fired = _idguard.guard_reply(
                g["text"], _owner, app_name=_app_name,
                app_names=_app_names)
            if _fired:
                g = dict(g, text=_guarded)
        except Exception:
            pass
        return g
    if isinstance(g, dict):
        return g
    return {"ok": False,
            "error": ("The brain could not answer that — I tried to "
                      "ask it, but it failed (no reason given). "
                      "Nothing was lost; say it again if you want me "
                      "to try again."),
            "streamed": True, "sentences_spoken": 0}


def _brain_reply(text):
    """Default reply for a heard phrase: the local brain, or a plain
    sentence when the brain cannot answer. Never raises, never a
    fake reply — a failed brain says so, and the turn is still
    answered in text."""
    from tools import brain

    # Persona kernel (V37, integration fix): the voice reply
    # used to hand the brain the bare turn, so it answered as
    # plain "Wren" even after a rename — chat said the new name
    # while voice said the old one. The same kernel the chat
    # and CLI paths build rides here now (current given name +
    # nickname), so voice, chat, and CLI all tell the brain who
    # it is, the same way. A failure leaves the bare turn, as
    # before — never a broken reply.
    try:
        from tools import forever_memory as _fm
        from tools import persona as _personamod
        _store = _fm.load_memories()
        prompt = _personamod.prompt_with_persona(
            text, app_name=_fm.app_name(_store),
            nickname=_fm.app_nickname(_store))
    except Exception:
        prompt = text
    try:
        g = brain.generate("chat", prompt, max_tokens=200)
    except Exception as e:
        return ("The brain could not answer that — the brain call "
                "itself failed (%s). Nothing was lost; say it again "
                "if you want me to try again." % e)
    if g.get("ok"):
        # Identity guard (V37): the small brain sometimes takes
        # the owner's name as its own ("Hi, I'm Bunny") — correct
        # the self-claim to Wren's current name before the reply
        # is spoken or shown. Inactive when no owner name is
        # known. Same guard as the GUI chat path (gui/chat.py)
        # and the CLI talk path (main.py). The owner name and the
        # app name are read best-effort from the stored memories;
        # a failure leaves the reply exactly as the brain wrote it.
        try:
            from tools import forever_memory as _fm
            from tools import identity_guard as _idguard
            _store = _fm.load_memories()
            _owner = _fm.owner_name(_fm.load_people(), _store)
            _guarded, _fired = _idguard.guard_reply(
                g["text"], _owner, app_name=_fm.app_name(_store),
                app_names=_fm.app_names(_store))
            if _fired:
                return _guarded
        except Exception:
            pass
        return g["text"]
    return ("The brain could not answer that — I tried to ask it, but "
            "it failed (%s). Nothing was lost; say it again if you "
            "want me to try again." % g.get("error", "no reason given"))


def voice_status(switches_path=None):
    """Plain facts about voice right now (read-only), for the
    status screen and the GUI later."""
    s = _read_switches(switches_path)
    from tools.switches import eyes_free_active
    return {
        "voice": bool(s.get(VOICE_SWITCH, False)),
        "eyes_free_active": eyes_free_active(s),
        "duplex_listening": bool(s.get(DUPLEX_SWITCH, False)),
        "handsfree": bool(s.get(HANDSFREE_SWITCH, False)),
        "handsfree_mode": handsfree_mode(switches_path),
        "blocked_reason": voice_blocked_reason(switches_path),
        "duplex_blocked_reason": duplex_status(switches_path),
        "tts_engine": tts_engine_name(),
        "tts_reason": tts_status(),
        "stt_reason": stt_status(),
        "vosk_model": str(model_dir()),
        "piper_voice": (str(piper_voice_path())
                        if piper_voice_path() else None),
    }


def _today():
    return datetime.date.today().isoformat()


def _log_helper_row(text, log_fn=None, chat_log_path=None):
    """Write one helper row (Wren's own words) to runs/chat.jsonl.

    This is the log hook for things the voice loops speak that
    never pass through ``reply_fn`` — the voice-note confirmation
    ("Noted." / the notes list) and the plain message when a note
    could not be saved — plus the loop's stop reason. Same row
    shape as the GUI's gui/chat.py log_chat_row and the CLI talk
    turn ({"date", "speaker": "helper", "text"}), and the same
    store-first order: the row is written BEFORE the text is
    spoken, so a spoken confirmation is never lost from the
    history the moment the session ends.

    ``log_fn(speaker, text)`` is the caller's logger when given
    (the CLI passes its own _log_chat, the GUI passes its chat
    writer); otherwise the row is appended to ``chat_log_path``.
    When neither is given, nothing is logged — the loops never
    write to the real runs/chat.jsonl on their own, so a test
    run with no logger configured leaves the real log alone.
    Returns True when the row was written. Never raises: a
    failed log is a False return, never a crash — the loop keeps
    working, the words are still spoken, and nothing the owner
    said is lost. No audio is ever logged, only the text that
    was spoken."""
    text = (text or "").strip()
    if not text:
        return False
    if log_fn is not None:
        try:
            return bool(log_fn("helper", text))
        except Exception:
            return False
    if chat_log_path is None:
        return False
    try:
        path = Path(chat_log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"date": _today(), "speaker": "helper", "text": text}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


class VoiceLoop:
    """Listen → transcribe → brain reply → speak → repeat.

    ``listen_fn(timeout) -> (ok, text, reason)`` defaults to the
    real offline Vosk listener; ``reply_fn(text) -> str`` defaults
    to the local brain; ``speak_fn(text) -> bool`` defaults to the
    real Speaker. ``duplex`` True speaks each reply while capturing
    and answers what was heard during it next, without listening
    again. ``log_fn(speaker, text)`` / ``chat_log_path`` is the log
    hook for spoken words that never pass through ``reply_fn``:
    voice-note confirmations (and the plain message when a note
    could not be saved) and the stop reason are written as helper
    rows to runs/chat.jsonl before they are spoken — the same
    store-first pattern as the GUI's _notify_chat. A failed log
    never stops the loop. The loop re-checks the switches before
    every turn, so the Master switch flipping off mid-loop stops it at
    once. The mic is opened fresh per listen and closed in a
    finally, so stopping never leaves a mic open. ``run`` returns
    a summary dict and never raises for a missing mic, a dead TTS
    engine, or a failed brain — those are reported in the summary."""

    def __init__(self, listen_fn=None, reply_fn=None, speak_fn=None,
                 switches_path=None, headphones=None, duplex=None,
                 stop_event=None, listen_timeout=5.0, duplex_session=None,
                 log_fn=None, chat_log_path=None):
        self.listen_fn = listen_fn or (lambda timeout: listen_once(timeout))
        self.reply_fn = reply_fn or _brain_reply
        self.speak_fn = speak_fn or (lambda text: Speaker().speak_all(text))
        self.switches_path = switches_path
        self.headphones = headphones
        self.duplex = duplex_enabled(switches_path) if duplex is None else bool(duplex)
        self.stop_event = stop_event or threading.Event()
        self.listen_timeout = listen_timeout
        # Test injection only: a DuplexSession standing in for the
        # real mic + speaker hardware path.
        self._duplex_session = duplex_session
        # Log hook (see _log_helper_row): the CLI and the GUI both
        # pass their own chat logger; tests pass a stub or a temp
        # path. Neither given means nothing is logged.
        self._log_fn = log_fn
        self._chat_log_path = chat_log_path
        self._tracker = MicFailureTracker()
        self.turns = 0
        self.heard = []
        self.spoken = []

    def _log_helper(self, text):
        """Write one helper row via the log hook. Never raises
        and never stops the loop — a False return just means the
        row did not land, and the words are spoken anyway."""
        return _log_helper_row(text, log_fn=self._log_fn,
                               chat_log_path=self._chat_log_path)

    def _log_stop_reason(self, summary):
        """Log the stop reason as a helper row, when there is one
        worth keeping. A bare "stopped" (the owner pressed stop)
        is not logged — it says nothing. Returns True when a row
        was written; the outcome is also kept on the summary as
        "stopped_reason_logged" so a caller that shows the reason
        (the GUI) can tell whether it is already in the history
        instead of logging it a second time."""
        reason = (summary.get("stopped_reason") or "").strip()
        summary["stopped_reason_logged"] = False
        if reason and reason != "stopped":
            summary["stopped_reason_logged"] = bool(
                self._log_helper(reason))
        return summary["stopped_reason_logged"]

    def stop(self):
        """Stop the loop. The current listen finishes at most at
        its timeout; the mic is closed by the listener itself."""
        self.stop_event.set()

    @property
    def running(self):
        return not self.stop_event.is_set()

    def run(self, max_turns=None):
        """Run until stopped, max_turns reached, or a plain stop
        reason (switch off, dead mic). Returns a
        summary dict: turns, heard, spoken, stopped_reason."""
        summary = {"turns": 0, "heard": [], "spoken": [],
                   "stopped_reason": ""}
        pending_input = None
        while not self.stop_event.is_set():
            if max_turns is not None and self.turns >= max_turns:
                summary["stopped_reason"] = (
                    "reached the turn limit (%d)" % max_turns)
                break
            reason = voice_blocked_reason(self.switches_path)
            if reason:
                summary["stopped_reason"] = reason
                break
            if self.duplex:
                # Duplex needs its own switch, Vosk, and a speech
                # engine — a missing piece stops the loop plainly
                # instead of silently falling back to half-duplex.
                # An injected duplex session replaces the hardware
                # path, so the hardware gate does not apply to it.
                if self._duplex_session is None:
                    reason = duplex_status(self.switches_path)
                    if reason:
                        summary["stopped_reason"] = reason
                        break
            if pending_input is not None:
                heard_text = pending_input
                pending_input = None
            else:
                ok, heard_text, listen_reason = self.listen_fn(self.listen_timeout)
                if self.stop_event.is_set():
                    break
                if not ok:
                    if listen_reason:
                        msg = self._tracker.note(False, listen_reason)
                        if msg:
                            summary["stopped_reason"] = msg
                            break
                        continue
                    # Silence — not a failure, just listen again.
                    self._tracker.note(False, "")
                    continue
                self._tracker.note(True)
            heard_text = (heard_text or "").strip()
            if not heard_text:
                continue
            # Quick voice note, spoken aloud: store it and say so,
            # instead of sending it to the brain as a question.
            # Same check as HandsFreeLoop._auto_send — the plain
            # listen loop is the second voice path. The phrase was
            # heard, so it stays in the heard log.
            from tools import forever_memory as fm
            from tools import voice_notes as notesmod
            _store = fm.load_memories()
            _note = notesmod.handle_turn(_store, heard_text)
            if _note["action"] in ("stored", "listed"):
                self.heard.append(heard_text)
                if _note["action"] == "stored":
                    try:
                        fm.save_memories(_store)
                    except OSError:
                        # The failure itself is spoken, so it is
                        # logged first like any other spoken
                        # confirmation — and the loop keeps going.
                        _fail = ("I could not save that note — it "
                                 "is not stored. Try again.")
                        self._log_helper(_fail)
                        self.speak_fn(_fail)
                        self.turns += 1
                        summary["turns"] = self.turns
                        summary["heard"] = list(self.heard)
                        continue
                # The confirmation is spoken through speak_fn, not
                # reply_fn, so no caller logs it — the loop logs
                # it first, then speaks it.
                self._log_helper(_note["reply"])
                self.speak_fn(_note["reply"])
                self.spoken.append(_note["reply"])
                self.turns += 1
                summary["turns"] = self.turns
                summary["heard"] = list(self.heard)
                summary["spoken"] = list(self.spoken)
                continue
            self.heard.append(heard_text)
            reply = self.reply_fn(heard_text)
            reply = (reply or "").strip()
            # No fixed fallback line (V40.7): the brain already
            # had its chance through reply_fn — silence, never
            # a canned "I have no reply". An empty reply speaks
            # nothing (the speaker returns True on no sentences).
            self.turns += 1
            summary["turns"] = self.turns
            summary["heard"] = list(self.heard)
            if self.duplex:
                result = self._duplex_turn(reply)
                summary["spoken"] = list(self.spoken)
                if result.get("answer_prompt"):
                    pending_input = result["answer_prompt"]
                elif result.get("echo_detected"):
                    # Echo is labelled, never answered — listen again.
                    pass
                continue
            if self.speak_fn(reply):
                self.spoken.append(reply)
            else:
                # Speaking failed — the text reply is still the
                # answer, and the loop keeps listening. The failure
                # itself is the speaker's plain last_error, kept
                # out of the spoken log so it is never re-spoken.
                self.spoken.append("[could not speak: %s]" % reply)
            summary["spoken"] = list(self.spoken)
        if not summary["stopped_reason"] and self.stop_event.is_set():
            summary["stopped_reason"] = "stopped"
        self._log_stop_reason(summary)
        return summary

    def _duplex_turn(self, reply):
        """Speak one reply while capturing, then sort out what was
        heard during it. Uses the injected speak/capture path when
        the loop was built with one (via run_duplex with a test
        session), otherwise the real hardware path."""
        session = getattr(self, "_duplex_session", None)
        if session is not None:
            result = session.run(reply)
        else:
            result = live_capture_speak(reply, headphones=self.headphones)
        self.spoken.append(reply)
        return result


# --------------------------------------------------------- hands-free loop

class HandsFreeLoop:
    """Continuous listening that auto-sends after N seconds of
    silence — mode "5s" (5.0 s) or "7s" (7.0 s). Nothing else
    differs between the modes: same listener, same timer shape,
    same kill rules.

    How it works: every heard phrase is added to a buffer (which
    mirrors the GUI entry box) and resets the silence timer;
    every live partial resets the timer too. A final phrase does
    NOT send by itself. When a listen returns silence and the
    buffer is non-blank and the timer is due, the buffer is sent
    — exactly once — through `on_auto_send` (the GUI: the normal
    `_send_chat` path, so the turn is learned and logged like a
    typed turn) or, when no `on_auto_send` is given (the CLI),
    through `reply_fn` + `speak_fn`. A blank buffer never sends
    (blank guard). Nothing sends silently: every auto-send was
    already announced as "Heard: ..." in the chat log.

    Pause-while-speaking: unless duplex is on, the loop does not
    listen while the speaker is speaking — it cancels the timer
    and waits — so a reply is never transcribed as input.
    Duplex on: the reply is spoken while capturing (the
    `DuplexSession` / `live_capture_speak` path, as in
    `VoiceLoop`); what was heard during it is answered next
    without listening again, and echo is labelled, never
    answered. In the GUI `on_auto_send` path the reply is spoken
    by the GUI's own `_speak`, so the duplex capture-while-
    speaking turn is not driven here — the loop simply does not
    pause, and the echo guidance in the UI copy applies.

    Typed-input racing (Q10): `note_owner_edit()` marks that the
    owner typed since the last partial. While that mark stands,
    partials are NOT forwarded — a partial must never wipe typed
    text. The mark clears when the entry is sent (`note_entry_sent`
    / an auto-send). The GUI applies the same guard a second
    time at the write site: a partial only replaces the entry
    when the entry is empty or still equals the previous partial.

    The loop re-checks `voice_blocked_reason()` before every
    listen, so master off (or Voice off) stops it at
    the next iteration; the in-flight listen finishes at most at
    its phrase bound (30 s once speech started) and the mic is
    closed by the listener's own finally. `run` returns a summary
    dict like `VoiceLoop.run` and never raises for a missing mic,
    a dead TTS engine, or a failed brain — those are reported in
    the summary. ``log_fn`` / ``chat_log_path`` is the log hook
    for the voice-note confirmation and the stop reason (see
    `VoiceLoop`): both are helper rows in runs/chat.jsonl, written
    before they are spoken."""

    def __init__(self, mode="5s", listen_fn=None, reply_fn=None,
                 speak_fn=None, on_partial=None, on_phrase=None,
                 on_auto_send=None, switches_path=None,
                 headphones=None, duplex=None, stop_event=None,
                 listen_timeout=5.0, clock=None, speaker=None,
                 duplex_session=None, sleep_fn=None,
                 log_fn=None, chat_log_path=None):
        self.mode = mode if mode in HANDSFREE_MODES else "5s"
        self.silence_seconds = HANDSFREE_SILENCE[self.mode]
        self.switches_path = switches_path
        self.headphones = headphones
        self.duplex = duplex_enabled(switches_path) if duplex is None \
            else bool(duplex)
        self.stop_event = stop_event or threading.Event()
        self.listen_timeout = listen_timeout
        self.clock = clock or time.monotonic
        self.sleep = sleep_fn or time.sleep
        # `speaker` is the shared Speaker the GUI already owns
        # (its `.speaking` flag is the pause check). The CLI
        # passes none and one is created lazily on first speak.
        self._speaker = speaker
        self._duplex_session = duplex_session
        self.listen_fn = listen_fn
        self.reply_fn = reply_fn or _brain_reply
        self.speak_fn = speak_fn
        self.on_partial = on_partial
        self.on_phrase = on_phrase
        self.on_auto_send = on_auto_send
        # Log hook (see _log_helper_row): same shape as
        # VoiceLoop — the CLI and the GUI both pass their own
        # chat logger; neither given means nothing is logged.
        # This matters here most: the voice-note branch below
        # answers WITHOUT calling on_auto_send, so without this
        # hook the GUI's chat_turn never sees the confirmation
        # at all — it was spoken and then gone.
        self._log_fn = log_fn
        self._chat_log_path = chat_log_path
        self._timer = SilenceTimer(self.silence_seconds, clock=self.clock)
        self._tracker = MicFailureTracker()
        self._buffer = ""
        self._owner_typed = False
        self.turns = 0
        self.heard = []
        self.spoken = []

    def _log_helper(self, text):
        """Write one helper row via the log hook. Never raises
        and never stops the loop — a False return just means the
        row did not land, and the words are spoken anyway."""
        return _log_helper_row(text, log_fn=self._log_fn,
                               chat_log_path=self._chat_log_path)

    def _log_stop_reason(self, summary):
        """Log the stop reason as a helper row, when there is one
        worth keeping. A bare "stopped" is not logged. Returns
        True when a row was written; the outcome is also kept on
        the summary as "stopped_reason_logged" so a caller that
        shows the reason (the GUI) can tell whether it is
        already in the history instead of logging it twice."""
        reason = (summary.get("stopped_reason") or "").strip()
        summary["stopped_reason_logged"] = False
        if reason and reason != "stopped":
            summary["stopped_reason_logged"] = bool(
                self._log_helper(reason))
        return summary["stopped_reason_logged"]

    @property
    def speaker(self):
        """The Speaker this loop speaks through — the injected
        shared one, or one created on first use."""
        if self._speaker is None:
            self._speaker = Speaker()
        return self._speaker

    @property
    def buffer(self):
        """Current un-sent text (mirrors the GUI entry)."""
        return self._buffer

    @property
    def owner_typed(self):
        """True when the owner typed since the last partial was
        shown — partials are held back while this stands."""
        return self._owner_typed

    def stop(self):
        """Stop the loop. The current listen finishes at most at
        its phrase bound; the mic is closed by the listener."""
        self.stop_event.set()

    @property
    def running(self):
        return not self.stop_event.is_set()

    def note_owner_edit(self):
        """The owner typed in the entry: partials stop replacing
        it, and the typing itself counts as activity, so the
        silence timer restarts — hands-free never sends over
        mid-keystroke typing."""
        self._owner_typed = True
        self._timer.reset()

    def note_activity(self):
        """Any owner activity (e.g. a keypress): restart the
        silence timer."""
        self._timer.reset()

    def note_entry_sent(self):
        """The entry was sent by hand (Send button / Return): the
        loop's buffer no longer matches it, so drop the buffer,
        cancel the timer, and let partials show again."""
        self._buffer = ""
        self._timer.cancel()
        self._owner_typed = False

    def _on_partial(self, partial):
        """Partial handler handed to the listener: every partial
        resets the silence timer; forwarding to the display
        callback is held back while the owner has typed."""
        partial = (partial or "").strip()
        if not partial:
            return
        self._timer.reset()
        if self._owner_typed:
            return
        if self.on_partial is not None:
            try:
                self.on_partial(partial)
            except Exception:
                pass

    def _call_listen(self, timeout):
        """Call the listen function, passing the partial handler
        when the function accepts one. The default is the real
        offline listener."""
        fn = self.listen_fn
        if fn is None:
            return listen_once(timeout, on_partial=self._on_partial)
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            params = {}
        if "on_partial" in params:
            return fn(timeout, on_partial=self._on_partial)
        return fn(timeout)

    def _is_speaking(self):
        """True when the shared speaker is speaking right now.
        No speaker injected yet means nothing is speaking."""
        speaker = self._speaker
        if speaker is None:
            return False
        try:
            return bool(speaker.speaking)
        except Exception:
            return False

    def _speak(self, text):
        if self.speak_fn is not None:
            return bool(self.speak_fn(text))
        return bool(self.speaker.speak_all(text))

    def _duplex_turn(self, reply):
        """Speak one reply while capturing, then sort out what was
        heard during it — same shape as VoiceLoop._duplex_turn."""
        session = self._duplex_session
        if session is not None:
            result = session.run(reply)
        else:
            result = live_capture_speak(reply, headphones=self.headphones)
        self.spoken.append(reply)
        return result

    def _answer(self, text, summary):
        """Answer one piece of heard text (CLI path): brain reply,
        then speak it — duplex capture-while-speaking when duplex
        is on. Returns a pending input string to answer next
        without listening again, or None. Counts one turn."""
        reply = (self.reply_fn(text) or "").strip()
        # No fixed fallback line (V40.7): the brain already had
        # its chance through reply_fn — silence, never a canned
        # "I have no reply".
        self.turns += 1
        summary["turns"] = self.turns
        if self.duplex:
            result = self._duplex_turn(reply)
            summary["spoken"] = list(self.spoken)
            if result.get("answer_prompt"):
                return result["answer_prompt"]
            # Echo is labelled, never answered — listen again.
            return None
        if self._speak(reply):
            self.spoken.append(reply)
        else:
            self.spoken.append("[could not speak: %s]" % reply)
        summary["spoken"] = list(self.spoken)
        return None

    def _auto_send(self, summary):
        """Send the buffer — exactly once. Returns a pending duplex
        input, or None. The buffer is cleared and the timer
        cancelled BEFORE the send, so a slow send can never
        double-send it."""
        text = self._buffer.strip()
        self._buffer = ""
        self._timer.cancel()
        self._owner_typed = False
        if not text:
            return None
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
                    # Spoken, so logged first like any other
                    # spoken confirmation — and the loop keeps
                    # going.
                    _fail = ("I could not save that note — it "
                             "is not stored. Try again.")
                    self._log_helper(_fail)
                    self._speak(_fail)
                    self.turns += 1
                    summary["turns"] = self.turns
                    return None
            # This branch answers WITHOUT calling on_auto_send,
            # so neither the CLI's reply logger nor the GUI's
            # chat_turn ever sees the confirmation — the loop
            # logs it first, then speaks it.
            self._log_helper(_note["reply"])
            self._speak(_note["reply"])
            self.spoken.append(_note["reply"])
            self.turns += 1
            summary["turns"] = self.turns
            return None
        if self.on_auto_send is not None:
            try:
                self.on_auto_send(text)
            except Exception:
                pass
            self.turns += 1
            summary["turns"] = self.turns
            return None
        return self._answer(text, summary)

    def run(self, max_turns=None):
        """Run until stopped, max_turns reached, or a plain stop
        reason (switch off, dead mic). Returns a
        summary dict: turns, heard, spoken, stopped_reason."""
        summary = {"turns": 0, "heard": [], "spoken": [],
                   "stopped_reason": ""}
        pending_input = None
        while not self.stop_event.is_set():
            if max_turns is not None and self.turns >= max_turns:
                summary["stopped_reason"] = (
                    "reached the turn limit (%d)" % max_turns)
                break
            reason = voice_blocked_reason(self.switches_path)
            if reason:
                summary["stopped_reason"] = reason
                break
            if self.duplex and self._duplex_session is None:
                # Duplex needs its own switch, Vosk, and a speech
                # engine — a missing piece stops the loop plainly
                # instead of silently falling back to half-duplex.
                # An injected duplex session replaces the hardware
                # path, so the hardware gate does not apply to it.
                reason = duplex_status(self.switches_path)
                if reason:
                    summary["stopped_reason"] = reason
                    break
            if pending_input is not None:
                heard_text = pending_input
                pending_input = None
                pending_input = self._answer(heard_text, summary)
                continue
            if not self.duplex and self._is_speaking():
                # Pause while speaking: never transcribe a reply
                # as input. The silence timer is deliberately NOT
                # cancelled here: cancelling it stranded any
                # un-sent buffer — the timer would never become due
                # again, so the buffer sat unsent until the next
                # phrase (or a manual send). Keeping the timer
                # running is safe because nothing sends while
                # speaking anyway: sending only happens after a
                # listen returns silence, and no listen runs while
                # speaking. So a buffer that was already waiting
                # out its silence sends on the first silence after
                # speaking ends, through the normal auto-send path.
                self.sleep(0.5)
                continue
            ok, text, listen_reason = self._call_listen(self.listen_timeout)
            if self.stop_event.is_set():
                break
            if not ok:
                if listen_reason:
                    msg = self._tracker.note(False, listen_reason)
                    if msg:
                        summary["stopped_reason"] = msg
                        break
                    continue
                # Silence — not a failure, just a chance to send.
                self._tracker.note(False, "")
                if self._buffer.strip() and self._timer.due():
                    pending_input = self._auto_send(summary)
                continue
            self._tracker.note(True)
            text = (text or "").strip()
            if not text:
                continue
            self.heard.append(text)
            summary["heard"] = list(self.heard)
            self._buffer = ((self._buffer + " " + text).strip()
                            if self._buffer else text)
            if self.on_phrase is not None:
                try:
                    self.on_phrase(text)
                except Exception:
                    pass
            self._timer.reset()
            # A final phrase does NOT send by itself. Sending
            # happens only via the silence timer (or the owner
            # pressing Send / typing Return).
        if not summary["stopped_reason"] and self.stop_event.is_set():
            summary["stopped_reason"] = "stopped"
        self._log_stop_reason(summary)
        return summary
