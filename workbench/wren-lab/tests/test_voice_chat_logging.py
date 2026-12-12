"""Tests for the voice-loop chat-log hook (V8 fix #3): spoken
confirmations that never pass through ``reply_fn`` must still
land in runs/chat.jsonl.

The gap: in both voice loops the quick voice-note branch speaks
its confirmation through ``speak_fn`` directly, bypassing
``reply_fn`` — and in the CLI the reply logger lives inside
``reply_fn``, while in the GUI hands-free the note branch answers
without calling ``on_auto_send``, so the GUI's chat_turn never
sees the confirmation either. Spoken, then gone. The fix is a
log hook (``log_fn`` / ``chat_log_path``) on both loops: the
confirmation is stored as a helper row first, then spoken. The
same hook logs the loop's stop reason (a bare "stopped" is not
worth a row), and a failed log never breaks the loop.

Stdlib unittest only. No microphone, no speakers, no models:
every listen / reply / speak function is injected, time is a
fake clock, and the memory store is a temp dict patched in —
nothing writes into the tree's real runs/ or self/. Genderless
language throughout. No audio is ever kept.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm  # noqa: E402
from tools import voice as voicemod  # noqa: E402


def _switches_file(tmpdir, voice=True, master=True):
    """A switches file with voice on (unless asked otherwise)."""
    path = Path(tmpdir) / "switches.json"
    path.write_text(json.dumps({
        "master": master, "voice": voice,
        "duplex_listening": False,
    }), encoding="utf-8")
    return str(path)


def _rows(chat_log_path):
    """Chat rows from a jsonl file, [] when it was never written."""
    path = Path(chat_log_path)
    if not path.exists():
        return []
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


class _FakeClock:
    """A clock the test moves by hand."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class _ScriptedListen:
    """An injected listen_fn for the hands-free loop: each call
    advances the fake clock and returns its canned result. When
    the steps run out it sets the stop event and returns silence,
    so a loop under test always terminates."""

    def __init__(self, clock, steps, stop_event=None):
        # steps: list of (advance_seconds, (ok, text, reason))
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
        advance, result = self.steps.pop(0)
        self.clock.advance(advance)
        return result


class _MemoryPatch:
    """Patch the forever store the loops load with a temp dict.

    The loops import forever_memory inside run(), so patching
    the module attributes is seen. The store is one shared dict,
    so a note stored on one turn is listable on the next."""

    def __init__(self):
        self.store = fm.empty_store()
        self.saved = 0

    def __enter__(self):
        self._load = mock.patch.object(
            fm, "load_memories", lambda _path=None: self.store)
        self._save = mock.patch.object(
            fm, "save_memories", lambda _s, _p=None: self._count_save())
        self._load.start()
        self._save.start()
        return self

    def _count_save(self):
        self.saved += 1

    def __exit__(self, *exc):
        self._save.stop()
        self._load.stop()
        return False


class VoiceLoopLoggingTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sw = _switches_file(self.tmp.name, voice=True)
        self.chat_log = str(Path(self.tmp.name) / "chat.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def _loop(self, listen_fn, **kw):
        kw.setdefault("switches_path", self.sw)
        kw.setdefault("reply_fn", lambda text: "Reply to: " + text)
        kw.setdefault("speak_fn", lambda _text: True)
        kw.setdefault("chat_log_path", self.chat_log)
        return voicemod.VoiceLoop(listen_fn=listen_fn, **kw)

    def test_voice_note_confirmation_lands_in_chat_log(self):
        """A spoken "remember this" confirmation is a helper row
        in runs/chat.jsonl — stored before it is spoken."""
        events = []

        def speak_fn(text):
            events.append(("speak", text))
            return True

        def listen_fn(_timeout):
            return True, "remember this: buy more tea", ""

        loop = self._loop(listen_fn, speak_fn=speak_fn)
        with _MemoryPatch():
            summary = loop.run(max_turns=1)
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(summary["spoken"], ["Noted."])
        rows = _rows(self.chat_log)
        self.assertTrue(
            any(r["speaker"] == "helper" and r["text"] == "Noted."
                for r in rows),
            "no helper row for the spoken confirmation: %r" % (rows,))
        # The row is the same shape as every other chat row.
        noted = [r for r in rows if r["text"] == "Noted."][0]
        self.assertEqual(sorted(noted), ["date", "speaker", "text"])
        # Store first, then speak: the log hook ran before the
        # speaker did (proved with a log_fn that records order).
        order = []
        loop2 = self._loop(
            listen_fn,
            speak_fn=lambda t: order.append("speak") or True,
            log_fn=lambda _s, t: order.append("log") or True,
            chat_log_path=None)
        with _MemoryPatch():
            loop2.run(max_turns=1)
        self.assertEqual(order[:2], ["log", "speak"])

    def test_voice_note_list_confirmation_is_logged(self):
        """"What did I note?" is answered out loud too — the
        spoken list lands in the log as a helper row."""
        state = {"n": 0}

        def listen_fn(_timeout):
            state["n"] += 1
            if state["n"] == 1:
                return True, "remember this: buy more tea", ""
            return True, "what did I note?", ""

        spoken = []
        loop = self._loop(
            listen_fn,
            speak_fn=lambda t: spoken.append(t) or True)
        with _MemoryPatch():
            summary = loop.run(max_turns=2)
        self.assertEqual(summary["turns"], 2)
        self.assertEqual(spoken[0], "Noted.")
        self.assertIn("buy more tea", spoken[1])
        rows = _rows(self.chat_log)
        self.assertTrue(
            any(r["speaker"] == "helper"
                and "buy more tea" in r["text"] for r in rows),
            "the spoken notes list was never logged: %r" % (rows,))

    def test_normal_turn_is_not_double_logged_by_the_loop(self):
        """A normal turn's reply is the caller's job (the CLI's
        reply_fn logs it) — the loop's hook must stay silent for
        it, or the history gets the reply twice. Only the stop
        reason is the loop's to log here."""
        logged = []
        loop = self._loop(
            lambda _t: (True, "hello there", ""),
            log_fn=lambda speaker, text: logged.append((speaker, text))
            or True)
        with _MemoryPatch():
            summary = loop.run(max_turns=1)
        self.assertEqual(summary["spoken"], ["Reply to: hello there"])
        self.assertEqual(logged, [("helper", "reached the turn limit (1)")])

    def test_stop_reason_is_logged(self):
        """A dead mic stops the loop with a plain reason — that
        reason is a helper row, and the summary says it landed."""
        loop = self._loop(
            lambda _t: (False, "", "could not open the microphone"))
        with _MemoryPatch():
            summary = loop.run(max_turns=10)
        self.assertEqual(summary["turns"], 0)
        self.assertIn("microphone kept failing", summary["stopped_reason"])
        self.assertTrue(summary["stopped_reason_logged"])
        rows = _rows(self.chat_log)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["speaker"], "helper")
        self.assertIn("microphone kept failing", rows[0]["text"])

    def test_bare_stopped_is_not_logged(self):
        """The owner pressing stop says nothing worth keeping —
        no row is written for a bare "stopped"."""
        loop_holder = {}
        state = {"n": 0}

        def listen_fn(_timeout):
            state["n"] += 1
            if state["n"] >= 2:
                loop_holder["loop"].stop()
            return False, "", ""

        loop = self._loop(listen_fn)
        loop_holder["loop"] = loop
        with _MemoryPatch():
            summary = loop.run(max_turns=5)
        self.assertEqual(summary["stopped_reason"], "stopped")
        self.assertFalse(summary["stopped_reason_logged"])
        self.assertEqual(_rows(self.chat_log), [])

    def test_log_failure_never_breaks_the_loop(self):
        """A log hook that raises (or says no) must not crash the
        loop or lose the owner's words — the turn still speaks,
        and the loop still listens for the next one."""
        def failing_log(_speaker, _text):
            raise OSError("disk full")

        state = {"n": 0}

        def listen_fn(_timeout):
            state["n"] += 1
            if state["n"] == 1:
                return True, "remember this: buy more tea", ""
            return True, "hello there", ""

        spoken = []
        loop = self._loop(
            listen_fn,
            speak_fn=lambda t: spoken.append(t) or True,
            log_fn=failing_log, chat_log_path=None)
        with _MemoryPatch():
            summary = loop.run(max_turns=2)
        self.assertEqual(summary["turns"], 2)
        self.assertEqual(spoken, ["Noted.", "Reply to: hello there"])

        # A log_fn that returns False (refused the row) is the
        # same: speak anyway, keep listening.
        loop2 = self._loop(
            listen_fn,
            speak_fn=lambda t: spoken.append(t) or True,
            log_fn=lambda _s, _t: False, chat_log_path=None)
        state["n"] = 0
        with _MemoryPatch():
            summary2 = loop2.run(max_turns=2)
        self.assertEqual(summary2["turns"], 2)


class HandsFreeLoopLoggingTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sw = _switches_file(self.tmp.name, voice=True)
        self.chat_log = str(Path(self.tmp.name) / "chat.jsonl")
        self.clock = _FakeClock()

    def tearDown(self):
        self.tmp.cleanup()

    def _loop(self, listen, **kw):
        kw.setdefault("switches_path", self.sw)
        kw.setdefault("clock", self.clock)
        kw.setdefault("listen_fn", listen)
        kw.setdefault("reply_fn", lambda text: "reply to: " + text)
        kw.setdefault("speak_fn", lambda _text: True)
        kw.setdefault("chat_log_path", self.chat_log)
        return voicemod.HandsFreeLoop(**kw), self.sw

    def test_handsfree_voice_note_confirmation_is_logged(self):
        """The hands-free note branch answers without calling
        on_auto_send, so the GUI's chat_turn never sees it — the
        loop itself must log the spoken confirmation."""
        import threading
        stop_event = threading.Event()
        listen = _ScriptedListen(self.clock, [
            (0.0, (True, "remember this: buy more tea", "")),
            (6.0, (False, "", "")),
        ], stop_event=stop_event)
        auto_sent = []
        spoken = []
        loop, _sw = self._loop(
            listen,
            speak_fn=lambda t: spoken.append(t) or True,
            on_auto_send=lambda text: auto_sent.append(text),
            stop_event=stop_event)
        with _MemoryPatch():
            summary = loop.run(max_turns=5)
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(spoken, ["Noted."])
        # The note never reached on_auto_send — that is the gap
        # this hook closes, not a path to rely on for logging.
        self.assertEqual(auto_sent, [])
        rows = _rows(self.chat_log)
        self.assertTrue(
            any(r["speaker"] == "helper" and r["text"] == "Noted."
                for r in rows),
            "no helper row for the spoken confirmation: %r" % (rows,))

    def test_handsfree_stop_reason_is_logged(self):
        """A dead mic stops hands-free with a plain reason — that
        reason is a helper row, and the summary says it landed."""
        loop, _sw = self._loop(
            lambda _t: (False, "", "could not open the microphone"))
        with _MemoryPatch():
            summary = loop.run(max_turns=10)
        self.assertEqual(summary["turns"], 0)
        self.assertIn("microphone kept failing", summary["stopped_reason"])
        self.assertTrue(summary["stopped_reason_logged"])
        rows = _rows(self.chat_log)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["speaker"], "helper")
        self.assertIn("microphone kept failing", rows[0]["text"])

    def test_handsfree_log_failure_never_breaks_the_loop(self):
        """A raising log hook in hands-free: the note is still
        spoken, the loop still runs, the owner's words are not
        lost."""
        import threading
        stop_event = threading.Event()
        listen = _ScriptedListen(self.clock, [
            (0.0, (True, "remember this: buy more tea", "")),
            (6.0, (False, "", "")),
        ], stop_event=stop_event)
        spoken = []

        def failing_log(_speaker, _text):
            raise OSError("disk full")

        loop, _sw = self._loop(
            listen,
            speak_fn=lambda t: spoken.append(t) or True,
            log_fn=failing_log, chat_log_path=None,
            stop_event=stop_event)
        with _MemoryPatch():
            summary = loop.run(max_turns=5)
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(spoken, ["Noted."])


if __name__ == "__main__":
    unittest.main()
