"""Streaming generation tests — V40.10.

generate_on_server_stream hands sentences to on_sentence as
soon as each one is complete, while the brain is still
generating the next one. The real runner is never called
here: _post_completion_stream is faked with scripted deltas,
so these tests run in seconds and prove the STREAMING —
filter, buffer, leg seam, DONE, ran-out, stop — not that a
model file generates text. Live proof against a real model
is separate. Invented examples only. Genderless language
throughout.
"""

import unittest
from unittest import mock

from tools import brain
from tools import runner

HANDLE = {"port": 1,
          "server": {"path": "fake-server", "mode": "server"},
          "cmd": []}


def _chunk(text, stop_type="eos", truncated=False, tokens=10):
    return {"ok": True, "text": text, "truncated": truncated,
            "stop_type": stop_type, "model_output_tokens": tokens,
            "elapsed_seconds": 0.5}


class FakeStreamPost:
    """Scripted _post_completion_stream: calls on_delta with
    the scripted deltas for each leg, in order, then returns
    the leg's result dict. Each leg is (deltas, result)."""

    def __init__(self, legs):
        self.legs = list(legs)
        self.calls = 0
        self.prompts = []

    def __call__(self, port, prompt, output_reserve, temperature,
                 on_delta, timeout_s=None, grammar=None):
        self.calls += 1
        self.prompts.append(prompt)
        if not self.legs:
            on_delta("And the rest.")
            return _chunk("And the rest.", stop_type="eos")
        deltas, result = self.legs.pop(0)
        for delta in deltas:
            on_delta(delta)
        return result


class StreamGenerateTestCase(unittest.TestCase):
    def test_sentences_arrive_in_order_as_they_complete(self):
        fake = FakeStreamPost([
            (["Hello world. ", "How are you ", "today? ",
              "I am here to help."],
             _chunk("Hello world. How are you today? "
                    "I am here to help.", stop_type="eos")),
        ])
        spoken = []
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, "Say hello.", context=1536, output_reserve=512,
                on_sentence=lambda s, j: spoken.append(s),
                job_id="job-1")
        self.assertTrue(out["ok"])
        self.assertTrue(out["streamed"])
        self.assertEqual(spoken, ["Hello world.", "How are you today?",
                                  "I am here to help."])
        self.assertEqual(out["sentences_spoken"], 3)
        self.assertIn("Hello world.", out["text"])
        self.assertIn("I am here to help.", out["text"])
        self.assertFalse(out["think_only"])

    def test_think_tags_never_reach_a_sentence(self):
        fake = FakeStreamPost([
            (["Hello <think>should I be careful</think> world. ",
              "The answer is 42."],
             _chunk("Hello <think>should I be careful</think> world. "
                    "The answer is 42.", stop_type="eos")),
        ])
        spoken = []
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, "Say hello.", context=1536, output_reserve=512,
                on_sentence=lambda s, j: spoken.append(s))
        self.assertTrue(out["ok"])
        for sentence in spoken:
            self.assertNotIn("<think>", sentence)
            self.assertNotIn("careful", sentence)
        self.assertNotIn("<think>", out["text"])
        self.assertNotIn("careful", out["text"])

    def test_split_think_tag_across_deltas_is_still_caught(self):
        fake = FakeStreamPost([
            (["Hello <thi", "nk>secret</th", "ink> world."],
             _chunk("Hello <think>secret</think> world.",
                    stop_type="eos")),
        ])
        spoken = []
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, "Say hello.", context=1536, output_reserve=512,
                on_sentence=lambda s, j: spoken.append(s))
        self.assertTrue(out["ok"])
        self.assertNotIn("secret", out["text"])
        self.assertEqual(spoken, ["Hello  world."])

    def test_think_only_reply_is_an_honest_failure(self):
        fake = FakeStreamPost([
            (["<think>all thinking, no answer</think>"],
             _chunk("<think>all thinking, no answer</think>",
                    stop_type="eos")),
        ])
        spoken = []
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, "Say hello.", context=1536, output_reserve=512,
                on_sentence=lambda s, j: spoken.append(s))
        self.assertFalse(out["ok"])
        self.assertTrue(out["think_only"])
        self.assertEqual(spoken, [])
        self.assertIn("private thinking", out["error"])

    def test_partial_sentence_carries_across_legs(self):
        fake = FakeStreamPost([
            (["The meeting is at thr"],
             _chunk("The meeting is at thr", stop_type="limit",
                    tokens=40)),
            (["ee o'clock. See you there."],
             _chunk("ee o'clock. See you there.", stop_type="eos")),
        ])
        spoken = []
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, "When is the meeting?", context=1536,
                output_reserve=512,
                on_sentence=lambda s, j: spoken.append(s))
        self.assertTrue(out["ok"])
        self.assertEqual(out["continuations_used"], 1)
        self.assertEqual(spoken, ["The meeting is at three o'clock.",
                                  "See you there."])
        self.assertIn("three o'clock", out["text"])

    def test_continuation_overlap_is_not_spoken_twice(self):
        # Leg 2 re-says the last words of leg 1; the seam
        # drops the repeat before anyone hears it.
        fake = FakeStreamPost([
            (["The meeting is at three o'clock."],
             _chunk("The meeting is at three o'clock.",
                    stop_type="limit", tokens=40)),
            (["three o'clock. See you there."],
             _chunk("three o'clock. See you there.",
                    stop_type="eos")),
        ])
        spoken = []
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, "When is the meeting?", context=1536,
                output_reserve=512,
                on_sentence=lambda s, j: spoken.append(s))
        self.assertTrue(out["ok"])
        self.assertEqual(spoken, ["The meeting is at three o'clock.",
                                  "See you there."])
        self.assertEqual(out["text"].count("three o'clock"), 1)

    def test_done_leg_ends_cleanly_without_speaking_done(self):
        fake = FakeStreamPost([
            (["The list is done."],
             _chunk("The list is done.", stop_type="limit",
                    tokens=40)),
            (["DONE"],
             _chunk("DONE", stop_type="eos")),
        ])
        spoken = []
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512,
                on_sentence=lambda s, j: spoken.append(s))
        self.assertTrue(out["ok"])
        self.assertFalse(out["ran_out_of_room"])
        self.assertEqual(spoken, ["The list is done."])
        self.assertNotIn("DONE", out["text"])

    def test_ran_out_drops_the_half_sentence(self):
        fake = FakeStreamPost([
            (["First sentence. Second half"],
             _chunk("First sentence. Second half", stop_type="limit",
                    tokens=40)),
        ])
        spoken = []
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, "Tell me a lot.", context=1536,
                output_reserve=512, max_continuations=0,
                on_sentence=lambda s, j: spoken.append(s))
        self.assertTrue(out["ok"])
        self.assertTrue(out["ran_out_of_room"])
        self.assertEqual(spoken[0], "First sentence.")
        # The half sentence is never spoken; the ran-out note
        # is spoken as a complete sentence of its own.
        self.assertNotIn("Second half", " ".join(spoken[:-1]))
        self.assertIn("ran out of room", spoken[-1])
        self.assertIn("ran out of room", out["text"])

    def test_stop_mid_stream_keeps_what_was_said(self):
        class StoppingPost(FakeStreamPost):
            def __call__(self, port, prompt, output_reserve,
                         temperature, on_delta, timeout_s=None,
                         grammar=None):
                on_delta("Hello world. ")
                on_delta("How are you ")
                raise runner.GenerationStopped(
                    "Generation stopped by the owner.")

        spoken = []
        with mock.patch("tools.runner._post_completion_stream",
                        StoppingPost([])):
            out = runner.generate_on_server_stream(
                HANDLE, "Say hello.", context=1536, output_reserve=512,
                on_sentence=lambda s, j: spoken.append(s))
        self.assertFalse(out["ok"])
        self.assertTrue(out["stopped"])
        self.assertEqual(spoken, ["Hello world."])
        self.assertIn("Hello world.", out["text"])

    def test_no_sentence_callback_still_returns_merged_text(self):
        fake = FakeStreamPost([
            (["Hello world. How are you?"],
             _chunk("Hello world. How are you?", stop_type="eos")),
        ])
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, "Say hello.", context=1536, output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertEqual(out["sentences_spoken"], 0)
        self.assertIn("Hello world.", out["text"])

    def test_stream_continuation_compresses_to_free_room(self):
        # V40.10 compress-instead-of-drop, streamed: the same
        # hook as the non-streamed path — when the context
        # fills mid-reply, the oldest turns fold into a
        # summary to free room, and the reply continues where
        # it stopped. The continuation prompt carries the
        # summary plus the newest request lines, exact.
        req_l1 = ("List the shelter parts with sizes, giving the "
                  "length of each piece of wood in metres and saying "
                  "what part of the shelter it is for, starting with "
                  "the longer walls, painted red.")
        req_l2 = ("Then list the shorter wall pieces the same way, "
                  "with their lengths in metres and what part of the "
                  "shelter each one is for, after the longer walls "
                  "are done, painted blue.")
        req_l3 = ("Then say what the roof is made of and how it is "
                  "fixed to the top of the walls, in a full sentence "
                  "of its own at the very end of the list, please.")
        req_l4 = ("Use whole sentences throughout and do not add "
                  "anything else at all beyond the parts, their "
                  "sizes, and the roof, with no extra greeting or "
                  "closing line.")
        user_text = ("Things I remember that may be relevant:\n"
                     "- old note one\n\n" + "\n".join(
                         [req_l1, req_l2, req_l3, req_l4]))
        long_chunk1 = (
            "- 2 pieces of wood, each 5 metres long, for the longer "
            "walls.\n- 2 pieces of wood, each 4 metres long, for the "
            "shorter walls.\n- 2 pieces of wood, each 3 metres long, "
            "for the roof beams, and")
        long_chunk2 = (
            " 2 pieces of wood, each 2 metres long, for the roof "
            "struts. The roof is metal.")
        # Guard the setup: the first prompt fits the 320-token
        # budget, and the plain continuation prompt does not.
        first = runner.build_prompt(runner.SYSTEM_PROMPT, user_text)
        self.assertLessEqual(len(first) // 4, 832 - 512)
        plain, plain_err = runner._continuation_prompt(
            user_text, long_chunk1, 832, 512)
        self.assertIsNone(plain)
        self.assertIn("does not fit", plain_err)
        fake = FakeStreamPost([
            ([long_chunk1],
             _chunk(long_chunk1, stop_type="limit", tokens=40)),
            ([long_chunk2],
             _chunk(long_chunk2, stop_type="eos", tokens=12)),
        ])
        spoken = []
        with mock.patch("tools.runner._post_completion_stream", fake):
            out = runner.generate_on_server_stream(
                HANDLE, user_text, context=832, output_reserve=512,
                on_sentence=lambda s, j: spoken.append(s))
        self.assertTrue(out["ok"])
        self.assertEqual(out["continuations_used"], 1)
        self.assertEqual(fake.calls, 2)
        self.assertTrue(out.get("context_compressed"))
        self.assertEqual(out.get("compressions_used"), 1)
        self.assertFalse(out["ran_out_of_room"])
        self.assertNotIn("ran out of room", out["text"])
        self.assertTrue(out["text"].rstrip().endswith(
            "The roof is metal."))
        cont_prompt = fake.prompts[1]
        self.assertIn("[Earlier, in short:", cont_prompt)
        self.assertIn(req_l3, cont_prompt)
        self.assertIn(req_l4, cont_prompt)
        self.assertNotIn("painted red", cont_prompt)
        self.assertNotIn("painted blue", cont_prompt)


def _fake_route(*args, **kwargs):
    return {"model": "fake-brain",
            "on_disk": {"path": "/fake/models/brain.gguf"},
            "output_reserve": 512,
            "context": 4096,
            "tier": "small"}


class ChatThinkStripTestCase(unittest.TestCase):
    """brain.generate("chat", ...) strips <think> markup from
    the reply — the chat path, not just the label path."""

    def _generate_chat(self, fake_text):
        fake_server = lambda *a, **k: {
            "ok": True, "text": fake_text, "truncated": False,
            "stop_type": "eos", "model_output_tokens": 10,
            "elapsed_seconds": 0.5}
        with mock.patch("tools.brain.route", _fake_route), \
                mock.patch("tools.runner.generate_with_server",
                           fake_server):
            return brain.generate("chat", "Hello there.")

    def test_chat_reply_strips_think_block(self):
        out = self._generate_chat(
            "<think>should I be careful here</think> Hello there.")
        self.assertTrue(out["ok"])
        self.assertNotIn("<think>", out["text"])
        self.assertNotIn("careful", out["text"])
        self.assertIn("Hello there.", out["text"])

    def test_chat_reply_all_think_is_an_honest_failure(self):
        out = self._generate_chat("<think>all thinking</think>")
        self.assertFalse(out["ok"])
        self.assertIn("private thinking", out["error"])

    def test_chat_reply_without_think_is_untouched(self):
        out = self._generate_chat("Hello there, good to see you.")
        self.assertTrue(out["ok"])
        self.assertEqual(out["text"], "Hello there, good to see you.")


class SpeakStreamTestCase(unittest.TestCase):
    """Speaker.speak_stream speaks sentences from a queue as
    they arrive, drops a cancelled job's words, and waits in
    silence when the brain is slow."""

    def _run_stream(self, speaker, q, job_id="job-1",
                    job_is_current=None):
        import threading
        result = {}

        def _run():
            result["ok"] = speaker.speak_stream(
                q, job_id=job_id, job_is_current=job_is_current)

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        return thread, result

    def test_sentences_spoken_in_order_then_queue_closes(self):
        import queue as queue_mod
        from tools import voice as voicemod
        speaker = voicemod.Speaker()
        spoken = []
        speaker._speak_fn = lambda s: spoken.append(s) or True
        q = queue_mod.Queue()
        thread, result = self._run_stream(speaker, q)
        q.put(("Hello world.", "job-1"))
        q.put(("How are you?", "job-1"))
        q.put(None)
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertTrue(result["ok"])
        self.assertEqual(spoken, ["Hello world.", "How are you?"])

    def test_wrong_job_sentence_is_dropped(self):
        import queue as queue_mod
        from tools import voice as voicemod
        speaker = voicemod.Speaker()
        spoken = []
        speaker._speak_fn = lambda s: spoken.append(s) or True
        q = queue_mod.Queue()
        thread, result = self._run_stream(speaker, q, job_id="job-1")
        q.put(("Hello world.", "job-1"))
        q.put(("Stale words from a cancelled job.", "job-0"))
        q.put(("How are you?", "job-1"))
        q.put(None)
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertTrue(result["ok"])
        self.assertEqual(spoken, ["Hello world.", "How are you?"])

    def test_stop_ends_the_stream(self):
        import queue as queue_mod
        from tools import voice as voicemod
        speaker = voicemod.Speaker()
        spoken = []
        speaker._speak_fn = lambda s: spoken.append(s) or True
        q = queue_mod.Queue()
        thread, result = self._run_stream(speaker, q)
        q.put(("Hello world.", "job-1"))
        # Let the first sentence land, then stop.
        import time
        deadline = time.time() + 5
        while len(spoken) < 1 and time.time() < deadline:
            time.sleep(0.05)
        speaker.stop()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(result["ok"])
        self.assertEqual(spoken, ["Hello world."])

    def test_superseded_job_ends_the_stream(self):
        import queue as queue_mod
        from tools import voice as voicemod
        speaker = voicemod.Speaker()
        spoken = []
        speaker._speak_fn = lambda s: spoken.append(s) or True
        q = queue_mod.Queue()
        current = {"job": "job-1"}
        thread, result = self._run_stream(
            speaker, q,
            job_is_current=lambda j: current["job"] == j)
        q.put(("Hello world.", "job-1"))
        import time
        deadline = time.time() + 5
        while len(spoken) < 1 and time.time() < deadline:
            time.sleep(0.05)
        current["job"] = "job-2"
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(result["ok"])
        self.assertEqual(spoken, ["Hello world."])

    def test_speak_failure_returns_false_with_error(self):
        import queue as queue_mod
        from tools import voice as voicemod
        speaker = voicemod.Speaker()

        def _failing(sentence):
            raise RuntimeError("no voice")

        speaker._speak_fn = _failing
        q = queue_mod.Queue()
        thread, result = self._run_stream(speaker, q)
        q.put(("Hello world.", "job-1"))
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(result["ok"])
        self.assertIn("voice engine failed", speaker.last_error)


class BrainGenerateStreamTestCase(unittest.TestCase):
    """brain.generate_stream: the streaming twin of generate()'s
    single-model llama path — same route/fit/guide, sentences
    out as they finish. The runner is faked; the routing and
    the guide are real enough to prove the wiring."""

    def _fake_route(self):
        return {"task": "chat", "slot": "brain",
                "model": "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf",
                "file": "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf",
                "tier": "small", "context": 4096,
                "output_reserve": 512,
                "prompt_budget": 3584, "backend": "llama",
                "on_disk": {"path": "/tmp/fake-4b.gguf"},
                "status": "routed to the 4B starter"}

    def test_stream_calls_runner_and_returns_merged_text(self):
        seen = []

        def _fake_stream(model_path, fitted, context, reserve,
                         temperature=0.7, on_sentence=None, job_id=None):
            for sentence in ("Hello there.", "How are you?"):
                on_sentence(sentence, job_id)
            return {"ok": True, "text": "Hello there. How are you?",
                    "streamed": True, "sentences_spoken": 2,
                    "think_only": False}

        with mock.patch.object(brain, "route",
                               return_value=self._fake_route()), \
                mock.patch.object(brain, "local_runner",
                                  return_value="llama"), \
                mock.patch.object(runner, "generate_with_server_stream",
                                  side_effect=_fake_stream):
            out = brain.generate_stream(
                "chat", "Hello",
                lambda s, j: seen.append((s, j)), job_id="job-1")
        self.assertTrue(out.get("ok"))
        self.assertTrue(out.get("streamed"))
        self.assertEqual(out.get("text"), "Hello there. How are you?")
        self.assertEqual(out.get("sentences_spoken"), 2)
        self.assertEqual(out.get("multimodel", {}).get("mode"), "single")
        self.assertEqual(
            [s for s, _j in seen], ["Hello there.", "How are you?"])
        self.assertTrue(all(j == "job-1" for _s, j in seen))

    def test_stream_needs_a_callback(self):
        out = brain.generate_stream("chat", "Hello", None)
        self.assertFalse(out.get("ok"))
        self.assertIn("on_sentence", out.get("error", ""))

    def test_stream_refuses_gpt4all_plainly(self):
        with mock.patch.object(brain, "local_runner",
                               return_value="gpt4all"):
            out = brain.generate_stream(
                "chat", "Hello", lambda s, j: None)
        self.assertFalse(out.get("ok"))
        self.assertIn("GPT4All", out.get("error", ""))

    def test_stream_no_brain_is_an_honest_error(self):
        with mock.patch.object(
                brain, "route",
                return_value={"model": None,
                              "status": "no brain is loaded"}), \
                mock.patch.object(brain, "local_runner",
                                  return_value="llama"):
            out = brain.generate_stream(
                "chat", "Hello", lambda s, j: None)
        self.assertFalse(out.get("ok"))
        self.assertIn("no brain", out.get("error", ""))


class VoiceBrainReplyStreamTestCase(unittest.TestCase):
    """voice._brain_reply_stream: same persona kernel as
    _brain_reply, streamed — and the identity guard runs per
    sentence, before it is handed over."""

    def _fake_generate_stream(self, sentences, merged):
        def _fake(task, prompt, on_sentence, job_id=None,
                  max_tokens=None):
            for sentence in sentences:
                on_sentence(sentence, job_id)
            return {"ok": True, "text": merged, "streamed": True,
                    "sentences_spoken": len(sentences),
                    "think_only": False}
        return _fake

    def test_sentences_are_guarded_before_handover(self):
        from tools import voice as voicemod
        handed = []
        fake = self._fake_generate_stream(
            ["Hi, I'm Bunny.", "How are you?"],
            "Hi, I'm Bunny. How are you?")
        with mock.patch.object(brain, "generate_stream",
                               side_effect=fake), \
                mock.patch.object(voicemod, "_brain_reply",
                                  return_value="unused"):
            # The owner name is Bunny (the guard's ground):
            # the self-claim in the first sentence must be
            # corrected to Wren's name BEFORE it is handed over.
            import tools.forever_memory as fmmod
            with mock.patch.object(fmmod, "owner_name",
                                   return_value="Bunny"), \
                    mock.patch.object(fmmod, "app_name",
                                      return_value="Wren"), \
                    mock.patch.object(fmmod, "app_names",
                                      return_value=["Wren"]):
                out = voicemod._brain_reply_stream(
                    "Hello", lambda s, j: handed.append(s),
                    job_id="job-1")
        self.assertTrue(out.get("ok"))
        self.assertEqual(len(handed), 2)
        self.assertNotIn("Bunny", handed[0])
        self.assertIn("Wren", handed[0])
        self.assertNotIn("Bunny", out.get("text", ""))

    def test_stream_failure_is_an_honest_error_dict(self):
        from tools import voice as voicemod

        def _failing(task, prompt, on_sentence, job_id=None,
                     max_tokens=None):
            raise RuntimeError("no server")

        with mock.patch.object(brain, "generate_stream",
                               side_effect=_failing):
            out = voicemod._brain_reply_stream(
                "Hello", lambda s, j: None, job_id="job-1")
        self.assertFalse(out.get("ok"))
        self.assertTrue(out.get("streamed"))


if __name__ == "__main__":
    unittest.main()
