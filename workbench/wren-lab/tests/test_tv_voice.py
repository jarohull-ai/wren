"""TV / movie / game voice separation in Wren.

Bunny (Nov 13 ~06:05): Wren must talk with her while she watches
TV, watches a film, or plays a video game — telling her voice
apart from the TV / film / game sound — and tell which microphone
her voice is coming through (a headset mic, the PC's built-in
mic, or another mic).

Stdlib unittest only. No sherpa-onnx, no mic, no real TV, no real
voices here: the echo canceller runs on synthetic tones, the
embeddings are fake vectors, the devices are fake sounddevice
objects, and the live proof with her + her TV and games at real
volume is still the gate — exactly as the module docstring says.
"""

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import tv_voice as tvmod  # noqa: E402
from tools import voice as voicemod  # noqa: E402
from tools.voice_embedding import EmbeddingVoiceSeparator  # noqa: E402

TREE = Path(__file__).resolve().parent.parent
RATE = 16000


def _sine(freq, secs=2.0, amp=0.5):
    return [amp * math.sin(2 * math.pi * freq * i / RATE)
            for i in range(int(RATE * secs))]


def _rms(x):
    return math.sqrt(sum(v * v for v in x) / len(x)) if x else 0.0


def _corr(a, b):
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    num = sum(x * y for x, y in zip(a, b))
    den = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return num / den if den else 0.0


def _goertzel(x, freq):
    """Amplitude of one frequency component in x (no numpy)."""
    n = len(x)
    k = int(round(freq * n / RATE))
    w = 2 * math.pi * k / n
    c = 2 * math.cos(w)
    s1 = s2 = 0.0
    for v in x:
        s0 = v + c * s1 - s2
        s2, s1 = s1, s0
    power = s1 * s1 + s2 * s2 - c * s1 * s2
    return 2 * math.sqrt(max(power, 0.0)) / n


def _echo(ref, delay=32, gain=0.7):
    """Reference delayed and scaled, as the microphone would hear it."""
    if delay <= 0:
        return [gain * v for v in ref]
    return [0.0] * delay + [gain * v for v in ref[:-delay]]


def _switches_file(tmp, voice=True, session=True, master=True):
    path = Path(tmp) / "switches.json"
    path.write_text(json.dumps({
        "master": master,
        "voice": voice, "voice_session": session,
    }), encoding="utf-8")
    return str(path)


def _norm(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


E_A = _norm([1.0, 0.0, 0.0])
E_B = _norm([0.0, 1.0, 0.0])


def _fake_sd(devices, default_index=0):
    """A sounddevice stand-in: query_devices() + default.device."""
    return SimpleNamespace(
        query_devices=lambda: list(devices),
        default=SimpleNamespace(device=(default_index, -1)))


class TestEchoCancellation(unittest.TestCase):
    def test_tv_only_echo_is_removed(self):
        ref = _sine(880, 2.0, 0.6)
        mic = _echo(ref, delay=32)
        canceller = tvmod.EchoCanceller()
        out, stats = canceller.process(mic, ref)
        half = len(out) // 2
        self.assertLess(_rms(out[half:]) / _rms(mic[half:]), 0.05)
        self.assertGreater(stats["reduction_db"], 20.0)
        self.assertTrue(stats["adapted"])

    def test_mixed_voice_survives_and_echo_goes(self):
        voice = _sine(440, 2.0, 0.5)
        ref = _sine(880, 2.0, 0.6)
        mic = [v + e for v, e in zip(voice, _echo(ref, delay=32))]
        canceller = tvmod.EchoCanceller()
        out, _stats = canceller.process(mic, ref)
        half = len(out) // 2
        # Her voice is still her voice afterwards.
        self.assertGreater(_corr(out[half:], voice[half:]), 0.8)
        self.assertLess(abs(_rms(out[half:]) - _rms(voice[half:]))
                        / _rms(voice[half:]), 0.3)
        # The TV's 880 Hz tone is (nearly) gone.
        self.assertLess(_goertzel(out[half:], 880)
                        / _goertzel(mic[half:], 880), 0.2)

    def test_delay_within_the_filter_is_learned(self):
        ref = _sine(880, 2.0, 0.6)
        mic = _echo(ref, delay=128)
        canceller = tvmod.EchoCanceller()
        out, _stats = canceller.process(mic, ref)
        half = len(out) // 2
        self.assertLess(_rms(out[half:]) / _rms(mic[half:]), 0.05)

    def test_delay_beyond_the_filter_is_not_pretended_away(self):
        # A 400-sample echo path does not fit in a 256-tap filter:
        # the residual stays loud, and the stats say so plainly.
        # White noise is the honest signal here: a pure tone
        # delayed by any amount is still the same tone with a
        # different phase, so a tone test would "pass" a delay
        # the filter cannot really reach. Noise cannot be faked.
        import random
        rng = random.Random(7)
        ref = [(rng.random() * 2 - 1) * 0.5 for _ in range(2 * RATE)]
        mic = _echo(ref, delay=400)
        canceller = tvmod.EchoCanceller()
        out, stats = canceller.process(mic, ref)
        half = len(out) // 2
        self.assertGreater(_rms(out[half:]) / _rms(mic[half:]), 0.5)
        self.assertLess(stats["reduction_db"], 6.0)

    def test_broadband_echo_inside_the_filter_is_removed(self):
        # The same white noise with a 32-sample path IS inside the
        # filter and is cancelled.
        import random
        rng = random.Random(7)
        ref = [(rng.random() * 2 - 1) * 0.5 for _ in range(2 * RATE)]
        mic = _echo(ref, delay=32)
        canceller = tvmod.EchoCanceller()
        out, stats = canceller.process(mic, ref)
        half = len(out) // 2
        self.assertLess(_rms(out[half:]) / _rms(mic[half:]), 0.05)
        self.assertGreater(stats["reduction_db"], 10.0)

    def test_no_reference_falls_back_plainly(self):
        voice = _sine(440, 2.0, 0.5)
        cleaned, report = tvmod.cancel_tv(voice, None)
        self.assertEqual(report["mode"], "embedding-only")
        self.assertIn("No reference", report["reason"])
        self.assertEqual(cleaned, voice)
        cleaned, report = tvmod.cancel_tv(voice, [])
        self.assertEqual(report["mode"], "embedding-only")

    def test_mismatched_lengths_truncate_with_a_note(self):
        ref = _sine(880, 2.0, 0.6)
        mic = _echo(ref, delay=32)[:RATE]  # 1 s of mic, 2 s of ref
        canceller = tvmod.EchoCanceller()
        out, stats = canceller.process(mic, ref)
        self.assertEqual(len(out), RATE)
        self.assertIn("different lengths", stats.get("note", ""))

    def test_empty_mic_is_an_error_not_a_crash(self):
        canceller = tvmod.EchoCanceller()
        out, stats = canceller.process([], _sine(880, 1.0))
        self.assertEqual(out, [])
        self.assertIn("error", stats)

    def test_reset_forgets_what_was_learned(self):
        ref = _sine(880, 2.0, 0.6)
        mic = _echo(ref, delay=32)
        canceller = tvmod.EchoCanceller()
        canceller.process(mic, ref)
        self.assertTrue(canceller.adapted)
        canceller.reset()
        self.assertFalse(canceller.adapted)
        self.assertEqual(canceller.samples_seen, 0)


class TestGating(unittest.TestCase):
    def test_refused_when_master_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp, master=False)
            st = tvmod.tv_status(path)
            self.assertEqual(st["mode"], "refused")
            self.assertIn("Master", st["reason"])

    def test_refused_when_voice_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp, voice=False)
            st = tvmod.tv_status(path)
            self.assertEqual(st["mode"], "refused")
            self.assertIn("Voice is OFF", st["reason"])

    def test_refused_when_separation_switch_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp, session=False)
            st = tvmod.tv_status(path)
            self.assertEqual(st["mode"], "refused")
            self.assertIn("separation", st["reason"].lower())

    def test_refused_without_sherpa_names_it(self):
        # The sandbox has no sherpa-onnx: the refusal names it.
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp)
            st = tvmod.tv_status(path)
            self.assertEqual(st["mode"], "refused")
            self.assertIn("sherpa-onnx", st["reason"])

    def test_cancelled_when_reference_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp)
            st = tvmod.tv_status(
                path,
                ref_check=lambda: (True, "Speakers (Realtek)"),
                sep_check=lambda p: "")
            self.assertEqual(st["mode"], "cancelled")
            self.assertEqual(st["reference"], "Speakers (Realtek)")
            self.assertTrue(st["separation_ready"])

    def test_embedding_only_when_no_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp)
            st = tvmod.tv_status(
                path,
                ref_check=lambda: (False, "no loopback tap"),
                sep_check=lambda p: "")
            self.assertEqual(st["mode"], "embedding-only")
            self.assertIn("No reference", st["reason"])
            self.assertTrue(st["separation_ready"])

    def test_reference_check_failure_is_plain(self):
        ok, reason = tvmod.reference_available(
            ref_check=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertFalse(ok)
        self.assertIn("reference check failed", reason)


class TestSeparationOnCleanedSignal(unittest.TestCase):
    def _session_with_owner(self):
        sep = EmbeddingVoiceSeparator()
        sep.start()
        sep.label_samples(_sine(440, 2.0), RATE, lambda s, r: E_A)
        sep.mark_owner("Guest Voice 1")
        return sep

    def test_owner_voice_is_flagged(self):
        sep = self._session_with_owner()
        label, is_owner, _detail = tvmod.separate_turn(
            _sine(440, 2.0), sep, lambda s, r: E_A)
        self.assertEqual(label, "Guest Voice 1")
        self.assertTrue(is_owner)

    def test_guest_voice_is_not_the_owner(self):
        sep = self._session_with_owner()
        label, is_owner, _detail = tvmod.separate_turn(
            _sine(440, 2.0), sep, lambda s, r: E_B)
        self.assertEqual(label, "Guest Voice 2")
        self.assertFalse(is_owner)

    def test_no_session_is_uncertain(self):
        label, is_owner, detail = tvmod.separate_turn(
            _sine(440, 2.0), None, lambda s, r: E_A)
        self.assertEqual(label, "uncertain")
        self.assertFalse(is_owner)
        self.assertIn("no voice session", detail["reason"])

    def test_no_audio_is_uncertain(self):
        sep = self._session_with_owner()
        label, is_owner, _detail = tvmod.separate_turn(
            None, sep, lambda s, r: E_A)
        self.assertEqual(label, "uncertain")
        self.assertFalse(is_owner)


class TestInputDevices(unittest.TestCase):
    DEVICES = [
        {"name": "USB Headset Microphone", "max_input_channels": 1},
        {"name": "Internal Microphone Array", "max_input_channels": 2},
        {"name": "Yeti Stereo Microphone", "max_input_channels": 2},
        {"name": "Speakers (Realtek)", "max_input_channels": 0},
        {"name": "", "max_input_channels": 1},
    ]

    def test_devices_are_listed_and_classified(self):
        devices, reason = tvmod.list_input_devices(
            _fake_sd(self.DEVICES, default_index=1))
        self.assertEqual(reason, "")
        self.assertEqual(len(devices), 4)  # the output-only one is skipped
        kinds = {d["name"]: d["kind"] for d in devices}
        self.assertEqual(kinds["USB Headset Microphone"], "headset")
        self.assertEqual(kinds["Internal Microphone Array"], "built-in")
        self.assertEqual(kinds["Yeti Stereo Microphone"], "other")
        self.assertEqual(kinds[""], "unknown")
        defaults = [d for d in devices if d["default"]]
        self.assertEqual(len(defaults), 1)
        self.assertEqual(defaults[0]["name"], "Internal Microphone Array")

    def test_default_device_is_found(self):
        devices, _ = tvmod.list_input_devices(
            _fake_sd(self.DEVICES, default_index=0))
        self.assertEqual(tvmod.default_input_device(devices)["name"],
                         "USB Headset Microphone")
        self.assertIsNone(tvmod.default_input_device([]))

    def test_no_devices_is_plain_not_a_crash(self):
        devices, reason = tvmod.list_input_devices(_fake_sd([]))
        self.assertEqual(devices, [])
        self.assertIn("No microphone", reason)

    def test_broken_enumeration_is_plain(self):
        class _Broken:
            def query_devices(self):
                raise RuntimeError("no backend")

            default = SimpleNamespace(device=(0, -1))

        devices, reason = tvmod.list_input_devices(_Broken())
        self.assertEqual(devices, [])
        self.assertIn("could not list microphones", reason.lower())

    def test_describe_names_each_kind_plainly(self):
        self.assertEqual(
            tvmod.describe_input_device(
                {"name": "USB Headset", "kind": "headset"}),
            "headset microphone (USB Headset)")
        self.assertEqual(
            tvmod.describe_input_device(
                {"name": "Internal Microphone Array", "kind": "built-in"}),
            "the PC's built-in microphone (Internal Microphone Array)")
        self.assertEqual(
            tvmod.describe_input_device(
                {"name": "Yeti Stereo Microphone", "kind": "other"}),
            "another microphone (Yeti Stereo Microphone)")
        self.assertEqual(
            tvmod.describe_input_device({"name": "", "kind": "unknown"}),
            "a microphone I could not name")
        self.assertIn("could not tell which one",
                      tvmod.describe_input_device(None))

    def test_tag_turn_never_guesses(self):
        self.assertIn("could not tell which one", tvmod.tag_turn(None))
        self.assertIn("headset", tvmod.tag_turn(
            {"name": "USB Headset", "kind": "headset"}))

    def test_describe_turn_lines(self):
        line = tvmod.describe_turn(
            "Guest Voice 1", True, "headset microphone (USB Headset)",
            "cancelled")
        self.assertIn("Owner (this session)", line)
        self.assertIn("headset microphone", line)
        self.assertIn("TV sound cancelled", line)
        line = tvmod.describe_turn(
            "Guest Voice 2", False, "the PC's built-in microphone",
            "embedding-only")
        self.assertIn("Guest Voice 2", line)
        self.assertIn("no TV reference", line)
        line = tvmod.describe_turn(
            "uncertain", False, "another microphone (Yeti)", "cancelled")
        self.assertIn("could not place", line)


if __name__ == "__main__":
    unittest.main()
