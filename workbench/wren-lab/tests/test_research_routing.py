"""Research routing (Phase 3 B4 fix, Nov 22, 2026).

Every research-routed turn goes through the brain with the research
result (and the live context) in view, every time, for every lookup
type — the bypass that answered without the brain seeing the turn is
gone as a class. The brain's contribution is voluntary: nothing
forces it to mention a loop, and no canned line is added. These
tests run the full CLI talk path with a stubbed brain and a stubbed
search, on a temp tree only — never the dev self/.

The three bypass shapes: a bare weather ask (deterministic rule),
a rain ask (deterministic rule — it shortlists nothing), and a
lookup-verb search (decision brain). Plus the correction case: a
correction overlapping a research-routed question also yields to
the brain, with the correction in view.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import main as mainmod  # noqa: E402
from tools import brain, curiosity, dayreview  # noqa: E402
from tools import do_channel as dc  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import project_note as projectmod  # noqa: E402
from tools import research as researchmod  # noqa: E402
from tools import soak as soakmod  # noqa: E402

FAKE_ROUTE = {
    "task": "chat", "slot": "brain", "model": "dolphin-1b",
    "path": "models/Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
    "reason": "test route",
}

WANT_ROW = {
    "id": 1, "kind": "reflection", "ref_kind": "want",
    "text": "Still open: fix the fence before the rain comes",
    "status": "live", "tier": "warm", "created": "2026-11-21",
    "valid_from": "2026-11-21", "valid_to": None,
    "superseded_by": None, "merged_into": None,
    "source": "day review", "topic": "open loop: fix the fence",
    "confidence": "plausible", "frequency": 1,
}

CORRECTION = {
    "entries": [{
        "reason": "Don't assume I'm free on weekends — ask me first.",
        "turn": "Don't assume I'm free on weekends — ask me first.",
        "created": "2026-11-21"}],
}

WEATHER_ANSWER = (
    "Looks like rain is on the way this week — showers most days, "
    "heaviest on Thursday. Bring a coat if you're heading out.")

WEATHER_ANSWER_WITH_LOOP = (
    "Looks like rain is on the way this week — showers most days, "
    "heaviest on Thursday. That fence still needs fixing before "
    "it comes, by the way.")

FORECAST_HITS = [{
    "title": "Mandeville weather",
    "url": "https://ex.am/mandeville",
    "snippet": "Rain in Mandeville this week, with showers most days.",
    "source": "web", "date": "2026-11-22"}]


def _fake_search(query, **kw):
    return {"ok": True, "query": query, "results": list(FORECAST_HITS),
            "source": "test", "date": "2026-11-22",
            "preferred_sources": [], "note": ""}


def _fake_fetch(url, **kw):
    return {"ok": True, "title": "Mandeville weather",
            "url": url,
            "text": ("Rain in Mandeville this week, with showers most "
                     "days and the heaviest rain on Thursday. "
                     "Temperatures near 70 during the day."),
            "fetched_date": "2026-11-22", "source": "ex.am",
            "truncated": False, "trust": "unchecked"}


class ResearchRoutingTestCase(unittest.TestCase):
    """The brain sees the turn + the result + the live context,
    and answers in its own words — no forced loop line."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "tree"
        (self.root / "self").mkdir(parents=True)
        (self.root / "runs").mkdir(parents=True)
        (self.root / "self" / "switches.json").write_text(json.dumps(
            {"master": True, "tools": True, "security": True,
             "network": True,
             "soak_digest": False}))
        self.mem = self.root / "self" / "memories.json"
        self.cor = self.root / "self" / "corrections.json"
        self.peo = self.root / "self" / "people.json"
        self.imp = self.root / "self" / "importance.json"
        self.cpath = self.root / "self" / "curiosities.json"
        self.mpath = self.root / "self" / "memory.json"
        self.processed = self.root / "runs" / "processed-turns.json"
        self._seed_store()
        self.prompts = []

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_store(self, want=True, correction=False):
        rows = [dict(WANT_ROW)] if want else []
        self.mem.write_text(json.dumps(
            {"schema_version": 1, "rows": rows, "next_id": 2}))
        self.cor.write_text(json.dumps(
            dict(CORRECTION) if correction else {"entries": []}))
        self.peo.write_text(json.dumps({"people": {}}))
        self.imp.write_text(json.dumps({}))
        self.cpath.write_text(json.dumps({"curiosities": []}))
        self.mpath.write_text(json.dumps({"open_loops": []}))

    def _patches(self, answer=WEATHER_ANSWER, decision=None):
        def _generate(task, prompt, **kw):
            self.prompts.append((task, prompt))
            if task == "decide":
                return {"ok": True, "text": json.dumps(
                    decision or {"action": "research",
                                 "args": {"query": "best fence paint"},
                                 "guess": False})}
            return {"ok": True, "text": answer}

        return [
            mock.patch.object(mainmod, "BASE", self.root),
            mock.patch.object(fm, "MEMORIES_PATH", self.mem),
            mock.patch.object(fm, "CORRECTIONS_PATH", self.cor),
            mock.patch.object(fm, "PEOPLE_PATH", self.peo),
            mock.patch.object(fm, "IMPORTANCE_PATH", self.imp),
            mock.patch.object(fm, "MEMORY_JSON_PATH", self.mpath),
            mock.patch.object(dayreview, "PROCESSED_FILE", self.processed),
            mock.patch.object(soakmod, "SWITCHES_FILE",
                              self.root / "self" / "switches.json"),
            mock.patch.object(curiosity, "SELF_DIR", self.root / "self"),
            mock.patch.object(curiosity, "CURIOSITIES_FILE", self.cpath),
            mock.patch.object(curiosity, "MEMORIES_FILE", self.mpath),
            mock.patch.object(brain, "route",
                              return_value=dict(FAKE_ROUTE)),
            mock.patch.object(brain, "generate", side_effect=_generate),
            mock.patch.object(projectmod, "NOTE_PATH",
                              self.root / "self" / "current_project.md"),
            mock.patch.object(researchmod, "search", _fake_search),
            mock.patch.object(researchmod, "fetch", _fake_fetch),
        ]

    def _talk(self, text, **kw):
        patches = self._patches(**kw)
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        args = mock.Mock()
        args.text = text
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mainmod.cmd_talk(args)
        return rc, buf.getvalue()

    def _talk_prompt(self):
        """The talk-brain prompt: the chat call whose prompt
        carries the do-channel observation."""
        for task, prompt in self.prompts:
            if task == "chat" and \
                    "Something I just did for this turn:" in prompt:
                return prompt
        return ""

    def test_weather_turn_reaches_brain_with_result_and_context(self):
        # Bare weather ask (deterministic rule): the brain sees
        # the turn, the forecast, and the live want row — and
        # answers in its own words WITHOUT mentioning the fence.
        # Nothing forces the loop in: the reply is exactly what
        # the stub brain wrote.
        rc, out = self._talk("Will it rain this week?")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.prompts, "the brain was never called")
        prompt = self._talk_prompt()
        self.assertIn("Rain in Mandeville this week", prompt)
        self.assertIn("Still open: fix the fence", prompt)
        self.assertIn(WEATHER_ANSWER, out)
        self.assertNotIn("fence", out)

    def test_brain_may_mention_the_loop_voluntarily(self):
        # Same turn, same live context — but this time the brain
        # itself chooses to mention the fence. The mention is
        # allowed (it is the brain's own words), never forced:
        # the previous test proves nothing adds it when the
        # brain does not write it.
        rc, out = self._talk("Will it rain this week?",
                             answer=WEATHER_ANSWER_WITH_LOOP)
        self.assertEqual(rc, 0, out)
        self.assertIn(WEATHER_ANSWER_WITH_LOOP, out)
        self.assertIn("fence", out)

    def test_rain_turn_reaches_brain(self):
        # A rain ask shortlists nothing, so only the
        # deterministic rule can route it — and the brain still
        # sees the turn, the forecast, and the want row.
        rc, out = self._talk("will it rain tomorrow")
        self.assertEqual(rc, 0, out)
        prompt = self._talk_prompt()
        self.assertIn("Rain in Mandeville this week", prompt)
        self.assertIn("Still open: fix the fence", prompt)
        self.assertIn(WEATHER_ANSWER, out)
        self.assertNotIn("fence", out)

    def test_lookup_verb_turn_reaches_brain_with_result(self):
        # A lookup verb goes straight to research — since the
        # Nov 23 B4 lookup-verb fix, the deterministic rule
        # routes it (the decision brain used to pick research
        # and extract the query, but the 1B picks "reply" for
        # lookup verbs, so the rule decides now); the talk brain
        # then answers with the result in view.
        patches = self._patches()
        patches.append(mock.patch.object(
            dc, "_decision_brain_loadable",
            lambda *a, **k: True))
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        args = mock.Mock()
        args.text = "search for the best fence paint"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mainmod.cmd_talk(args)
        out = buf.getvalue()
        self.assertEqual(rc, 0, out)
        decided = [t for t, _ in self.prompts if t == "decide"]
        self.assertFalse(
            decided, "the decision brain was called — the "
            "deterministic rule should have decided")
        prompt = self._talk_prompt()
        self.assertIn("Rain in Mandeville this week", prompt)
        self.assertIn(WEATHER_ANSWER, out)

    def test_no_overlap_turn_gains_no_loop_line(self):
        # No live loop at all: the turn still goes through the
        # brain with the result, and no loop line appears —
        # nothing is invented to fill the gap.
        self._seed_store(want=False)
        rc, out = self._talk("Will it rain this week?")
        self.assertEqual(rc, 0, out)
        self.assertIn(WEATHER_ANSWER, out)
        self.assertNotIn("fence", out)
        self.assertNotIn("Still open", self._talk_prompt())

    def test_correction_overlapping_a_lookup_reaches_brain(self):
        # A correction overlapping a research-routed question
        # also yields to the brain: the correction is in the
        # talk prompt alongside the search result.
        self._seed_store(want=True, correction=True)
        rc, out = self._talk("Will it rain this week?")
        self.assertEqual(rc, 0, out)
        prompt = self._talk_prompt()
        self.assertIn("Rain in Mandeville this week", prompt)
        self.assertIn("Don't assume I'm free on weekends", prompt)
        self.assertIn(WEATHER_ANSWER, out)


if __name__ == "__main__":
    unittest.main()
