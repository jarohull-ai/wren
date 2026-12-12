"""Voice separation in Wren — ported from Neuro Sentin PC, 2026-11-09.

Bunny: "put it in the ones that it can go in" (2026-11-09 ~17:49).
The separator is the PC's voice_embedding.py (sherpa-onnx + TitaNet
embeddings, Guest Voice 1/2/3, session-only) — the PC's
voice_session.py prototype (pitch/spectral route) is deliberately
NOT ported: its own docstring says it merges plausible real voices.

Stdlib unittest only. No sherpa-onnx, no mic, no real voices here:
the backend is a fake embed_fn, the audio is synthetic PCM, and the
live multi-speaker proof on a real PC with real people is still the
gate — exactly as on the PC.
"""

import io
import json
import math
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import voice as voicemod  # noqa: E402
from tools.voice_embedding import (EmbeddingVoiceSeparator,  # noqa: E402
                                   default_model_paths, wav_to_samples)

TREE = Path(__file__).resolve().parent.parent


def _norm(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


E_A = _norm([1.0, 0.0, 0.0])
E_B = _norm([0.0, 1.0, 0.0])
E_MID = _norm([1.0, 1.0, 0.0])  # cos 0.707 to both anchors
E_AMBIG = _norm([0.4, math.sqrt(1 - 0.16), 0.0])  # cos 0.4 to E_A


def _pcm(seconds=2.0, rate=16000, amplitude=12000):
    n = int(rate * seconds)
    out = bytearray()
    for i in range(n):
        v = int(amplitude * math.sin(2 * math.pi * 440.0 * i / rate))
        out += struct.pack("<h", v)
    return bytes(out)


def _wav_bytes(pcm, rate=16000, channels=1):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class _StubRecognizer:
    """A recogniser standing in for Vosk: canned final text."""

    def __init__(self, final_text="", accept_on=0):
        self.final_text = final_text
        self.accept_on = accept_on
        self.calls = 0

    def AcceptWaveform(self, _chunk):
        self.calls += 1
        return self.calls > self.accept_on

    def Result(self):
        return json.dumps({"text": self.final_text})

    def PartialResult(self):
        return json.dumps({"partial": ""})

    def FinalResult(self):
        return json.dumps({"text": self.final_text})


def _switches_file(tmpdir, session_on):
    path = Path(tmpdir) / "switches.json"
    path.write_text(json.dumps({"voice": True,
                                "voice_session": session_on}),
                    encoding="utf-8")
    return str(path)


class TestSeparator(unittest.TestCase):
    def _sep(self):
        sep = EmbeddingVoiceSeparator()
        sep.start()
        return sep

    def test_first_segment_becomes_guest_voice_1(self):
        sep = self._sep()
        label, detail = sep.label_embedding(E_A, 2.0)
        self.assertEqual(label, "Guest Voice 1")
        self.assertEqual(sep.labels(), ["Guest Voice 1"])

    def test_same_voice_assigns_to_its_anchor(self):
        sep = self._sep()
        sep.label_embedding(E_A, 2.0)
        label, _d = sep.label_embedding(E_A, 2.0)
        self.assertEqual(label, "Guest Voice 1")
        self.assertEqual(len(sep.labels()), 1)

    def test_far_voice_becomes_guest_voice_2(self):
        sep = self._sep()
        sep.label_embedding(E_A, 2.0)
        label, detail = sep.label_embedding(E_B, 2.0)
        self.assertEqual(label, "Guest Voice 2")
        self.assertEqual(detail["reason"],
                         "new voice (far from every voice so far)")

    def test_short_segment_is_uncertain(self):
        sep = self._sep()
        label, detail = sep.label_embedding(E_A, 0.5)
        self.assertEqual(label, "uncertain")
        self.assertIn("short", detail["reason"])
        self.assertEqual(sep.labels(), [])

    def test_inactive_is_uncertain(self):
        sep = EmbeddingVoiceSeparator()
        label, detail = sep.label_embedding(E_A, 2.0)
        self.assertEqual(label, "uncertain")
        self.assertEqual(detail["reason"], "no voice session active")

    def test_overlap_guard_is_uncertain(self):
        sep = self._sep()
        sep.label_embedding(E_A, 2.0)
        sep.label_embedding(E_B, 2.0)
        label, detail = sep.label_embedding(E_MID, 2.0)
        self.assertEqual(label, "uncertain")
        self.assertIn("overlap guard", detail["reason"])
        self.assertEqual(len(sep.labels()), 2)

    def test_pending_candidate_confirmed_by_a_second_segment(self):
        sep = self._sep()
        sep.label_embedding(E_A, 2.0)
        label, _d = sep.label_embedding(E_AMBIG, 2.0)
        self.assertEqual(label, "uncertain")  # held, not labelled
        self.assertEqual(len(sep.labels()), 1)
        label, detail = sep.label_embedding(E_AMBIG, 2.0)
        self.assertEqual(label, "Guest Voice 2")
        self.assertIn("two mutually-close ambiguous segments",
                      detail["reason"])

    def test_end_session_clears_and_restarts_at_voice_1(self):
        sep = self._sep()
        sep.label_embedding(E_A, 2.0)
        sep.label_embedding(E_B, 2.0)
        self.assertEqual(sep.end_session(), 2)
        self.assertEqual(sep.labels(), [])
        sep.start()
        label, _d = sep.label_embedding(E_B, 2.0)
        self.assertEqual(label, "Guest Voice 1")

    def test_mark_owner_only_for_a_real_label(self):
        sep = self._sep()
        sep.label_embedding(E_A, 2.0)
        self.assertFalse(sep.mark_owner("uncertain"))
        self.assertFalse(sep.mark_owner("Guest Voice 9"))
        self.assertTrue(sep.mark_owner("Guest Voice 1"))
        self.assertIn("Owner (this session)",
                      sep.display_label("Guest Voice 1"))
        sep.end_session()
        self.assertIsNone(sep.owner_label)

    def test_label_samples_refuses_wrong_rate_without_calling_backend(self):
        sep = self._sep()
        called = []
        fn = lambda s, r: called.append((s, r)) or E_A
        label, detail = sep.label_samples([0.1] * 32000, 8000, fn)
        self.assertEqual(label, "uncertain")
        self.assertIn("16000", detail["reason"])
        self.assertEqual(called, [])

    def test_label_samples_short_never_calls_backend(self):
        sep = self._sep()
        called = []
        fn = lambda s, r: called.append((s, r)) or E_A
        label, detail = sep.label_samples([0.1] * 8000, 16000, fn)
        self.assertEqual(label, "uncertain")
        self.assertEqual(called, [])

    def test_label_samples_labels_through_the_backend(self):
        sep = self._sep()
        fn = lambda s, r: E_A
        label, _d = sep.label_samples([0.1] * 32000, 16000, fn)
        self.assertEqual(label, "Guest Voice 1")


class TestWavDecoding(unittest.TestCase):
    def test_valid_wav_decodes(self):
        rate, samples, reason = wav_to_samples(_wav_bytes(_pcm(1.0)))
        self.assertEqual(rate, 16000)
        self.assertEqual(len(samples), 16000)
        self.assertEqual(reason, "")

    def test_garbage_is_not_guessed(self):
        rate, samples, reason = wav_to_samples(b"not a wav at all")
        self.assertIsNone(rate)
        self.assertIsNone(samples)
        self.assertIn("unreadable", reason)


class TestListenWithAudio(unittest.TestCase):
    def test_phrase_audio_round_trips(self):
        pcm = _pcm(1.0)
        rec = _StubRecognizer(final_text="hello there", accept_on=0)
        ok, text, reason, wav = voicemod.listen_once_with_audio(
            timeout=5.0, _stream=[pcm], _recognizer=rec)
        self.assertTrue(ok)
        self.assertEqual(text, "hello there")
        self.assertEqual(reason, "")
        rate, samples, wreason = wav_to_samples(wav)
        self.assertEqual(rate, 16000)
        self.assertEqual(len(samples), 16000)
        self.assertEqual(wreason, "")

    def test_silence_has_no_audio(self):
        rec = _StubRecognizer(final_text="", accept_on=99)
        ok, text, reason, wav = voicemod.listen_once_with_audio(
            timeout=5.0, _stream=[b"\x00" * 8000, b"\x00" * 8000],
            _recognizer=rec)
        self.assertFalse(ok)
        self.assertIsNone(wav)

    def test_listen_once_contract_unchanged(self):
        rec = _StubRecognizer(final_text="hello there", accept_on=0)
        out = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000], _recognizer=rec)
        self.assertEqual(len(out), 3)
        self.assertEqual(out, (True, "hello there", ""))


class TestSessionWiring(unittest.TestCase):
    def test_switch_defaults_off_and_flips(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp, False)
            self.assertFalse(voicemod.voice_session_enabled(path))
            voicemod.set_voice_session(True, path)
            self.assertTrue(voicemod.voice_session_enabled(path))
            voicemod.set_voice_session(False, path)
            self.assertFalse(voicemod.voice_session_enabled(path))

    def test_start_refuses_plainly_when_switched_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp, False)
            sep, fn, reason = voicemod.start_voice_session(path)
            self.assertIsNone(sep)
            self.assertIn("voice session-on", reason)

    def test_start_refuses_plainly_without_sherpa(self):
        # The sandbox has no sherpa-onnx: the refusal names it.
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp, True)
            sep, fn, reason = voicemod.start_voice_session(path)
            self.assertIsNone(sep)
            self.assertIn("sherpa-onnx", reason)

    def test_model_path_defaults_to_the_tree_models_dir(self):
        first = default_model_paths()[0]
        self.assertEqual(first, TREE / "models" / "nemo_en_titanet_small.onnx")

    def test_label_heard_phrase_never_labels_without_a_session(self):
        label, detail = voicemod.label_heard_phrase(
            None, None, _wav_bytes(_pcm(2.0)))
        self.assertEqual(label, "uncertain")
        label, detail = voicemod.label_heard_phrase(
            EmbeddingVoiceSeparator(), lambda s, r: E_A, None)
        self.assertEqual(label, "uncertain")

    def test_label_heard_phrase_labels_with_a_fake_backend(self):
        sep = EmbeddingVoiceSeparator()
        sep.start()
        label, detail = voicemod.label_heard_phrase(
            sep, lambda s, r: E_A, _wav_bytes(_pcm(2.0)))
        self.assertEqual(label, "Guest Voice 1")
        label, detail = voicemod.label_heard_phrase(
            sep, lambda s, r: E_B, _wav_bytes(_pcm(2.0)))
        self.assertEqual(label, "Guest Voice 2")


if __name__ == "__main__":
    unittest.main()
