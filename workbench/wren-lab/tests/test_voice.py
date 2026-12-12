"""Tests for tools/voice.py (V4 voice: offline Vosk listening,
offline TTS speaking, duplex listening, voice loop, switches).

Stdlib unittest only. Genderless language throughout. No audio is
ever kept: a heard phrase is transcribed and dropped at once.

Tests that need real hardware or real models are gated, not faked:
- Real Vosk recogniser tests run only when a Vosk model folder is
  visible (WREN_VOSK_MODEL set, or models/vosk-model-small-en-us-0.15
  in the tree). Otherwise they skip plainly.
- Real-speech fixture tests run only when WREN_VOICE_FIXTURE_DIR
  points at 16 kHz mono 16-bit WAVs.
- Real Piper synthesis runs only when a Piper voice model is
  visible (WREN_PIPER_VOICE set, or a .onnx + .onnx.json pair in
  voices/). Otherwise those tests skip plainly.
Everything else — echo detection, switch gating, the
loop, resampling, refusals — runs anywhere with injected
functions and a stub recogniser.
"""

import io
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import voice as voicemod  # noqa: E402

SOURCE = Path(__file__).resolve().parent.parent
IGNORE = shutil.ignore_patterns(
    "models", "bin", "runs", "__pycache__", ".git",
    "phase7-scratch", "phase7-clean-test")


def _sine_pcm(freq=440.0, seconds=1.0, rate=16000, amplitude=12000):
    """1 s of a pure sine tone as 16-bit mono PCM bytes."""
    n = int(rate * seconds)
    out = bytearray()
    for i in range(n):
        v = int(amplitude * math.sin(2 * math.pi * freq * i / rate))
        out += struct.pack("<h", v)
    return bytes(out)


def _wav_bytes(pcm, rate=16000, channels=1, width=2):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _switches_file(tmp, **overrides):
    data = {"master": True, "network": False,
            "security": True, "soak_digest": False, "tools": True,
            "voice": False, "duplex_listening": False}
    data.update(overrides)
    path = Path(tmp) / "switches.json"
    path.write_text(json.dumps(data, indent=2))
    return str(path)


def _vosk_model_dir():
    """Real Vosk model folder for the live tests, or None."""
    override = os.environ.get("WREN_VOSK_MODEL")
    if override and voicemod._model_files_present(override):
        return override
    if voicemod._model_files_present(voicemod.model_dir()):
        return str(voicemod.model_dir())
    return None


class _StubRecognizer:
    """A recogniser standing in for Vosk: canned partial/final text."""

    def __init__(self, final_text="", partial_text="", accept_on=0):
        self.final_text = final_text
        self.partial_text = partial_text
        self.accept_on = accept_on
        self.calls = 0

    def AcceptWaveform(self, _chunk):
        self.calls += 1
        return self.calls > self.accept_on

    def Result(self):
        return json.dumps({"text": self.final_text})

    def PartialResult(self):
        return json.dumps({"partial": self.partial_text})

    def FinalResult(self):
        return json.dumps({"text": self.final_text})


class SwitchTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sw = _switches_file(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_voice_and_duplex_default_off(self):
        self.assertFalse(voicemod.voice_enabled(self.sw))
        self.assertFalse(voicemod.duplex_enabled(self.sw))

    def test_set_voice_keeps_other_switches(self):
        voicemod.set_voice(True, self.sw)
        self.assertTrue(voicemod.voice_enabled(self.sw))
        data = json.loads(Path(self.sw).read_text())
        self.assertTrue(data["master"])
        voicemod.set_voice(False, self.sw)
        self.assertFalse(voicemod.voice_enabled(self.sw))

    def test_set_duplex_round_trip(self):
        voicemod.set_duplex(True, self.sw)
        self.assertTrue(voicemod.duplex_enabled(self.sw))
        voicemod.set_duplex(False, self.sw)
        self.assertFalse(voicemod.duplex_enabled(self.sw))

    def test_blocked_reason_voice_off(self):
        self.assertIn("Voice is OFF",
                      voicemod.voice_blocked_reason(self.sw))

    def test_blocked_reason_master_off(self):
        voicemod.set_voice(True, self.sw)
        data = json.loads(Path(self.sw).read_text())
        data["master"] = False
        Path(self.sw).write_text(json.dumps(data))
        self.assertIn("Master",
                      voicemod.voice_blocked_reason(self.sw))

    def test_blocked_reason_master_off(self):
        voicemod.set_voice(True, self.sw)
        data = json.loads(Path(self.sw).read_text())
        data["master"] = False
        Path(self.sw).write_text(json.dumps(data))
        self.assertIn("Master switch is OFF",
                      voicemod.voice_blocked_reason(self.sw))

    def test_missing_switches_file_means_voice_off(self):
        missing = str(Path(self.tmp.name) / "nope.json")
        self.assertFalse(voicemod.voice_enabled(missing))
        self.assertIn("Voice is OFF",
                      voicemod.voice_blocked_reason(missing))


class ResampleTestCase(unittest.TestCase):
    def test_same_rate_returns_input_unchanged(self):
        pcm = _sine_pcm()
        self.assertEqual(voicemod.resample_pcm(pcm, 16000, 16000), pcm)

    def test_22050_to_16000_length_ratio(self):
        pcm = _sine_pcm(rate=22050)
        out = voicemod.resample_pcm(pcm, 22050, 16000)
        self.assertEqual(len(out) // 2, 16000)

    def test_22050_to_16000_keeps_tone(self):
        """A 440 Hz tone resampled still crosses zero ~880 times."""
        pcm = _sine_pcm(freq=440.0, rate=22050)
        out = voicemod.resample_pcm(pcm, 22050, 16000)
        samples = struct.unpack("<%dh" % (len(out) // 2), out)
        crossings = sum(1 for a, b in zip(samples, samples[1:])
                        if (a < 0) != (b < 0))
        self.assertTrue(800 <= crossings <= 960, crossings)

    def test_empty_input_returns_empty(self):
        self.assertEqual(voicemod.resample_pcm(b"", 22050, 16000), b"")

    def test_bad_rate_raises(self):
        with self.assertRaises(ValueError):
            voicemod.resample_pcm(b"\x00\x00", 0, 16000)

    def test_pure_python_fallback_matches_numpy(self):
        pcm = _sine_pcm(freq=440.0, rate=22050)
        with_numpy = voicemod.resample_pcm(pcm, 22050, 16000)
        real_numpy = sys.modules.get("numpy")
        sys.modules["numpy"] = None
        try:
            fallback = voicemod.resample_pcm(pcm, 22050, 16000)
        finally:
            if real_numpy is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = real_numpy
        self.assertEqual(len(fallback), len(with_numpy))
        a = struct.unpack("<%dh" % (len(fallback) // 2), fallback)
        b = struct.unpack("<%dh" % (len(with_numpy) // 2), with_numpy)
        worst = max(abs(x - y) for x, y in zip(a, b))
        self.assertLessEqual(worst, 2)

    def test_decode_wav_resamples_and_downmixes(self):
        stereo = bytearray()
        mono = _sine_pcm(freq=440.0, rate=22050)
        samples = struct.unpack("<%dh" % (len(mono) // 2), mono)
        for v in samples:
            stereo += struct.pack("<hh", v, v)
        pcm, reason = voicemod.decode_wav_pcm(
            _wav_bytes(bytes(stereo), rate=22050, channels=2))
        self.assertEqual(reason, "")
        self.assertEqual(len(pcm) // 2, 16000)

    def test_decode_wav_rejects_unsupported_width(self):
        pcm, reason = voicemod.decode_wav_pcm(
            _wav_bytes(b"\x00" * 12, rate=16000, width=4))
        self.assertEqual(pcm, "")
        self.assertIn("not supported", reason)

    def test_decode_wav_rejects_garbage(self):
        pcm, reason = voicemod.decode_wav_pcm(b"this is not a wav")
        self.assertEqual(pcm, "")
        self.assertIn("Could not read WAV", reason)


class ListenStubTestCase(unittest.TestCase):
    def test_listen_once_returns_stub_phrase(self):
        rec = _StubRecognizer(final_text="hello there", accept_on=0)
        ok, text, reason = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000], _recognizer=rec)
        self.assertTrue(ok)
        self.assertEqual(text, "hello there")
        self.assertEqual(reason, "")

    def test_listen_once_normalizes_rin_to_wren(self):
        """V40.9: the small Vosk model hears "Wren" as "rin" —
        the name is normalized in transcription, so the brain
        always sees "Wren" when the owner said the name."""
        rec = _StubRecognizer(final_text="hello rin what time is it",
                              accept_on=0)
        ok, text, reason = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000], _recognizer=rec)
        self.assertTrue(ok)
        self.assertEqual(text, "hello Wren what time is it")
        self.assertEqual(reason, "")

    def test_listen_once_normalizes_rin_at_the_start(self):
        rec = _StubRecognizer(
            final_text="rin please remember that i like coffee",
            accept_on=0)
        ok, text, reason = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000], _recognizer=rec)
        self.assertTrue(ok)
        self.assertEqual(text,
                         "Wren please remember that i like coffee")

    def test_normalize_heard_name_leaves_other_words_alone(self):
        """Only the standalone word "rin" becomes "Wren" — words
        that merely contain "rin" are untouched."""
        norm = voicemod.normalize_heard_name
        self.assertEqual(norm("ring the bell"), "ring the bell")
        self.assertEqual(norm("during the meeting"), "during the meeting")
        self.assertEqual(norm("rinse it out"), "rinse it out")
        self.assertEqual(norm("bring it here"), "bring it here")
        self.assertEqual(norm("print it"), "print it")
        self.assertEqual(norm("rin"), "Wren")
        self.assertEqual(norm("Rin"), "Wren")
        self.assertEqual(norm(""), "")

    def test_listen_once_closes_stream_when_start_fails(self):
        """V40.9: if the created sounddevice stream's start()
        raises, the stream is closed on the failure path — it is
        never left open."""
        closed = {"close": False}

        class FailingStream:
            def start(self):
                raise RuntimeError("mic busy")

            def read(self, _n):
                return b"\x00" * 8000, False

            def stop(self):
                pass

            def close(self):
                closed["close"] = True

        class FakeSD:
            def InputStream(self, **_kw):
                return FailingStream()

        real_sd = sys.modules.get("sounddevice")
        sys.modules["sounddevice"] = FakeSD()
        try:
            rec = _StubRecognizer(final_text="", partial_text="")
            ok, text, reason = voicemod.listen_once(
                timeout=0.2, _recognizer=rec)
        finally:
            if real_sd is None:
                sys.modules.pop("sounddevice", None)
            else:
                sys.modules["sounddevice"] = real_sd
        self.assertFalse(ok)
        self.assertEqual(text, "")
        self.assertIn("Could not open the microphone", reason)
        self.assertTrue(closed["close"], "stream was not closed")

    def test_listen_once_silence_is_not_an_error(self):
        rec = _StubRecognizer(final_text="", partial_text="")
        ok, text, reason = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000, b"\x00" * 8000],
            _recognizer=rec)
        self.assertFalse(ok)
        self.assertEqual(text, "")
        self.assertEqual(reason, "")

    def test_listen_once_missing_model_refuses_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok, text, reason = voicemod.listen_once(
                timeout=5.0, _model_dir=str(Path(tmp) / "no-model"))
            self.assertFalse(ok)
            self.assertEqual(text, "")
            self.assertIn("Vosk model is missing", reason)

    def test_listen_once_missing_vosk_library_refuses_plainly(self):
        real = sys.modules.get("vosk")
        sys.modules["vosk"] = None
        try:
            ok, text, reason = voicemod.listen_once(timeout=5.0)
            self.assertFalse(ok)
            self.assertIn("Vosk is not installed", reason)
        finally:
            if real is None:
                sys.modules.pop("vosk", None)
            else:
                sys.modules["vosk"] = real

    def test_listen_once_closes_real_stream(self):
        """A fake sounddevice stream is stopped and closed even
        when nothing is heard — the mic is never left open."""
        closed = {"stop": False, "close": False}

        class FakeStream:
            def start(self):
                pass

            def read(self, _n):
                return b"\x00" * 8000, False

            def stop(self):
                closed["stop"] = True

            def close(self):
                closed["close"] = True

        class FakeSD:
            def InputStream(self, **_kw):
                return FakeStream()

        real_sd = sys.modules.get("sounddevice")
        sys.modules["sounddevice"] = FakeSD()
        try:
            rec = _StubRecognizer(final_text="", partial_text="")
            ok, text, reason = voicemod.listen_once(
                timeout=0.2, _recognizer=rec)
        finally:
            if real_sd is None:
                sys.modules.pop("sounddevice", None)
            else:
                sys.modules["sounddevice"] = real_sd
        self.assertFalse(ok)
        self.assertEqual(reason, "")
        self.assertTrue(closed["stop"], "stream was not stopped")
        self.assertTrue(closed["close"], "stream was not closed")

    @unittest.skipUnless(_vosk_model_dir(),
                          "no Vosk model visible — set WREN_VOSK_MODEL")
    def test_listen_once_missing_sounddevice_refuses_plainly(self):
        real_sd = sys.modules.get("sounddevice")
        sys.modules["sounddevice"] = None
        try:
            # No injected stream and no injected recogniser: the
            # real path must open the mic, and sounddevice is gone.
            ok, text, reason = voicemod.listen_once(
                timeout=5.0, _model_dir=_vosk_model_dir())
            self.assertFalse(ok)
            self.assertIn("sounddevice is not installed", reason)
        finally:
            if real_sd is None:
                sys.modules.pop("sounddevice", None)
            else:
                sys.modules["sounddevice"] = real_sd


class MicFailureTrackerTestCase(unittest.TestCase):
    def test_silence_is_not_a_failure(self):
        t = voicemod.MicFailureTracker(limit=3)
        self.assertIsNone(t.note(False, ""))
        self.assertIsNone(t.note(False, ""))
        self.assertEqual(t.consecutive, 0)

    def test_three_real_failures_disable(self):
        t = voicemod.MicFailureTracker(limit=3)
        self.assertIsNone(t.note(False, "mic dead"))
        self.assertIsNone(t.note(False, "mic dead"))
        msg = t.note(False, "mic dead")
        self.assertIn("microphone kept failing", msg)
        self.assertIn("3 times", msg)

    def test_success_resets_the_streak(self):
        t = voicemod.MicFailureTracker(limit=3)
        t.note(False, "mic dead")
        t.note(False, "mic dead")
        self.assertIsNone(t.note(True))
        self.assertEqual(t.consecutive, 0)


class SilenceTimerTestCase(unittest.TestCase):
    def test_fires_once_after_deadline(self):
        clock = [0.0]
        timer = voicemod.SilenceTimer(seconds=5.0,
                                      clock=lambda: clock[0])
        timer.reset()
        self.assertFalse(timer.due())
        clock[0] = 5.0
        self.assertTrue(timer.due())
        self.assertFalse(timer.due(), "must fire only once")
        timer.reset()
        clock[0] = 9.9
        self.assertFalse(timer.due())
        clock[0] = 10.0
        self.assertTrue(timer.due())

    def test_cancel_prevents_firing(self):
        clock = [0.0]
        timer = voicemod.SilenceTimer(seconds=5.0,
                                      clock=lambda: clock[0])
        timer.reset()
        timer.cancel()
        clock[0] = 100.0
        self.assertFalse(timer.due())


class EchoTestCase(unittest.TestCase):
    SPOKEN = ("The garden needs watering before the sun gets "
              "too strong today")

    def test_exact_playback_is_echo(self):
        self.assertTrue(voicemod.echo_detected(self.SPOKEN, self.SPOKEN))

    def test_near_playback_is_echo(self):
        self.assertTrue(voicemod.echo_detected(
            self.SPOKEN,
            "the garden needs watering before the sun gets too strong"))

    def test_different_sentence_is_not_echo(self):
        self.assertFalse(voicemod.echo_detected(
            self.SPOKEN,
            "can you remind me what the weather looks like tomorrow"))

    def test_two_shared_words_are_not_echo(self):
        self.assertFalse(voicemod.echo_detected(
            "the quick brown fox jumps over the lazy dog",
            "the quick brown cat runs home today"))

    def test_short_heard_phrase_is_not_echo(self):
        self.assertFalse(voicemod.echo_detected(self.SPOKEN, "yes please"))
        self.assertFalse(voicemod.echo_detected(self.SPOKEN, "garden needs"))

    def test_empty_inputs_are_not_echo(self):
        self.assertFalse(voicemod.echo_detected("", "hello there friend"))
        self.assertFalse(voicemod.echo_detected(self.SPOKEN, ""))

    def test_echo_risk_labels(self):
        risk, _label = voicemod.assess_echo_risk(True)
        self.assertEqual(risk, "low")
        risk, label = voicemod.assess_echo_risk(False)
        self.assertEqual(risk, "high")
        self.assertIn("Headphones recommended", label)
        risk, _label = voicemod.assess_echo_risk(None)
        self.assertEqual(risk, "unknown")


class FinishTurnTestCase(unittest.TestCase):
    def test_genuine_heard_speech_is_the_answer_prompt(self):
        result = voicemod.finish_turn(
            "Hello, how are you today", True, b"\x00" * 8000, True,
            transcribe_fn=lambda _pcm: ("what time is it", ""))
        self.assertEqual(result["answer_prompt"], "what time is it")
        self.assertFalse(result["echo_detected"])
        self.assertEqual(result["mode_label"], "headphones")

    def test_echo_is_labelled_never_answered(self):
        spoken = "The garden needs watering before the sun gets too strong today"
        result = voicemod.finish_turn(
            spoken, True, b"\x00" * 8000, False,
            transcribe_fn=lambda _pcm: (spoken, ""))
        self.assertTrue(result["echo_detected"])
        self.assertEqual(result["answer_prompt"], "")
        self.assertEqual(result["heard_text"], "")
        self.assertIn("echo", result["heard_reason"])
        self.assertIn("speaker mode", result["mode_label"])

    def test_nothing_captured_is_reported_not_faked(self):
        result = voicemod.finish_turn("Hello", True, b"", True)
        self.assertEqual(result["answer_prompt"], "")
        self.assertIn("nothing was captured", result["heard_reason"])

    def test_silence_while_speaking_is_reported(self):
        result = voicemod.finish_turn(
            "Hello", True, b"\x00" * 8000, True,
            transcribe_fn=lambda _pcm: ("", ""))
        self.assertIn("silence", result["heard_reason"])

    def test_transcribe_failure_is_reported(self):
        result = voicemod.finish_turn(
            "Hello", True, b"\x00" * 8000, True,
            transcribe_fn=lambda _pcm: ("", "Vosk model is missing (x)"))
        self.assertIn("Vosk model is missing", result["heard_reason"])


class DuplexSessionTestCase(unittest.TestCase):
    def test_speaker_finishes_then_heard_is_answered(self):
        ran = {"spoke": False, "captured": False}

        def speaker_fn(text):
            ran["spoke"] = True
            return True

        def capture_fn():
            ran["captured"] = True
            return b"\x00" * 8000

        session = voicemod.DuplexSession(
            speaker_fn=speaker_fn, capture_fn=capture_fn,
            transcribe_fn=lambda _pcm: ("what time is it", ""),
            headphones=True)
        result = session.run("Hello, how are you today")
        self.assertTrue(ran["spoke"])
        self.assertTrue(ran["captured"])
        self.assertTrue(result["spoken_fully"])
        self.assertEqual(result["answer_prompt"], "what time is it")

    def test_capture_failure_is_reported_not_raised(self):
        def capture_fn():
            raise RuntimeError("mic unplugged")

        session = voicemod.DuplexSession(
            speaker_fn=lambda _t: True, capture_fn=capture_fn,
            transcribe_fn=lambda _pcm: ("hello", ""), headphones=True)
        result = session.run("Hello there")
        self.assertIn("capture failed", result["heard_reason"])
        self.assertEqual(result["answer_prompt"], "")

    def test_speak_failure_is_reported_not_raised(self):
        def speaker_fn(_text):
            raise RuntimeError("no speaker")

        session = voicemod.DuplexSession(
            speaker_fn=speaker_fn, capture_fn=lambda: b"\x00" * 8000,
            transcribe_fn=lambda _pcm: ("hello", ""), headphones=True)
        result = session.run("Hello there")
        self.assertIn("speaking failed", result["heard_reason"])

    def test_run_duplex_refuses_when_switch_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            sw = _switches_file(tmp, voice=True)
            result = voicemod.run_duplex("Hello", switches_path=sw)
            self.assertFalse(result["spoken_fully"])
            self.assertIn("Duplex listening is OFF",
                          result["heard_reason"])


class VoiceLoopTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sw = _switches_file(self.tmp.name, voice=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _loop(self, listen_fn, **kw):
        kw.setdefault("switches_path", self.sw)
        kw.setdefault("reply_fn", lambda text: "Reply to: " + text)
        kw.setdefault("speak_fn", lambda _text: True)
        return voicemod.VoiceLoop(listen_fn=listen_fn, **kw)

    def test_one_turn_listen_reply_speak(self):
        calls = {"listen": 0}

        def listen_fn(_timeout):
            calls["listen"] += 1
            return True, "hello there", ""

        spoken = []
        loop = self._loop(listen_fn,
                          speak_fn=lambda t: spoken.append(t) or True)
        summary = loop.run(max_turns=1)
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(summary["heard"], ["hello there"])
        self.assertEqual(summary["spoken"], ["Reply to: hello there"])
        self.assertIn("turn limit", summary["stopped_reason"])

    def test_silence_turns_do_not_reply_or_speak(self):
        state = {"n": 0}
        loop_holder = {}

        def listen_fn(_timeout):
            state["n"] += 1
            if state["n"] >= 3:
                loop_holder["loop"].stop()
            return False, "", ""

        heard = []
        loop = self._loop(listen_fn,
                          reply_fn=lambda t: heard.append(t) or "x")
        loop_holder["loop"] = loop
        summary = loop.run(max_turns=5)
        self.assertEqual(summary["turns"], 0)
        self.assertEqual(heard, [])
        self.assertEqual(state["n"], 3)
        self.assertEqual(summary["stopped_reason"], "stopped")

    def test_master_off_mid_loop_stops_at_once(self):
        state = {"n": 0}
        sw_path = self.sw

        def listen_fn(_timeout):
            state["n"] += 1
            if state["n"] == 1:
                data = json.loads(Path(sw_path).read_text())
                data["master"] = False
                Path(sw_path).write_text(json.dumps(data))
                return True, "first phrase", ""
            return False, "", ""

        loop = self._loop(listen_fn)
        summary = loop.run(max_turns=10)
        self.assertEqual(summary["turns"], 1)
        self.assertIn("Master", summary["stopped_reason"])

    def test_voice_switch_off_mid_loop_stops(self):
        state = {"n": 0}
        sw_path = self.sw

        def listen_fn(_timeout):
            state["n"] += 1
            if state["n"] == 1:
                data = json.loads(Path(sw_path).read_text())
                data["voice"] = False
                Path(sw_path).write_text(json.dumps(data))
                return True, "first phrase", ""
            return False, "", ""

        loop = self._loop(listen_fn)
        summary = loop.run(max_turns=10)
        self.assertEqual(summary["turns"], 1)
        self.assertIn("Voice is OFF", summary["stopped_reason"])

    def test_dead_mic_stops_after_three_failures(self):
        loop = self._loop(
            lambda _t: (False, "", "could not open the microphone"))
        summary = loop.run(max_turns=10)
        self.assertEqual(summary["turns"], 0)
        self.assertIn("microphone kept failing", summary["stopped_reason"])
        self.assertIn("3 times", summary["stopped_reason"])

    def test_voice_off_at_start_refuses(self):
        sw = _switches_file(self.tmp.name, voice=False)
        loop = voicemod.VoiceLoop(
            listen_fn=lambda _t: (True, "hi", ""),
            switches_path=sw)
        summary = loop.run(max_turns=1)
        self.assertEqual(summary["turns"], 0)
        self.assertIn("Voice is OFF", summary["stopped_reason"])

    def test_speak_failure_keeps_listening(self):
        calls = {"n": 0}

        def listen_fn(_timeout):
            calls["n"] += 1
            if calls["n"] == 1:
                return True, "first phrase", ""
            return True, "second phrase", ""

        loop = self._loop(listen_fn, speak_fn=lambda _t: False)
        summary = loop.run(max_turns=2)
        self.assertEqual(summary["turns"], 2)
        self.assertTrue(all(s.startswith("[could not speak:")
                            for s in summary["spoken"]))

    def test_duplex_turn_answers_what_was_heard_while_speaking(self):
        sw = _switches_file(self.tmp.name, voice=True,
                            duplex_listening=True)
        listen_calls = {"n": 0}

        def listen_fn(_timeout):
            listen_calls["n"] += 1
            return True, "first question", ""

        session = voicemod.DuplexSession(
            speaker_fn=lambda _t: True,
            capture_fn=lambda: b"\x00" * 8000,
            transcribe_fn=lambda _pcm: ("second question", ""),
            headphones=True)
        loop = voicemod.VoiceLoop(
            listen_fn=listen_fn,
            reply_fn=lambda text: "Reply to: " + text,
            switches_path=sw, duplex=True, duplex_session=session)
        summary = loop.run(max_turns=2)
        self.assertEqual(summary["turns"], 2)
        self.assertEqual(summary["heard"],
                         ["first question", "second question"])
        # The second turn came from the duplex capture, not a
        # second listen.
        self.assertEqual(listen_calls["n"], 1)

    def test_duplex_echo_is_not_answered(self):
        sw = _switches_file(self.tmp.name, voice=True,
                            duplex_listening=True)
        spoken = "The garden needs watering before the sun gets too strong today"
        session = voicemod.DuplexSession(
            speaker_fn=lambda _t: True,
            capture_fn=lambda: b"\x00" * 8000,
            transcribe_fn=lambda _pcm: (spoken, ""),
            headphones=False)
        loop = voicemod.VoiceLoop(
            listen_fn=lambda _t: (True, "first question", ""),
            reply_fn=lambda _text: spoken,
            switches_path=sw, duplex=True, duplex_session=session)
        summary = loop.run(max_turns=1)
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(summary["heard"], ["first question"])


class TtsRefusalTestCase(unittest.TestCase):
    @unittest.skipUnless(
        os.name != "nt" and voicemod.tts_engine_name() == "none",
        "a speech engine is present here — refusal cannot be shown")
    def test_no_engine_refuses_plainly(self):
        self.assertEqual(voicemod.tts_engine_name(), "none")
        reason = voicemod.tts_status()
        self.assertIn("No speech engine", reason)
        self.assertIn("pyttsx3", reason)
        self.assertIn("Piper", reason)

    @unittest.skipUnless(
        os.name != "nt" and voicemod.tts_engine_name() == "none",
        "a speech engine is present here — refusal cannot be shown")
    def test_speaker_without_engine_fails_plainly(self):
        speaker = voicemod.Speaker()
        self.assertFalse(speaker.speak_all("Hello there."))
        self.assertIn("no voice engine", speaker.last_error)

    def test_split_sentences(self):
        self.assertEqual(voicemod.split_sentences(
            "Hello there. How are you? Fine!"),
            ["Hello there.", "How are you?", "Fine!"])
        self.assertEqual(voicemod.split_sentences(""), [])
        self.assertEqual(voicemod.split_sentences("one sentence"),
                         ["one sentence"])


@unittest.skipUnless(_vosk_model_dir(),
                     "no Vosk model visible — set WREN_VOSK_MODEL")
class RealVoskTestCase(unittest.TestCase):
    """The REAL recogniser: generated and real audio through the
    real Vosk model. Skipped when no model folder is visible."""

    def test_silence_hears_nothing(self):
        text, reason = voicemod.transcribe_pcm(
            b"\x00" * 32000, _model_dir=_vosk_model_dir())
        self.assertEqual(text, "")
        self.assertEqual(reason, "")

    def test_pure_tone_hears_no_words(self):
        text, reason = voicemod.transcribe_pcm(
            _sine_pcm(freq=440.0, seconds=1.0),
            _model_dir=_vosk_model_dir())
        self.assertEqual(text, "")
        self.assertEqual(reason, "")

    def test_transcribe_wav_bytes_round_trip(self):
        wav = _wav_bytes(b"\x00" * 32000, rate=16000)
        ok, text, reason = voicemod.transcribe_wav_bytes(
            wav, _model_dir=_vosk_model_dir())
        self.assertTrue(ok, reason)
        self.assertEqual(text, "")

    def test_listen_once_with_injected_silence_stream(self):
        ok, text, reason = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000, b"\x00" * 8000],
            _model_dir=_vosk_model_dir())
        self.assertFalse(ok)
        self.assertEqual(text, "")
        self.assertEqual(reason, "")


@unittest.skipUnless(
    os.environ.get("WREN_VOICE_FIXTURE_DIR") and _vosk_model_dir(),
    "no speech fixtures visible — set WREN_VOICE_FIXTURE_DIR and "
    "WREN_VOSK_MODEL")
class RealSpeechFixtureTestCase(unittest.TestCase):
    """Real spoken WAVs through the real recogniser."""

    def test_fixtures_transcribe_to_real_sentences(self):
        fixture_dir = Path(os.environ["WREN_VOICE_FIXTURE_DIR"])
        heard = {}
        for i in range(6):
            wav = (fixture_dir / f"test_{i}.wav").read_bytes()
            ok, text, reason = voicemod.transcribe_wav_bytes(
                wav, _model_dir=_vosk_model_dir())
            self.assertTrue(ok, reason)
            self.assertTrue(text, f"fixture {i} heard nothing")
            heard[i] = text
        self.assertIn("weather", heard[0])
        self.assertIn("book", heard[5])


@unittest.skipUnless(
    voicemod._piper_available() and _vosk_model_dir(),
    "no Piper voice model + Vosk model visible")
class PiperRoundTripTestCase(unittest.TestCase):
    """Piper speaks a known sentence, Vosk hears it back — the
    full TTS -> audio -> STT path, live, with no microphone."""

    def test_piper_speech_is_heard_by_vosk(self):
        voice = voicemod._load_piper_voice(voicemod.piper_voice_path())
        pcm = b""
        rate = None
        for chunk in voice.synthesize("Hello, this is a test of the voice."):
            pcm += chunk.audio_int16_bytes
            rate = chunk.sample_rate
        self.assertTrue(pcm)
        self.assertEqual(rate, 22050)
        pcm16k = voicemod.resample_pcm(pcm, rate, 16000)
        text, reason = voicemod.transcribe_pcm(
            pcm16k, _model_dir=_vosk_model_dir())
        self.assertEqual(reason, "")
        self.assertIn("hello", text)
        self.assertIn("test", text)

    def test_speaker_plays_piper_audio_through_injected_player(self):
        played = []

        def play_fn(pcm, rate):
            played.append((len(pcm), rate))
            return True

        speaker = voicemod.Speaker()
        speaker._play_fn = play_fn
        self.assertTrue(speaker.speak_all("Hello, this is a test."))
        self.assertTrue(played)
        self.assertTrue(all(n > 0 for n, _r in played))
        self.assertTrue(all(r == 22050 for _n, r in played))

    def test_speaker_stop_ends_piper_playback(self):
        speaker = voicemod.Speaker()

        def play_fn(_pcm, _rate):
            speaker.stop()
            return True

        speaker._play_fn = play_fn
        self.assertFalse(speaker.speak_all(
            "First sentence. Second sentence."))
        self.assertEqual(speaker.last_error, "")


def _run_cli(cwd, *args, env=None):
    # The temp copy has no models/ and no voices/, so the CLI tests
    # must not inherit a real model path from the outer environment
    # — otherwise a test meant to prove "model missing" would find
    # the developer's model instead.
    full_env = dict(os.environ)
    full_env.pop("WREN_VOSK_MODEL", None)
    full_env.pop("WREN_PIPER_VOICE", None)
    if env:
        full_env.update(env)
    r = subprocess.run(
        [sys.executable, "main.py", *args], cwd=str(cwd),
        capture_output=True, text=True, timeout=120, env=full_env)
    return r.returncode, r.stdout + r.stderr


class VoiceCliTestCase(unittest.TestCase):
    """The real CLI against a temp copy — the real self/ files
    are never touched."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "helper"
        shutil.copytree(SOURCE, self.root, ignore=IGNORE)

    def tearDown(self):
        self.tmp.cleanup()

    def _switches(self):
        return json.loads(
            (self.root / "self" / "switches.json").read_text())

    def test_status_reports_voice_off_and_engine(self):
        rc, out = _run_cli(self.root, "voice", "status")
        self.assertEqual(rc, 0, out)
        self.assertIn("Voice: OFF", out)
        self.assertIn("speech engine", out)
        self.assertIn("Headphones recommended", out)

    def test_status_command_shows_voice_switches(self):
        rc, out = _run_cli(self.root, "status")
        self.assertEqual(rc, 0, out)
        self.assertIn("voice=False", out)
        self.assertIn("duplex_listening=False", out)

    def test_voice_on_off_round_trip(self):
        rc, out = _run_cli(self.root, "voice", "on")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self._switches()["voice"])
        rc, out = _run_cli(self.root, "voice", "off")
        self.assertEqual(rc, 0, out)
        self.assertFalse(self._switches()["voice"])

    def test_duplex_on_off_round_trip(self):
        rc, out = _run_cli(self.root, "voice", "duplex-on")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self._switches()["duplex_listening"])
        rc, out = _run_cli(self.root, "voice", "duplex-off")
        self.assertEqual(rc, 0, out)
        self.assertFalse(self._switches()["duplex_listening"])

    def test_voice_on_blocked_by_master_off(self):
        switches = self._switches()
        switches["master"] = False
        (self.root / "self" / "switches.json").write_text(
            json.dumps(switches, indent=2))
        rc, out = _run_cli(self.root, "voice", "on")
        self.assertEqual(rc, 1, out)
        self.assertIn("Master", out)
        self.assertFalse(self._switches()["voice"])

    def test_listen_refuses_when_voice_off(self):
        rc, out = _run_cli(self.root, "voice", "listen")
        self.assertEqual(rc, 1, out)
        self.assertIn("Voice is OFF", out)

    def test_listen_refuses_without_vosk_model(self):
        _run_cli(self.root, "voice", "on")
        # The temp copy excludes models/, so no Vosk model is there.
        rc, out = _run_cli(self.root, "voice", "listen")
        self.assertEqual(rc, 1, out)
        self.assertIn("Vosk model is missing", out)


if __name__ == "__main__":
    unittest.main()
