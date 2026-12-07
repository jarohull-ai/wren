"""Tests for hands-free listening (V5 base): the live-partial
channel in listen_once, HandsFreeLoop, the mode switches, and
the `voice handsfree` CLI.

Stdlib unittest only. No microphone, no speakers, no models:
every listen / reply / speak function is injected, and time is a
fake clock. Genderless language throughout. No audio is ever
kept: a heard phrase is transcribed and the audio is dropped at
once.

Real-mic proof is NOT possible on this sandbox (PortAudio is
missing — see the integration plan, Q1) and is Windows/T430-
gated. What these tests prove is the loop itself: both timers,
the blank guard, the kill rules, pause-while-speaking, duplex
pending input, echo labelling, and the typed-input guard.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import voice as voicemod  # noqa: E402

SOURCE = Path(__file__).resolve().parent.parent


def _switches_file(tmpdir, voice=True, master=True):
    """A switches file with voice on (unless asked otherwise)."""
    path = Path(tmpdir) / "switches.json"
    path.write_text(json.dumps({
        "master": master, "voice": voice,
        "duplex_listening": False,
    }), encoding="utf-8")
    return str(path)


class _FakeClock:
    """A clock the test moves by hand."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class _EvolvingRecognizer:
    """A recogniser standing in for Vosk: a different partial per
    chunk, then a final phrase once it accepts."""

    def __init__(self, partials, final_text="", accept_on=3):
        self.partials = list(partials)
        self.final_text = final_text
        self.accept_on = accept_on
        self.calls = 0

    def AcceptWaveform(self, _chunk):
        self.calls += 1
        return self.calls > self.accept_on

    def Result(self):
        return json.dumps({"text": self.final_text})

    def PartialResult(self):
        idx = min(self.calls - 1, len(self.partials) - 1)
        return json.dumps({"partial": self.partials[idx]})

    def FinalResult(self):
        return json.dumps({"text": self.final_text})


class _ScriptedListen:
    """An injected listen_fn: each call advances the fake clock,
    emits its partials through on_partial, and returns its canned
    result. When the steps run out it sets the stop event and
    returns silence, so a loop under test always terminates."""

    def __init__(self, clock, steps, stop_event=None):
        # steps: list of (advance_seconds, [partials],
        #                 (ok, text, reason))
        self.clock = clock
        self.steps = list(steps)
        self.calls = 0
        self.stop_event = stop_event

    def __call__(self, timeout, on_partial=None):
        self.calls += 1
        if not self.steps:
            if self.stop_event is not None:
                self.stop_event.set()
            return False, "", ""
        advance, partials, result = self.steps.pop(0)
        self.clock.advance(advance)
        for partial in partials:
            if on_partial is not None:
                on_partial(partial)
        return result


class _FakeSpeaker:
    """A speaker standing in for the real one: `.speaking` is a
    plain flag the test flips."""

    def __init__(self):
        self.speaking = False
        self.spoken = []

    def speak_all(self, text):
        self.spoken.append(text)
        return True


class _FakeDuplexSession:
    """A DuplexSession standing in for the hardware path: each
    run() returns the next canned result."""

    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def run(self, reply):
        self.calls.append(reply)
        if self.results:
            return self.results.pop(0)
        return {"answer_prompt": "", "echo_detected": False}


def _loop(tmpdir, clock, listen, **kw):
    sw = _switches_file(tmpdir)
    kw.setdefault("switches_path", sw)
    kw.setdefault("clock", clock)
    kw.setdefault("listen_fn", listen)
    kw.setdefault("reply_fn", lambda text: "reply to: " + text)
    return voicemod.HandsFreeLoop(**kw), sw


class SilenceTimerModeTestCase(unittest.TestCase):
    def test_5s_fires_only_after_five(self):
        clock = _FakeClock()
        timer = voicemod.SilenceTimer(5.0, clock=clock)
        timer.reset()
        clock.advance(4.9)
        self.assertFalse(timer.due())
        clock.advance(0.2)
        self.assertTrue(timer.due())

    def test_7s_does_not_fire_at_five(self):
        clock = _FakeClock()
        timer = voicemod.SilenceTimer(7.0, clock=clock)
        timer.reset()
        clock.advance(5.0)
        self.assertFalse(timer.due())
        clock.advance(2.0)
        self.assertTrue(timer.due())

    def test_reset_restarts_and_cancel_prevents_firing(self):
        clock = _FakeClock()
        timer = voicemod.SilenceTimer(5.0, clock=clock)
        timer.reset()
        clock.advance(4.0)
        timer.reset()
        clock.advance(4.0)
        self.assertFalse(timer.due())
        timer.cancel()
        clock.advance(10.0)
        self.assertFalse(timer.due())


class PartialCallbackTestCase(unittest.TestCase):
    def test_partials_arrive_in_order(self):
        rec = _EvolvingRecognizer(["he", "hel", "hell"],
                                  final_text="hello", accept_on=3)
        got = []
        ok, text, reason = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000] * 4,
            _recognizer=rec, on_partial=got.append)
        self.assertTrue(ok)
        self.assertEqual(text, "hello")
        self.assertEqual(reason, "")
        self.assertEqual(got, ["he", "hel", "hell"])

    def test_partial_only_listen_still_reports_silence(self):
        """Partials alone are not a phrase: the listen returns
        silence, but the partials were still delivered live."""
        rec = _EvolvingRecognizer(["hel", "hell"], final_text="",
                                  accept_on=100)
        got = []
        ok, text, reason = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000] * 3,
            _recognizer=rec, on_partial=got.append)
        self.assertFalse(ok)
        self.assertEqual(text, "")
        self.assertEqual(reason, "")
        self.assertEqual(got, ["hel", "hell", "hell"])

    def test_no_callback_behaves_exactly_as_before(self):
        rec = _EvolvingRecognizer(["he"], final_text="hello",
                                  accept_on=0)
        ok, text, reason = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000], _recognizer=rec)
        self.assertTrue(ok)
        self.assertEqual(text, "hello")
        self.assertEqual(reason, "")

    def test_failing_callback_never_kills_the_listen(self):
        def _boom(_partial):
            raise RuntimeError("display broke")

        rec = _EvolvingRecognizer(["he"], final_text="hello",
                                  accept_on=1)
        ok, text, _reason = voicemod.listen_once(
            timeout=5.0, _stream=[b"\x00" * 8000] * 2,
            _recognizer=rec, on_partial=_boom)
        self.assertTrue(ok)
        self.assertEqual(text, "hello")


class ModeSwitchTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sw = _switches_file(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_mode_is_5s(self):
        self.assertEqual(voicemod.handsfree_mode(self.sw), "5s")

    def test_set_7s_round_trip(self):
        self.assertEqual(voicemod.set_handsfree_mode("7s", self.sw),
                         "7s")
        self.assertEqual(voicemod.handsfree_mode(self.sw), "7s")
        self.assertEqual(voicemod.set_handsfree_mode("5s", self.sw),
                         "5s")

    def test_unknown_mode_stores_and_reads_as_5s(self):
        self.assertEqual(voicemod.set_handsfree_mode("9s", self.sw),
                         "5s")
        self.assertEqual(voicemod.handsfree_mode(self.sw), "5s")
        data = json.loads(Path(self.sw).read_text())
        data["handsfree_mode"] = "9s"
        Path(self.sw).write_text(json.dumps(data))
        self.assertEqual(voicemod.handsfree_mode(self.sw), "5s")

    def test_handsfree_switch_round_trip(self):
        self.assertFalse(voicemod.handsfree_enabled(self.sw))
        voicemod.set_handsfree(True, self.sw)
        self.assertTrue(voicemod.handsfree_enabled(self.sw))
        voicemod.set_handsfree(False, self.sw)
        self.assertFalse(voicemod.handsfree_enabled(self.sw))

    def test_voice_status_carries_handsfree_mode(self):
        voicemod.set_handsfree_mode("7s", self.sw)
        st = voicemod.voice_status(self.sw)
        self.assertEqual(st["handsfree_mode"], "7s")
        self.assertFalse(st["handsfree"])

    def test_loop_mode_validation(self):
        self.assertEqual(
            voicemod.HandsFreeLoop(mode="7s").silence_seconds, 7.0)
        self.assertEqual(
            voicemod.HandsFreeLoop(mode="5s").silence_seconds, 5.0)
        bad = voicemod.HandsFreeLoop(mode="9s")
        self.assertEqual(bad.mode, "5s")
        self.assertEqual(bad.silence_seconds, 5.0)


class LoopAutoSendTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, mode, steps, **kw):
        clock = _FakeClock()
        listen = _ScriptedListen(clock, steps)
        speaker = _FakeSpeaker()
        max_turns = kw.pop("max_turns", 1)
        loop, _sw = _loop(self.tmp.name, clock, listen, mode=mode,
                          speaker=speaker, **kw)
        summary = loop.run(max_turns=max_turns)
        return loop, speaker, listen, summary

    def test_5s_auto_sends_after_five_seconds_of_silence(self):
        steps = [(0, [], (True, "hello there", "")),
                 (6, [], (False, "", ""))]
        loop, speaker, _listen, summary = self._run("5s", steps)
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(summary["heard"], ["hello there"])
        self.assertEqual(summary["spoken"],
                         ["reply to: hello there"])
        self.assertEqual(speaker.spoken, ["reply to: hello there"])

    def test_7s_does_not_fire_at_five_but_fires_at_seven(self):
        """The two timers, end to end: at 5 s nothing has sent;
        at 7 s exactly one send has happened."""
        clock = _FakeClock()
        listen = _ScriptedListen(clock, [
            (0, [], (True, "hello there", "")),
            (5, [], (False, "", "")),
            (2, [], (False, "", "")),
        ])
        speaker = _FakeSpeaker()
        sent = []
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="7s",
                          speaker=speaker, on_auto_send=sent.append)
        summary = loop.run(max_turns=1)
        self.assertEqual(listen.calls, 3)
        self.assertEqual(sent, ["hello there"])
        self.assertEqual(summary["turns"], 1)

    def test_5s_would_have_fired_where_7s_did_not(self):
        """Same script under mode 5s: the send happens on the
        second listen (at 5 s), not the third."""
        clock = _FakeClock()
        listen = _ScriptedListen(clock, [
            (0, [], (True, "hello there", "")),
            (5, [], (False, "", "")),
            (2, [], (False, "", "")),
        ])
        speaker = _FakeSpeaker()
        sent = []
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, on_auto_send=sent.append)
        summary = loop.run(max_turns=1)
        self.assertEqual(listen.calls, 2)
        self.assertEqual(sent, ["hello there"])
        self.assertEqual(summary["turns"], 1)

    def test_blank_buffer_never_sends(self):
        import threading
        clock = _FakeClock()
        stop = threading.Event()
        listen = _ScriptedListen(clock, [
            (6, [], (False, "", "")),
            (6, [], (False, "", "")),
        ], stop_event=stop)
        speaker = _FakeSpeaker()
        sent = []
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, on_auto_send=sent.append,
                          stop_event=stop)
        summary = loop.run(max_turns=1)
        # The scripted listen stops the loop when it runs out.
        self.assertEqual(sent, [])
        self.assertEqual(summary["turns"], 0)
        self.assertEqual(speaker.spoken, [])

    def test_whitespace_buffer_never_sends_even_when_timer_is_due(self):
        """Blank guard at the call site: a due timer with a blank
        (whitespace-only) buffer still sends nothing."""
        clock = _FakeClock()
        stop = __import__("threading").Event()
        listen = _ScriptedListen(clock, [(6, [], (False, "", ""))],
                                 stop_event=stop)
        speaker = _FakeSpeaker()
        sent = []
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, on_auto_send=sent.append,
                          stop_event=stop)
        loop._buffer = "   "
        loop._timer.reset()
        summary = loop.run(max_turns=1)
        self.assertEqual(sent, [])
        self.assertEqual(summary["turns"], 0)

    def test_two_phrases_accumulate_into_one_send(self):
        steps = [(0, [], (True, "first", "")),
                 (0, [], (True, "second", "")),
                 (6, [], (False, "", ""))]
        loop, _speaker, _listen, summary = self._run("5s", steps)
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(summary["heard"], ["first", "second"])
        self.assertEqual(summary["spoken"], ["reply to: first second"])

    def test_partial_resets_the_timer(self):
        """A partial arriving late restarts the silence window:
        4 s of quiet, a partial, then 4 s more quiet is still not
        a send under mode 5s (the partial reset the timer)."""
        clock = _FakeClock()
        listen = _ScriptedListen(clock, [
            (0, [], (True, "hello", "")),
            (4, ["hello th"], (False, "", "")),
            (4, [], (False, "", "")),
            (2, [], (False, "", "")),
        ])
        speaker = _FakeSpeaker()
        sent = []
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, on_auto_send=sent.append)
        summary = loop.run(max_turns=1)
        self.assertEqual(listen.calls, 4)
        self.assertEqual(sent, ["hello"])
        self.assertEqual(summary["turns"], 1)

    def test_on_auto_send_handoff_counts_a_turn_without_speaking(self):
        """GUI path: the loop hands the text off and speaks
        nothing itself — the GUI's own _send_chat speaks."""
        steps = [(0, [], (True, "hello", "")),
                 (6, [], (False, "", ""))]
        clock = _FakeClock()
        listen = _ScriptedListen(clock, steps)
        speaker = _FakeSpeaker()
        sent = []
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, on_auto_send=sent.append)
        summary = loop.run(max_turns=1)
        self.assertEqual(sent, ["hello"])
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(summary["spoken"], [])
        self.assertEqual(speaker.spoken, [])


class LoopKillTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_master_off_flipped_mid_run_stops_the_loop(self):
        clock = _FakeClock()
        sw = _switches_file(self.tmp.name)

        def _flip_and_silence(timeout, on_partial=None):
            data = json.loads(Path(sw).read_text())
            data["master"] = False
            Path(sw).write_text(json.dumps(data))
            return False, "", ""

        listen = _ScriptedListen(clock, [
            (0, [], (True, "hello", "")),
        ])
        # Second listen flips the master off, then silence.
        calls = {"n": 0}
        orig = listen

        def _listen(timeout, on_partial=None):
            calls["n"] += 1
            if calls["n"] == 2:
                return _flip_and_silence(timeout, on_partial)
            return orig(timeout, on_partial)

        speaker = _FakeSpeaker()
        loop = voicemod.HandsFreeLoop(
            mode="5s", listen_fn=_listen, speaker=speaker,
            switches_path=sw, clock=clock,
            reply_fn=lambda text: "reply to: " + text)
        summary = loop.run(max_turns=5)
        self.assertIn("Master", summary["stopped_reason"])
        self.assertEqual(summary["turns"], 0)

    def test_stop_event_exits(self):
        clock = _FakeClock()
        stop = __import__("threading").Event()
        listen = _ScriptedListen(clock, [
            (0, [], (True, "hello", "")),
        ], stop_event=stop)
        speaker = _FakeSpeaker()
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, stop_event=stop)
        summary = loop.run(max_turns=5)
        self.assertEqual(summary["stopped_reason"], "stopped")
        self.assertFalse(loop.running)

    def test_three_real_failures_stop_the_loop(self):
        clock = _FakeClock()
        listen = _ScriptedListen(clock, [
            (0, [], (False, "", "Could not open the microphone")),
            (0, [], (False, "", "Could not open the microphone")),
            (0, [], (False, "", "Could not open the microphone")),
        ])
        speaker = _FakeSpeaker()
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker)
        summary = loop.run(max_turns=5)
        self.assertIn("microphone kept failing",
                      summary["stopped_reason"])
        self.assertEqual(summary["turns"], 0)

    def test_silence_streaks_never_count_as_failures(self):
        clock = _FakeClock()
        stop = __import__("threading").Event()
        listen = _ScriptedListen(clock, [
            (0, [], (False, "", "")),
            (0, [], (False, "", "Could not open the microphone")),
            (0, [], (False, "", "")),
            (0, [], (False, "", "Could not open the microphone")),
            (0, [], (False, "", "")),
            (0, [], (False, "", "Could not open the microphone")),
        ], stop_event=stop)
        speaker = _FakeSpeaker()
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, stop_event=stop)
        summary = loop.run(max_turns=5)
        # Silence reset the streak each time: the loop stopped
        # because the script ran out (stop event), not dead mic.
        self.assertEqual(summary["stopped_reason"], "stopped")
        self.assertEqual(summary["turns"], 0)


class PauseWhileSpeakingTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_listen_while_speaking_and_timer_cancelled(self):
        clock = _FakeClock()
        speaker = _FakeSpeaker()
        speaker.speaking = True
        events = []

        def _sleep(seconds):
            events.append("sleep")
            if len(events) >= 2:
                speaker.speaking = False

        def _listen(timeout, on_partial=None):
            events.append("listen")
            return False, "", ""

        listen = _ScriptedListen(clock, [
            (0, [], (True, "hello", "")),
            (6, [], (False, "", "")),
        ])
        # The scripted listen records its own calls; wrap it so
        # the order of sleeps vs listens is visible.
        orig = listen

        def _wrapped(timeout, on_partial=None):
            events.append("listen")
            return orig(timeout, on_partial)

        loop, _sw = _loop(self.tmp.name, clock, _wrapped, mode="5s",
                          speaker=speaker, sleep_fn=_sleep)
        summary = loop.run(max_turns=1)
        self.assertEqual(events[:2], ["sleep", "sleep"])
        self.assertNotIn("listen", events[:2])
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(summary["spoken"], ["reply to: hello"])

    def test_duplex_on_skips_the_pause(self):
        """Duplex ON: the loop listens while speaking — no sleep
        pause happens at all."""
        clock = _FakeClock()
        speaker = _FakeSpeaker()
        speaker.speaking = True
        sleeps = []

        def _sleep(seconds):
            sleeps.append(seconds)

        session = _FakeDuplexSession([{"answer_prompt": "",
                                       "echo_detected": False}])
        listen = _ScriptedListen(clock, [
            (0, [], (True, "hello", "")),
            (6, [], (False, "", "")),
        ])
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, sleep_fn=_sleep,
                          duplex=True, duplex_session=session)
        summary = loop.run(max_turns=1)
        self.assertEqual(sleeps, [])
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(session.calls, ["reply to: hello"])


class DuplexLoopTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_pending_input_answered_without_listening_again(self):
        clock = _FakeClock()
        session = _FakeDuplexSession([
            {"answer_prompt": "and then", "echo_detected": False},
            {"answer_prompt": "", "echo_detected": False},
        ])
        listen = _ScriptedListen(clock, [
            (0, [], (True, "first phrase", "")),
            (6, [], (False, "", "")),
        ])
        speaker = _FakeSpeaker()
        replies = []
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, duplex=True,
                          duplex_session=session,
                          reply_fn=lambda t: replies.append(t) or
                          ("reply to: " + t))
        summary = loop.run(max_turns=2)
        # Two listens only: the phrase listen and the silence listen
        # that triggered the auto-send. The duplex follow-up
        # ("and then") was answered without a third listen.
        self.assertEqual(listen.calls, 2)
        self.assertEqual(replies, ["first phrase", "and then"])
        self.assertEqual(summary["turns"], 2)

    def test_echo_heard_during_duplex_is_never_answered(self):
        clock = _FakeClock()
        session = _FakeDuplexSession([
            {"answer_prompt": "", "echo_detected": True},
        ])
        listen = _ScriptedListen(clock, [
            (0, [], (True, "hello", "")),
            (6, [], (False, "", "")),
        ])
        speaker = _FakeSpeaker()
        replies = []
        loop, _sw = _loop(self.tmp.name, clock, listen, mode="5s",
                          speaker=speaker, duplex=True,
                          duplex_session=session,
                          reply_fn=lambda t: replies.append(t) or
                          ("reply to: " + t))
        summary = loop.run(max_turns=1)
        self.assertEqual(replies, ["hello"])
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(session.calls, ["reply to: hello"])


class TypedInputGuardTestCase(unittest.TestCase):
    """Q10: a partial must only replace the entry when the owner
    has not typed since the last partial."""

    def test_partial_held_back_after_owner_edit(self):
        loop = voicemod.HandsFreeLoop(mode="5s")
        forwarded = []
        loop.on_partial = forwarded.append
        loop._on_partial("hel")
        self.assertEqual(forwarded, ["hel"])
        loop.note_owner_edit()
        self.assertTrue(loop.owner_typed)
        loop._on_partial("hell")
        self.assertEqual(forwarded, ["hel"])
        loop.note_entry_sent()
        self.assertFalse(loop.owner_typed)
        loop._on_partial("hello")
        self.assertEqual(forwarded, ["hel", "hello"])

    def test_owner_edit_restarts_the_silence_timer(self):
        clock = _FakeClock()
        loop = voicemod.HandsFreeLoop(mode="5s", clock=clock)
        loop._timer.reset()
        clock.advance(4.0)
        loop.note_owner_edit()
        clock.advance(4.0)
        self.assertFalse(loop._timer.due())
        clock.advance(1.5)
        self.assertTrue(loop._timer.due())

    def test_manual_send_clears_buffer_and_timer(self):
        clock = _FakeClock()
        loop = voicemod.HandsFreeLoop(mode="5s", clock=clock)
        loop._buffer = "hello"
        loop._timer.reset()
        loop.note_owner_edit()
        loop.note_entry_sent()
        self.assertEqual(loop.buffer, "")
        self.assertFalse(loop._timer.due())
        self.assertFalse(loop.owner_typed)


class StrandedBufferTestCase(unittest.TestCase):
    """The stranded-buffer edge: speaking starts while a buffer
    is un-sent. Before the fix the pause-while-speaking branch
    cancelled the silence timer, so the buffer never became due
    again and sat unsent until the next phrase or a manual send.
    After the fix the timer keeps running through the pause, and
    the buffer sends on the first silence after speaking ends,
    through the normal auto-send path."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_buffer_sends_after_speaking_ends(self):
        import threading
        clock = _FakeClock()
        stop = threading.Event()
        speaker = _FakeSpeaker()
        listen = _ScriptedListen(clock, [
            (0, [], (True, "hello", "")),
            (0, [], (False, "", "")),
        ], stop_event=stop)
        calls = {"n": 0}
        orig = listen

        def _wrapped(timeout, on_partial=None):
            calls["n"] += 1
            result = orig(timeout, on_partial=on_partial)
            if calls["n"] == 1:
                # Speaking starts right after the phrase lands,
                # while its buffer is still un-sent.
                speaker.speaking = True
            return result

        def _sleep(seconds):
            # Speaking lasts 6 s (past the 5 s silence window),
            # then ends.
            clock.advance(6.0)
            speaker.speaking = False

        sent = []
        loop, _sw = _loop(self.tmp.name, clock, _wrapped, mode="5s",
                          speaker=speaker, sleep_fn=_sleep,
                          on_auto_send=sent.append, stop_event=stop)
        summary = loop.run(max_turns=1)
        self.assertEqual(sent, ["hello"])
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(summary["heard"], ["hello"])

    def test_pause_while_speaking_never_sends_mid_speech(self):
        """The fix keeps the timer, not the send: while speaking
        is still going, nothing sends — the send waits until
        speaking has ended and a silence listen comes back. The
        buffer is also not cleared by the pause: it is still
        there, waiting, not silently dropped."""
        import threading
        clock = _FakeClock()
        stop = threading.Event()
        speaker = _FakeSpeaker()
        speaker.speaking = True
        sent = []
        sleeps = {"n": 0}

        def _sleep(seconds):
            sleeps["n"] += 1
            clock.advance(6.0)
            if sleeps["n"] >= 2:
                stop.set()

        listen = _ScriptedListen(clock, [], stop_event=stop)
        loop = voicemod.HandsFreeLoop(
            mode="5s", listen_fn=listen, speaker=speaker,
            switches_path=_switches_file(self.tmp.name),
            clock=clock, reply_fn=lambda text: "reply to: " + text,
            on_auto_send=sent.append, stop_event=stop,
            sleep_fn=_sleep)
        loop._buffer = "hello"
        loop._timer.reset()
        summary = loop.run(max_turns=1)
        self.assertEqual(sent, [])
        self.assertEqual(summary["turns"], 0)
        self.assertEqual(loop.buffer, "hello")
        self.assertGreaterEqual(sleeps["n"], 2)


class CliTestCase(unittest.TestCase):
    def test_invalid_mode_rejected(self):
        proc = subprocess.run(
            [sys.executable, "main.py", "voice", "handsfree",
             "--mode", "9s"],
            cwd=str(SOURCE), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid choice", proc.stderr)

    def test_status_prints_handsfree_mode_line(self):
        proc = subprocess.run(
            [sys.executable, "main.py", "voice", "status"],
            cwd=str(SOURCE), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("hands-free mode: 5s", proc.stdout)

    def test_handsfree_refuses_plainly_when_voice_off(self):
        """The shipped switches have Voice OFF, so the gate fires
        before anything is persisted or any mic opens."""
        sw_path = Path(SOURCE / "self" / "switches.json")
        before = sw_path.read_text() if sw_path.exists() else None
        proc = subprocess.run(
            [sys.executable, "main.py", "voice", "handsfree",
             "--mode", "7s"],
            cwd=str(SOURCE), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Voice is OFF", proc.stdout)
        after = sw_path.read_text() if sw_path.exists() else None
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
