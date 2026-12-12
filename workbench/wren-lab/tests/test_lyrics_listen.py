"""Tests for the lyrics worker (V28, item 5): window
accumulation, the confidence filters, the background thread,
and the plain unavailable reason when faster-whisper is missing."""

import threading
import time

from tools import lyrics_listen as lymod


def _samples(seconds=24.0):
    return [0.05] * int(seconds * lymod.SAMPLE_RATE)


def test_pick_model_tiers():
    assert lymod.pick_model(gpu={"usable": True}) == "large-v3-turbo"
    assert lymod.pick_model(gpu={"usable": False}, avx2=True) == "small"
    assert lymod.pick_model(gpu={"usable": False}, avx2=False) == "base.en"
    assert lymod.pick_model(gpu=None, avx2=False) == "base.en"


def test_worker_buffers_to_a_full_window_then_transcribes():
    seen = []
    done = threading.Event()

    def _transcribe(samples, model_name):
        seen.append((len(samples), model_name))
        done.set()
        return [("la la la", -0.2)]

    lines = []
    worker = lymod.LyricsWorker(
        model_name="base.en", on_line=lines.append,
        transcribe_fn=_transcribe)
    try:
        # 4 s turns: nothing queued until 24 s are buffered.
        for _ in range(5):
            worker.offer(_samples(4.0), music_playing=True)
        assert seen == []
        worker.offer(_samples(4.0), music_playing=True)
        assert done.wait(timeout=5.0), "the worker never ran"
        assert seen == [(384000, "base.en")]
        # _transcribe sets `done` before it returns, and the
        # worker calls on_line after that — so the line can
        # still be in flight when `done` fires. Wait for it
        # instead of asserting immediately (a race on a loaded
        # machine, not a worker failure).
        deadline = time.monotonic() + 5.0
        while len(lines) < 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(lines) == 1
        assert lines[0].kind == "lyrics"
        assert lines[0].text == "la la la"
        assert worker.status()["available"] is True
    finally:
        worker.stop()


def test_worker_ignores_windows_when_no_music():
    seen = []

    def _transcribe(samples, model_name):
        seen.append(True)
        return [("words", -0.2)]

    worker = lymod.LyricsWorker(
        model_name="base.en",
        transcribe_fn=_transcribe)
    try:
        for _ in range(6):
            worker.offer(_samples(4.0), music_playing=False)
        time.sleep(0.3)
        assert seen == []
        assert worker.status()["windows"] == 0
    finally:
        worker.stop()


def test_worker_passes_lines_through():
    """The worker trusts its transcribe function — the
    confidence filtering lives in _default_transcribe (tested
    below), not in the worker thread."""

    def _transcribe(samples, model_name):
        return [("good line", -0.2),
                ("another line", -0.9)]

    lines = []
    worker = lymod.LyricsWorker(
        model_name="base.en", on_line=lines.append,
        transcribe_fn=_transcribe)
    try:
        worker.offer(_samples(24.0), music_playing=True)
        deadline = time.monotonic() + 5.0
        while len(lines) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert [line.text for line in lines] == ["good line",
                                                 "another line"]
    finally:
        worker.stop()


def test_default_transcribe_filters_segments():
    """The segment filters in _default_transcribe, exercised
    with a fake faster_whisper module."""
    import sys
    import types

    class _Segment:
        def __init__(self, text, no_speech, logprob, ratio):
            self.text = text
            self.no_speech_prob = no_speech
            self.avg_logprob = logprob
            self.compression_ratio = ratio

    class _Model:
        def transcribe(self, audio, **kwargs):
            return ([_Segment("kept", 0.1, -0.2, 1.0),
                     _Segment("silence words", 0.9, -0.2, 1.0),
                     _Segment("unsure", 0.1, -1.5, 1.0),
                     _Segment("looped looped looped", 0.1, -0.2, 5.0),
                     _Segment("   ", 0.1, -0.2, 1.0)],
                    None)

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = lambda *a, **k: _Model()
    sys.modules["faster_whisper"] = fake
    try:
        lymod._MODEL_CACHE.clear()
        found = lymod._default_transcribe([0.0] * 1600, "base.en")
    finally:
        sys.modules.pop("faster_whisper", None)
        lymod._MODEL_CACHE.clear()
    assert [text for text, _c in found] == ["kept"]


def test_worker_unavailable_when_transcribe_raises():
    def _boom(samples, model_name):
        raise RuntimeError("faster-whisper is not installed")

    worker = lymod.LyricsWorker(
        model_name="base.en", transcribe_fn=_boom)
    try:
        worker.offer(_samples(24.0), music_playing=True)
        deadline = time.monotonic() + 5.0
        while worker.status()["available"] is None \
                and time.monotonic() < deadline:
            time.sleep(0.05)
        status = worker.status()
        assert status["available"] is False
        assert "faster-whisper" in status["reason"]
        assert status["windows"] == 1
    finally:
        worker.stop()


def test_worker_queue_never_grows():
    # Six full windows offered at once: at most two wait.
    seen = []
    block = threading.Event()

    def _transcribe(samples, model_name):
        seen.append(1)
        block.wait(timeout=5.0)
        return []

    worker = lymod.LyricsWorker(
        model_name="base.en", transcribe_fn=_transcribe)
    try:
        for _ in range(6):
            worker.offer(_samples(24.0), music_playing=True)
        assert worker._queue.qsize() <= 2
        block.set()
    finally:
        worker.stop()


def test_default_transcribe_install_failure_names_venv_command(monkeypatch):
    # V36 (Nov 18): a lyrics window installs faster-whisper on
    # first use; a failed install raises with the plain detail
    # (venv command), never a bare "pip install faster-whisper".
    import pytest

    monkeypatch.setattr(
        lymod.venv_pip, "ensure_packages",
        lambda *a, **k: (False, "Could not install faster-whisper "
                               "— still missing. Try again later "
                               "with:\n  python3 -m pip install "
                               "faster-whisper"))
    with pytest.raises(RuntimeError) as ei:
        lymod._default_transcribe([0.0] * 1600, "base.en")
    assert "python3 -m pip install faster-whisper" in str(ei.value)
    assert "\npip install" not in str(ei.value)
