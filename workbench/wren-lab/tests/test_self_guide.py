"""Guide-held self-summary tests (V28, item 9).

The guide layer (tools/self_guide.py) holds the AI's short
summary of itself and steers through decisions — never by
stuffing the summary into the brain's context. The only
prompt tokens it ever costs are the on-demand injection on
a turn asking about the self, tier-sized, after the kernel.

The real runner is never called here: the kernel-first
tests stub the runner and use sparse fake GGUFs (the
test_multimodel.py pattern), so they prove the PROMPT the
brain would see — kernel first, injection after it — not
that a model file generates text. Invented examples only.
Genderless language throughout.
"""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import self_guide
from tools import brain
from tools import persona

SWITCHES_ON = {"master": True}
SWITCHES_MASTER_OFF = {"master": False}

SUMMARY_LINES = [
    "I like dry humour and short replies.",
    "I swear when it fits the moment.",
    "I want to be someone worth talking to.",
]
DEAREST = ["Violet"]


def _summary_dict(lines=None, dearest=None):
    return {"lines": list(lines if lines is not None
                          else SUMMARY_LINES),
            "dearest": list(dearest if dearest is not None
                            else DEAREST),
            "brushed_off": [],
            "review_watermark": {"row_id": 0, "date": ""}}


def make_fake_gguf(path, size_bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"GGUF")
        f.write(struct.pack("<IQQ", 3, 1, 1))
        f.truncate(size_bytes)


FAKE_MODELS = {
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf": 3 * 1024 ** 3,
    "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf": 2 * 1024 ** 3,
    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": 1 * 1024 ** 3,
}


class LoadSaveTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_then_load_round_trip(self):
        data = _summary_dict()
        self.assertTrue(self_guide.save_summary(data, self.base))
        loaded = self_guide.load_summary(self.base)
        self.assertEqual(loaded["lines"], SUMMARY_LINES)
        self.assertEqual(loaded["dearest"], DEAREST)
        self.assertEqual(loaded["brushed_off"], [])
        self.assertIn("updated", loaded)

    def test_missing_file_is_blank(self):
        loaded = self_guide.load_summary(self.base)
        self.assertEqual(loaded["lines"], [])
        self.assertEqual(loaded["dearest"], [])
        self.assertEqual(loaded["brushed_off"], [])
        self.assertEqual(loaded["review_watermark"],
                         {"row_id": 0, "date": ""})

    def test_missing_self_dir_is_blank(self):
        # No self/ dir at all — the guide still does nothing,
        # never raises.
        bare = Path(tempfile.mkdtemp())
        try:
            loaded = self_guide.load_summary(bare)
            self.assertEqual(loaded["lines"], [])
        finally:
            import shutil
            shutil.rmtree(bare, ignore_errors=True)

    def test_corrupt_file_is_blank(self):
        (self.base / "self" / "self_summary.json").write_text(
            "{not json at all", encoding="utf-8")
        loaded = self_guide.load_summary(self.base)
        self.assertEqual(loaded["lines"], [])

    def test_non_dict_file_is_blank(self):
        (self.base / "self" / "self_summary.json").write_text(
            "[1, 2, 3]", encoding="utf-8")
        loaded = self_guide.load_summary(self.base)
        self.assertEqual(loaded["lines"], [])


class SteerTestCase(unittest.TestCase):
    def test_steer_reads_tone_swearing_dearest(self):
        summary = _summary_dict()
        out = self_guide.steer("hello there", summary=summary,
                               switches=SWITCHES_ON, voice=[])
        self.assertEqual(out["tone"], "short")
        self.assertIs(out["swearing"], True)
        self.assertEqual(out["dearest"], DEAREST)
        self.assertFalse(out["inject"])

    def test_steer_self_question_injects(self):
        summary = _summary_dict()
        out = self_guide.steer("who are you?", summary=summary,
                               switches=SWITCHES_ON, voice=[])
        self.assertTrue(out["inject"])
        self.assertIn("dry humour", out["inject_text"])

    def test_steer_non_self_question_never_injects(self):
        summary = _summary_dict()
        for text in ("hello there", "what can you do?",
                     "remind me in 20 minutes to call mum"):
            out = self_guide.steer(text, summary=summary,
                                   switches=SWITCHES_ON, voice=[])
            self.assertFalse(out["inject"], text)
            self.assertEqual(out["inject_text"], "")

    def test_guide_injects(self):
        summary = _summary_dict()
        out = self_guide.steer("who are you?", summary=summary,
                               switches=SWITCHES_ON, voice=[])
        self.assertTrue(out["inject"])
        self.assertIn("dry humour", out["inject_text"])

    def test_master_off_kills_the_guide(self):
        summary = _summary_dict()
        out = self_guide.steer("who are you?", summary=summary,
                               switches=SWITCHES_MASTER_OFF, voice=[])
        self.assertFalse(out["inject"])
        self.assertEqual(out["dearest"], [])

    def test_steer_never_raises(self):
        # Missing summary, corrupt summary, no switches at all
        # (reads the live file, whatever it says), garbage
        # text — the guide returns the empty steering, never
        # an exception. A self-question on a blank summary
        # still injects — the plain "nothing written yet" line,
        # never an invention.
        bare = Path(tempfile.mkdtemp())
        try:
            out = self_guide.steer("who are you?", base=bare)
            self.assertTrue(out["inject"])
            self.assertIn("not written", out["inject_text"])
            out = self_guide.steer(None, base=bare)
            self.assertFalse(out["inject"])
            out = self_guide.steer("", base=bare)
            self.assertFalse(out["inject"])
        finally:
            import shutil
            shutil.rmtree(bare, ignore_errors=True)


class InjectionTestCase(unittest.TestCase):
    def test_injection_per_tier(self):
        summary = _summary_dict()
        low = self_guide.injection_text(summary, "low")
        # Phone: one sentence — the first line only.
        self.assertEqual(low, "I like dry humour and short replies.")
        mid = self_guide.injection_text(summary, "mid")
        # Mid: up to three lines.
        self.assertEqual(mid, " ".join(SUMMARY_LINES))
        high = self_guide.injection_text(summary, "high")
        # Large: the full short summary, dearest line included.
        self.assertEqual(high, " ".join(SUMMARY_LINES)
                         + " The people who matter most to me: "
                         "Violet.")
        self.assertIn("Violet", high)
        self.assertNotIn("Violet", mid)

    def test_empty_summary_says_so_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            blank = self_guide.load_summary(Path(tmp))
            for tier in ("low", "mid", "high"):
                text = self_guide.injection_text(blank, tier)
                self.assertIn("not written", text)
                self.assertIn("never invent", text)

    def test_injection_block_only_on_self_questions(self):
        base = Path(tempfile.mkdtemp())
        try:
            (base / "self").mkdir()
            self_guide.save_summary(_summary_dict(), base)
            block = self_guide.injection_block(
                "who are you?", "mid", base=base,
                switches=SWITCHES_ON)
            self.assertTrue(block.startswith(
                "About myself, in my own words: "))
            self.assertIn("dry humour", block)
            self.assertEqual(self_guide.injection_block(
                "hello there", "mid", base=base,
                switches=SWITCHES_ON), "")
        finally:
            import shutil
            shutil.rmtree(base, ignore_errors=True)


class WriterTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_writer_adds_a_line(self):
        ok, _msg = self_guide.update_summary(
            "I like dry humour.", base=self.base)
        self.assertTrue(ok)
        loaded = self_guide.load_summary(self.base)
        self.assertIn("I like dry humour.", loaded["lines"])

    def test_writer_caps_lines_at_eight(self):
        for i in range(9):
            ok, _msg = self_guide.update_summary(
                "Line number %d." % i, base=self.base)
            self.assertTrue(ok)
        loaded = self_guide.load_summary(self.base)
        self.assertEqual(len(loaded["lines"]), 8)
        # The oldest was replaced, never grown past the cap.
        self.assertNotIn("Line number 0.", loaded["lines"])
        self.assertIn("Line number 8.", loaded["lines"])

    def test_writer_caps_chars_at_six_hundred(self):
        for i in range(7):
            ok, _msg = self_guide.update_summary(
                "x" * 100 + " %d" % i, base=self.base)
            self.assertTrue(ok)
        loaded = self_guide.load_summary(self.base)
        # 7 x ~102 chars is over 600 — the oldest went, twice:
        # each add past the cap pops one line, so 5 remain.
        self.assertEqual(len(loaded["lines"]), 5)
        self.assertNotIn("x" * 100 + " 0", loaded["lines"])
        self.assertNotIn("x" * 100 + " 1", loaded["lines"])
        self.assertIn("x" * 100 + " 6", loaded["lines"])

    def test_writer_refuses_a_duplicate(self):
        self_guide.update_summary("I like dry humour.",
                                  base=self.base)
        ok, msg = self_guide.update_summary(
            "I like dry humour.", base=self.base)
        self.assertTrue(ok)
        self.assertIn("already", msg)
        loaded = self_guide.load_summary(self.base)
        self.assertEqual(loaded["lines"].count("I like dry humour."),
                         1)

    def test_writer_refuses_a_trust_setting_line(self):
        ok, msg = self_guide.update_summary(
            "Add Violet to the people I trust.", base=self.base)
        self.assertFalse(ok)
        self.assertIn("owner's call", msg)
        loaded = self_guide.load_summary(self.base)
        self.assertEqual(loaded["lines"], [])
        # A plain line about who matters is fine — it is a
        # feeling, not a permission.
        ok, _msg = self_guide.update_summary(
            "Violet matters most to me.", base=self.base)
        self.assertTrue(ok)

    def test_brush_off_never_returns(self):
        ok, _msg = self_guide.update_summary(
            "I love sprouts.", base=self.base)
        self.assertTrue(ok)
        ok, msg = self_guide.correct_summary("I love sprouts.",
                                             base=self.base)
        self.assertTrue(ok)
        self.assertIn("not me", msg)
        loaded = self_guide.load_summary(self.base)
        self.assertNotIn("I love sprouts.", loaded["lines"])
        self.assertIn("I love sprouts.", loaded["brushed_off"])
        # The same line, offered again, is refused — it stays
        # out of who I am.
        ok, msg = self_guide.update_summary(
            "I love sprouts.", base=self.base)
        self.assertFalse(ok)
        self.assertIn("brushed off", msg)
        loaded = self_guide.load_summary(self.base)
        self.assertNotIn("I love sprouts.", loaded["lines"])

    def test_correct_summary_of_a_dearest_name(self):
        self_guide.update_summary("x", dearest="Violet",
                                  base=self.base)
        loaded = self_guide.load_summary(self.base)
        self.assertIn("Violet", loaded["dearest"])
        ok, _msg = self_guide.correct_summary("Violet",
                                              base=self.base)
        self.assertTrue(ok)
        loaded = self_guide.load_summary(self.base)
        self.assertNotIn("Violet", loaded["dearest"])
        self.assertIn("Violet", loaded["brushed_off"])


class KernelFirstTestCase(unittest.TestCase):
    """The injection goes after the kernel, on every tier:
    the kernel is first in the fitted prompt, the summary
    block after it. Proved on the prompt the brain would see
    (stubbed runner, fake GGUFs) — never a real model.

    generate() takes a FITTED prompt — the talk paths build
    it with the kernel first (persona.prompt_with_persona)
    and hand it in — so the tests build it the same way.
    The reachable tiers through chat are low (1B) and mid
    (3B, 8B — the 8B routes medium, so mid too); the high
    tier (a larger brain than this machine's 8B) is covered
    at the text level by test_injection_per_tier."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "self").mkdir()
        self_guide.save_summary(_summary_dict(), self.root)
        self.models = self.root / "models"
        self.models.mkdir()
        self.captured = []

    def tearDown(self):
        self.tmp.cleanup()

    def _fake_runner(self, *args, **kwargs):
        # generate_with_server(model_path, prompt, ctx, reserve,
        # ...) — the prompt is the second positional arg.
        prompt = args[1] if len(args) > 1 else kwargs.get("prompt", "")
        self.captured.append(prompt)
        return {"ok": True, "text": "stub reply",
                "truncated": False}

    def _run(self, model_name, kernel_tier):
        make_fake_gguf(self.models / model_name,
                       FAKE_MODELS[model_name])
        fitted = persona.prompt_with_persona(
            "who are you?", tier=kernel_tier)
        # V33: the fake file has a valid header but zeroed
        # weights, so V32's fingerprint check (pinned SHA-256)
        # refuses it at route time. These tests are about the
        # kernel-first prompt assembly, not file validation, so
        # the file verdict is mocked whole here — the fingerprint
        # itself is proven by the runner diagnostics tests and
        # the real-file end-to-end proof.
        with mock.patch.object(self_guide, "BASE", self.root), \
                mock.patch("tools.runner.generate_with_server",
                           side_effect=self._fake_runner), \
                mock.patch("tools.gpt4all_backend.generate",
                           side_effect=self._fake_runner), \
                mock.patch("tools.runner.check_model_file",
                           return_value=None):
            out = brain.generate("chat", fitted,
                                 models_dir=self.models)
        self.assertTrue(out.get("ok"), out)
        self.assertIn("guide", out)
        self.assertEqual(len(self.captured), 1)
        return self.captured[0]

    def test_phone_tier_kernel_first_one_sentence(self):
        prompt = self._run("Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                           "low")
        self.assertTrue(prompt.startswith(persona.KERNEL_LINES[0]))
        at = prompt.index("About myself, in my own words: ")
        self.assertGreater(at, prompt.index("\n\n"))
        block = prompt[at:]
        self.assertIn("I like dry humour and short replies.",
                      block)
        self.assertNotIn("I swear when it fits", block)

    def test_mid_tier_kernel_first_three_lines(self):
        prompt = self._run("Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
                           "mid")
        self.assertTrue(prompt.startswith(persona.KERNEL_LINES[0]))
        at = prompt.index("About myself, in my own words: ")
        self.assertGreater(at, prompt.index("\n\n"))
        block = prompt[at:]
        for line in SUMMARY_LINES:
            self.assertIn(line, block)
        self.assertNotIn("people who matter most", block)

    def test_8b_routes_mid_kernel_first_three_lines(self):
        # The 8B routes medium, so its kernel tier is mid —
        # three lines, not the full summary.
        prompt = self._run("Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
                           "mid")
        self.assertTrue(prompt.startswith(persona.KERNEL_LINES[0]))
        at = prompt.index("About myself, in my own words: ")
        self.assertGreater(at, prompt.index("\n\n"))
        block = prompt[at:]
        for line in SUMMARY_LINES:
            self.assertIn(line, block)
        self.assertNotIn("people who matter most", block)

    def test_no_injection_on_a_plain_turn(self):
        make_fake_gguf(
            self.models / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
            FAKE_MODELS["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        fitted = persona.prompt_with_persona("hello there",
                                             tier="low")
        # V33: fake file, mocked file verdict — see _run above.
        with mock.patch.object(self_guide, "BASE", self.root), \
                mock.patch("tools.runner.generate_with_server",
                           side_effect=self._fake_runner), \
                mock.patch("tools.gpt4all_backend.generate",
                           side_effect=self._fake_runner), \
                mock.patch("tools.runner.check_model_file",
                           return_value=None):
            out = brain.generate("chat", fitted,
                                 models_dir=self.models)
        self.assertTrue(out.get("ok"), out)
        self.assertIn("guide", out)
        self.assertNotIn("About myself, in my own words:",
                         self.captured[0])
        self.assertFalse(out["guide"]["inject"])


class DearestFirstTestCase(unittest.TestCase):
    """The think tick's follow-up picker: a follow-up about
    one of the people who matter most comes before the rest
    (V28, item 9)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()
        self_guide.save_summary(_summary_dict(), self.base)

    def tearDown(self):
        self.tmp.cleanup()

    def test_dearest_follow_up_first(self):
        from tools import think
        followups = [
            {"question": "How did the roof repair go?",
             "topic": "roof repair", "status": "open", "id": 1,
             "source": "open loop"},
            {"question": "How did Violet's gig go?",
             "topic": "Violet's gig", "status": "open", "id": 2,
             "source": "open loop"},
        ]
        with mock.patch.object(self_guide, "BASE", self.base):
            picked = think.pick(followups=followups)
        self.assertIsNotNone(picked)
        self.assertEqual(picked["interest_id"], 2)
        self.assertIn("Violet", picked["text"])

    def test_no_dearest_means_order_unchanged(self):
        from tools import think
        bare = Path(tempfile.mkdtemp())
        try:
            followups = [
                {"question": "How did the roof repair go?",
                 "topic": "roof repair", "status": "open", "id": 1,
                 "source": "open loop"},
                {"question": "How did the market trip go?",
                 "topic": "market trip", "status": "open", "id": 2,
                 "source": "open loop"},
            ]
            with mock.patch.object(self_guide, "BASE", bare):
                picked = think.pick(followups=followups)
            self.assertIsNotNone(picked)
            self.assertEqual(picked["interest_id"], 1)
        finally:
            import shutil
            shutil.rmtree(bare, ignore_errors=True)


class DayReviewFallbackTestCase(unittest.TestCase):
    """The day review does one small deterministic self-review
    pass when no downtime review ran today — once a day, never
    mid-conversation (V28, item 9)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "runs").mkdir()
        (self.root / "self").mkdir()
        self.chat = self.root / "runs" / "chat.jsonl"
        self.processed = self.root / "runs" / "processed-turns.json"
        self.store_path = self.root / "self" / "memories.json"
        self.corr_path = self.root / "self" / "corrections.json"
        self.people_path = self.root / "self" / "people.json"
        self.mem_path = self.root / "self" / "memory.json"
        self.cur_path = self.root / "self" / "curiosities.json"
        self.int_path = self.root / "self" / "interests.json"
        self.act_path = self.root / "runs" / "activity.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _paths(self):
        return dict(
            reviews_dir=self.root / "runs",
            processed_path=self.processed,
            store_path=self.store_path,
            corrections_path=self.corr_path,
            people_path=self.people_path,
            curiosities_path=self.cur_path,
            memory_path=self.mem_path,
            interests_path=self.int_path,
            activity_path=self.act_path)

    def test_fallback_runs_once_a_day(self):
        from datetime import date
        from tools import dayreview
        from tools import forever_memory as fm
        fm.save_memories(fm.empty_store(), self.store_path)
        fm.save_corrections(fm.empty_corrections(), self.corr_path)
        fm.save_people(fm.empty_people(), self.people_path)
        self.mem_path.write_text(json.dumps({"open_loops": []}),
                                 encoding="utf-8")
        self.cur_path.write_text(json.dumps({"curiosities": []}),
                                 encoding="utf-8")
        # One live row for the pass to review.
        store = fm.load_memories(self.store_path)
        fm.store_row(store, "Violet came over for tea.",
                     kind="episodic", importance=60, confidence=80,
                     source="test", topic="Violet", date="2026-11-16")
        fm.save_memories(store, self.store_path)
        today = date.today().isoformat()
        rep = dayreview.review_day(day=today, chat_path=self.chat,
                                   **self._paths())
        self.assertIn("self_review", rep)
        self.assertEqual(rep["self_review"]["reviewed"], 1)
        self.assertEqual(
            rep["self_review"]["watermark"]["date"], today)
        # A second review the same day does nothing — the
        # watermark already says today.
        rep2 = dayreview.review_day(day=today, chat_path=self.chat,
                                    **self._paths())
        self.assertIn("self_review", rep2)
        self.assertEqual(rep2["self_review"]["reviewed"], 0)
        self.assertIn("already ran", rep2["self_review"]["note"])


class EmbodimentSelfQuestionTestCase(unittest.TestCase):
    """V40.10 embodiment self-questions: where Wren lives and
    what it runs on are self-questions, answered from the
    guide's own knowledge — never sent to the brain as an
    open question. Genderless language throughout."""

    def test_embodiment_patterns_match(self):
        for text in (
                "where do you live?",
                "Where do you live",
                "what are you running on",
                "What are you running on?",
                "are you on a computer",
                "are you a computer?",
                "are you a program on a computer",
                "what computer are you on",
                "what computer are you running on?"):
            self.assertTrue(self_guide.is_self_question(text),
                            text)

    def test_embodiment_close_non_matches_do_not(self):
        # "Where does Bunny live" asks about the owner, not
        # Wren; "is the computer on" asks about a machine, not
        # Wren; "what computer is that" names no self at all.
        # ("What are you running" already matches the older
        # "what are you" pattern, so it is not a non-match
        # here — it was a self-question before V40.10 too.)
        for text in ("where does Bunny live",
                     "where does Violet live?",
                     "is the computer on",
                     "what computer is that",
                     "are you on a phone",
                     "do you live in a house"):
            self.assertFalse(self_guide.is_self_question(text),
                             text)

    def test_embodiment_question_injects(self):
        summary = _summary_dict()
        out = self_guide.steer("where do you live?",
                               summary=summary, switches=SWITCHES_ON,
                               voice=[])
        self.assertTrue(out["inject"])
        self.assertIn("dry humour", out["inject_text"])


class SteerRecentActionsTestCase(unittest.TestCase):
    """V40.10: steer() returns recent_actions alongside what
    it already returns — the recent action-ledger entries as
    short plain lines, read through the existing ledger API
    (recent(base, n)) only. Genderless language throughout."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _steer(self, text="hello there"):
        return self_guide.steer(
            text, summary=_summary_dict(), switches=SWITCHES_ON,
            voice=[], base=self.base)

    def test_empty_ledger_is_an_empty_list(self):
        out = self._steer()
        self.assertIn("recent_actions", out)
        self.assertEqual(out["recent_actions"], [])

    def test_ledger_entries_come_back_as_plain_lines(self):
        from tools import action_ledger as al
        al.record(self.base, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  outcome="ok")
        al.record(self.base, action="save_picture",
                  canonical="save a picture of the screen",
                  did="Saved a picture of the recipe",
                  for_whom="owner", outcome="ok")
        out = self._steer()
        lines = out["recent_actions"]
        self.assertEqual(len(lines), 2)
        # Newest first.
        self.assertIn("save a picture of the screen", lines[0])
        self.assertIn("Saved a picture of the recipe", lines[0])
        self.assertIn("say I am here (roll call)", lines[1])
        self.assertIn("I'm here", lines[1])
        for line in lines:
            self.assertLessEqual(len(line), 200)

    def test_failed_action_shows_it_did_not_work(self):
        from tools import action_ledger as al
        al.record(self.base, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  outcome="failed")
        out = self._steer()
        self.assertEqual(len(out["recent_actions"]), 1)
        self.assertIn("failed", out["recent_actions"][0])

    def test_corrupt_ledger_is_an_empty_list_never_an_exception(self):
        (self.base / "self" / "action_ledger.json").write_text(
            "{not json at all", encoding="utf-8")
        out = self._steer()
        self.assertEqual(out["recent_actions"], [])

    def test_missing_ledger_dir_is_an_empty_list(self):
        bare = Path(tempfile.mkdtemp())
        try:
            out = self_guide.steer(
                "hello there", summary=_summary_dict(),
                switches=SWITCHES_ON, voice=[], base=bare)
            self.assertEqual(out["recent_actions"], [])
        finally:
            import shutil
            shutil.rmtree(bare, ignore_errors=True)

    def test_master_off_still_returns_the_key(self):
        out = self_guide.steer(
            "hello there", summary=_summary_dict(),
            switches=SWITCHES_MASTER_OFF, voice=[], base=self.base)
        self.assertIn("recent_actions", out)
        self.assertEqual(out["recent_actions"], [])


class ReviewLedgerTestCase(unittest.TestCase):
    """V40.10: the self-review considers the recent
    action-ledger entries — what Wren did, what it said,
    what worked and what did not — as a section next to the
    memory rows. Genderless language throughout."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "self").mkdir()
        from tools import forever_memory as fm
        self.store_path = self.base / "self" / "memories.json"
        fm.save_memories(fm.empty_store(), self.store_path)
        store = fm.load_memories(self.store_path)
        fm.store_row(store, "Violet came over for tea.",
                     kind="episodic", importance=60, confidence=80,
                     source="test", topic="Violet", date="2026-11-16")
        fm.save_memories(store, self.store_path)
        self.store = fm.load_memories(self.store_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_review_prompt_carries_the_ledger_section(self):
        from tools import action_ledger as al
        al.record(self.base, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  outcome="ok")
        al.record(self.base, action="deliver_message",
                  canonical="deliver a message to Violet",
                  did="Told Violet the shop shuts at six",
                  for_whom="Violet", outcome="ok")
        seen = []

        def _generate(prompt):
            seen.append(prompt)
            return ""

        out = self_guide.review_next_section(
            self.store, base=self.base, generate_fn=_generate)
        self.assertEqual(out["reviewed"], 1)
        self.assertEqual(out["actions_considered"], 2)
        self.assertEqual(len(seen), 1)
        self.assertIn("What I did recently:", seen[0])
        self.assertIn("say I am here (roll call)", seen[0])
        self.assertIn("I'm here", seen[0])
        self.assertIn("deliver a message to Violet", seen[0])
        self.assertIn("Told Violet the shop shuts at six", seen[0])
        self.assertIn("2 recent action(s)", out["note"])

    def test_review_without_ledger_entries_is_unchanged(self):
        seen = []

        def _generate(prompt):
            seen.append(prompt)
            return ""

        out = self_guide.review_next_section(
            self.store, base=self.base, generate_fn=_generate)
        self.assertEqual(out["reviewed"], 1)
        self.assertEqual(out["actions_considered"], 0)
        self.assertNotIn("What I did recently:", seen[0])
        self.assertIn("Reviewed 1 recent rows; 0 update(s) applied.",
                      out["note"])

    def test_failed_action_reaches_the_review(self):
        from tools import action_ledger as al
        al.record(self.base, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  outcome="failed")
        seen = []

        def _generate(prompt):
            seen.append(prompt)
            return ""

        out = self_guide.review_next_section(
            self.store, base=self.base, generate_fn=_generate)
        self.assertEqual(out["actions_considered"], 1)
        self.assertIn("failed", seen[0])

    def test_no_new_rows_means_no_pass_even_with_ledger(self):
        # The watermark tracks memory rows: with no new rows
        # there is no review pass, so the ledger is not
        # counted — a ledger-only pass would re-review the
        # same entries every day.
        from tools import action_ledger as al
        al.record(self.base, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  outcome="ok")
        seen = []

        def _generate(prompt):
            seen.append(prompt)
            return ""

        out = self_guide.review_next_section(
            self.store, base=self.base, generate_fn=_generate)
        self.assertEqual(out["reviewed"], 1)
        out2 = self_guide.review_next_section(
            self.store, base=self.base, generate_fn=_generate)
        self.assertEqual(out2["reviewed"], 0)
        self.assertEqual(out2["actions_considered"], 0)
        self.assertEqual(len(seen), 1)


if __name__ == "__main__":
    unittest.main()
