"""System sound listening for Wren (order 2026-11-08).

Listen to whatever sound is coming through the PC — the FULL
system output mix, every app at once: browser videos, music
players, games, calls, anything playing — and transcribe any
speech in it with the bundled offline Vosk recogniser. Audio
never leaves the PC.

Capture route (researched for the PC build first, reused here
after checking it still fits — verified, not re-derived blindly):
- PyAudioWPatch 0.2.12.9 (Apache-2.0, free/open) — a PyAudio fork
  whose PortAudio adds WASAPI loopback. One small wheel per
  Python version, installed offline by the Windows installer.
  get_default_wasapi_loopback() gives the tap for the current
  default output device — the master mix going to that device,
  every app at once. That is deliberately the whole mix, NOT
  per-app capture: Windows can capture one process at a time
  (WASAPI per-process, Windows 10 2004+), but that is one source
  at a time, which is the opposite of what was asked for, so it
  is not used here.
- sounddevice (already bundled) CANNOT do this: PortAudio's
  WASAPI backend does not expose loopback capture reliably.
- soundcard was NOT picked: it needs numpy for a second capture
  stack that does the same job.
- ffmpeg dshow was NOT picked: it needs the ffmpeg program and
  a "Stereo Mix" device that most PCs do not have.

The loopback tap gives the device mix (usually 48 kHz stereo
float32). This module converts it to 16 kHz mono 16-bit PCM for
Vosk with a stdlib-only resampler (no numpy anywhere).

Heard speech is labelled as heard, never as if the owner said
it: a heard phrase goes into the soak buffer as a heard note
(tools/soak.py append_heard), and the digest stores it as an
episodic row whose text starts "Heard in the PC's sound: " with
source "system audio (heard)". It is never learned as an owner
turn. The app says plainly what it heard, and plainly when it
cannot hear.

Honest limits, stated in-app and in every result:
- Windows only: WASAPI loopback is a Windows API. On Linux the
  switch reports plainly that system sound is not available
  there — nothing is faked. Turning the switch on off Windows
  is refused, and the switch stays OFF.
- The tap follows the DEFAULT output device, and only it:
  sound playing through another device (a second output, a
  headset when the speakers are default, or the other way
  round) is NOT heard. The listener says which device it is
  tapped into when it starts; switching the default device in
  Windows sound settings switches what gets captured, so stop
  and start listening again after switching devices.
- An app in WASAPI exclusive mode bypasses the shared mix and
  is NOT heard — its sound goes straight to the device, past
  the tap. Most apps (browsers, music players, games, calls)
  use shared mode and are heard.
- Nothing playing is normal: when no sound is playing, the tap
  is silent, and the listener says so instead of reporting
  words. Silence is not an error.
- The mic is a separate source: there is no mic capture in
  this build, and system sound never goes through a mic path.
- The Master switch stops it, including mid-capture (the listener
  re-checks allowed() every block).
- Wren is a CLI, not a daemon: listening advances when Wren is
  invoked (sysaudio listen for one phrase, sysaudio watch to
  keep listening until stopped). There is no background process
  between invocations.

Genderless language throughout. Offline (Vosk); the only
network-free path. Stdlib only, except the optional Vosk and
PyAudioWPatch imports, which are both guarded.
"""

import hashlib
import json
import os
import struct
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
SWITCHES_FILE = SELF_DIR / "switches.json"
MODELS_DIR = BASE / "models"
MODEL_DIR_NAME = "vosk-model-small-en-us-0.15"

# Vosk wants 16 kHz mono 16-bit PCM; a captured block is this many
# frames at the device rate before resampling.
SAMPLE_RATE = 16000
BLOCK_FRAMES = 4000
# A phrase that keeps going is cut off here, so one long sound
# never holds the listener forever.
PHRASE_TIME_LIMIT = 30.0

SYSTEM_AUDIO_SWITCH = "system_audio"

# Below this RMS (0.0–1.0 of full scale) a captured stretch counts
# as silence — nothing is playing. System sound at normal volume is
# far above this; a silent tap sits at or near zero.
SILENCE_RMS = 0.005
# How many real capture failures in a row (not silence — silence is
# normal) before the listener disables itself with a plain message
# instead of looping forever on a dead tap.
FAILURE_LIMIT = 3

# Switch defaults when self/switches.json is missing or unreadable.
# Same shape as main.py's _DEFAULT_SWITCHES; system sound is off
# unless the file says otherwise.
_DEFAULT_SWITCHES = {
    "master": True, "network": False,
    "security": True, "soak_digest": False, "tools": True,
    "system_audio": False,
}

SYSTEM_AUDIO_EXPLANATION = (
    "System sound: Wren listens to whatever sound is coming "
    "through the PC — the full output mix, every app at once "
    "(browser, music, games, calls) — and says plainly what "
    "speech it hears in it, using the bundled offline recogniser. "
    "Heard speech is saved as a heard note, never as if the owner "
    "said it. Windows only (WASAPI loopback is a Windows sound "
    "feature); the tap follows the default output device only, and "
    "an app in exclusive mode bypasses the mix and is not heard. "
    "Nothing playing is silence, not an error. The Master switch stops "
    "it at once. Off by default."
)

_MODEL_CACHE = {}


def default_switches():
    """A fresh copy of the switch defaults (system sound off)."""
    return dict(_DEFAULT_SWITCHES)


def read_switches(switches_path=None):
    """Switches with defaults merged in. A missing or unreadable
    file is the defaults, said nowhere — the callers that need a
    plain word for a missing piece say it themselves."""
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    merged = dict(_DEFAULT_SWITCHES)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return merged
    if isinstance(data, dict):
        merged.update(data)
    return merged


def system_audio_allowed(switches=None):
    """True only when the master switch is on and the
    system_audio switch is on. ``switches`` is a dict, or
    None to read the live switches file."""
    s = switches if isinstance(switches, dict) else read_switches()
    return bool(s.get("master")
                and s.get(SYSTEM_AUDIO_SWITCH))


def set_system_audio(enabled, switches_path=None):
    """Flip the system_audio switch, keeping every other switch as
    it is. Returns the new value. The switches file is written
    atomically; a failed write leaves the old switches intact,
    says so plainly, and re-raises."""
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data[SYSTEM_AUDIO_SWITCH] = bool(enabled)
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
              "system-sound switch is unchanged." % (path, e))
        raise
    return bool(enabled)


def vosk_model_dir():
    """Bundled Vosk model folder. WREN_VOSK_MODEL overrides it
    (tests / a user-supplied model); otherwise models/ next to
    this package."""
    override = os.environ.get("WREN_VOSK_MODEL")
    if override:
        return Path(override)
    return MODELS_DIR / MODEL_DIR_NAME


def _model_files_present(path):
    p = Path(path)
    return ((p / "am" / "final.mdl").is_file()
            and (p / "graph" / "Gr.fst").is_file()
            and (p / "conf" / "model.conf").is_file())


def vosk_available():
    """True when the Vosk library imports AND the bundled model is
    in place."""
    try:
        import vosk  # noqa
    except Exception:
        return False
    return _model_files_present(vosk_model_dir())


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
        return json.loads(result_json).get("text", "").strip()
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
            return "", ("Vosk is not installed — system-sound listening "
                        "cannot run on this PC yet.")
        mdir = Path(_model_dir) if _model_dir is not None else vosk_model_dir()
        if not _model_files_present(mdir):
            return "", (f"Vosk model is missing ({mdir}) — system-sound "
                        "listening cannot run until the bundled model is in place.")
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
                    % exc)
    return (final or text).strip(), ""


def pyaudiowpatch_available():
    """True when the loopback library imports (Windows only — the
    wheel ships Windows .pyd files, so this is False on Linux)."""
    try:
        import pyaudiowpatch  # noqa
        return True
    except Exception:
        return False


def loopback_device_name():
    """Name of the default output device the loopback tap would
    follow, or "" when there is none to follow (not Windows, no
    library, no default device). Never raises: every failure is
    silence here, and system_audio_status() names the reason."""
    if not pyaudiowpatch_available():
        return ""
    try:
        import pyaudiowpatch as pyaudio
        p = pyaudio.PyAudio()
        try:
            info = p.get_default_wasapi_loopback()
        finally:
            p.terminate()
        return (info or {}).get("name", "") or ""
    except Exception:
        return ""


def _status_reason(switches=None, check_switch=True):
    """Plain one-line reason system-sound listening cannot run, or
    "" when it can. Never silent: every missing piece is named.
    The checks run in the order a listener would hit them: the switch
    itself (skipped by system_audio_ready, which asks whether
    turning the switch on would be honest), then the platform, the
    loopback library, the recogniser and its model, then the output
    device."""
    s = switches if isinstance(switches, dict) else read_switches()
    if check_switch and not s.get(SYSTEM_AUDIO_SWITCH):
        return ("System sound is OFF — turn it on before I listen to "
                "what the PC is playing.")
    try:
        return _platform_reason()
    except Exception as exc:
        # A weird failure while checking (a broken path, a library
        # that raises on import) is a plain reason, never a crash:
        # the listener stays off until it is sorted.
        return ("System sound cannot be checked on this PC "
                "(%s: %s) — system-sound listening is off until that "
                "is sorted." % (exc.__class__.__name__, exc))


def _platform_reason():
    """The platform-dependent half of _status_reason: Windows-only,
    loopback library, recogniser and model, output device. Assumes
    the switch itself was already checked."""
    if os.name != "nt":
        return ("System sound is Windows only — WASAPI loopback is a "
                "Windows sound feature, so this PC cannot hear its own "
                "output. Nothing is faked.")
    if not pyaudiowpatch_available():
        return ("The system-sound library (PyAudioWPatch) is not "
                "installed — system-sound listening cannot open the "
                "loopback tap. Run the installer again (it installs "
                "the library on Windows), or install it by hand "
                "with: python -m pip install pyaudiowpatch, then "
                "restart the app.")
    try:
        import vosk  # noqa
    except Exception:
        return ("Vosk is not installed — system-sound listening cannot "
                "run on this PC yet.")
    mdir = vosk_model_dir()
    if not _model_files_present(mdir):
        return (f"Vosk model is missing ({mdir}) — system-sound "
                "listening cannot run until the bundled model is in place.")
    name = loopback_device_name()
    if not name:
        return ("No output device to listen to — Windows reports no "
                "default speakers or headphones. Check Windows Sound "
                "settings and make sure an output device is enabled.")
    return ""


def system_audio_status(switches=None):
    """Plain one-line reason system-sound listening cannot run, or
    "" when it can. ``switches`` is a dict, or None to read the
    live switches file."""
    return _status_reason(switches, check_switch=True)


def system_audio_ready(switches=None):
    """Plain one-line reason turning system sound on would be
    dishonest (wrong platform, missing library,
    model, or device), or "" when flipping the switch on would
    give a listener that can actually run. The switch itself is
    not checked — this is the question asked before flipping it."""
    return _status_reason(switches, check_switch=False)


def rms_level(pcm_s16_bytes):
    """RMS amplitude of 16-bit mono PCM, 0.0–1.0 of full scale.
    Empty input is silence (0.0)."""
    if not pcm_s16_bytes:
        return 0.0
    n = len(pcm_s16_bytes) // 2
    if n == 0:
        return 0.0
    samples = struct.unpack("<%dh" % n, pcm_s16_bytes[:2 * n])
    total = 0.0
    for s in samples:
        v = s / 32768.0
        total += v * v
    return (total / n) ** 0.5


def resample_f32_to_s16_mono(frames, in_rate, channels, out_rate=SAMPLE_RATE):
    """Convert float32 interleaved PCM to 16 kHz mono 16-bit PCM.

    ``frames`` is bytes of little-endian float32 samples,
    ``channels`` interleaved (1 or 2). The mix is folded to mono by
    averaging channels, then resampled to ``out_rate`` with linear
    interpolation (exact integer ratios average whole blocks
    instead, which keeps the level honest). Stdlib only — no numpy
    anywhere. Empty input returns b""."""
    if not frames or in_rate <= 0 or channels <= 0:
        return b""
    n_frames = len(frames) // (4 * channels)
    if n_frames == 0:
        return b""
    floats = struct.unpack("<%df" % (n_frames * channels),
                           frames[:4 * n_frames * channels])
    if channels == 1:
        mono = list(floats)
    else:
        mono = [sum(floats[i * channels:(i + 1) * channels]) / channels
                for i in range(n_frames)]
    if in_rate == out_rate:
        out = mono
    elif in_rate % out_rate == 0:
        step = in_rate // out_rate
        out = [sum(mono[i * step:(i + 1) * step]) / step
               for i in range(n_frames // step)]
    else:
        # Linear interpolation between source samples.
        ratio = in_rate / float(out_rate)
        n_out = int(n_frames / ratio)
        out = []
        for j in range(n_out):
            pos = j * ratio
            i = int(pos)
            frac = pos - i
            a = mono[i]
            b = mono[i + 1] if i + 1 < n_frames else mono[-1]
            out.append(a + (b - a) * frac)
    clipped = []
    for v in out:
        if v > 1.0:
            v = 1.0
        elif v < -1.0:
            v = -1.0
        clipped.append(int(v * 32767))
    return struct.pack("<%dh" % len(clipped), *clipped)


class _LoopbackStream:
    """The real WASAPI loopback tap, as a small object the listener
    reads blocks from. Opens the default output device's loopback
    (the master mix) at its own mix rate; the caller converts
    blocks with resample_f32_to_s16_mono. Closing is explicit and
    never raises out of close()."""

    def __init__(self):
        import pyaudiowpatch as pyaudio
        self._pyaudio = pyaudio
        self._p = pyaudio.PyAudio()
        try:
            info = self._p.get_default_wasapi_loopback()
        except Exception as exc:
            self._p.terminate()
            raise RuntimeError(
                "could not find the default output device (%s: %s)"
                % (exc.__class__.__name__, exc))
        if not info:
            self._p.terminate()
            raise RuntimeError("no default output device to tap")
        self.device_name = info.get("name", "")
        self.rate = int(info.get("defaultSampleRate", 48000))
        self.channels = max(1, int(info.get("maxInputChannels", 2)))
        self._stream = self._p.open(
            format=pyaudio.paFloat32, channels=self.channels,
            rate=self.rate, input=True,
            input_device_index=info["index"],
            frames_per_buffer=BLOCK_FRAMES)

    def read_block(self):
        """One block of raw device-format frames (float32 bytes).
        Raises on a dead tap — the caller reports it plainly."""
        data = self._stream.read(BLOCK_FRAMES, exception_on_overflow=False)
        return bytes(data)

    def close(self):
        try:
            self._stream.stop_stream()
        except Exception:
            pass
        try:
            self._stream.close()
        except Exception:
            pass
        try:
            self._p.terminate()
        except Exception:
            pass


def listen_system_once(timeout=5.0, _frames=None, _recognizer=None,
                       _model_dir=None, _clock=None):
    """One phrase heard in the PC's own sound, via offline Vosk.

    Returns (ok, text, reason): ok True + text when speech in the
    system sound was transcribed; (False, "", "") when nothing was
    playing or nothing was said (silence is normal, not a failure);
    (False, "", reason) for a real failure, named plainly.
    ``_frames`` is test injection only: an iterable of
    (bytes, rate, channels) float32 chunks standing in for the
    loopback tap. Production passes none of them.
    """
    clock = _clock or time.monotonic
    if _recognizer is None:
        try:
            import vosk  # noqa
        except Exception:
            return False, "", ("Vosk is not installed — system-sound "
                               "listening cannot run on this PC yet.")
        mdir = Path(_model_dir) if _model_dir is not None else vosk_model_dir()
        if not _model_files_present(mdir):
            return False, "", (f"Vosk model is missing ({mdir}) — "
                               "system-sound listening cannot run until "
                               "the bundled model is in place.")
        try:
            _recognizer = _new_recognizer(mdir)
        except Exception as exc:
            return False, "", (f"Could not start offline recognition "
                              f"({exc.__class__.__name__}: {exc}).")
    stream = None
    start = clock()
    deadline_box = [start + timeout]
    if _frames is None:
        try:
            stream = _LoopbackStream()
        except Exception as exc:
            return False, "", f"Could not open the system-sound tap ({exc})."
        chunks = _stream_chunks(stream, deadline_box, clock)
    else:
        chunks = iter(_frames)
    heard = False
    phrase_start = None
    captured = []
    try:
        for raw, rate, channels in chunks:
            if not raw:
                continue
            pcm = resample_f32_to_s16_mono(raw, rate, channels)
            if not pcm:
                continue
            captured.append(pcm)
            if _recognizer.AcceptWaveform(pcm):
                text = _result_text(_recognizer.Result())
                if text:
                    return True, text, ""
            else:
                partial = _result_text(_recognizer.PartialResult())
                if partial and not heard:
                    heard = True
                    phrase_start = clock()
                    deadline_box[0] = phrase_start + PHRASE_TIME_LIMIT
            if heard and phrase_start is not None and clock() - phrase_start > PHRASE_TIME_LIMIT:
                break
        final = _result_text(_recognizer.FinalResult())
        if final:
            return True, final, ""
    except Exception as exc:
        return False, "", (f"system-sound listening failed "
                          f"({exc.__class__.__name__})")
    finally:
        if stream is not None:
            stream.close()
    if captured and rms_level(b"".join(captured)) < SILENCE_RMS:
        # The tap was silent the whole window: nothing is playing.
        return False, "", ""
    return False, "", ""


def _stream_chunks(stream, deadline_box, clock):
    """Yield (raw_bytes, rate, channels) blocks from a live loopback
    tap until the deadline. Each block is ~0.25 s of audio at the
    device rate, so the deadline is checked between blocks."""
    while clock() < deadline_box[0]:
        try:
            raw = stream.read_block()
        except Exception:
            return
        yield raw, stream.rate, stream.channels


class SystemAudioFailureTracker:
    """Counts consecutive REAL capture failures (not silence —
    silence means nothing is playing and resets the streak). When
    the count reaches the limit, ``disable_message`` says plainly
    that system-sound listening is turning itself off and why, and
    the rest of the app keeps working."""

    def __init__(self, limit=FAILURE_LIMIT):
        self.limit = limit
        self.consecutive = 0
        self.last_reason = ""

    def note(self, ok, reason=""):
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
            return ("System-sound listening is turning itself off — the "
                    "loopback tap kept failing (%s, %d times in a row). "
                    "Chat still works; turn system sound back on "
                    "when the PC's sound is fixed."
                    % (reason, self.consecutive))
        return None

    def reset(self):
        self.consecutive = 0
        self.last_reason = ""


class SystemAudioListener:
    """Listens to the PC's own sound in a background thread while
    the system_audio switch is ON, transcribing phrases heard in
    the mix and handing them to ``on_heard(text)``. ``on_status(msg)``
    gets the plain-word reports (device tapped, nothing playing,
    tap failed, master-switch stop).

    ``switches`` is a dict of switches, or None to read the live
    switches file on every check — so flipping the file mid-listen
    (switch OFF) stops the loop. ``allowed_fn``
    and ``status_fn`` are test injection only: callables matching
    system_audio_allowed / system_audio_status. ``listen_fn`` is
    test injection only: a callable returning (ok, text, reason)
    like listen_system_once. Production passes none of them and
    the real tap is used.
    """

    def __init__(self, on_heard=None, on_status=None, listen_fn=None,
                 allowed_fn=None, status_fn=None, switches=None):
        self._switches = switches
        self.on_heard = on_heard or (lambda text: None)
        self.on_status = on_status or (lambda msg: None)
        self.listen_fn = listen_fn or listen_system_once
        self._allowed_fn = allowed_fn or (
            lambda: system_audio_allowed(self._switches))
        self._status_fn = status_fn or system_audio_status
        self._stop = threading.Event()
        self._thread = None
        self.running = False
        self.device_name = ""
        self._failures = SystemAudioFailureTracker()

    def start(self):
        """Start listening. Returns (ok, reason): a refused start
        names the reason plainly instead of starting a dead loop."""
        reason = self._status_fn(self._switches)
        if reason:
            return False, reason
        self.device_name = loopback_device_name()
        self._stop.clear()
        self._failures.reset()
        self.running = True
        # Announce before the thread starts: otherwise a tap that
        # fails at once could report its failure before the
        # "listening" line, which reads backwards.
        self.on_status("Listening to the PC's sound%s — the full mix, "
                       "every app at once (browser, music, games, "
                       "calls). Sound on another output device, or an "
                       "app in exclusive mode, is not heard."
                       % (f" ({self.device_name})" if self.device_name else ""))
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True, ""

    def stop(self):
        """Stop listening at once (switch OFF, app
        closing). Never raises; a second stop is a no-op."""
        self._stop.set()
        self.running = False
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
        self._thread = None

    def _loop(self):
        while not self._stop.is_set():
            if not self._allowed_fn():
                # Switch OFF mid-listen: stop at
                # once, and say so plainly instead of going quiet.
                self.on_status("System-sound listening stopped — the "
                               "switch went off.")
                break
            try:
                ok, text, reason = self.listen_fn(timeout=5.0)
            except Exception as exc:
                ok, text, reason = False, "", (
                    "system-sound listening failed "
                    f"({exc.__class__.__name__})")
            if ok and text:
                self._failures.note(True)
                try:
                    self.on_heard(text)
                except Exception:
                    pass
            elif reason:
                msg = self._failures.note(False, reason)
                if msg is not None:
                    self.on_status(msg)
                    break
            # Silence (ok False, no reason) is normal: nothing is
            # playing, so the loop just listens again.
        self.running = False


def record_heard(text, state_path=None, switches_path=None, date=None,
                 store_path=None, corrections_path=None, people_path=None,
                 curiosities_path=None, memory_path=None, reviews_dir=None,
                 processed_path=None):
    """Save one heard phrase as a heard note in the soak buffer
    (tools/soak.py ingestion — never as an owner turn).

    Returns (ok, message): the message says plainly where the note
    went. A heard note reaches forever memory at the next digest:
    when the soak-and-digest switch is on and the buffer fills, the
    digest runs here; when soak is off, the note waits in the
    buffer until the next digest (soak on, or soak digest --force).
    The store_* paths are test injection only (where the digest
    writes); production passes none and the real files are used.
    Never raises: a failed save is a plain (False, reason).
    Empty text is not a note — (False, "nothing was heard")."""
    from tools import soak as soakmod

    text = (text or "").strip()
    if not text:
        return False, "Nothing was heard, so nothing was saved."
    try:
        state = soakmod.load_state(state_path)
        entry = soakmod.append_heard(state, text, date=date)
        if entry is None:
            return True, ("That phrase was already in the soak buffer "
                          "as a heard note — nothing was added twice.")
        soakmod.save_state(state, state_path)
    except Exception as exc:
        return False, ("I could not save that heard note (%s) — it was "
                       "heard but not kept." % exc)
    if soakmod.soak_enabled(switches_path):
        try:
            full, _reason = soakmod.is_full(state)
        except Exception:
            full = False
        if full:
            try:
                rep = soakmod.digest(state_path=state_path,
                                     store_path=store_path,
                                     corrections_path=corrections_path,
                                     people_path=people_path,
                                     curiosities_path=curiosities_path,
                                     memory_path=memory_path,
                                     reviews_dir=reviews_dir,
                                     processed_path=processed_path,
                                     switches_path=switches_path)
                if rep.get("ok") and not rep.get("deferred"):
                    return True, ("Heard note saved — the soak buffer "
                                  "was full, so it digested straight "
                                  "away into forever memory.")
            except Exception as exc:
                return True, ("Heard note saved in the soak buffer, but "
                              "the digest could not run (%s) — the note "
                              "is safe in the buffer." % exc)
    return True, ("Heard note saved in the soak buffer — it reaches "
                  "forever memory at the next digest.")


def handle_heard(text, state_path=None, switches_path=None, date=None,
                 **digest_kwargs):
    """Say plainly what was heard in the PC's sound, and save it as
    a heard note. Returns (ok, message) from record_heard; the
    heard text itself is printed, never returned as if the owner
    said it. ``digest_kwargs`` are the digest store paths
    record_heard takes (test injection only)."""
    text = (text or "").strip()
    if not text:
        print("Nothing was heard, so nothing was saved.")
        return False, "Nothing was heard, so nothing was saved."
    print('Heard in the PC\'s sound: "%s"' % text)
    ok, message = record_heard(text, state_path=state_path,
                               switches_path=switches_path, date=date,
                               **digest_kwargs)
    print(message)
    return ok, message


def heard_note_hash(text, date=None):
    """Stable hash of one heard note (date + text), for dedup in
    the soak buffer. Same shape as the chat-turn hash, with the
    speaker fixed to the system-audio source."""
    raw = "|".join([str(date or ""), "system_audio", str(text or "")])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
