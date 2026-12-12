"""Continuation ("think again, post the rest") tests — V8.

A long brain reply that hits the output reserve is resumed and
finished instead of being left cut off mid-sentence. The real
runner is never called here: _post_completion is faked with
scripted chunks, so these tests run in seconds and prove the
LOOP — detection, resume, join, cap — not that a model file
generates text. Live proof against a real model is separate.
Invented examples only. Genderless language throughout.
"""

import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from tools import brain
from tools import ollama
from tools import runner

BASE = Path(__file__).resolve().parent.parent

HANDLE = {"port": 1,
          "server": {"path": "fake-server", "mode": "server"},
          "cmd": []}

CHUNK1 = ("- 2 pieces of wood, each 5 metres long, for the longer "
          "walls.\n- 2 pieces of wood, each")
CHUNK2 = " 4 metres long, for the shorter walls. The roof is metal."
DONE_TEXT = "DONE"


def _chunk(text, stop_type="eos", truncated=False, tokens=10):
    return {"ok": True, "text": text, "truncated": truncated,
            "stop_type": stop_type, "model_output_tokens": tokens,
            "elapsed_seconds": 0.5}


class FakePost:
    """Scripted _post_completion: returns the chunks in order,
    records every prompt it was given."""

    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.prompts = []
        self.timeouts = []
        self.calls = 0

    def __call__(self, port, prompt, output_reserve, temperature,
                 timeout_s):
        self.calls += 1
        self.prompts.append(prompt)
        self.timeouts.append(timeout_s)
        if not self.chunks:
            return _chunk("And the rest.", stop_type="eos")
        return self.chunks.pop(0)


class CutOffDetectionTestCase(unittest.TestCase):
    def test_limit_mid_sentence_is_cut_off(self):
        self.assertTrue(runner.is_cut_off(
            CHUNK1, truncated=False, stop_type="limit",
            predicted_n=40, output_reserve=40))

    def test_old_truncated_flag_still_counts(self):
        # Older servers set `truncated` with no stop_type.
        self.assertTrue(runner.is_cut_off(
            CHUNK1, truncated=True, stop_type=None))

    def test_limit_with_clean_ending_is_still_cut_off(self):
        # A capped chunk that ends with a full stop is still
        # cut off: the server says the model never emitted a
        # stop token. Proven live — a 60-token chunk ended
        # "II." at the cap and was an empty section header,
        # the answer plainly unfinished. The DONE reply in
        # the continuation prompt is the guard, not the
        # punctuation.
        self.assertTrue(runner.is_cut_off(
            "The roof is metal.", truncated=False,
            stop_type="limit", predicted_n=40, output_reserve=40))

    def test_natural_eos_is_never_cut_off(self):
        self.assertFalse(runner.is_cut_off(
            "The roof is metal.", truncated=False, stop_type="eos",
            predicted_n=11, output_reserve=512))
        self.assertFalse(runner.is_cut_off(
            "The roof is metal", truncated=False, stop_type="word",
            predicted_n=11, output_reserve=512))

    def test_token_count_fallback_without_stop_type(self):
        # No stop_type at all: predicted tokens reaching
        # n_predict is a cut-off, whatever the ending.
        self.assertTrue(runner.is_cut_off(
            CHUNK1, truncated=False, stop_type=None,
            predicted_n=512, output_reserve=512))
        self.assertTrue(runner.is_cut_off(
            "The roof is metal.", truncated=False, stop_type=None,
            predicted_n=512, output_reserve=512))
        self.assertFalse(runner.is_cut_off(
            CHUNK1, truncated=False, stop_type=None,
            predicted_n=11, output_reserve=512))

    def test_empty_text_at_cap_is_cut_off(self):
        self.assertTrue(runner.is_cut_off(
            "", truncated=False, stop_type="limit"))


class ContinuationLoopTestCase(unittest.TestCase):
    def test_long_answer_completes_across_continuations(self):
        fake = FakePost([
            _chunk(CHUNK1, stop_type="limit", tokens=40),
            _chunk(CHUNK2, stop_type="eos", tokens=12),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the shelter parts with sizes.",
                context=1536, output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertIn("longer walls", out["text"])
        self.assertIn("shorter walls", out["text"])
        self.assertIn("The roof is metal.", out["text"])
        self.assertFalse(out["truncated"])
        self.assertFalse(out["ran_out_of_room"])
        self.assertEqual(out["continuations_used"], 1)
        self.assertEqual(fake.calls, 2)
        # The continuation prompt is assistant-prefill: the
        # request, then the tail of what was already said as
        # the assistant's own unfinished words — no fresh
        # instruction for the model to misread.
        self.assertIn("List the shelter parts", fake.prompts[1])
        self.assertIn("longer walls", fake.prompts[1])
        self.assertTrue(fake.prompts[1].endswith(
            "each 5 metres long, for the longer walls.\n"
            "- 2 pieces of wood, each"))
        self.assertNotIn("Continue from exactly", fake.prompts[1])

    def test_leg_sizes_record_every_leg(self):
        # Fixer #6: the result carries one leg size per
        # generation leg, in order — the first chunk, then
        # one entry per continuation pass — so the run log
        # can say how the answer was built.
        fake = FakePost([
            _chunk(CHUNK1, stop_type="limit", tokens=40),
            _chunk(CHUNK2, stop_type="eos", tokens=12),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the shelter parts with sizes.",
                context=1536, output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertEqual(out["continuations_used"], 1)
        # CHUNK2 has a leading space the runner strips before
        # recording its size; CHUNK1 has none.
        self.assertEqual(out["leg_sizes"], [len(CHUNK1),
                                            len(CHUNK2.strip())])
        self.assertEqual(len(out["leg_sizes"]),
                         out["continuations_used"] + 1)

    def test_leg_sizes_record_a_done_leg_as_zero(self):
        # A continuation pass that fetched only DONE added
        # nothing — it still counts as a leg (the cap counts
        # passes attempted), with size 0.
        fake = FakePost([
            _chunk(CHUNK1, stop_type="limit", tokens=40),
            _chunk(DONE_TEXT, stop_type="eos"),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the shelter parts with sizes.",
                context=1536, output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertEqual(out["continuations_used"], 1)
        self.assertEqual(out["leg_sizes"], [len(CHUNK1), 0])

    def test_natural_finish_is_not_continued(self):
        fake = FakePost([_chunk("The roof is metal.",
                                stop_type="eos")])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "What is the roof made of?",
                context=1536, output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertEqual(out["text"], "The roof is metal.")
        self.assertEqual(out["continuations_used"], 0)
        self.assertEqual(fake.calls, 1)

    def test_cap_stops_a_runaway(self):
        fake = FakePost([
            _chunk("part one, and", stop_type="limit", tokens=40),
            _chunk("part two, and", stop_type="limit", tokens=40),
            _chunk("part three, and", stop_type="limit", tokens=40),
            _chunk("part four, and", stop_type="limit", tokens=40),
            _chunk("part five, and", stop_type="limit", tokens=40),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512, max_continuations=3)
        self.assertTrue(out["ok"])
        self.assertTrue(out["truncated"])
        self.assertTrue(out["ran_out_of_room"])
        self.assertEqual(out["continuations_used"], 3)
        # One first chunk plus exactly three continuations.
        self.assertEqual(fake.calls, 4)
        self.assertIn("ran out of room", out["text"])
        self.assertIn("smaller piece", out["text"])

    def test_done_chunk_ends_the_loop_without_appending(self):
        fake = FakePost([
            _chunk(CHUNK1, stop_type="limit", tokens=40),
            _chunk(DONE_TEXT, stop_type="eos"),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertNotIn("DONE", out["text"])
        self.assertFalse(out["truncated"])
        self.assertEqual(out["continuations_used"], 1)

    def test_repeated_words_are_not_doubled(self):
        fake = FakePost([
            _chunk("The frame uses posts and",
                   stop_type="limit", tokens=40),
            _chunk("posts and beams. The roof is metal.",
                   stop_type="eos"),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "Describe the frame.", context=1536,
                output_reserve=512)
        self.assertEqual(
            out["text"],
            "The frame uses posts and beams. The roof is metal.")
        self.assertEqual(out["continuations_used"], 1)

    def test_continuation_failure_keeps_what_was_said(self):
        def failing(port, prompt, output_reserve, temperature,
                    timeout_s):
            if not hasattr(failing, "seen"):
                failing.seen = 0
            failing.seen += 1
            if failing.seen == 1:
                return _chunk(CHUNK1, stop_type="limit", tokens=40)
            raise ConnectionError("server went away")
        with mock.patch("tools.runner._post_completion", failing):
            out = runner.generate_on_server(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertIn("longer walls", out["text"])
        self.assertTrue(out["ran_out_of_room"])
        self.assertIn("ran out of room", out["text"])
        # The run log says why it stopped early, not just
        # that it did.
        self.assertIn("server went away",
                      out.get("ran_out_reason") or "")

    def test_empty_eos_continuation_ends_cleanly(self):
        # Fixer #6, live 8B finding (2026-11-11): the cap hit
        # exactly as the list finished (item 25, the last one),
        # so the loop asked for one more leg — and the model
        # stopped at once with nothing to add (empty content,
        # stop_type "eos"). That is a finished answer, not a
        # run-out: no ran-out note, not truncated, and the
        # legs list keeps continuations_used + 1 entries.
        def empty_eos(port, prompt, output_reserve, temperature,
                      timeout_s):
            if not hasattr(empty_eos, "seen"):
                empty_eos.seen = 0
            empty_eos.seen += 1
            if empty_eos.seen == 1:
                return _chunk(CHUNK1, stop_type="limit", tokens=40)
            return {"ok": False,
                    "error": "llama-server returned empty content. "
                             "No text was faked in its place.",
                    "empty": True, "stop_type": "eos", "raw": {}}
        with mock.patch("tools.runner._post_completion", empty_eos):
            out = runner.generate_on_server(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertIn("longer walls", out["text"])
        self.assertFalse(out["truncated"])
        self.assertFalse(out["ran_out_of_room"])
        self.assertNotIn("ran out of room", out["text"])
        self.assertIsNone(out.get("ran_out_reason"))
        self.assertEqual(out["continuations_used"], 0)
        self.assertEqual(out["leg_sizes"], [len(CHUNK1)])

    def test_empty_non_eos_continuation_still_runs_out(self):
        # The same empty reply WITHOUT the model's own stop
        # signal is not a finished answer — it stays a
        # ran-out, with the reason recorded.
        def empty_limit(port, prompt, output_reserve, temperature,
                        timeout_s):
            if not hasattr(empty_limit, "seen"):
                empty_limit.seen = 0
            empty_limit.seen += 1
            if empty_limit.seen == 1:
                return _chunk(CHUNK1, stop_type="limit", tokens=40)
            return {"ok": False,
                    "error": "llama-server returned empty content. "
                             "No text was faked in its place.",
                    "empty": True, "stop_type": "limit", "raw": {}}
        with mock.patch("tools.runner._post_completion", empty_limit):
            out = runner.generate_on_server(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertTrue(out["ran_out_of_room"])
        self.assertIn("ran out of room", out["text"])
        self.assertIn("empty content",
                      out.get("ran_out_reason") or "")

    def test_single_shot_opt_out(self):
        fake = FakePost([_chunk(CHUNK1, stop_type="limit",
                                tokens=40)])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512, max_continuations=0)
        self.assertTrue(out["truncated"])
        self.assertEqual(fake.calls, 1)


class ContinuationPromptTestCase(unittest.TestCase):
    def test_prompt_carries_request_not_memories(self):
        prompt = runner.build_continuation_prompt(
            "Things I remember that may be relevant:\n"
            "- old note one\n- old note two\n\n"
            "List the shelter parts with sizes.",
            CHUNK1)
        self.assertIn("List the shelter parts", prompt)
        self.assertNotIn("old note one", prompt)
        self.assertIn("longer walls", prompt)
        # Prefill: the prompt ENDS with the partial answer's
        # tail, after the assistant marker.
        self.assertTrue(prompt.endswith(CHUNK1))
        self.assertIn("<|im_start|>assistant\n", prompt)

    def test_prompt_fits_the_phone_budget(self):
        prompt, err = runner._continuation_prompt(
            "List the shelter parts with sizes.",
            "x" * 20000, context=1536, output_reserve=512)
        self.assertIsNone(err)
        self.assertLessEqual(len(prompt) // 4, 1536 - 512)


class TierScaledLegCapTestCase(unittest.TestCase):
    def test_leg_cap_scales_by_reserve(self):
        # Small brains get smaller chunks and MORE legs; bigger
        # brains get more room per leg. Every tier can produce
        # about the same total answer (~3000 tokens).
        self.assertEqual(runner.continuations_for_reserve(512), 5)
        self.assertEqual(runner.continuations_for_reserve(768), 3)
        self.assertEqual(runner.continuations_for_reserve(1024), 2)
        # An unknown reserve falls back to the plain default.
        self.assertEqual(runner.continuations_for_reserve(999), 3)
        self.assertEqual(runner.continuations_for_reserve(None), 3)

    def test_phone_tier_gets_five_legs_by_default(self):
        fake = FakePost([
            _chunk("part %d " % i, stop_type="limit", tokens=40)
            for i in range(6)])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertTrue(out["ran_out_of_room"])
        self.assertEqual(out["continuations_used"], 5)
        # One first chunk plus exactly five continuations.
        self.assertEqual(fake.calls, 6)

    def test_large_tier_gets_two_legs_by_default(self):
        fake = FakePost([
            _chunk("part %d " % i, stop_type="limit", tokens=40)
            for i in range(4)])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the parts.", context=16384,
                output_reserve=1024)
        self.assertTrue(out["ok"])
        self.assertTrue(out["ran_out_of_room"])
        self.assertEqual(out["continuations_used"], 2)
        # One first chunk plus exactly two continuations.
        self.assertEqual(fake.calls, 3)

    def test_explicit_cap_still_wins_over_the_tier_default(self):
        fake = FakePost([
            _chunk("part %d " % i, stop_type="limit", tokens=40)
            for i in range(4)])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512, max_continuations=1)
        self.assertEqual(out["continuations_used"], 1)
        self.assertEqual(fake.calls, 2)


class GgufMeasurementTestCase(unittest.TestCase):
    def test_real_1b_file_measures_1_24b(self):
        path = BASE / "models" / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"
        if not path.exists():
            self.skipTest("1B model file not on disk here")
        got = brain.gguf_parameter_count(str(path))
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["parameters"], 1235818528)
        self.assertEqual(got["architecture"], "llama")

    def test_tier_boundaries(self):
        self.assertEqual(brain.tier_for_parameters(1_240_000_000),
                         "phone")
        self.assertEqual(brain.tier_for_parameters(3_210_000_000),
                         "small")
        self.assertEqual(brain.tier_for_parameters(8_030_000_000),
                         "medium")
        self.assertEqual(brain.tier_for_parameters(14_000_000_000),
                         "large")
        self.assertEqual(brain.tier_for_parameters(2_000_000_000),
                         "small")
        self.assertEqual(brain.tier_for_parameters(10_000_000_000),
                         "large")

    def test_fake_gguf_falls_back_to_chain_tier(self):
        import struct
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "models"
            d.mkdir()
            fake = (d / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
            with open(fake, "wb") as f:
                f.write(b"GGUF")
                f.write(struct.pack("<IQQ", 3, 1, 1))
                f.truncate(1024 ** 3)
            # V32 fingerprint pinning refuses a fake (zeros)
            # model at routing time — the stub is the established
            # shape (scheduler / parallel-brains / multimodel
            # suites): a file on disk looks whole, a missing file
            # still goes through the real check.
            real_check = runner.check_model_file

            def _fake(path):
                try:
                    if Path(path).is_file():
                        return None
                except Exception:
                    pass
                return real_check(path)

            with mock.patch.object(runner, "check_model_file",
                                   side_effect=_fake):
                r = brain.route("chat", d)
            self.assertEqual(r["model"], "dolphin-1b")
            self.assertEqual(r["tier"], "phone")
            self.assertEqual(r["tier_source"], "chain")
            self.assertIsNone(r["parameters_billions"])

    def test_real_1b_routes_to_measured_phone_tier(self):
        import tempfile
        src = (BASE / "models"
               / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
        if not src.exists():
            self.skipTest("1B model file not on disk here")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "models"
            d.mkdir()
            os.symlink(str(src),
                       d / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
            r = brain.route("chat", d)
            self.assertEqual(r["model"], "dolphin-1b")
            self.assertEqual(r["tier"], "phone")
            self.assertEqual(r["tier_source"], "measured")
            self.assertEqual(r["parameters_billions"], 1.24)
            self.assertEqual(r["context"], 1536)
            self.assertEqual(r["output_reserve"], 512)

    def test_gguf_header_returns_context_and_quantisation(self):
        # Fixer #2: the header reader reports the file's own
        # declared context length and quantisation, not just
        # the parameter count. Measured 2026-11-11: the
        # Dolphins declare 131072 (the research note's 8192
        # was wrong), Qwen Coder 32768, the MiniLM reranker
        # 512 — so the ceiling never binds today, but the
        # check is what makes that safe instead of luck.
        cases = [
            ("Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", 131072, "Q4_K"),
            ("Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf", 131072, "Q4_K"),
            ("Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf", 131072, "Q4_K"),
            ("Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
             32768, "Q4_K"),
            ("ms-marco-MiniLM-L6-v2-Q8_0.gguf", 512, "F32"),
        ]
        for filename, context_length, quantisation in cases:
            path = BASE / "models" / filename
            if not path.exists():
                self.skipTest("model file not on disk here: %s"
                              % filename)
            got = brain.gguf_parameter_count(str(path))
            self.assertTrue(got["ok"], got)
            self.assertEqual(got["context_length"], context_length)
            self.assertEqual(got["quantisation"], quantisation)

    def test_header_ceiling_drops_a_tier(self):
        # Fixer #2: a file declaring less context than its
        # tier needs drops a tier, with a plain message.
        tier, dropped, note = brain.apply_header_ceiling(
            "small", 2048)
        self.assertEqual(tier, "phone")
        self.assertTrue(dropped)
        self.assertIn("2048", note)
        self.assertIn("small", note)
        tier, dropped, note = brain.apply_header_ceiling(
            "large", 8192)
        self.assertEqual(tier, "medium")
        self.assertTrue(dropped)
        # A file declaring more than its tier needs stands.
        tier, dropped, note = brain.apply_header_ceiling(
            "medium", 131072)
        self.assertEqual(tier, "medium")
        self.assertFalse(dropped)
        self.assertEqual(note, "")
        # Below the phone tier's own 1536 the model still
        # runs at phone — there is no tier below it — but the
        # status says so plainly.
        tier, dropped, note = brain.apply_header_ceiling(
            "phone", 512)
        self.assertEqual(tier, "phone")
        self.assertFalse(dropped)
        self.assertIn("512", note)

    def test_tier_for_context(self):
        self.assertIsNone(brain.tier_for_context(None))
        self.assertIsNone(brain.tier_for_context(512))
        self.assertEqual(brain.tier_for_context(1536), "phone")
        self.assertEqual(brain.tier_for_context(2048), "phone")
        self.assertEqual(brain.tier_for_context(4096), "small")
        self.assertEqual(brain.tier_for_context(8192), "medium")
        self.assertEqual(brain.tier_for_context(16384), "large")
        self.assertEqual(brain.tier_for_context(131072), "large")

    def test_route_reports_context_length(self):
        import tempfile
        src = (BASE / "models"
               / "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf")
        if not src.exists():
            self.skipTest("8B model file not on disk here")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "models"
            d.mkdir()
            os.symlink(str(src),
                       d / "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf")
            r = brain.route("chat", d)
            self.assertEqual(r["model"], "dolphin-8b")
            self.assertEqual(r["tier"], "medium")
            self.assertEqual(r["context_length"], 131072)
            self.assertIn("measured", r["tier_source"])


class PromptBudgetingTestCase(unittest.TestCase):
    def test_fit_drops_memory_lines_keeps_request(self):
        prompt = ("Things I remember that may be relevant:\n"
                  "- " + "a" * 4000 + "\n"
                  "- " + "b" * 4000 + "\n\n"
                  "List the parts.")
        fitted = brain.fit_prompt_to_budget(prompt, 1536, 512)
        self.assertIn("List the parts.", fitted)
        self.assertLessEqual(len(fitted) // 4, 1024)

    def test_fit_counts_the_runner_wrapper(self):
        # Defect D, 2026-11-11: the trimmer measured the
        # unwrapped prompt and the runner's guard measured the
        # wrapped one (system prompt + ChatML markers, ~147
        # tokens) — a prompt the trimmer passed was refused by
        # the guard, and every 1B turn that retrieved a memory
        # failed. With the overhead passed, the trimmed prompt
        # must pass the runner's own guard.
        prompt = ("Things I remember that may be relevant:\n"
                  "- " + "a" * 3800 + "\n\n"
                  "Who is Mara?")
        # Without the overhead the trimmer thinks it fits.
        self.assertEqual(
            brain.fit_prompt_to_budget(prompt, 1536, 512), prompt)
        fitted = brain.fit_prompt_to_budget(
            prompt, 1536, 512,
            overhead_chars=runner.prompt_overhead_tokens())
        wrapped = runner.build_prompt(runner.SYSTEM_PROMPT, fitted)
        self.assertIsNone(
            runner._prompt_budget_check(wrapped, 1536, 512))
        self.assertIn("Who is Mara?", fitted)

    def test_fit_keeps_the_kernel_and_drops_memory_first(self):
        # Defect D, 2026-11-11: the trimmer used to drop lines
        # from the FRONT — the persona kernel first — although
        # the kernel's own module promises memories trim before
        # it does. Now the context nearest the request drops
        # first and the kernel survives.
        from tools import capabilities as capmod
        from tools import persona as personamod
        kernel = personamod.build_prompt(
            tier="low",
            capabilities=capmod.build_capabilities_summary(
                {}, compact=True))
        prompt = (kernel + "\n\nThings I remember:\n- "
                  + "y" * 3000 + "\n\nWho is Mara?")
        fitted = brain.fit_prompt_to_budget(
            prompt, 1536, 512,
            overhead_chars=runner.prompt_overhead_tokens())
        # V33 fence: the kernel opens with KERNEL_LINES[0] (the
        # fence itself, "The lines below describe YOU, Wren..."),
        # not the old "You are Wren," first line — the trimmer
        # must keep that opening, and the memories must drop
        # before it does.
        self.assertTrue(fitted.startswith(
            "The lines below describe YOU, Wren,"),
            fitted[:80])
        self.assertTrue(fitted.endswith("Who is Mara?"))
        wrapped = runner.build_prompt(runner.SYSTEM_PROMPT, fitted)
        self.assertIsNone(
            runner._prompt_budget_check(wrapped, 1536, 512))

    def test_overhead_ceil_never_underestimates_the_guard(self):
        # The trimmer's side (floor(text/4) + ceil(wrapper/4))
        # must never be smaller than the runner's side
        # (floor((text + wrapper)/4)) — checked exhaustively
        # over every prompt length, so a passed prompt is never
        # refused for being over budget.
        import math
        wrapper = runner.prompt_overhead_chars()
        for length in range(0, 6000):
            self.assertGreaterEqual(
                length // 4 + math.ceil(wrapper / 4),
                (length + wrapper) // 4)

    def test_fit_leaves_a_fitting_prompt_alone(self):
        prompt = "Things I remember:\n- a short note\n\nList the parts."
        self.assertEqual(
            brain.fit_prompt_to_budget(prompt, 1536, 512), prompt)

    def test_fit_never_cuts_the_request_itself(self):
        prompt = "Things I remember:\n- a note\n\n" + "x" * 8000
        self.assertEqual(
            brain.fit_prompt_to_budget(prompt, 1536, 512), prompt)

    def test_talk_memory_top_k_by_tier(self):
        self.assertEqual(
            brain.talk_memory_top_k({"tier": "phone"}), 1)
        # Eight, not two/three: the Tomas recall miss of
        # 2026-11-09 proved three drops facts — the Tomas row
        # ranked 7th for a two-part question and never reached
        # the model.
        self.assertEqual(
            brain.talk_memory_top_k({"tier": "small"}), 8)
        self.assertEqual(
            brain.talk_memory_top_k({"tier": "medium"}), 8)
        self.assertEqual(
            brain.talk_memory_top_k({"tier": "large"}), 8)
        self.assertEqual(brain.talk_memory_top_k({}), 3)
        self.assertEqual(brain.talk_memory_top_k(None), 3)

    def test_tier_margins(self):
        # Fixer #3: the trimmer aims at 90% of the measured
        # budget on phone, 95% on small, 100% on medium and
        # large. An unknown tier is never given a margin that
        # would shrink it silently.
        self.assertEqual(brain.tier_margin("phone"), 0.90)
        self.assertEqual(brain.tier_margin("small"), 0.95)
        self.assertEqual(brain.tier_margin("medium"), 1.0)
        self.assertEqual(brain.tier_margin("large"), 1.0)
        self.assertEqual(brain.tier_margin("bogus"), 1.0)
        self.assertEqual(brain.tier_margin(None), 1.0)

    def test_margin_trims_more_on_phone(self):
        # Fixer #3, measured: a prompt of 837 estimated
        # tokens fits the full 877-token phone budget but not
        # the 774-token margin budget, so the margin trimmer
        # drops lines the full-budget trimmer keeps — and the
        # request itself always survives.
        lines = ["Memory row %03d about Mara and the garden "
                 "party at the old mill on Cedar Road, honey "
                 "cake." % i for i in range(37)]
        prompt = "\n".join(lines) + "\n\nWhat does Mara like?"
        overhead = runner.prompt_overhead_tokens()
        fitted = brain.fit_prompt_to_budget(
            prompt, 1536, 512, overhead_chars=overhead,
            margin=brain.tier_margin("phone"))
        self.assertLessEqual(len(fitted) // 4,
                             int(1024 * 0.90) - overhead)
        self.assertTrue(fitted.endswith("What does Mara like?"))
        full = brain.fit_prompt_to_budget(
            prompt, 1536, 512, overhead_chars=overhead,
            margin=1.0)
        self.assertEqual(len(full.split("\n")) - 2, 37)
        self.assertLess(len(fitted.split("\n")),
                        len(full.split("\n")))

    def test_split_request_answers_from_first_part(self):
        # Fixer #8, decided by Bunny 2026-11-11: when the
        # owner's request alone is over the phone budget, the
        # first part is answered and the rest is plainly said
        # not to have been read. The split is at a sentence
        # boundary, and the note is the unmissable bracketed
        # one prepended to the reply.
        def sent(n):
            return " ".join(["apple"] * n) + "."
        kernel = "You are Wren, a helper."
        request = " ".join(sent(120) for _ in range(6))
        prompt = kernel + "\n\n" + request
        split, note, not_read = brain.split_request_to_budget(
            prompt, 1536, 512, overhead_chars=147, margin=0.90)
        self.assertIsNotNone(split)
        self.assertNotEqual(split, prompt)
        self.assertEqual(note, brain.REQUEST_SPLIT_NOTE)
        self.assertGreater(not_read, 0)
        self.assertLessEqual(len(split) // 4, 774)
        self.assertTrue(split.startswith(kernel))
        # The kept part is whole sentences only: four of the
        # six (three ". " separators between them).
        self.assertEqual(split.count(". "), 3)
        self.assertIn("I only read the first part", note)
        self.assertIn("was not read", note)

    def test_split_request_refuses_without_sentence_boundary(self):
        kernel = "You are Wren, a helper."
        prompt, note, not_read = brain.split_request_to_budget(
            kernel + "\n\n" + "x" * 4000, 1536, 512,
            overhead_chars=147, margin=0.90)
        self.assertIsNone(prompt)
        self.assertIsNone(note)
        self.assertEqual(not_read, 0)

    def test_split_request_refuses_when_first_sentence_too_big(self):
        kernel = "You are Wren, a helper."
        request = " ".join(["word"] * 4000) + ". Short one."
        prompt, note, not_read = brain.split_request_to_budget(
            kernel + "\n\n" + request, 1536, 512,
            overhead_chars=147, margin=0.90)
        self.assertIsNone(prompt)
        self.assertIsNone(note)

    def test_split_request_leaves_fitting_prompt_alone(self):
        kernel = "You are Wren, a helper."
        prompt = kernel + "\n\n" + "Hello there."
        split, note, not_read = brain.split_request_to_budget(
            prompt, 1536, 512, overhead_chars=147, margin=0.90)
        self.assertEqual(split, prompt)
        self.assertIsNone(note)
        self.assertEqual(not_read, 0)


class BrainGenerateTestCase(unittest.TestCase):
    def test_generate_uses_full_tier_reserve(self):
        import tempfile
        src = (BASE / "models"
               / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
        if not src.exists():
            self.skipTest("1B model file not on disk here")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "models"
            d.mkdir()
            os.symlink(str(src),
                       d / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
            seen = {}

            def fake_runner(model_path, prompt, context, reserve,
                            temperature=0.7, **kw):
                seen["reserve"] = reserve
                seen["context"] = context
                return {"ok": True, "text": "a finished answer.",
                        "truncated": False}

            with mock.patch("tools.runner.generate_with_server",
                            fake_runner):
                out = brain.generate("chat", "List the parts.",
                                     models_dir=d)
            self.assertTrue(out["ok"])
            # The phone tier's full 512-token reserve — not the
            # old 200-token talk cap.
            self.assertEqual(seen["reserve"], 512)
            self.assertEqual(seen["context"], 1536)


class NoTimeoutTestCase(unittest.TestCase):
    def test_no_timeout_helper_left(self):
        # NO-TIMEOUT RULE: the generation timeout is removed,
        # not raised — there is no timeout_for_output any more.
        self.assertFalse(hasattr(runner, "timeout_for_output"))

    def test_generation_passes_no_timeout(self):
        fake = FakePost([
            _chunk(CHUNK1, stop_type="limit", tokens=40),
            _chunk(CHUNK2, stop_type="eos", tokens=12),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            runner.generate_on_server(
                HANDLE, "List the parts.", context=1536,
                output_reserve=512)
        # Both posts (first chunk and continuation) wait as
        # long as the brain needs — timeout None, not a number.
        self.assertEqual(fake.timeouts, [None, None])


class GuiTalkWiringTestCase(unittest.TestCase):
    """The GUI talk line goes through the same brain.generate
    — no 200-token cap, and the merged reply is what gets
    logged, whole."""

    def test_gui_talk_logs_the_merged_reply_whole(self):
        import tempfile
        from gui import chat as chatmod
        merged = ("- 2 pieces of wood, each 5 metres long.\n"
                  "- 2 pieces of wood, each 4 metres long. "
                  "The roof is metal.")
        seen = {}

        def fake_generate(task, prompt, **kw):
            seen.setdefault(task, {}).update(kw)
            return {"ok": True, "text": merged, "truncated": False,
                    "continuations_used": 1, "ran_out_of_room": False}

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            paths = {
                "store": str(d / "memories.json"),
                "corrections": str(d / "corrections.json"),
                "people": str(d / "people.json"),
                "profile": str(d / "profile.json"),
                "switches": str(d / "switches.json"),
                "soak_state": str(d / "soak-state.json"),
                "chat_log": str(d / "chat.jsonl"),
                "last_cited": str(d / "last_cited.json"),
                "curiosities": str(d / "curiosities.json"),
                "processed": str(d / "processed.json"),
            }
            with mock.patch.object(
                    chatmod.brain, "route",
                    lambda task, **kw: {
                        "model": "dolphin-1b", "tier": "phone",
                        "context": 1536, "output_reserve": 512}), \
                    mock.patch.object(chatmod.brain, "generate",
                                      fake_generate), \
                    mock.patch.object(
                        chatmod.projectmod, "NOTE_PATH",
                        # The talk path writes the project note
                        # through project_note's own NOTE_PATH, so
                        # point it at the tmp dir or the real
                        # dev-tree note gets test lines in it
                        # (2026-11-09).
                        d / "current_project.md"):
                result = chatmod.chat_turn(
                    "List the shelter parts with sizes.", paths)
            rows = [json.loads(line)
                    for line in Path(paths["chat_log"]).read_text()
                    .splitlines()]
        self.assertTrue(result["ok"])
        self.assertEqual(result["reply"], merged)
        # No max_tokens cap passed to the brain for the talk
        # reply: the tier's full reserve applies. (V36: the
        # do-channel's decide call IS capped at 200 tokens —
        # a decision, not a reply — so the check is over the
        # "chat" call only.)
        self.assertNotIn("max_tokens", seen.get("chat", {}))
        helper_rows = [r for r in rows if r["speaker"] == "helper"]
        self.assertEqual(len(helper_rows), 1)
        self.assertEqual(helper_rows[0]["text"], merged)


class OllamaContinuationTestCase(unittest.TestCase):
    def _fake_post(self, replies):
        calls = []

        def post(url, path, payload, timeout=300):
            calls.append(payload)
            data = replies.pop(0)
            return data, None

        post.calls = calls
        return post

    def test_ollama_long_answer_completes(self):
        replies = [
            {"message": {"content": CHUNK1},
             "done_reason": "length", "eval_count": 40},
            {"message": {"content": CHUNK2},
             "done_reason": "stop", "eval_count": 12},
        ]
        fake = self._fake_post(replies)
        with mock.patch("tools.ollama._post", fake):
            out = ollama.generate("some-model", "List the parts.",
                                  max_tokens=40)
        self.assertTrue(out["ok"])
        self.assertIn("shorter walls", out["text"])
        self.assertFalse(out["truncated"])
        self.assertEqual(out["continuations_used"], 1)
        self.assertEqual(len(fake.calls), 2)
        # Fixer #6: one leg size per leg, in order (CHUNK2 has
        # a leading space the runner strips before recording).
        self.assertEqual(out["leg_sizes"],
                         [len(CHUNK1), len(CHUNK2.strip())])

    def test_ollama_natural_finish_is_one_call(self):
        replies = [{"message": {"content": "The roof is metal."},
                    "done_reason": "stop", "eval_count": 11}]
        fake = self._fake_post(replies)
        with mock.patch("tools.ollama._post", fake):
            out = ollama.generate("some-model", "What is the roof?")
        self.assertTrue(out["ok"])
        self.assertEqual(out["continuations_used"], 0)
        self.assertEqual(len(fake.calls), 1)

    def test_ollama_leg_cap_scales_by_reserve(self):
        # max_tokens=512 is the phone tier's reserve: five legs.
        replies = [
            {"message": {"content": "part %d " % i},
             "done_reason": "length", "eval_count": 40}
            for i in range(5)]
        replies.append({"message": {"content": "done."},
                        "done_reason": "stop", "eval_count": 5})
        fake = self._fake_post(replies)
        with mock.patch("tools.ollama._post", fake):
            out = ollama.generate("some-model", "List the parts.",
                                  max_tokens=512)
        self.assertTrue(out["ok"])
        self.assertEqual(out["continuations_used"], 5)
        self.assertEqual(len(fake.calls), 6)

    def test_ollama_continuation_is_prefill_not_instruction(self):
        # Fixer #5: the continuation is a single trailing
        # assistant message carrying the tail (the prefill
        # form, as on the llama path) — NOT an assistant turn
        # plus a user message telling the model to continue.
        # The instruction form restarted the answer from the
        # top on the llama path; the prefill form is what
        # fixed it there.
        replies = [
            {"message": {"content": CHUNK1},
             "done_reason": "length", "eval_count": 40},
            {"message": {"content": CHUNK2},
             "done_reason": "stop", "eval_count": 12},
        ]
        fake = self._fake_post(replies)
        with mock.patch("tools.ollama._post", fake):
            out = ollama.generate("some-model", "List the parts.",
                                  max_tokens=40)
        self.assertTrue(out["ok"])
        self.assertEqual(out["continuations_used"], 1)
        second = fake.calls[1]
        messages = second["messages"]
        # The last message is the assistant turn — nothing
        # after it, no user message telling it to continue.
        self.assertEqual(messages[-1]["role"], "assistant")
        self.assertEqual(messages[-1]["content"], CHUNK1)
        self.assertEqual(
            [m["role"] for m in messages],
            ["system", "user", "assistant"])
        joined = "\n".join(m.get("content", "") for m in messages)
        self.assertNotIn(runner.CONTINUE_INSTRUCTION, joined)
        self.assertNotIn("do not repeat any of it", joined)

    def test_ollama_carried_context_stays_bounded(self):
        # A long merged answer must not grow the prompt by a
        # full chunk per leg: the assistant turn carries only
        # the tail of what was said so far.
        long_chunk = "word " * 900
        replies = [
            {"message": {"content": long_chunk},
             "done_reason": "length", "eval_count": 40},
            {"message": {"content": "done."},
             "done_reason": "stop", "eval_count": 5},
        ]
        fake = self._fake_post(replies)
        with mock.patch("tools.ollama._post", fake):
            out = ollama.generate("some-model", "List the parts.",
                                  max_tokens=512)
        self.assertTrue(out["ok"])
        second = fake.calls[1]
        assistant = [m for m in second["messages"]
                     if m["role"] == "assistant"]
        self.assertEqual(len(assistant), 1)
        self.assertLessEqual(len(assistant[0]["content"]),
                             runner.CONTINUATION_TAIL_CHARS)


class MultipartLiveTestCase(unittest.TestCase):
    """Live multi-part proof (research note #34, fixer #6):
    a long answer on the real 1B and the real 8B, asserting
    the legs arrive, stitch cleanly, and end with a stop —
    not a refusal, a restart, or a runaway. Opt-in only
    (WREN_LIVE_MULTIPART=1): a server start per model, and
    the 8B is slow on a small machine. The output reserve is
    deliberately small (96 tokens) so the loop is forced on
    both models — the test proves the LOOP against real
    models, not that a list fits in a tier's full reserve.
    Leg sizes are asserted too: leg_sizes has one entry per
    leg (continuations_used + 1), every entry positive, and
    the merged text is about the sum of the legs (the stitch
    did not drop or duplicate a leg)."""

    # 40 items for the 1B, 25 for the 8B: the 1B answers a
    # 12-item list in ~50 tokens (one terse line per item),
    # so a short prompt never exercises the loop at all — the
    # count is what forces it. The 8B gets fewer items
    # because it writes full sentences and would outgrow the
    # 12-leg cap on a 40-item verbose list (a test-design
    # limit, not a product limit).
    PROMPT = ("List {n} pieces of wood for a small shelter, one "
              "per line, numbered 1 to {n}. For each piece give "
              "its length in metres and a full sentence saying "
              "what part of the shelter it is for. Do not add "
              "anything else.")
    RESERVE = 96

    def _run_long_answer(self, model_file, context, n_items,
                         max_continuations=12):
        started = runner.start_server(
            str(BASE / "models" / model_file), context)
        self.assertTrue(started["ok"],
                        "server did not start: %s" % started)
        handle = started["handle"]
        try:
            # max_continuations: the small test reserve (96)
            # is not a tier reserve, so the tier-scaled cap
            # would fall back to 3 legs — too few for a long
            # list. The cap is a test parameter here; the loop,
            # not the cap, is under test. The 8B gets 20: it
            # writes full sentences, so 25 items need more
            # legs than the 1B's terse lines at the same small
            # reserve (12 legs ran out on the 8B in Nov 2026
            # — the runner appended its ran-out note, which is
            # the designed behaviour, not a loop defect).
            out = runner.generate_on_server(
                handle, self.PROMPT.format(n=n_items),
                context, self.RESERVE,
                temperature=0, max_continuations=max_continuations)
        finally:
            runner.stop_server(handle)
        return out

    def _assert_multipart(self, out, model_name):
        self.assertTrue(out["ok"],
                        "%s refused: %s" % (model_name, out))
        text = out["text"]
        self.assertGreaterEqual(out["continuations_used"], 1,
                                "%s answered in one leg — the loop "
                                "was not exercised: %r"
                                % (model_name, text[:200]))
        legs = out.get("leg_sizes")
        self.assertIsInstance(legs, list)
        self.assertEqual(len(legs), out["continuations_used"] + 1,
                         "%s leg_sizes %r does not match "
                         "continuations_used %d"
                         % (model_name, legs,
                            out["continuations_used"]))
        self.assertTrue(all(isinstance(n, int) and n > 0
                            for n in legs),
                        "%s has an empty leg: %r"
                        % (model_name, legs))
        # The stitch kept every leg: the merged text is the
        # legs joined (a small slack for join separators, and
        # the ran-out note when the run stopped early — the
        # note is part of the text, not a leg). The truncation
        # check comes first, so a run that stopped early fails
        # as "ran out of legs", not as a confusing length
        # mismatch.
        self.assertFalse(out["truncated"],
                         "%s ran out of legs after %d continuations "
                         "(legs %r): %r"
                         % (model_name, out["continuations_used"],
                            legs, text[-200:]))
        self.assertNotIn(runner.RAN_OUT_NOTE, text)
        self.assertAlmostEqual(len(text), sum(legs), delta=8,
                               msg="%s merged text %d chars vs legs "
                               "summing to %d"
                               % (model_name, len(text), sum(legs)))
        # Ended with a stop, not a refusal, a restart, or a
        # runaway: not truncated, no ran-out note, no refusal
        # markers, and the numbered items run in order with no
        # repeats (a restart would repeat 1, 2, 3...).
        self.assertNotIn("Prompt too long", text)
        self.assertNotIn("could not", text)
        numbers = [int(n) for n in re.findall(
            r"(?m)^\s*(\d+)[.)]", text)]
        self.assertGreaterEqual(
            len(numbers), 6,
            "%s listed fewer than 6 numbered items: %r"
            % (model_name, text[:400]))
        self.assertEqual(numbers, sorted(set(numbers)),
                         "%s numbers out of order or repeated: %r"
                         % (model_name, numbers))
        # No contiguity check: the model itself can lose count
        # across legs on a long verbose list (the 8B skipped
        # item 20 of 25 in Nov 2026, going 19 straight to 21)
        # — a model counting slip, not a loop defect: the
        # stitch is faithful (the length check above proves
        # no leg was dropped), and a restart or disorder is
        # already caught by the sorted-set check. The loop's
        # job is to deliver what the model wrote, whole; the
        # model's arithmetic is its own.

    @unittest.skipUnless(
        os.environ.get("WREN_LIVE_MULTIPART") == "1",
        "live-model check: run with WREN_LIVE_MULTIPART=1")
    def test_live_multipart_dolphin_1b(self):
        out = self._run_long_answer(
            "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf", 1536, 40)
        self._assert_multipart(out, "dolphin-1b")

    @unittest.skipUnless(
        os.environ.get("WREN_LIVE_MULTIPART") == "1",
        "live-model check: run with WREN_LIVE_MULTIPART=1")
    def test_live_multipart_dolphin_8b(self):
        out = self._run_long_answer(
            "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf", 8192, 25,
            max_continuations=20)
        self._assert_multipart(out, "dolphin-8b")


class ContinuationCompressionTestCase(unittest.TestCase):
    """V40.10 compress-instead-of-drop in the continuation loop:
    when the context fills mid-reply, the oldest turns fold into
    a summary to free room, and the reply continues where it
    stopped — ending after the last complete sentence, never
    with a half sentence spoken. The real runner is never called
    here: _post_completion is faked with scripted chunks, so
    these tests prove the LOOP — compress, retry, join — not
    that a model file generates text."""

    # Four request lines, each one turn of a long request. The
    # two oldest end in distinctive words ("painted red" /
    # "painted blue") that sit past the first 100 chars, so the
    # test can tell a folded line from its gist: the gist is
    # carried, the full line is not.
    REQ_L1 = ("List the shelter parts with sizes, giving the "
              "length of each piece of wood in metres and saying "
              "what part of the shelter it is for, starting with "
              "the longer walls, painted red.")
    REQ_L2 = ("Then list the shorter wall pieces the same way, "
              "with their lengths in metres and what part of the "
              "shelter each one is for, after the longer walls "
              "are done, painted blue.")
    REQ_L3 = ("Then say what the roof is made of and how it is "
              "fixed to the top of the walls, in a full sentence "
              "of its own at the very end of the list, please.")
    REQ_L4 = ("Use whole sentences throughout and do not add "
              "anything else at all beyond the parts, their "
              "sizes, and the roof, with no extra greeting or "
              "closing line.")
    # A first chunk over 150 chars, cut off mid-sentence: long
    # enough that the shortest continuation tail (150 chars) is
    # really used, so the continuation prompt is at its biggest.
    LONG_CHUNK1 = (
        "- 2 pieces of wood, each 5 metres long, for the longer "
        "walls.\n- 2 pieces of wood, each 4 metres long, for the "
        "shorter walls.\n- 2 pieces of wood, each 3 metres long, "
        "for the roof beams, and")
    LONG_CHUNK2 = (
        " 2 pieces of wood, each 2 metres long, for the roof "
        "struts. The roof is metal.")

    def _user_text(self):
        head = ("Things I remember that may be relevant:\n"
                "- old note one")
        block = "\n".join([self.REQ_L1, self.REQ_L2,
                           self.REQ_L3, self.REQ_L4])
        return head + "\n\n" + block

    def test_continuation_compresses_to_free_room_and_continues(self):
        user_text = self._user_text()
        # Guard the setup: the first prompt fits the 320-token
        # budget, and the plain continuation prompt does not —
        # without compression this turn runs out mid-reply.
        first = runner.build_prompt(runner.SYSTEM_PROMPT, user_text)
        self.assertLessEqual(len(first) // 4, 832 - 512)
        plain, plain_err = runner._continuation_prompt(
            user_text, self.LONG_CHUNK1, 832, 512)
        self.assertIsNone(plain)
        self.assertIn("does not fit", plain_err)
        fake = FakePost([
            _chunk(self.LONG_CHUNK1, stop_type="limit", tokens=40),
            _chunk(self.LONG_CHUNK2, stop_type="eos", tokens=12),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, user_text, context=832, output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertEqual(out["continuations_used"], 1)
        self.assertEqual(fake.calls, 2)
        # The loop compressed to free room, once, and the reply
        # continued where it stopped.
        self.assertTrue(out.get("context_compressed"))
        self.assertEqual(out.get("compressions_used"), 1)
        self.assertFalse(out["ran_out_of_room"])
        self.assertFalse(out["truncated"])
        self.assertNotIn("ran out of room", out["text"])
        # The reply ends after the last complete sentence: no
        # half sentence, no trailing fragment.
        self.assertTrue(out["text"].rstrip().endswith(
            "The roof is metal."))
        self.assertIn("longer walls", out["text"])
        self.assertIn("shorter walls", out["text"])
        self.assertIn("roof struts", out["text"])
        # The continuation prompt carried the summary of the
        # oldest turns plus the newest request lines, exact —
        # and the folded lines' full text is gone from it.
        cont_prompt = fake.prompts[1]
        self.assertIn("[Earlier, in short:", cont_prompt)
        self.assertIn(self.REQ_L3, cont_prompt)
        self.assertIn(self.REQ_L4, cont_prompt)
        self.assertNotIn("painted red", cont_prompt)
        self.assertNotIn("painted blue", cont_prompt)
        # And the tail of the partial answer is still the
        # prefill, so the model resumes its own sentence.
        self.assertTrue(cont_prompt.endswith(
            self.LONG_CHUNK1[-150:]))

    def test_continuation_runs_out_when_nothing_left_to_compress(self):
        # A single-line request too big for the continuation
        # prompt: there are no oldest turns to fold (the one
        # line IS the newest ask, and it is never folded), so
        # the loop stops honestly instead of faking room.
        user_text = "List the shelter parts. " + "x" * 820
        first = runner.build_prompt(runner.SYSTEM_PROMPT, user_text)
        self.assertLessEqual(len(first) // 4, 880 - 512)
        fake = FakePost([
            _chunk(self.LONG_CHUNK1, stop_type="limit", tokens=40),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, user_text, context=880, output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertTrue(out["ran_out_of_room"])
        self.assertTrue(out["truncated"])
        self.assertIn("ran out of room", out["text"])
        self.assertFalse(out.get("context_compressed"))
        self.assertEqual(out.get("compressions_used"), 0)
        self.assertEqual(out["continuations_used"], 0)
        self.assertEqual(fake.calls, 1)
        self.assertIn("does not fit",
                      out.get("ran_out_reason") or "")

    def test_continuation_without_compression_needed_reports_none(self):
        # The ordinary path is untouched: a continuation that
        # fits needs no compression, and the result says so.
        fake = FakePost([
            _chunk(CHUNK1, stop_type="limit", tokens=40),
            _chunk(CHUNK2, stop_type="eos", tokens=12),
        ])
        with mock.patch("tools.runner._post_completion", fake):
            out = runner.generate_on_server(
                HANDLE, "List the shelter parts with sizes.",
                context=1536, output_reserve=512)
        self.assertTrue(out["ok"])
        self.assertEqual(out["continuations_used"], 1)
        self.assertFalse(out.get("context_compressed"))
        self.assertEqual(out.get("compressions_used"), 0)
        self.assertFalse(out["ran_out_of_room"])


if __name__ == "__main__":
    unittest.main()
