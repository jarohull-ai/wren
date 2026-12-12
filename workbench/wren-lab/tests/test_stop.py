"""Stop button + no-timeout behaviour — V8.

Bunny's rule: the brain gets as long as it needs to finish
thinking (no generation timeout), and a generation that only
LOOKS stuck gets a real Stop: press it, the partial reply is
thrown away, and just talk again. The stop only sets an abandon
flag — it never forcibly clears the generation slot, so a second
generation can never start on top of a still-running one.

These tests use fakes, never a real model: a slow fake server
proves the wait and the stop, a dead fake server proves startup
detection still works. Live proof against a real brain is
separate. Genderless language throughout.
"""

import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_multimodel import FAKE_MODELS, make_fake_gguf, make_models_dir
from tools import brain
from tools import ollama
from tools import runner

BASE = Path(__file__).resolve().parent.parent

HANDLE = {"port": 1,
          "server": {"path": "fake-server", "mode": "server"},
          "cmd": ["llama-server", "-m", "fake.gguf"]}


def _completion(text, stop_type="eos", tokens=10):
    return {"content": text, "stop_type": stop_type,
            "timings": {"predicted_n": tokens, "predicted_ms": 100}}


def _start_check_stub():
    """V32 fingerprint pinning refuses sparse fake brains at
    routing time — the same stub the scheduler, parallel-brains
    and multimodel suites use: a file on disk looks whole, a
    missing file still goes through the real check. File
    validation itself stays proven by test_runner with real
    files."""
    real = runner.check_model_file

    def _fake(path):
        try:
            if Path(path).is_file():
                return None
        except Exception:
            pass
        return real(path)

    patcher = mock.patch.object(runner, "check_model_file",
                                side_effect=_fake)
    patcher.start()
    return patcher


class _FakeResp:
    """A urllib response stand-in. read() blocks until the test
    releases it (or close() is called, which is how a stop
    unblocks the reader thread)."""

    def __init__(self, payload, delay=0.0):
        self.payload = payload
        self.delay = delay
        self._done = threading.Event()
        self.closed = False

    def read(self):
        if self.delay:
            time.sleep(self.delay)
        self._done.wait(timeout=30)
        if self.closed:
            raise ValueError("response closed")
        return json.dumps(self.payload).encode()

    def close(self):
        self.closed = True
        self._done.set()

    def release(self):
        self._done.set()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class SlowGenerationTestCase(unittest.TestCase):
    def tearDown(self):
        runner.clear_stop()

    def test_slow_generation_completes_with_no_timeout(self):
        # The old 300s cap would have killed a generation that
        # took longer than 5 minutes. The proof the cap is gone
        # is the timeout value handed to urlopen (None), plus a
        # slow fake server completing at all. A literal 300s
        # wait is not run in this suite — that is the live
        # proof's job, one real 8B generation past 300s.
        seen = {}

        def fake_urlopen(req, timeout=None):
            seen["timeout"] = timeout
            resp = _FakeResp(_completion("The roof is metal.",
                                         stop_type="eos"))
            resp.release()
            return resp

        with mock.patch.object(runner.urllib.request, "urlopen",
                               fake_urlopen):
            out = runner.generate_on_server(
                HANDLE, "What is the roof made of?", 8192, 512)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["text"], "The roof is metal.")
        self.assertIsNone(seen["timeout"])

    def test_slow_server_takes_seconds_and_still_completes(self):
        # A 2s generation (slow brain, quiet machine) completes
        # without any timeout error.
        def fake_urlopen(req, timeout=None):
            resp = _FakeResp(_completion("Slow but finished.",
                                         stop_type="eos"), delay=2.0)
            resp.release()
            return resp

        with mock.patch.object(runner.urllib.request, "urlopen",
                               fake_urlopen):
            out = runner.generate_on_server(
                HANDLE, "Take your time.", 8192, 512)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["text"], "Slow but finished.")


class StopGenerationTestCase(unittest.TestCase):
    def tearDown(self):
        runner.clear_stop()

    def test_stop_stops_a_slow_generation_promptly(self):
        resp = _FakeResp(_completion("half an answer that must "
                                     "never be shown"))
        # The read never finishes on its own: only the stop
        # (via close()) unblocks it.
        with mock.patch.object(runner.urllib.request, "urlopen",
                               lambda req, timeout=None: resp):
            box = {}

            def run():
                box["out"] = runner.generate_on_server(
                    HANDLE, "List every part.", 8192, 512)

            t = threading.Thread(target=run, daemon=True)
            t.start()
            deadline = time.time() + 10
            while not runner.generation_busy() and time.time() < deadline:
                time.sleep(0.05)
            self.assertTrue(runner.generation_busy(),
                            "the generation never started")
            started = time.time()
            runner.request_stop()
            t.join(timeout=10)
            stopped_in = time.time() - started
            self.assertFalse(t.is_alive(), "stop did not end the run")
            self.assertLess(stopped_in, 5,
                            "stop took too long: %.1fs" % stopped_in)
            out = box["out"]
            self.assertFalse(out["ok"])
            self.assertTrue(out.get("stopped"), out)
            self.assertNotIn("text", out,
                             "the partial reply was not discarded")
            self.assertFalse(runner.generation_busy())

    def test_talk_again_after_a_stop_just_works(self):
        # A stop never leaks into the next turn: the next
        # generation clears the flag at its start and runs.
        resp = _FakeResp(_completion("never shown"))
        with mock.patch.object(runner.urllib.request, "urlopen",
                               lambda req, timeout=None: resp):
            box = {}

            def run():
                box["out"] = runner.generate_on_server(
                    HANDLE, "List every part.", 8192, 512)

            t = threading.Thread(target=run, daemon=True)
            t.start()
            deadline = time.time() + 10
            while not runner.generation_busy() and time.time() < deadline:
                time.sleep(0.05)
            runner.request_stop()
            t.join(timeout=10)
            self.assertTrue(box["out"].get("stopped"))

        def fast_urlopen(req, timeout=None):
            r = _FakeResp(_completion("The full answer, this time.",
                                      stop_type="eos"))
            r.release()
            return r

        with mock.patch.object(runner.urllib.request, "urlopen",
                               fast_urlopen):
            out = runner.generate_on_server(
                HANDLE, "Try again, please.", 8192, 512)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["text"], "The full answer, this time.")

    def test_stop_flag_alone_does_not_start_a_second_run(self):
        # generation_busy() is the guard the GUI and CLI use:
        # while one run holds the slot, a second turn waits
        # instead of starting on top of it.
        self.assertFalse(runner.generation_busy())
        with runner._GENERATION_LOCK:
            self.assertTrue(runner.generation_busy())
        self.assertFalse(runner.generation_busy())

    def test_ollama_stop_returns_stopped_not_partial(self):
        started = threading.Event()
        release = threading.Event()

        def fake_post(url, path, payload, timeout=None):
            started.set()
            # Mirrors the real _post's stop awareness: it polls
            # the flag while waiting for the server.
            while not release.wait(timeout=0.1):
                if runner.stop_requested():
                    return None, "__STOPPED__"
            return ({"message": {"content": "half an answer"},
                     "done_reason": "length", "eval_count": 5}, None)

        with mock.patch.object(ollama, "_post", fake_post):
            box = {}

            def run():
                box["out"] = ollama.generate("fake-model",
                                             "List every part.")

            t = threading.Thread(target=run, daemon=True)
            t.start()
            self.assertTrue(started.wait(timeout=10))
            self.assertTrue(runner.generation_busy())
            runner.request_stop()
            t.join(timeout=10)
            self.assertFalse(t.is_alive(), "ollama stop did not end")
            out = box["out"]
            self.assertFalse(out["ok"])
            self.assertTrue(out.get("stopped"), out)
            self.assertNotIn("text", out)


class StartupDetectionTestCase(unittest.TestCase):
    def test_dead_server_reported_promptly_with_exit_code(self):
        # A server that exits during startup is reported at
        # once, with its exit code and the exact command — never
        # waited on for the whole deadline.
        class DeadProc:
            returncode = 1

            def poll(self):
                return 1

        started = time.time()
        err = runner._wait_until_healthy(
            DeadProc(), 12345, ["llama-server", "-m", "bad.gguf"])
        self.assertLess(time.time() - started, 5)
        self.assertIn("exit code 1", err)
        self.assertIn("llama-server -m bad.gguf", err)

    def test_startup_wait_is_generous_not_180s(self):
        # An 8B load alone takes over 120s and can pass 180s
        # under load, so the deadline is 600s. Proven with a
        # fake clock (no 10-minute test): the wait must still
        # be running at 590s of fake time and only give up at
        # 600s.
        class AliveProc:
            def poll(self):
                return None

        clock = [0.0]

        def fake_time():
            clock[0] += 10.0
            return clock[0]

        def fake_urlopen(*a, **k):
            raise ConnectionError("not up yet")

        with mock.patch.object(runner.time, "time", fake_time), \
                mock.patch.object(runner.time, "sleep",
                                  lambda s: None), \
                mock.patch.object(runner.urllib.request, "urlopen",
                                  fake_urlopen):
            err = runner._wait_until_healthy(
                AliveProc(), 12345, ["llama-server", "-m", "slow.gguf"])
        self.assertIn("600s", err)
        self.assertNotIn("180s", err)


class MultimodelStopTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = make_models_dir(
            self.tmp.name,
            ["Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
             "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf"])
        self._check_patcher = _start_check_stub()

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def test_primary_stop_propagates_through_multimodel(self):
        # A stop during the primary pass must reach the caller
        # as "stopped", not as a plain primary failure.
        def fake_run(route, prompt, max_tokens, temperature=0.7):
            return {"ok": False, "error": "stopped by the owner",
                    "stopped": True}

        out = brain.generate_multimodel(
            "design", "How thick should the plate be?",
            models_dir=self.dir, generate_fn=fake_run)
        self.assertFalse(out["ok"])
        self.assertTrue(out.get("stopped"), out)


class CliStopTestCase(unittest.TestCase):
    """Ctrl+C during a CLI talk turn: the CLI stop. Runs the
    real main.py in a copied tree (the integration-test method),
    with a probe that makes the brain raise KeyboardInterrupt
    mid-generation — the same thing a real Ctrl+C does."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "helper"
        shutil.copytree(BASE, self.root, ignore=shutil.ignore_patterns(
            "models", "bin", "runs", "__pycache__", ".git",
            "phase7-scratch", "phase7-clean-test"))
        probe = (
            "import sys\n"
            "sys.path.insert(0, '.')\n"
            "import main as wren_main\n"
            "from tools import brain\n"
            "# No models in the copied tree, so route to a fake\n"
            "# one — the point is the interrupt path, not the\n"
            "# model. generate then raises KeyboardInterrupt,\n"
            "# exactly as a real Ctrl+C does mid-generation.\n"
            "brain.route = lambda *a, **k: {'model': 'fake-1b',\n"
            "                                'tier': 'phone'}\n"
            "def _boom(*a, **k):\n"
            "    raise KeyboardInterrupt()\n"
            "brain.generate = _boom\n"
            "sys.argv = ['main.py', 'talk',\n"
            "            'Hello Wren, this is a stop test.']\n"
            "try:\n"
            "    wren_main.main()\n"
            "except SystemExit as e:\n"
            "    raise SystemExit(e.code)\n")
        (self.root / "stop_probe.py").write_text(probe)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ctrl_c_during_talk_says_stopped_and_loses_nothing(self):
        r = subprocess.run(
            [sys.executable, "stop_probe.py"],
            cwd=str(self.root), capture_output=True, text=True,
            timeout=120)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertIn(runner.STOPPED_TEXT, out)
        # The owner's words were saved before generation: the
        # turn is in the chat log, the stopped note is the
        # helper row, and no partial reply was ever printed.
        rows = (self.root / "runs" / "chat.jsonl").read_text()
        self.assertIn("Hello Wren, this is a stop test.", rows)
        self.assertIn(runner.STOPPED_TEXT, rows)


class GuiStopButtonTestCase(unittest.TestCase):
    """The GUI Stop button: while a generation runs, Send
    becomes Stop; pressing it stops the run, the partial reply
    is thrown away, and Send comes back. Needs a display — run
    under Xvfb; skips plainly without one (like the other GUI
    tests)."""

    def test_send_becomes_stop_and_stop_discards(self):
        import pytest
        from test_chat_layout import _build_window
        from gui import chat as chatmod

        monkeypatch = pytest.MonkeyPatch()
        try:
            root, app = _build_window(monkeypatch)
        except BaseException:
            # BaseException, not Exception: pytest's skip (no
            # display here) is a BaseException, so `except
            # Exception` never caught it — the fake switches
            # from _build_window stayed installed for the rest
            # of the suite run and every later read_switches
            # call returned the fake (avatar on, size half).
            # Found by the V9 clean-copy verification.
            monkeypatch.undo()
            raise
        try:
            app._speak = lambda *a, **k: None  # no TTS in tests
            started = threading.Event()
            release = threading.Event()

            def fake_turn(text, owner_rec=None, name_flow=None):
                # Mirror the real generation contract: hold the
                # slot, clear the flag at the start, honour a
                # stop by returning the stopped reply. Stage 5
                # S7: _send_chat passes owner_rec (the owner
                # recognition coordinator) to chat_turn, so the
                # fake takes it too — and ignores it, like the
                # real turn would for this text. Nov 28, V40.2:
                # _send_chat also passes name_flow (the
                # session-only name book) — the fake takes that
                # too, and ignores it the same way.
                with runner._GENERATION_LOCK:
                    runner.clear_stop()
                    started.set()
                    release.wait(timeout=10)
                    if runner.stop_requested():
                        return {"ok": True,
                                "reply": runner.STOPPED_TEXT,
                                "rule_only": False, "model": "fake",
                                "curiosity": None, "correction": False,
                                "stopped": True, "error": None}
                    # The full reply names the turn it answers,
                    # so the test can tell the stopped turn's
                    # answer (thrown away) from the queued
                    # turn's answer (kept) apart.
                    return {"ok": True,
                            "reply": "A full answer to %r." % text,
                            "rule_only": False, "model": "fake",
                            "curiosity": None, "correction": False,
                            "stopped": False, "error": None}

            monkeypatch.setattr(chatmod, "chat_turn", fake_turn)
            app.chat_entry.insert(0, "Hello, are you there?")
            app._send_chat()
            self.assertTrue(started.wait(timeout=10),
                            "the turn never started")
            root.update_idletasks()
            root.update()
            self.assertEqual(app._send_btn.cget("text"), "\u23f9 Stop")
            # A second send while the brain is busy is QUEUED,
            # not refused and not stacked on top of the running
            # turn (Bunny's queue, Nov 22): it waits in the
            # line and is answered when this reply finishes —
            # nothing dropped. The old "Still thinking"
            # refusal only fires when the line itself is not
            # available.
            app.chat_entry.delete(0, "end")
            app.chat_entry.insert(0, "second turn")
            app._send_chat()
            root.update_idletasks()
            root.update()
            self.assertIn("Saved — I'll answer that when I've "
                          "finished this reply.",
                          app.chat_log.get("1.0", "end"))
            self.assertEqual(app._input_queue.waiting_count(), 1)
            # Press Stop.
            app._stop_chat_generation()
            self.assertTrue(runner.stop_requested())
            release.set()
            # The queued turn's reply has to land in the chat log
            # inside this window. 900 ms was fine solo (19.65 s
            # whole test) but under pack load the box starved and
            # the reply never landed in time — the flake failed
            # in-pack twice (Nov 30, 19:18 and 20:04 runs).
            # 5 s gives the drain room; the window is test-only,
            # the queue behaviour itself is unchanged.
            root.after(5000, root.quit)
            root.mainloop()
            root.update_idletasks()
            root.update()
            log = app.chat_log.get("1.0", "end")
            self.assertIn(runner.STOPPED_TEXT, log)
            # The stopped turn's answer was thrown away — but
            # the queued message was NOT dropped with it: it
            # drained once the brain was free and got its own
            # answer. The stop kills the running reply, not
            # the owner's waiting words.
            self.assertNotIn("A full answer to 'Hello, are you "
                             "there?'.", log)
            self.assertIn("A full answer to 'second turn'.", log)
            self.assertEqual(app._send_btn.cget("text"), "Send")
            self.assertFalse(runner.generation_busy())
        finally:
            runner.clear_stop()
            monkeypatch.undo()
            try:
                root.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
