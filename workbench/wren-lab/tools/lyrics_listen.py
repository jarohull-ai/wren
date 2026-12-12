"""Hear the words of a song playing on the PC (V28, lyrics).

Sung words need a singing-capable recognizer: Vosk will not do
them. This module runs a Whisper-class model (faster-whisper,
offline) in a background thread, on 16 kHz loopback windows
offered by the loopback listener while music is playing.

The shape follows the research in
~/workspace/wren-lyrics-transcription-research-2026-11-16.md:

- Whisper-class via faster-whisper is the only serious offline
  option. There is no widely-used downloadable Whisper model
  fine-tuned for lyrics; the state of the art is a pipeline
  around stock Whisper (Demucs separation + VAD + Whisper,
  ~20% word error on Jam-ALT).
- Tiered by hardware, picked by pick_model(): a GPU PC gets
  large-v3-turbo INT8 (about 88 in 100 words right, faster
  than real time); a modern CPU gets small INT8 (about 1 word
  in 5 wrong); the T430 gets base.en INT8 — rough lyrics,
  delayed 10-60 seconds behind the music, roughly half to
  two-thirds of the words right. Demucs is NOT run on the
  T430 (too slow and too much RAM, and it needs PyTorch) and
  its weights are research-licenced, not MIT — confirm the
  licence before any commercial use (Wren is planned as a
  paid product).
- Windows are 24 seconds with a 4-second overlap, VAD first
  (faster-whisper's built-in VAD), and every line is
  confidence-flagged: segments with a high no-speech
  probability, a low average log-probability, or a high
  compression ratio (Whisper inventing words in instrumental
  breaks, humming, or silence — its signature failure) are
  dropped, never shown. A line is never presented as a quote
  when the confidence is low.

The worker needs faster-whisper installed (into Wren's own
venv — see venv_pip) and its model downloaded on first use. When
either is missing, the worker is unavailable with the plain
reason in status() — nothing is faked, and the rest of
watch-and-listen (speech + music) keeps working.

A window is offered only while music is playing (the listener
gates on its last CLAP score). The worker never writes files
except the model download faster-whisper does itself, and
never raises out of offer().
"""

import queue
import sys
import threading
import time

from tools import venv_pip

SAMPLE_RATE = 16000
WINDOW_SECONDS = 24.0
OVERLAP_SECONDS = 4.0
MAX_QUEUED_WINDOWS = 2

# faster-whisper model ids, tiered by hardware.
MODEL_GPU = "large-v3-turbo"
MODEL_CPU = "small"
MODEL_WEAK = "base.en"

# A segment is kept only when it clears all three filters.
MAX_NO_SPEECH_PROB = 0.6
MIN_AVG_LOGPROB = -1.0
MAX_COMPRESSION_RATIO = 2.4


def _has_avx2():
    """True when the CPU reports AVX2 (Linux /proc/cpuinfo).
    Anything else is unknown — treated as no AVX2, which picks
    the weak tier rather than a model the machine may not run
    well. Never raises."""
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8",
                  errors="replace") as handle:
            for line in handle:
                if line.startswith("flags"):
                    return "avx2" in line.split()
    except Exception:
        pass
    return False


def pick_model(gpu=None, avx2=None):
    """The lyrics model for this machine: large-v3-turbo on a
    usable GPU, small on a modern CPU, base.en on a weak one
    (the T430). ``gpu`` is a tools.gpu.detect_gpu() dict (or
    None to detect); ``avx2`` overrides the CPU check (or None
    to detect). Never raises."""
    if gpu is None:
        try:
            from tools import gpu as gpumod
            gpu = gpumod.detect_gpu()
        except Exception:
            gpu = {}
    if isinstance(gpu, dict) and gpu.get("usable"):
        return MODEL_GPU
    if avx2 is None:
        avx2 = _has_avx2()
    if avx2:
        return MODEL_CPU
    return MODEL_WEAK


_MODEL_CACHE = {}


def _default_transcribe(samples, model_name):
    """One 16 kHz window through faster-whisper. Returns
    [(text, confidence), ...] — confidence is the average
    log-probability (closer to 0 is surer), or [] when nothing
    in the window passed the filters. Raises RuntimeError with
    the plain reason when faster-whisper or the model is
    unavailable (the worker turns that into unavailable, once).
    The model loads once per model id and is reused (module
    cache)."""
    try:
        from faster_whisper import WhisperModel
    except Exception:
        # V36, Nov 18: install on first use and verify by
        # import, like the other libraries — a lyrics window is
        # an action, so the install belongs here, not on a
        # status probe. A failed install raises with the plain
        # detail (which names the venv command), never a bare
        # "pip install faster-whisper".
        ok, detail = venv_pip.ensure_packages(
            sys.executable, ["faster-whisper"], timeout=180)
        if ok:
            try:
                from faster_whisper import WhisperModel
            except Exception:
                raise RuntimeError(
                    "faster-whisper installed but still cannot "
                    "be imported — lyrics stay off. Speech and "
                    "music listening still work without it.")
        else:
            raise RuntimeError(
                "faster-whisper is not installed — lyrics need "
                "it first, and the model downloads on first use. "
                "%s Speech and music listening still work "
                "without it." % detail)
    model = _MODEL_CACHE.get(model_name)
    if model is None:
        try:
            from tools import gpu as gpumod
            usable = bool((gpumod.detect_gpu() or {}).get("usable"))
        except Exception:
            usable = False
        model = WhisperModel(
            model_name,
            device="cuda" if usable else "cpu",
            compute_type="int8")
        _MODEL_CACHE[model_name] = model
    try:
        import numpy as np
        audio = np.array(samples, dtype=np.float32)
    except Exception:
        audio = samples
    try:
        segments, _info = model.transcribe(
            audio, language=None, vad_filter=True, beam_size=1,
            word_timestamps=False)
    except Exception as exc:
        raise RuntimeError("lyrics transcription failed (%s: %s)"
                           % (exc.__class__.__name__, exc))
    lines = []
    for segment in segments:
        try:
            no_speech = float(getattr(segment, "no_speech_prob", 0.0))
            avg_logprob = float(getattr(segment, "avg_logprob", 0.0))
            ratio = float(getattr(segment, "compression_ratio", 0.0))
            text = (getattr(segment, "text", "") or "").strip()
        except Exception:
            continue
        if no_speech > MAX_NO_SPEECH_PROB:
            continue
        if avg_logprob < MIN_AVG_LOGPROB:
            continue
        if ratio > MAX_COMPRESSION_RATIO:
            continue
        if not text:
            continue
        lines.append((text, avg_logprob))
    return lines


class LyricsWorker:
    """A background thread that turns offered loopback windows
    into lyric lines.

    ``on_line`` is called with a HeardLine (kind "lyrics") for
    each completed window that produced words; ``transcribe_fn``
    is (samples, model_name) -> [(text, confidence)] and is
    test injection — production uses _default_transcribe.
    ``model_name`` is a faster-whisper model id (or None to
    pick for this machine). The worker starts its thread on
    the first offer and stops it on stop(). Never raises out
    of offer()."""

    def __init__(self, model_name=None, on_line=None,
                 transcribe_fn=None, clock=None):
        self._model_name = model_name or pick_model()
        self._on_line = on_line
        self._transcribe_fn = transcribe_fn or _default_transcribe
        self._clock = clock or time.monotonic
        self._queue = queue.Queue(maxsize=MAX_QUEUED_WINDOWS)
        self._buf = []
        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._available = None
        self._reason = ""
        self._windows = 0
        self._lines = 0

    # -- offering windows ------------------------------------------

    def offer(self, samples, music_playing=False):
        """Offer one turn of 16 kHz loopback floats. Only windows
        offered while music is playing are kept — speech windows
        are not lyrics. When 24 seconds are buffered, a window
        is queued for the worker thread (the last 4 seconds are
        kept as the overlap for the next window). A full queue
        drops the oldest window, never grows. Never raises."""
        if not music_playing:
            return
        self._buf.extend(float(v) for v in samples)
        need = int(WINDOW_SECONDS * SAMPLE_RATE)
        if len(self._buf) < need:
            return
        window = self._buf[:need]
        overlap = int(OVERLAP_SECONDS * SAMPLE_RATE)
        self._buf = self._buf[need - overlap:]
        try:
            self._queue.put_nowait(window)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(window)
            except queue.Full:
                pass
        self._ensure_thread()

    def _ensure_thread(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            thread = threading.Thread(
                target=self._run, name="lyrics-worker", daemon=True)
            self._thread = thread
        thread.start()

    # -- the worker thread ------------------------------------------

    def _run(self):
        while not self._stop.is_set():
            try:
                window = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            self._windows += 1
            try:
                found = self._transcribe_fn(
                    window, self._model_name)
                self._available = True
                self._reason = ""
            except Exception as exc:
                if self._available is not False:
                    self._available = False
                    self._reason = str(exc)
                continue
            for text, confidence in found or []:
                if not (text or "").strip():
                    continue
                self._lines += 1
                if self._on_line is not None:
                    try:
                        from tools.loopback_listen import HeardLine
                        self._on_line(HeardLine(
                            "lyrics", text, confidence=confidence,
                            at=self._clock()))
                    except Exception:
                        pass

    def stop(self):
        """Stop the worker thread (the model stays loaded in
        this process; a new worker reloads it). Never raises."""
        self._stop.set()
        thread = None
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)

    # -- state -------------------------------------------------------

    def status(self):
        """Plain-words state: which model, whether lyrics can
        run, and why not when they cannot."""
        if self._available is True:
            return {"available": True, "model": self._model_name,
                    "reason": "",
                    "windows": self._windows,
                    "lines": self._lines}
        if self._available is False:
            return {"available": False, "model": self._model_name,
                    "reason": self._reason,
                    "windows": self._windows,
                    "lines": self._lines}
        return {"available": None, "model": self._model_name,
                "reason": ("lyrics have not run yet — the first "
                           "window is still being collected"),
                "windows": self._windows,
                "lines": self._lines}
