"""Tests for the listen-to-both second stream (V28, items 2-5):
the loopback listener, the live registry, the 16 kHz loopback
reference fix, and the always-listening loop's watch-and-listen
wiring."""

import json
import math
import struct
from pathlib import Path

import pytest

from tools import always_listening as almod
from tools import loopback_listen as lblmod


# --- helpers ---------------------------------------------------------

def _switches(**overrides):
    data = {"master": True, "voice": True,
            "voice_session": True, "watch_and_listen": True}
    data.update(overrides)
    return data


class _Clock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def _listener(transcribe=None, music=None, lyrics=None, clock=None,
              heard=None, lines=None):
    heard = heard if heard is not None else []
    lines = lines if lines is not None else []
    return lblmod.LoopbackListener(
        transcribe_fn=transcribe or (lambda samples: ("", "")),
        music_fn=music or (lambda samples48: ("", 0.0)),
        lyrics=lyrics,
        on_line=lambda line: lines.append(line),
        record_heard_fn=lambda text: heard.append(text),
        clock=clock or _Clock())


def _speech_turns(listener, switches, n=1, length=64000):
    """Feed n turns of loud loopback audio (4 s at 16 kHz)."""
    out = []
    for _ in range(n):
        out.extend(listener.feed([0.05] * length, switches))
    return out


# --- the mode gate -----------------------------------------------------

def test_mode_active_needs_all_gates():
    assert lblmod.mode_active(_switches()) is True
    for off in ({"master": False},
                {"voice": False}, {"voice_session": False},
                {"watch_and_listen": False}):
        assert lblmod.mode_active(_switches(**off)) is False
    assert lblmod.mode_active(None) is False
    assert lblmod.mode_active({}) is False


def test_mode_reason_names_the_closed_gate():
    assert lblmod.mode_reason(_switches()) == ""
    assert "master" in lblmod.mode_reason(
        _switches(master=False)).lower()
    assert "voice session" in lblmod.mode_reason(
        _switches(voice_session=False)).lower()
    assert "Watch and listen" in lblmod.mode_reason(
        _switches(watch_and_listen=False))


# --- speech lines ------------------------------------------------------

def test_feed_speech_line_when_mode_on():
    lines = []
    listener = _listener(
        transcribe=lambda samples: ("hello from the video", ""),
        lines=lines)
    got = listener.feed([0.05] * 64000, _switches())
    assert len(got) == 1
    assert got[0].source == "pc"
    assert got[0].kind == "speech"
    assert got[0].text == "hello from the video"
    # Feed lines come back as the return value — on_line is
    # only for lines from the lyrics worker thread.
    assert lines == []
    assert listener.recent_lines() == got


def test_note_line_notifies_only_for_worker_lines():
    lines = []
    listener = _listener(lines=lines)
    # The lines are stamped on the listener's own (fake) clock:
    # a HeardLine built bare stamps real monotonic time, and
    # recent_lines() filters on the listener's clock — on a
    # freshly booted machine real monotonic is still below the
    # fake clock's window and the lines would vanish. Pinning
    # the stamps to the fake clock's now keeps the test true
    # at any uptime.
    worker_line = lblmod.HeardLine("lyrics", "sung words",
                                   at=1000.0)
    listener.note_line(worker_line)
    assert lines == [worker_line]
    feed_line = lblmod.HeardLine("speech", "spoken words",
                                 at=1000.0)
    listener.note_line(feed_line, notify=False)
    assert lines == [worker_line]
    assert listener.recent_lines() == [worker_line, feed_line]


def test_feed_drops_audio_when_mode_off():
    calls = []

    def _transcribe(samples):
        calls.append("x")
        return "hello", ""

    listener = _listener(transcribe=_transcribe)
    got = listener.feed([0.05] * 64000, _switches(watch_and_listen=False))
    assert got == []
    assert calls == []
    assert listener.recent_lines() == []


def test_feed_silence_is_no_line_no_raise():
    listener = _listener(transcribe=lambda samples: ("", ""))
    assert listener.feed([0.0] * 64000, _switches()) == []


def test_feed_transcribe_failure_is_no_line_no_raise():
    def _boom(samples):
        raise RuntimeError("vosk exploded")
    listener = _listener(transcribe=_boom)
    assert listener.feed([0.05] * 64000, _switches()) == []


def test_recent_lines_expire():
    clock = _Clock()
    listener = _listener(
        transcribe=lambda samples: ("a line", ""), clock=clock)
    listener.feed([0.05] * 64000, _switches())
    assert len(listener.recent_lines(seconds=120)) == 1
    clock.advance(130)
    assert listener.recent_lines(seconds=120) == []


# --- music lines ---------------------------------------------------------

def test_music_line_after_a_full_window_then_rate_limited():
    clock = _Clock()
    calls = []
    texts = iter(["Sounds like rock", "Sounds like jazz"])

    def _music(samples48):
        calls.append(len(samples48))
        return next(texts), 0.9

    listener = _listener(music=_music, clock=clock)
    switches = _switches()
    # Two 4 s turns are only 8 s — no window yet.
    assert _speech_turns(listener, switches, n=2) == []
    assert calls == []
    # The third turn completes the 10 s window.
    got = _speech_turns(listener, switches, n=1)
    assert len(got) == 1
    assert got[0].kind == "music"
    assert got[0].text == "Sounds like rock"
    assert got[0].confidence == 0.9
    assert calls == [480000]
    # More turns inside the minute: no second music line.
    assert _speech_turns(listener, switches, n=3) == []
    assert len(calls) == 1
    # A minute later a fresh window scores again — and a
    # changed description is a new line.
    clock.advance(61)
    got = _speech_turns(listener, switches, n=3)
    assert len(got) == 1
    assert got[0].text == "Sounds like jazz"
    assert len(calls) == 2


def test_music_unclear_is_no_line():
    listener = _listener(music=lambda samples48: ("", 0.1))
    assert _speech_turns(listener, _switches(), n=3) == []
    assert listener._music_playing is False


def test_upsample_keeps_pitch_positions():
    # 16 kHz sine at 1 kHz, upsampled 3x: the same sine, 3x the
    # samples, same phase positions.
    samples = [math.sin(2 * math.pi * 1000 * i / 16000)
               for i in range(160)]
    up = lblmod._upsample_16k_to_48k(samples)
    assert len(up) == 480
    for j in (0, 3, 30, 300):
        assert up[j] == pytest.approx(samples[j // 3], abs=1e-6)


# --- heard notes ---------------------------------------------------------

def test_heard_notes_rate_limited_and_deduped():
    clock = _Clock()
    heard = []
    texts = iter(["first line", "second line", "third line"])
    listener = _listener(
        transcribe=lambda samples: (next(texts), ""), clock=clock,
        heard=heard)
    switches = _switches()
    listener.feed([0.05] * 64000, switches)
    assert heard == ["first line"]
    clock.advance(10)
    listener.feed([0.05] * 64000, switches)
    assert heard == ["first line"]
    clock.advance(25)
    listener.feed([0.05] * 64000, switches)
    assert heard == ["first line", "third line"]


# --- lyrics offer ----------------------------------------------------------

class _FakeLyrics:
    def __init__(self):
        self.offers = 0

    def offer(self, samples, music_playing=False):
        if music_playing:
            self.offers += 1

    def status(self):
        return {"available": True, "model": "fake"}


def test_lyrics_offered_only_while_music_plays():
    fake = _FakeLyrics()
    listener = _listener(
        music=lambda samples48: ("Sounds like pop", 0.9),
        lyrics=fake)
    _speech_turns(listener, _switches(), n=3)
    assert fake.offers >= 1
    fake2 = _FakeLyrics()
    listener2 = _listener(
        music=lambda samples48: ("", 0.1), lyrics=fake2)
    _speech_turns(listener2, _switches(), n=3)
    assert fake2.offers == 0


# --- live registry ----------------------------------------------------------

def test_live_registry():
    listener = _listener(
        transcribe=lambda samples: ("from the pc", ""))
    lblmod.register_live(listener)
    try:
        assert lblmod.live_listener() is listener
        listener.feed([0.05] * 64000, _switches())
        got = lblmod.recent_pc_lines(seconds=120)
        assert len(got) == 1
        assert got[0].text == "from the pc"
    finally:
        lblmod.unregister_live(listener)
    assert lblmod.live_listener() is None
    assert lblmod.recent_pc_lines() == []


# --- the 16 kHz loopback reference -------------------------------------------

class _FakeMicStream:
    def __init__(self, **kwargs):
        pass

    def start(self):
        pass

    def read(self, nframes):
        return [1000] * nframes, False

    def stop(self):
        pass

    def close(self):
        pass


class _FakeSDModule:
    def __init__(self, devices):
        self._devices = devices
        self.default = type("D", (), {"device": (0, 1)})()

    def query_devices(self):
        return self._devices

    def InputStream(self, **kwargs):
        return _FakeMicStream(**kwargs)


class _RampLoopback:
    """A 48 kHz stereo tap whose samples count up, so the
    resampling is visible in the values."""
    rate = 48000
    channels = 2

    def __init__(self):
        self._n = 0

    def read_block(self):
        values = []
        for _ in range(4000):
            values.extend([self._n * 0.001, self._n * 0.001])
            self._n += 1
        return struct.pack("<%df" % len(values), *values)

    def close(self):
        pass


def test_live_capture_loopback_is_16khz_mono(tmp_path):
    devices = [{"index": 0, "name": "Fake Mic",
                "max_input_channels": 1,
                "default_samplerate": 16000}]
    capture = almod.LiveCapture(
        sd_module=_FakeSDModule(devices),
        ref_check=lambda: (True, "Fake Speakers"),
        turn_seconds=0.25, _loopback_cls=_RampLoopback)
    ok, reason = capture.open()
    assert ok, reason
    try:
        streams, ref, reason = capture.read_turn()
    finally:
        capture.close()
    assert reason == ""
    # The mic and the reference cover the same 0.25 s at the
    # same rate: 4000 samples each.
    assert len(streams[0]) == 4000
    assert ref is not None and len(ref) == 4000
    # 48 kHz downsampled 3:1 by averaging: ref[j] is the mean
    # of ramp frames 3j, 3j+1, 3j+2.
    assert ref[0] == pytest.approx(0.001, abs=1e-6)
    assert ref[1] == pytest.approx(0.004, abs=1e-6)
    assert ref[100] == pytest.approx(0.301, abs=1e-6)


# --- the canceller in watch mode ----------------------------------------------

def test_cleaned_skips_canceller_in_watch_mode():
    ref = [0.3 * math.sin(2 * math.pi * 440 * i / 16000)
           for i in range(4000)]
    mic = [0.2 * math.sin(2 * math.pi * 300 * i / 16000)
           + 0.3 * ref[i] for i in range(4000)]
    loop = almod.AlwaysListeningLoop(
        _FakeSession([]), lambda: ([], None, ""))
    rms = lambda xs: math.sqrt(sum(x * x for x in xs) / len(xs))
    cancelled = loop._cleaned(mic, ref, cancel=True)
    uncancelled = loop._cleaned(mic, ref, cancel=False)
    assert cancelled and uncancelled
    # Canceller on: the PC sound comes out of the mic.
    assert rms(cancelled) < rms(mic)
    # Canceller off: the mic passes through with only the
    # quiet-frame gate — exactly the gated mic, no cancellation.
    from tools import robot_hearing as rhmod
    gated, _ = rhmod.gate_quiet_frames(mic)
    assert uncancelled == gated
    assert rms(uncancelled) > rms(cancelled)


# --- the loop wiring ------------------------------------------------------------

class _FakeSession:
    def __init__(self, reports):
        self.reports = list(reports)
        self.refs_seen = []
        self.ended = 0

    def hear_turn(self, streams, ref_stream, clues):
        self.refs_seen.append(ref_stream is not None)
        if self.reports:
            return self.reports.pop(0)
        return {"label": "uncertain", "is_owner": False,
                "addressee": "uncertain", "direction": "unknown",
                "mode": "cancelled", "per_mic": [],
                "status_line": "", "reason": ""}

    def end_session(self):
        self.ended += 1
        return 0


def _report(addressee="for Wren", is_owner=True):
    return {"label": "owner", "is_owner": is_owner,
            "addressee": addressee, "direction": "person",
            "mode": "cancelled", "per_mic": [],
            "status_line": "", "reason": ""}


def _switches_file(tmp_path, **overrides):
    data = {"master": True, "voice": True,
            "voice_session": True}
    data.update(overrides)
    path = tmp_path / "switches.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


class _FakeListener:
    """A loopback listener that returns canned lines."""

    def __init__(self, lines):
        self.lines = list(lines)
        self.feeds = 0
        self._recent = list(lines)

    def feed(self, ref_stream, switches=None):
        self.feeds += 1
        return list(self.lines)

    def recent_lines(self, seconds=120):
        return list(self._recent)

    def note_line(self, line):
        self._recent.append(line)


def _make_loop(session, hear_fn, texts, replies=None, prompts=None,
               history=None, displayed=None, switches_path=None,
               loopback_listener=None, trust_base=None):
    replies = list(replies) if replies is not None else []
    prompts = prompts if prompts is not None else []
    history = history if history is not None else []
    displayed = displayed if displayed is not None else []
    if trust_base is None and switches_path:
        trust_base = str(Path(switches_path).parent)

    def _reply(prompt):
        prompts.append(prompt)
        return replies.pop(0) if replies else "Heard you."

    loop = almod.AlwaysListeningLoop(
        session, hear_fn,
        transcribe_fn=lambda samples: (texts.pop(0), "")
        if texts else ("", ""),
        reply_fn=_reply,
        speak_fn=lambda text: None,
        stop_speak_fn=lambda: None,
        history_fn=lambda speaker, text: history.append((speaker, text)),
        mark_processed_fn=lambda speaker, text: None,
        on_display=lambda who, text: displayed.append((who, text)),
        switches_path=switches_path,
        trust_base=trust_base,
        loopback_listener=loopback_listener)
    return loop


def test_loop_feeds_loopback_and_logs_pc_lines(tmp_path):
    line = lblmod.HeardLine("speech", "he said hello in the video")
    fake = _FakeListener([line])
    history = []
    displayed = []
    prompts = []
    session = _FakeSession([_report()])
    switches = _switches_file(tmp_path, watch_and_listen=True)
    loop = _make_loop(
        session,
        lambda: ([[0.1] * 4000], [0.05] * 4000, ""),
        ["Wren, what did he say?"], replies=["He said hello."],
        prompts=prompts, history=history, displayed=displayed,
        switches_path=switches, loopback_listener=fake)
    summary = loop.run(max_turns=1)
    assert fake.feeds == 1
    assert summary["pc_lines_heard"] == 1
    assert ("the screen", "he said hello in the video") in history
    assert ("the screen", "he said hello in the video") in displayed
    # The PC line reached the reply prompt, so the brain could
    # answer from what was actually heard.
    assert prompts
    assert "From the PC" in prompts[0]
    assert "he said hello in the video" in prompts[0]


def test_loop_does_not_feed_loopback_when_mode_off(tmp_path):
    line = lblmod.HeardLine("speech", "he said hello in the video")
    fake = _FakeListener([line])
    session = _FakeSession([_report()])
    switches = _switches_file(tmp_path, watch_and_listen=False)
    loop = _make_loop(
        session,
        lambda: ([[0.1] * 4000], [0.05] * 4000, ""),
        ["Wren, hello?"], switches_path=switches,
        loopback_listener=fake)
    summary = loop.run(max_turns=1)
    assert fake.feeds == 0
    assert summary["pc_lines_heard"] == 0


def test_loop_feeds_loopback_on_quiet_mic_turns(tmp_path):
    # The room is silent but the video talks: the second stream
    # still hears it.
    line = lblmod.HeardLine("speech", "the video narrator speaks")
    fake = _FakeListener([line])
    session = _FakeSession([_report()])
    switches = _switches_file(tmp_path, watch_and_listen=True)
    loop = _make_loop(
        session,
        lambda: ([], [0.05] * 4000, ""),
        [], switches_path=switches, loopback_listener=fake)
    summary = loop.run(max_turns=1)
    assert fake.feeds == 1
    assert summary["pc_lines_heard"] == 1


def test_reply_prompt_carries_pc_lines_only_in_watch_mode(tmp_path):
    line = lblmod.HeardLine("speech", "he said the password is rosebud")
    fake = _FakeListener([line])
    prompts = []
    session = _FakeSession([_report()])
    switches = _switches_file(tmp_path, watch_and_listen=True)
    loop = _make_loop(
        session,
        lambda: ([[0.1] * 4000], [0.05] * 4000, ""),
        ["Wren, what did he say?"], replies=["He said rosebud."],
        prompts=prompts, switches_path=switches,
        loopback_listener=fake)
    loop.run(max_turns=1)
    assert prompts
    assert "From the PC" in prompts[0]
    assert "rosebud" in prompts[0]
    # Watch mode off: the prompt carries nothing from the screen.
    assert loop._pc_lines_for_prompt(False) == []


def test_build_reply_prompt_pc_lines():
    prompt = almod.build_reply_prompt(
        "the owner", "what did he say?", "for Wren",
        {"loopback_live": True,
         "pc_lines": ["he said hello", "then he laughed"]})
    assert "From the PC" in prompt
    assert "he said hello" in prompt
    prompt2 = almod.build_reply_prompt(
        "the owner", "hello", "for Wren", {})
    assert "From the PC" not in prompt2
