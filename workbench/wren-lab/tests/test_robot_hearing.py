"""Tests for tools/robot_hearing.py — robot-like hearing.

Mocked only: the sandbox has no microphones, no room, no mic
array, no TV. Signals are synthetic (tones and bursts), the
sounddevice module is faked, and the embedding backend is a fake
that tells two tones apart the way the real separator tells two
voices apart. Nothing here proves live hearing — that needs her
T430 with real mics and real people.
"""

import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import robot_hearing as rhmod
from tools import tv_voice as tvmod

SAMPLE_RATE = 16000


def _sine(freq, seconds, amp=0.5):
    n = int(seconds * SAMPLE_RATE)
    return [amp * math.sin(2.0 * math.pi * freq * i / SAMPLE_RATE)
            for i in range(n)]


def _bursts(freq, seconds, amp=0.5):
    """A tone gated 0.4 s on / 0.1 s off — a bursty stand-in for
    speech, so the noise floor can learn the gaps between bursts
    the way it learns the gaps between words."""
    out = []
    n = int(seconds * SAMPLE_RATE)
    for i in range(n):
        t = i / SAMPLE_RATE
        on = (t % 0.5) < 0.4
        out.append(amp * math.sin(2.0 * math.pi * freq * i / SAMPLE_RATE)
                   if on else 0.0)
    return out


def _echo(ref, delay=32, gain=0.7):
    """Reference delayed and scaled, as the microphone would hear it."""
    if delay <= 0:
        return [gain * v for v in ref]
    return [0.0] * delay + [gain * v for v in ref[:-delay]]


def _rms(v):
    if not v:
        return 0.0
    return math.sqrt(sum(x * x for x in v) / len(v))


def _goertzel(samples, freq):
    n = len(samples)
    if n == 0:
        return 0.0
    k = int(round(freq * n / SAMPLE_RATE))
    if k <= 0 or k >= n:
        return 0.0
    c = 2.0 * math.cos(2.0 * math.pi * k / n)
    s0 = s1 = s2 = 0.0
    for x in samples:
        s0 = x + c * s1 - s2
        s2, s1 = s1, s0
    power = s1 * s1 + s2 * s2 - c * s1 * s2
    return 2.0 * math.sqrt(max(power, 0.0)) / n


def _cosine(a, b):
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def _norm(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


E_A = _norm([1.0, 0.0, 0.0])
E_B = _norm([0.0, 1.0, 0.0])


def _fake_embed(samples):
    """Two tones, two voices: 440 Hz is one voice, 660 Hz another."""
    if _goertzel(samples, 660) > _goertzel(samples, 440):
        return list(E_B)
    return list(E_A)


class _FakeSeparator:
    """Stands in for EmbeddingVoiceSeparator: same interface
    (start / end_session / mark_owner / label_samples /
    owner_label), same duration rules (under 1 s never labelled,
    under 2 s never a new voice), same cosine matching."""

    def __init__(self):
        self._anchors = []
        self._owner = None
        self.started = False

    def start(self):
        # Like the real separator: (re)starting clears the labels.
        self._anchors = []
        self._owner = None
        self.started = True
        return True

    def end_session(self):
        n = len(self._anchors)
        self._anchors = []
        self._owner = None
        self.started = False
        return n

    @property
    def owner_label(self):
        return self._owner

    def mark_owner(self, label):
        if any(l == label for l, _ in self._anchors):
            self._owner = label
            return True
        return False

    def label_samples(self, samples, sr, embed_fn):
        if not self.started:
            return "uncertain", {"reason": "no voice session active"}
        dur = len(samples) / sr
        if dur < 1.0:
            return "uncertain", {"reason": "short (under 1 s)"}
        vec = embed_fn(samples)
        if vec is None:
            return "uncertain", {"reason": "no embedding (backend failed)"}
        best, best_cos = None, -1.0
        for label, anchor in self._anchors:
            c = _cosine(vec, anchor)
            if c > best_cos:
                best, best_cos = label, c
        if best is not None and best_cos >= 0.50:
            return best, {"reason": "matched", "cosine": best_cos,
                          "margin": 0.0}
        if dur < 2.0:
            return "uncertain", {"reason": "short for a new voice (under 2 s)"}
        label = "Guest Voice %d" % (len(self._anchors) + 1)
        self._anchors.append((label, vec))
        return label, {"reason": "first voice in session", "cosine": 1.0,
                       "margin": 0.0}


def _fake_sd(devices, default_index=0):
    return SimpleNamespace(
        query_devices=lambda: list(devices),
        default=SimpleNamespace(device=(default_index, -1)))


def _devices():
    return [
        {"index": 0, "name": "Headset Microphone", "kind": "headset",
         "default": False, "max_input_channels": 1},
        {"index": 1, "name": "Internal Microphone Array", "kind": "built-in",
         "default": True, "max_input_channels": 1},
        {"index": 2, "name": "USB Microphone", "kind": "other",
         "default": False, "max_input_channels": 1},
    ]


def _switches_file(tmp, voice=True, session=True, master=True):
    path = Path(tmp) / "switches.json"
    path.write_text(json.dumps({
        "master": master,
        "voice": voice, "voice_session": session,
    }), encoding="utf-8")
    return str(path)


class TestSelectMicrophones(unittest.TestCase):
    def test_default_mic_only_when_nothing_asked(self):
        selected, notes = rhmod.select_microphones(_devices())
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["index"], 1)  # the marked default
        self.assertEqual(notes, "")

    def test_all_microphones(self):
        selected, notes = rhmod.select_microphones(_devices(), "all")
        self.assertEqual([d["index"] for d in selected], [0, 1, 2])
        self.assertEqual(notes, "")

    def test_named_microphones_in_wanted_order(self):
        selected, notes = rhmod.select_microphones(
            _devices(), ["USB Microphone", "Headset Microphone"])
        self.assertEqual([d["index"] for d in selected], [2, 0])
        self.assertEqual(notes, "")

    def test_missing_microphone_is_noted_not_crashed(self):
        selected, notes = rhmod.select_microphones(
            _devices(), ["USB Microphone", "No Such Mic"])
        self.assertEqual([d["index"] for d in selected], [2])
        self.assertIn("No Such Mic", notes)
        self.assertIn("not found", notes)

    def test_only_a_missing_microphone_is_a_plain_refusal(self):
        selected, notes = rhmod.select_microphones(
            _devices(), ["No Such Mic"])
        self.assertEqual(selected, [])
        self.assertIn("No Such Mic", notes)

    def test_no_devices_at_all(self):
        selected, notes = rhmod.select_microphones([])
        self.assertEqual(selected, [])
        self.assertIn("No microphone found", notes)

    def test_same_microphone_twice_is_selected_once(self):
        selected, _ = rhmod.select_microphones(
            _devices(), ["USB Microphone", 2])
        self.assertEqual(len(selected), 1)

    def test_bad_input_never_raises(self):
        selected, notes = rhmod.select_microphones(None, None)
        self.assertEqual(selected, [])
        self.assertIn("No microphone found", notes)


class TestDirection(unittest.TestCase):
    def test_clear_loudest_wins(self):
        idx, conf = rhmod.direction_from_levels([0.1, 0.5, 0.2])
        self.assertEqual((idx, conf), (1, "clear"))

    def test_close_levels_are_unknown(self):
        idx, conf = rhmod.direction_from_levels([0.4, 0.5])
        self.assertEqual(idx, None)
        self.assertEqual(conf, "close")

    def test_one_microphone_has_no_direction(self):
        self.assertEqual(rhmod.direction_from_levels([0.5]),
                         (None, "unknown"))

    def test_silence_has_no_direction(self):
        self.assertEqual(rhmod.direction_from_levels([0.0, 0.0]),
                         (None, "unknown"))

    def test_bad_input_never_raises(self):
        self.assertEqual(rhmod.direction_from_levels(None),
                         (None, "unknown"))
        self.assertEqual(rhmod.direction_from_levels(["loud"]),
                         (None, "unknown"))


class TestNoiseFloorVad(unittest.TestCase):
    def test_silence_is_never_speech(self):
        floor = rhmod.NoiseFloor()
        flags, segments = rhmod.vad_frames([0.0] * 32000, floor)
        self.assertEqual(sum(flags), 0)
        self.assertEqual(segments, [])

    def test_bursts_are_found_as_speech(self):
        floor = rhmod.NoiseFloor()
        flags, segments = rhmod.vad_frames(_bursts(440, 2.0, 0.5), floor)
        self.assertGreater(sum(flags), 0)
        speech_secs = sum(e - s for s, e in segments) / SAMPLE_RATE
        self.assertGreaterEqual(speech_secs, 1.0)

    def test_steady_tone_is_noise_not_speech(self):
        # A steady unchanging sound IS the floor — no words in it.
        floor = rhmod.NoiseFloor()
        flags, _ = rhmod.vad_frames(_sine(440, 2.0, 0.05), floor)
        self.assertEqual(sum(flags), 0)

    def test_gate_turns_quiet_frames_down_and_keeps_speech(self):
        floor = rhmod.NoiseFloor()
        samples = _bursts(440, 2.0, 0.5)
        gated, gated_frames = rhmod.gate_quiet_frames(samples, floor)
        self.assertGreater(gated_frames, 0)
        self.assertEqual(len(gated), len(samples))
        # A speech frame comes back untouched; a quiet frame is 0.1x.
        flags, _ = rhmod.vad_frames(samples, rhmod.NoiseFloor())
        speech_frame = next(i for i, f in enumerate(flags) if f)
        quiet_frame = next(i for i, f in enumerate(flags) if not f)
        sf = samples[speech_frame * 320:(speech_frame + 1) * 320]
        gf = gated[speech_frame * 320:(speech_frame + 1) * 320]
        self.assertEqual(sf, gf)
        qf = samples[quiet_frame * 320:(quiet_frame + 1) * 320]
        qg = gated[quiet_frame * 320:(quiet_frame + 1) * 320]
        self.assertLess(_rms(qg), 0.2 * max(_rms(qf), 1e-9) + 1e-9)

    def test_silence_gate_turns_everything_down(self):
        _gated, gated_frames = rhmod.gate_quiet_frames([0.0] * 32000)
        self.assertEqual(gated_frames, 100)  # 2 s / 20 ms

    def test_snr_is_positive_for_a_loud_frame(self):
        floor = rhmod.NoiseFloor()
        floor.update(0.01)
        self.assertGreater(floor.snr_db(0.4), 20.0)

    def test_bad_input_never_raises(self):
        self.assertEqual(rhmod.vad_frames(None), ([], []))
        self.assertEqual(rhmod.gate_quiet_frames("nope"), ([], 0))
        self.assertEqual(rhmod.vad_frames([1.0] * 10)[1], [])


class TestAddressee(unittest.TestCase):
    def test_two_clues_means_for_wren(self):
        decision, detail = rhmod.addressee_decision(
            {"direction": "person", "gaze": True})
        self.assertEqual(decision, "for Wren")
        self.assertEqual(detail["clues"], 2)

    def test_wake_word_plus_known_voice_means_for_wren(self):
        decision, _ = rhmod.addressee_decision(
            {"wake_word": True, "known_voice": True})
        self.assertEqual(decision, "for Wren")

    def test_one_clue_is_uncertain_never_acted_on(self):
        decision, detail = rhmod.addressee_decision({"gaze": True})
        self.assertEqual(decision, "uncertain")
        self.assertIn("only one clue", detail["reason"])

    def test_no_clues_is_not_for_wren(self):
        decision, detail = rhmod.addressee_decision({})
        self.assertEqual(decision, "not for Wren")
        self.assertEqual(detail["clues"], 0)

    def test_wake_word_from_the_tv_is_a_false_trigger(self):
        decision, detail = rhmod.addressee_decision(
            {"wake_word": True, "direction": "tv",
             "gaze": True, "known_voice": True})
        self.assertEqual(decision, "not for Wren")
        self.assertTrue(detail.get("tv_false_trigger"))

    def test_tv_direction_alone_is_not_for_wren(self):
        decision, _ = rhmod.addressee_decision({"direction": "tv"})
        self.assertEqual(decision, "not for Wren")

    def test_unknown_clues_do_not_count(self):
        decision, detail = rhmod.addressee_decision(
            {"wake_word": None, "gaze": None, "direction": "unknown",
             "known_voice": None})
        self.assertEqual(decision, "not for Wren")
        self.assertEqual(detail["clues"], 0)

    def test_bad_input_never_raises(self):
        # No clues at all is a real answer (0 clues, not for Wren);
        # unreadable clues are "uncertain".
        self.assertEqual(rhmod.addressee_decision(None)[0], "not for Wren")
        self.assertEqual(rhmod.addressee_decision("garbage")[0],
                         "uncertain")


class TestSession(unittest.TestCase):
    def _session(self, n_mics=2):
        sep = _FakeSeparator()
        sep.start()
        session = rhmod.RobotHearingSession(sep, _fake_embed)
        ok, reason = session.start(_devices()[:n_mics], "loopback")
        self.assertTrue(ok, reason)
        return session, sep

    def test_start_with_no_microphones_refuses(self):
        session = rhmod.RobotHearingSession(_FakeSeparator(), _fake_embed)
        ok, reason = session.start([], "")
        self.assertFalse(ok)
        self.assertIn("No microphone", reason)

    def test_two_mics_two_voices_get_two_labels(self):
        session, _sep = self._session()
        ref = _sine(880, 2.0, 0.6)
        mic0 = [v + e for v, e in zip(_bursts(440, 2.0, 0.5),
                                      _echo(ref, delay=32))]
        mic1 = [v + e for v, e in zip(_bursts(660, 2.0, 0.35),
                                      _echo(ref, delay=32))]
        report = session.hear_turn([mic0, mic1], ref)
        self.assertEqual(report["mode"], "cancelled")
        self.assertEqual(len(report["per_mic"]), 2)
        labels = [m["label"] for m in report["per_mic"]]
        self.assertEqual(sorted(labels), ["Guest Voice 1", "Guest Voice 2"])
        self.assertIn(report["label"], labels)
        # Levels are close (0.5 vs 0.35), so no direction is claimed.
        self.assertEqual(report["addressee"], "not for Wren")
        self.assertIn("Guest Voice", report["status_line"])

    def test_tv_only_turn_is_not_a_voice(self):
        session, _sep = self._session(n_mics=1)
        ref = _sine(880, 2.0, 0.6)
        mic = _echo(ref, delay=32)
        report = session.hear_turn([mic], ref)
        self.assertEqual(report["label"], "uncertain")
        self.assertEqual(report["per_mic"][0]["label"], "uncertain")
        self.assertIn("too short", report["per_mic"][0]["reason"])

    def test_embedding_only_mode_without_a_reference(self):
        session, _sep = self._session(n_mics=1)
        report = session.hear_turn([_bursts(440, 2.0, 0.5)], None)
        self.assertEqual(report["mode"], "embedding-only")
        self.assertEqual(report["label"], "Guest Voice 1")

    def test_mark_owner_then_known_voice_counts_as_a_clue(self):
        session, _sep = self._session(n_mics=1)
        ref = _sine(880, 2.0, 0.6)
        mic = [v + e for v, e in zip(_bursts(440, 2.0, 0.5),
                                     _echo(ref, delay=32))]
        first = session.hear_turn([mic], ref)
        self.assertEqual(first["label"], "Guest Voice 1")
        self.assertTrue(session.mark_owner("Guest Voice 1"))
        second = session.hear_turn([mic], ref, {"gaze": True})
        self.assertTrue(second["is_owner"])
        # Known voice + face turned toward the screen = 2 clues.
        self.assertEqual(second["addressee"], "for Wren")

    def test_direction_person_when_the_tv_mic_is_known(self):
        session, _sep = self._session(n_mics=2)
        # The TV is heard loudest on mic 1; the person is on mic 0.
        self.assertTrue(session.set_tv_microphone(1))
        mic0 = _bursts(440, 2.0, 0.5)
        mic1 = _bursts(660, 2.0, 0.2)
        report = session.hear_turn([mic0, mic1], None,
                                   {"gaze": True})
        self.assertEqual(report["mode"], "embedding-only")
        # Loudest mic (0) is not the TV mic (1): a person.
        # Person + gaze = 2 clues.
        self.assertEqual(report["addressee"], "for Wren")

    def test_direction_tv_when_the_tv_mic_is_loudest(self):
        session, _sep = self._session(n_mics=2)
        self.assertTrue(session.set_tv_microphone(0))
        mic0 = _bursts(440, 2.0, 0.5)
        mic1 = _bursts(660, 2.0, 0.2)
        report = session.hear_turn([mic0, mic1], None)
        self.assertEqual(report["addressee"], "not for Wren")

    def test_set_tv_microphone_rejects_a_bad_index(self):
        session, _sep = self._session(n_mics=2)
        self.assertFalse(session.set_tv_microphone(5))
        self.assertFalse(session.set_tv_microphone("nope"))

    def test_end_session_forgets_every_label(self):
        session, _sep = self._session()
        ref = _sine(880, 2.0, 0.6)
        mic0 = [v + e for v, e in zip(_bursts(440, 2.0, 0.5),
                                      _echo(ref, delay=32))]
        mic1 = [v + e for v, e in zip(_bursts(660, 2.0, 0.35),
                                      _echo(ref, delay=32))]
        session.hear_turn([mic0, mic1], ref)
        forgotten = session.end_session()
        self.assertEqual(forgotten, 2)
        self.assertFalse(session.active)
        # A new session starts labelling from Guest Voice 1 again.
        ok, _ = session.start(_devices()[:2], "loopback")
        self.assertTrue(ok)
        report = session.hear_turn([mic0, mic1], ref)
        self.assertEqual(sorted(m["label"] for m in report["per_mic"]),
                         ["Guest Voice 1", "Guest Voice 2"])

    def test_hear_turn_without_a_session_is_uncertain(self):
        session = rhmod.RobotHearingSession(_FakeSeparator(), _fake_embed)
        report = session.hear_turn([_bursts(440, 2.0, 0.5)], None)
        self.assertEqual(report["label"], "uncertain")
        self.assertIn("no hearing session", report["reason"])

    def test_hear_turn_with_no_audio_is_uncertain(self):
        session, _sep = self._session(n_mics=1)
        report = session.hear_turn([[]], None)
        self.assertEqual(report["label"], "uncertain")
        self.assertIn("no microphone audio", report["reason"])

    def test_no_backend_means_plain_refusal_not_a_fake_label(self):
        session = rhmod.RobotHearingSession(None, None)
        ok, _ = session.start(_devices()[:1], "")
        self.assertTrue(ok)
        report = session.hear_turn([_bursts(440, 2.0, 0.5)], None)
        self.assertEqual(report["label"], "uncertain")
        self.assertIn("sherpa-onnx", report["per_mic"][0]["reason"])

    def test_session_writes_no_files(self):
        import os as _os
        session, _sep = self._session(n_mics=1)
        ref = _sine(880, 2.0, 0.6)
        mic = [v + e for v, e in zip(_bursts(440, 2.0, 0.5),
                                     _echo(ref, delay=32))]
        cwd = _os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            _os.chdir(tmp)
            try:
                session.hear_turn([mic], ref)
                session.mark_owner("Guest Voice 1")
                session.end_session()
                self.assertEqual(_os.listdir(tmp), [])
            finally:
                _os.chdir(cwd)


class TestStatusAndGates(unittest.TestCase):
    def test_hearing_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp)
            status = rhmod.hearing_status(path, _fake_sd(_devices()),
                                           ref_check=lambda: (True, "loop"),
                                           sep_check=lambda p: "")
            self.assertNotEqual(status["mode"], "refused")
            self.assertEqual(status["listening_sign"],
                             "Listening — microphone open.")

    def test_master_off_kills_hearing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp, master=False)
            status = rhmod.hearing_status(path, _fake_sd(_devices()),
                                           ref_check=lambda: (True, "loop"),
                                           sep_check=lambda p: "")
            self.assertEqual(status["mode"], "refused")
            self.assertIn("Master", status["reason"])

    def test_voice_off_kills_hearing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp, voice=False)
            status = rhmod.hearing_status(path, _fake_sd(_devices()),
                                           ref_check=lambda: (True, "loop"),
                                           sep_check=lambda p: "")
            self.assertEqual(status["mode"], "refused")
            self.assertIn("Voice is OFF", status["reason"])

    def test_separation_switch_off_refuses_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp, session=False)
            status = rhmod.hearing_status(path, _fake_sd(_devices()),
                                           ref_check=lambda: (True, "loop"))
            self.assertEqual(status["mode"], "refused")
            self.assertIn("Voice separation is off", status["reason"])

    def test_cancelled_mode_when_reference_and_separation_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp)
            status = rhmod.hearing_status(
                path, _fake_sd(_devices()),
                ref_check=lambda: (True, "Speakers (loopback)"),
                sep_check=lambda p: "")
            self.assertEqual(status["mode"], "cancelled")
            self.assertEqual(status["reference"], "Speakers (loopback)")
            self.assertEqual(len(status["microphones"]), 3)
            self.assertTrue(status["separation_ready"])
            self.assertEqual(status["listening_sign"],
                             "Listening — microphone open.")

    def test_embedding_only_mode_when_no_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp)
            status = rhmod.hearing_status(
                path, _fake_sd(_devices()),
                ref_check=lambda: (False, "no loopback tap"),
                sep_check=lambda p: "")
            self.assertEqual(status["mode"], "embedding-only")
            self.assertIn("No reference", status["reason"])
            self.assertEqual(status["listening_sign"],
                             "Listening — microphone open.")

    def test_start_hearing_session_happy_path_with_fake_backend(self):
        from tools import voice as voicemod
        with tempfile.TemporaryDirectory() as tmp:
            path = _switches_file(tmp)
            fake_sep = _FakeSeparator()
            fake_sep.start()
            orig = voicemod.start_voice_session
            voicemod.start_voice_session = (
                lambda *a, **k: (fake_sep, _fake_embed, ""))
            try:
                session, reason = rhmod.start_hearing_session(
                    path, sd_module=_fake_sd(_devices()),
                    ref_check=lambda: (True, "loop"),
                    sep_check=lambda p: "")
            finally:
                voicemod.start_voice_session = orig
            self.assertEqual(reason, "")
            self.assertIsNotNone(session)
            self.assertTrue(session.active)
            self.assertEqual(len(session.microphones), 1)  # default mic
            self.assertEqual(session.reference_name, "loop")
            self.assertEqual(session.end_session(), 0)


class TestDescribe(unittest.TestCase):
    def test_describe_setup_names_microphones_and_mode(self):
        line = rhmod.describe_setup(_devices(), "loop", "cancelled")
        self.assertIn("3 microphones", line)
        self.assertIn("Headset Microphone", line)
        self.assertIn("TV sound cancelled", line)

    def test_describe_setup_embedding_only(self):
        line = rhmod.describe_setup(_devices()[:1], "", "embedding-only")
        self.assertIn("1 microphone", line)
        self.assertIn("telling voices apart by sound only", line)

    def test_describe_setup_with_no_microphones(self):
        self.assertIn("no microphone",
                      rhmod.describe_setup([], "", "refused"))

    def test_listening_sign(self):
        self.assertEqual(rhmod.listening_sign(True),
                         "Listening — microphone open.")
        self.assertEqual(rhmod.listening_sign(False), "Microphone closed.")

    def test_list_microphones_wraps_tv_voice(self):
        devices, reason = rhmod.list_microphones(_fake_sd(_devices()))
        self.assertEqual(len(devices), 3)
        self.assertEqual(reason, "")


class TestDescriptionText(unittest.TestCase):
    GUIDE = Path(__file__).resolve().parent.parent / "gui" / "guide_text.py"
    FEATURES = Path(__file__).resolve().parent.parent / "SWITCHES_AND_FEATURES.md"

    def test_guide_describes_robot_hearing(self):
        # Whitespace-normalised: the paragraph wraps across lines.
        text = " ".join(self.GUIDE.read_text(encoding="utf-8").split())
        for phrase in (
                "Robot-like hearing",
                "a mic on each person",
                "microphone array",
                "hardest case",
                "never saved",
                "no voiceprint",
                "more than one clue",
                "says so instead of guessing"):
            self.assertIn(phrase, text)

    def test_guide_hearing_paragraph_claims_no_future(self):
        text = self.GUIDE.read_text(encoding="utf-8")
        main = text.split("21. COMING - NOT IN THIS BUILD YET")[0]
        hearing = main[main.index("Robot-like hearing"):]
        hearing = hearing[:hearing.index("\n\nSystem sound")]
        self.assertNotIn("coming", hearing.lower())
        self.assertNotIn("not in this build yet", hearing.lower())

    def test_guide_coming_bullet_now_names_the_built_hearing(self):
        text = self.GUIDE.read_text(encoding="utf-8")
        coming = text.split("21. COMING - NOT IN THIS BUILD YET")[1]
        self.assertIn("the hearing for it is built", coming)
        # V21: the live mode that talks back is built now too —
        # the bullet no longer says it is still being built.
        self.assertIn("built now too", coming)
        self.assertNotIn("still being built", coming)

    def test_features_file_describes_robot_hearing(self):
        # Whitespace-normalised: the paragraph wraps across lines.
        text = " ".join(self.FEATURES.read_text(encoding="utf-8").split())
        for phrase in (
                "Robot-like hearing",
                "a microphone on each person",
                "a microphone array",
                "hardest case",
                "no voiceprint, ever",
                "No new switch"):
            self.assertIn(phrase, text)

    def test_features_file_heading_count_still_95(self):
        # 89 before the audit-gap fixes removed the People session
        # tracker and Robot camera sections (both duplicates), 87
        # after them, 88 once teach-me mode adds its section, 89
        # once GPU support adds its section, 87 once the Nov 14
        # sweep fixes remove the dead mic and pieced-avatar switch
        # sections, 88 once the Machine learning section (Nov 15,
        # Stage 2) adds its section, 89 once the Trust section
        # (Nov 15, trust model) adds its section, 90 once the
        # Pictures and files in chat section (Nov 15, V26)
        # adds its section, 91 once the Self-access section
        # (Nov 16, V27) adds its section, 94 once the
        # Watch-and-listen section (Nov 16, V28, item 3), the
        # Self-summary section (Nov 16, V28, item 9) and the
        # Learned voice section (Nov 16, V28, item 8) add
        # their sections, 96 once the Hearing sounds section
        # and the day-runner section (Nov 18, V36) add theirs,
        # 95 once the Private Mode removal (Nov 24) takes its
        # section out.
        text = self.FEATURES.read_text(encoding="utf-8")
        count = sum(1 for line in text.splitlines()
                    if line.startswith("### "))
        self.assertEqual(count, 95)

    def test_features_coming_bullet_now_names_the_built_hearing(self):
        text = " ".join(self.FEATURES.read_text(encoding="utf-8").split())
        self.assertIn("The hearing for it is built", text)
        # V21: the live mode that talks back is built now too —
        # the bullet no longer says it is still coming.
        self.assertIn("built now", text)
        self.assertNotIn("is still coming", text)
        self.assertIn("Nothing is proven yet", text)

    def test_module_writes_no_files_and_stores_no_voiceprint(self):
        source = (Path(__file__).resolve().parent.parent
                  / "tools" / "robot_hearing.py").read_text(encoding="utf-8")
        self.assertNotIn("open(", source)
        self.assertNotIn("write_text", source)
        self.assertNotIn("def enrol", source.lower())
        self.assertNotIn("enrol(", source.lower())
        self.assertNotIn("voiceprint.json", source)


if __name__ == "__main__":
    unittest.main()
