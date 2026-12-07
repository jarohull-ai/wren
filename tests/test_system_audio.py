"""Wren V4 — system sound (WASAPI loopback) tests.

Proves the switch wiring, the stdlib-only resampler, silence
detection, the fake-stream capture path through the REAL offline
Vosk recogniser (Harvard fixture, upsampled to a 48 kHz stereo
float32 loopback stream), the listener's switch-off kill and
failure-disable, the plain-word status gating (including the
Linux plain-refusal), and heard-text routing into the soak
buffer as heard notes — never as owner turns.

The Vosk model and the Harvard fixture live in the PC V10 tree
and are read-only references here: nothing is copied into this
tree, and the real-recogniser tests skip when that tree is not
there. The fake-recogniser tests need no model at all.

What is NOT proved here (device gate): a real WASAPI loopback
tap on real hardware — no Windows in this sandbox, so the live
tap is represented by the injected fake stream, and the
non-Windows status path is asserted instead of faked.

Genderless language throughout. Invented examples only.
"""

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))

from tools import forever_memory as fm  # noqa: E402
from tools import soak as soakmod  # noqa: E402
from tools import system_audio as samod  # noqa: E402

# Read-only references in the PC V10 tree (never copied here):
# the bundled Vosk model and the Harvard speech fixture.
PC_V10_MODEL = Path("/home/hatch/workspace/neuro-sentin-pc-v10/models"
                    "/vosk-model-small-en-us-0.15")
FIXTURE = Path("/home/hatch/workspace/neuro-sentin-pc-v10/tests/fixtures"
               "/harvard-first-sentence-16k.wav")
HAVE_REAL_VOSK = PC_V10_MODEL.is_dir() and FIXTURE.is_file()

IGNORE = shutil.ignore_patterns(
    "models", "bin", "runs", "__pycache__", ".git",
    "phase7-scratch", "phase7-clean-test")


def _f32_stereo_48k(pcm_s16_bytes, repeat=3):
    """Upsample 16 kHz mono int16 PCM to 48 kHz stereo float32 bytes
    (each sample repeated 3x, duplicated to both channels) — the
    shape a WASAPI loopback tap hands the resampler."""
    n = len(pcm_s16_bytes) // 2
    samples = struct.unpack("<%dh" % n, pcm_s16_bytes[:2 * n])
    out = []
    for s in samples:
        v = s / 32768.0
        for _ in range(repeat):
            out.append(v)
            out.append(v)
    return struct.pack("<%df" % len(out), *out)


def _chunks(f32_bytes, frames_per_chunk=4000, rate=48000, channels=2):
    """Split float32 bytes into (bytes, rate, channels) chunks."""
    step = frames_per_chunk * 4 * channels
    for i in range(0, len(f32_bytes), step):
        yield f32_bytes[i:i + step], rate, channels


def _temp_paths(tmp):
    """Fresh temp paths for switches, soak state and the memory
    store files a digest writes."""
    base = Path(tmp)
    return {
        "state": str(base / "soak-state.json"),
        "store": str(base / "memories.json"),
        "corrections": str(base / "corrections.json"),
        "people": str(base / "people.json"),
        "curiosities": str(base / "curiosities.json"),
        "memory": str(base / "memory.json"),
        "reviews": str(base / "runs"),
        "processed": str(base / "processed.json"),
        "switches": str(base / "switches.json"),
    }


def _seed_store(paths):
    store = fm.empty_store()
    fm.save_memories(store, paths["store"])
    return fm.load_memories(paths["store"])


def _write_switches(paths, **overrides):
    data = {"master": True, "network": False,
            "security": True, "soak_digest": False, "tools": True,
            "system_audio": False}
    data.update(overrides)
    Path(paths["switches"]).write_text(json.dumps(data))
    return data


class _FakeRecognizer:
    """A recogniser that hears nothing: no partial, no final text."""

    def AcceptWaveform(self, _pcm):
        return False

    def PartialResult(self):
        return "{}"

    def Result(self):
        return "{}"

    def FinalResult(self):
        return "{}"


class _TextRecognizer(_FakeRecognizer):
    """A recogniser that returns one fixed final text."""

    def __init__(self, text):
        self._text = text

    def FinalResult(self):
        return json.dumps({"text": self._text})


def _on_switches(**overrides):
    """A switches dict with system_audio ON (unless overridden)."""
    data = {"master": True, "network": False,
            "security": True, "soak_digest": False, "tools": True,
            "system_audio": True}
    data.update(overrides)
    return data


class ResamplerTest(unittest.TestCase):
    def test_48k_stereo_to_16k_mono_exact(self):
        frames = struct.pack("<96000f", *([0.5, 0.5] * 48000))
        out = samod.resample_f32_to_s16_mono(frames, 48000, 2)
        samples = struct.unpack("<16000h", out)
        self.assertEqual(len(out), 32000)
        self.assertTrue(all(s == 16383 for s in samples))

    def test_48k_mono_exact_average(self):
        frames = struct.pack("<48000f", *([0.5] * 48000))
        out = samod.resample_f32_to_s16_mono(frames, 48000, 1)
        samples = struct.unpack("<16000h", out)
        self.assertTrue(all(s == 16383 for s in samples))

    def test_44k1_stereo_length_and_level(self):
        frames = struct.pack("<88200f", *([0.5, 0.5] * 44100))
        out = samod.resample_f32_to_s16_mono(frames, 44100, 2)
        samples = struct.unpack("<%dh" % (len(out) // 2), out)
        self.assertEqual(len(samples), 16000)
        self.assertTrue(all(16000 <= s <= 16383 for s in samples))

    def test_16k_passthrough_keeps_values(self):
        frames = struct.pack("<16000f", *([0.25] * 16000))
        out = samod.resample_f32_to_s16_mono(frames, 16000, 1)
        samples = struct.unpack("<16000h", out)
        self.assertTrue(all(s == 8191 for s in samples))

    def test_clipping_at_full_scale(self):
        frames = struct.pack("<6f", 2.0, -2.0, 1.0, -1.0, 0.0, 0.5)
        out = samod.resample_f32_to_s16_mono(frames, 16000, 1)
        samples = struct.unpack("<6h", out)
        self.assertEqual(samples, (32767, -32767, 32767, -32767, 0, 16383))

    def test_empty_and_bad_input(self):
        self.assertEqual(samod.resample_f32_to_s16_mono(b"", 48000, 2), b"")
        self.assertEqual(samod.resample_f32_to_s16_mono(b"\x00" * 8, 0, 2), b"")
        self.assertEqual(samod.resample_f32_to_s16_mono(b"\x00" * 8, 48000, 0), b"")
        self.assertEqual(samod.resample_f32_to_s16_mono(b"\x00\x00", 48000, 2), b"")


class SilenceTest(unittest.TestCase):
    def test_rms_levels(self):
        self.assertEqual(samod.rms_level(b""), 0.0)
        self.assertEqual(samod.rms_level(struct.pack("<4000h", *([0] * 4000))), 0.0)
        level = samod.rms_level(struct.pack("<4000h", *([16384] * 4000)))
        self.assertAlmostEqual(level, 0.5, places=3)

    def test_silent_tap_is_not_an_error_fake_recogniser(self):
        silent = struct.pack("<96000f", *([0.0] * 96000))
        ok, text, reason = samod.listen_system_once(
            timeout=5.0, _frames=_chunks(silent),
            _recognizer=_FakeRecognizer())
        self.assertFalse(ok)
        self.assertEqual(text, "")
        self.assertEqual(reason, "")

    def test_fake_recogniser_final_text_is_heard(self):
        pcm = struct.pack("<16000f", *([0.1] * 16000))
        ok, text, reason = samod.listen_system_once(
            timeout=5.0, _frames=_chunks(pcm, rate=16000, channels=1),
            _recognizer=_TextRecognizer("hello from the speakers"))
        self.assertTrue(ok)
        self.assertEqual(text, "hello from the speakers")
        self.assertEqual(reason, "")


class SwitchGatingTest(unittest.TestCase):
    def test_default_switches_system_audio_off(self):
        self.assertIn("system_audio", samod.default_switches())
        self.assertFalse(samod.default_switches()["system_audio"])

    def test_read_switches_missing_file_is_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = samod.read_switches(str(Path(tmp) / "no-such.json"))
            self.assertFalse(s["system_audio"])
            self.assertTrue(s["master"])

    def test_set_system_audio_roundtrip_keeps_other_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "switches.json")
            Path(path).write_text(json.dumps(
                {"master": True, "tools": True}))
            self.assertTrue(samod.set_system_audio(True, path))
            data = json.loads(Path(path).read_text())
            self.assertTrue(data["system_audio"])
            self.assertTrue(data["master"])
            self.assertTrue(data["tools"])
            self.assertFalse(samod.set_system_audio(False, path))
            self.assertFalse(json.loads(Path(path).read_text())["system_audio"])

    def test_allowed_needs_master_and_switch(self):
        self.assertTrue(samod.system_audio_allowed(_on_switches()))
        self.assertFalse(samod.system_audio_allowed(
            _on_switches(master=False)))
        self.assertFalse(samod.system_audio_allowed(
            _on_switches(system_audio=False)))


class StatusGatingTest(unittest.TestCase):
    def test_switch_off_names_the_switch(self):
        reason = samod.system_audio_status(_on_switches(system_audio=False))
        self.assertIn("System sound is OFF", reason)

    def test_non_windows_says_windows_only(self):
        # This sandbox is Linux: the honest status is Windows-only,
        # never a faked "ready".
        reason = samod.system_audio_status(_on_switches())
        self.assertIn("Windows only", reason)

    def test_ready_skips_the_switch_check(self):
        # system_audio_ready asks whether flipping the switch on
        # would be honest — so a switch that is off is not itself
        # a reason, and on Linux the answer is still Windows-only.
        reason = samod.system_audio_ready(_on_switches(system_audio=False))
        self.assertIn("Windows only", reason)

    def test_library_missing_named_on_windows(self):
        with mock.patch("os.name", "nt"):
            with mock.patch(
                    "tools.system_audio.pyaudiowpatch_available",
                    return_value=False):
                reason = samod.system_audio_status(_on_switches())
        self.assertIn("PyAudioWPatch", reason)

    def test_library_missing_names_the_real_route(self):
        # V40.1 (Nov 24, 2026): the old message told the owner
        # to "install it from the bundled wheel" — a wheel
        # that did not exist in the Wren tree. The message now
        # names the real route: run the installer again, or
        # pip install by hand.
        with mock.patch("os.name", "nt"):
            with mock.patch(
                    "tools.system_audio.pyaudiowpatch_available",
                    return_value=False):
                reason = samod.system_audio_status(_on_switches())
        self.assertIn("PyAudioWPatch", reason)
        self.assertIn("Run the installer again", reason)
        self.assertIn("pip install pyaudiowpatch", reason)
        self.assertNotIn("bundled wheel", reason)

    def test_vosk_missing_named_on_windows(self):
        with mock.patch("os.name", "nt"):
            with mock.patch(
                    "tools.system_audio.pyaudiowpatch_available",
                    return_value=True):
                with mock.patch.dict("sys.modules", {"vosk": None}):
                    reason = samod.system_audio_status(_on_switches())
        self.assertIn("Vosk is not installed", reason)

    def test_model_missing_named_on_windows(self):
        # This tree has no Vosk model in models/ (the reference
        # model lives in the PC V10 tree and is never copied here),
        # so on a faked Windows the missing model is named plainly.
        # The vosk module is stubbed in sys.modules: patching
        # os.name to "nt" makes the real vosk import fail for its
        # own import-time reasons, which would mask the branch
        # under test with "Vosk is not installed".
        import types
        stub = types.ModuleType("vosk")
        with mock.patch("os.name", "nt"):
            with mock.patch(
                    "tools.system_audio.pyaudiowpatch_available",
                    return_value=True):
                with mock.patch.dict("sys.modules", {"vosk": stub}):
                    with mock.patch(
                            "tools.system_audio._model_files_present",
                            return_value=False):
                        reason = samod.system_audio_status(_on_switches())
        self.assertIn("Vosk model is missing", reason)


@unittest.skipUnless(HAVE_REAL_VOSK,
                     "reference Vosk model / fixture not present")
class FakeStreamCaptureTest(unittest.TestCase):
    """The fake loopback stream through the REAL Vosk recogniser:
    the Harvard fixture, upsampled to the 48 kHz stereo float32
    shape a WASAPI tap hands over, transcribed offline."""

    def _fixture_f32(self):
        with wave.open(str(FIXTURE), "rb") as w:
            self.assertEqual((w.getframerate(), w.getnchannels(),
                              w.getsampwidth()), (16000, 1, 2))
            pcm = w.readframes(w.getnframes())
        return _f32_stereo_48k(pcm)

    def test_fake_loopback_transcribes_real_speech(self):
        f32 = self._fixture_f32()
        ok, text, reason = samod.listen_system_once(
            timeout=5.0, _frames=_chunks(f32),
            _model_dir=PC_V10_MODEL)
        self.assertTrue(ok, reason)
        self.assertIn("birds", text)
        self.assertEqual(reason, "")

    def test_silent_tap_is_not_an_error_real_recogniser(self):
        silent = struct.pack("<96000f", *([0.0] * 96000))
        ok, text, reason = samod.listen_system_once(
            timeout=5.0, _frames=_chunks(silent),
            _model_dir=PC_V10_MODEL)
        self.assertFalse(ok)
        self.assertEqual(text, "")
        self.assertEqual(reason, "")

    def test_transcribe_pcm_real_recogniser(self):
        with wave.open(str(FIXTURE), "rb") as w:
            pcm = w.readframes(w.getnframes())
        text, reason = samod.transcribe_pcm(pcm, _model_dir=PC_V10_MODEL)
        self.assertEqual(reason, "")
        self.assertIn("birds", text)


class MissingVoskTest(unittest.TestCase):
    def test_missing_vosk_named_plainly(self):
        with mock.patch.dict("sys.modules", {"vosk": None}):
            ok, text, reason = samod.listen_system_once(
                timeout=5.0, _frames=[])
        self.assertFalse(ok)
        self.assertEqual(text, "")
        self.assertIn("Vosk is not installed", reason)


class FailureTrackerTest(unittest.TestCase):
    def test_silence_resets_the_streak(self):
        tracker = samod.SystemAudioFailureTracker(limit=3)
        self.assertIsNone(tracker.note(False, "tap died"))
        self.assertIsNone(tracker.note(False, "tap died"))
        self.assertIsNone(tracker.note(False, ""))  # silence: reset
        self.assertIsNone(tracker.note(False, "tap died"))
        self.assertIsNone(tracker.note(False, "tap died"))
        msg = tracker.note(False, "tap died")
        self.assertIsNotNone(msg)
        self.assertIn("turning itself off", msg)
        self.assertIn("tap died", msg)

    def test_success_resets_the_streak(self):
        tracker = samod.SystemAudioFailureTracker(limit=3)
        tracker.note(False, "tap died")
        tracker.note(False, "tap died")
        self.assertIsNone(tracker.note(True))
        self.assertIsNone(tracker.note(False, "tap died"))
        self.assertIsNone(tracker.note(False, "tap died"))
        self.assertIsNone(tracker.note(True))


class ListenerTest(unittest.TestCase):
    def _pump(self, listener, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline and listener.running:
            time.sleep(0.05)
        return listener.running

    def _ready_listener(self, **kw):
        """A listener whose start checks are stubbed to ready
        (this box is Linux, so the real check refuses) — the loop
        behaviour under test is the same."""
        kw.setdefault("status_fn", lambda switches=None: "")
        return samod.SystemAudioListener(**kw)

    def test_start_refuses_off_windows_with_plain_reason(self):
        listener = samod.SystemAudioListener(
            switches=_on_switches())
        ok, reason = listener.start()
        self.assertFalse(ok)
        self.assertIn("Windows only", reason)
        self.assertFalse(listener.running)

    def test_start_refuses_when_switch_off(self):
        listener = samod.SystemAudioListener(
            switches=_on_switches(system_audio=False))
        ok, reason = listener.start()
        self.assertFalse(ok)
        self.assertIn("System sound is OFF", reason)
        self.assertFalse(listener.running)

    def test_heard_phrase_reaches_on_heard(self):
        heard = []
        calls = {"n": 0}

        def _listen(timeout=5.0):
            calls["n"] += 1
            if calls["n"] == 1:
                return True, "hello from the speakers", ""
            time.sleep(0.05)
            return False, "", ""

        listener = self._ready_listener(
            on_heard=heard.append, listen_fn=_listen,
            allowed_fn=lambda: True)
        ok, _reason = listener.start()
        self.assertTrue(ok)
        deadline = time.time() + 5.0
        while time.time() < deadline and not heard:
            time.sleep(0.05)
        listener.stop()
        self.assertEqual(heard, ["hello from the speakers"])

    def test_switch_off_kills_mid_capture(self):
        statuses = []
        allowed = {"on": True}

        def _silent_listen(timeout=5.0):
            # After the first block, the switch goes off.
            allowed["on"] = False
            time.sleep(0.05)
            return False, "", ""

        listener = self._ready_listener(
            on_status=statuses.append, listen_fn=_silent_listen,
            allowed_fn=lambda: allowed["on"])
        ok, _reason = listener.start()
        self.assertTrue(ok)
        self._pump(listener)
        self.assertFalse(listener.running)
        self.assertTrue(any("switch went off" in s for s in statuses))

    def test_three_failures_disable_with_plain_message(self):
        statuses = []

        def _failing_listen(timeout=5.0):
            return False, "", "tap died"

        listener = self._ready_listener(
            on_status=statuses.append, listen_fn=_failing_listen,
            allowed_fn=lambda: True)
        ok, _reason = listener.start()
        self.assertTrue(ok)
        self._pump(listener)
        self.assertFalse(listener.running)
        self.assertTrue(any("turning itself off" in s for s in statuses))

    def test_safe_double_stop(self):
        listener = self._ready_listener(allowed_fn=lambda: True,
                                        listen_fn=lambda timeout=5.0: (False, "", ""))
        listener.start()
        listener.stop()
        listener.stop()  # no raise, no hang
        self.assertFalse(listener.running)


class HeardRoutingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = _temp_paths(self.tmp.name)
        _seed_store(self.paths)

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_heard_shape_and_dedupe(self):
        state = soakmod.load_state(self.paths["state"])
        entry = soakmod.append_heard(state, "hello from the speakers",
                                     date="2026-11-08")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["type"], "heard")
        self.assertEqual(entry["speaker"], "system_audio")
        self.assertEqual(entry["text"], "hello from the speakers")
        # Same heard note twice soaks once.
        self.assertIsNone(soakmod.append_heard(
            state, "hello from the speakers", date="2026-11-08"))
        self.assertEqual(len(state["entries"]), 1)
        # Empty text never soaks.
        self.assertIsNone(soakmod.append_heard(state, "   "))
        self.assertEqual(len(state["entries"]), 1)

    def test_buffer_chars_counts_heard_text(self):
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_heard(state, "hello from the speakers",
                             date="2026-11-08")
        self.assertEqual(soakmod.buffer_chars(state),
                         len("hello from the speakers"))

    def test_heard_breaks_a_thought_chain(self):
        from tools import dayreview  # noqa: F401  (chain uses turn hashes)
        chain_turns = [
            {"type": "turn", "hash": "a1", "date": "2026-11-08",
             "speaker": "owner",
             "text": "The lighthouse lamp flickered twice."},
            {"type": "turn", "hash": "a2", "date": "2026-11-08",
             "speaker": "owner",
             "text": "The lighthouse lamp flickered again tonight."},
        ]
        self.assertTrue(len(soakmod._thought_chain(chain_turns)) >= 1)
        with_heard = chain_turns + [
            {"type": "heard", "hash": "h1", "date": "2026-11-08",
             "speaker": "system_audio", "text": "hello from the speakers"}]
        self.assertEqual(soakmod._thought_chain(with_heard), [])

    def test_digest_stores_heard_labelled_never_as_owner(self):
        state = soakmod.load_state(self.paths["state"])
        soakmod.append_heard(state, "hello from the speakers",
                             date="2026-11-08")
        soakmod.save_state(state, self.paths["state"])
        rep = soakmod.digest(
            state_path=self.paths["state"], store_path=self.paths["store"],
            corrections_path=self.paths["corrections"],
            people_path=self.paths["people"],
            curiosities_path=self.paths["curiosities"],
            memory_path=self.paths["memory"],
            reviews_dir=self.paths["reviews"],
            processed_path=self.paths["processed"],
            switches_path=self.paths["switches"],
            date="2026-11-08", force=True)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["heard_seen"], 1)
        self.assertEqual(rep["heard_stored"], 1)
        self.assertTrue(rep["conservation_holds"])
        self.assertIsNotNone(rep["summary_row_id"])
        store = fm.load_memories(self.paths["store"])
        heard_rows = [r for r in store["rows"]
                      if r.get("source") == soakmod.HEARD_SOURCE]
        self.assertEqual(len(heard_rows), 1)
        row = heard_rows[0]
        self.assertEqual(row["kind"], "episodic")
        self.assertTrue(row["text"].startswith(
            "Heard in the PC's sound: hello from the speakers"))
        self.assertEqual(row["topic"], soakmod.HEARD_TOPIC)
        # And nothing was learned as an owner turn from it.
        owner_rows = [r for r in store["rows"]
                      if r.get("source") == "owner turn"
                      and "hello from the speakers" in r.get("text", "")]
        self.assertEqual(owner_rows, [])
        summary = fm.get_row(store, rep["summary_row_id"])
        self.assertIn("1 heard note(s)", summary["text"])

    def test_record_heard_saves_to_buffer(self):
        ok, message = samod.record_heard(
            "hello from the speakers", state_path=self.paths["state"],
            switches_path=self.paths["switches"], date="2026-11-08")
        self.assertTrue(ok)
        self.assertIn("soak buffer", message)
        state = soakmod.load_state(self.paths["state"])
        self.assertEqual(len(state["entries"]), 1)
        self.assertEqual(state["entries"][0]["type"], "heard")
        # Empty text is not a note.
        ok, message = samod.record_heard(
            "   ", state_path=self.paths["state"],
            switches_path=self.paths["switches"])
        self.assertFalse(ok)
        self.assertIn("Nothing was heard", message)

    def test_record_heard_full_buffer_digests_when_soak_on(self):
        _write_switches(self.paths, soak_digest=True)
        state = soakmod.load_state(self.paths["state"])
        for i in range(soakmod.MAX_ITEMS - 1):
            soakmod.append_heard(state, "heard note %d" % i,
                                 date="2026-11-08")
        soakmod.save_state(state, self.paths["state"])
        ok, message = samod.record_heard(
            "heard note last", state_path=self.paths["state"],
            switches_path=self.paths["switches"],
            store_path=self.paths["store"],
            corrections_path=self.paths["corrections"],
            people_path=self.paths["people"],
            curiosities_path=self.paths["curiosities"],
            memory_path=self.paths["memory"],
            reviews_dir=self.paths["reviews"],
            processed_path=self.paths["processed"],
            date="2026-11-08")
        self.assertTrue(ok)
        self.assertIn("digested straight away", message)
        store = fm.load_memories(self.paths["store"])
        heard_rows = [r for r in store["rows"]
                      if r.get("source") == soakmod.HEARD_SOURCE]
        self.assertEqual(len(heard_rows), soakmod.MAX_ITEMS)

    def test_handle_heard_prints_and_saves(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            ok, _message = samod.handle_heard(
                "hello from the speakers", state_path=self.paths["state"],
                switches_path=self.paths["switches"], date="2026-11-08")
        self.assertTrue(ok)
        out = buf.getvalue()
        self.assertIn('Heard in the PC\'s sound: "hello from the speakers"',
                      out)
        state = soakmod.load_state(self.paths["state"])
        self.assertEqual(len(state["entries"]), 1)


class CliTest(unittest.TestCase):
    """sysaudio commands on a copied tree (models/ excluded, so
    the real self/ files are never touched)."""

    def _copy_tree(self):
        tmp = tempfile.mkdtemp()
        dest = Path(tmp) / "wren"
        shutil.copytree(SOURCE, dest, ignore=IGNORE)
        self.addCleanup(shutil.rmtree, tmp, True)
        return dest

    def _run(self, tree, *args):
        return subprocess.run(
            [sys.executable, "main.py", "sysaudio", *args],
            cwd=str(tree), capture_output=True, text=True, timeout=60)

    def test_status_names_off_and_windows_only(self):
        tree = self._copy_tree()
        r = self._run(tree, "status")
        self.assertEqual(r.returncode, 0)
        self.assertIn("System sound: OFF", r.stdout)
        self.assertIn("Windows only", r.stdout)
        self.assertIn("heard note", r.stdout)

    def test_on_refuses_on_linux_and_switch_stays_off(self):
        tree = self._copy_tree()
        r = self._run(tree, "on")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Windows only", r.stdout)
        self.assertIn("stays OFF", r.stdout)
        sw = tree / "self" / "switches.json"
        if sw.exists():
            data = json.loads(sw.read_text())
            self.assertFalse(data["system_audio"])
            self.assertTrue(data["master"])

    def test_off_is_plain_and_keeps_switch_off(self):
        tree = self._copy_tree()
        r = self._run(tree, "off")
        self.assertEqual(r.returncode, 0)
        self.assertIn("System sound is OFF", r.stdout)
        data = json.loads((tree / "self" / "switches.json").read_text())
        self.assertFalse(data["system_audio"])

    def test_listen_with_switch_on_still_refuses_on_linux(self):
        tree = self._copy_tree()
        sw = tree / "self" / "switches.json"
        data = json.loads(sw.read_text()) if sw.exists() else {"master": True}
        data["system_audio"] = True
        sw.parent.mkdir(parents=True, exist_ok=True)
        sw.write_text(json.dumps(data))
        r = self._run(tree, "listen")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Windows only", r.stdout)

    def test_main_status_line_shows_system_audio(self):
        tree = self._copy_tree()
        r = subprocess.run(
            [sys.executable, "main.py", "status"],
            cwd=str(tree), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("system_audio=False", r.stdout)


if __name__ == "__main__":
    unittest.main()
