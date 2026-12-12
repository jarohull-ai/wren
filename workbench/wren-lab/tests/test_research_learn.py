"""Learning by looking it up online (tools/learn.py learn_from_research).

Bunny, 2026-11-09 ~21:30 CST: learn from research, never from
untrusted people. ~21:37: when it doesn't know something it
looks it up online to learn it. The first result from a source
the owner has APPROVED is stored as a learned memory row with
its source URL and date — so the companion remembers what it
learned AND where it came from, the way a person remembers
where they read something. A result from an unapproved source
is never learned, however good it looks.

Stdlib unittest only. The web is faked (search_fn), the source
catalog and memories file are temp files — no network, no real
files touched.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import learn as learnmod  # noqa: E402

D = "2026-11-09"


def _sources(tmp_path, rows):
    p = tmp_path / "sources.json"
    p.write_text(json.dumps({"sources": rows}), encoding="utf-8")
    return p


def _approved(name, url, covers=""):
    return {"name": name, "url": url, "covers": covers,
            "status": "approved",
            "say_so": {"by": "owner", "date": D}}


def _proposed(name, url, covers=""):
    return {"name": name, "url": url, "covers": covers,
            "status": "proposed"}


def _search(results, ok=True, error=""):
    def fn(query):
        return {"ok": ok, "query": query, "results": results,
                "source": "DuckDuckGo Lite", "date": D,
                "preferred_sources": [], "note": "",
                "error": error}
    return fn


def _memories(tmp_path):
    return tmp_path / "memories.json"


def _rows(memories_path):
    if not memories_path.is_file():
        return []
    data = json.loads(memories_path.read_text(encoding="utf-8"))
    return data.get("rows", [])


class LearnFromResearchTestCase(unittest.TestCase):
    def test_learns_first_trusted_result(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            sources = _sources(tmp, [
                _approved("Wikipedia", "https://en.wikipedia.org",
                          "general knowledge")])
            mem = _memories(tmp)
            hits = [
                {"title": "Random blog", "url": "https://random.example/x",
                 "snippet": "shiny but untrusted", "source": "random.example"},
                {"title": "Coop height",
                 "url": "https://en.wikipedia.org/wiki/Chicken_coop",
                 "snippet": "Coops are raised off the ground.",
                 "source": "en.wikipedia.org"},
            ]
            r = learnmod.learn_from_research(
                "how high should a chicken coop sit", today=D,
                sources_path=sources, memories_path=mem,
                search_fn=_search(hits))
            self.assertTrue(r["ok"])
            self.assertEqual(r["status"], "learned")
            self.assertIn("en.wikipedia.org", r["source"])
            rows = _rows(mem)
            self.assertEqual(len(rows), 1)
            self.assertIn("Coops are raised", rows[0]["text"])
            self.assertEqual(rows[0]["source"], "research:en.wikipedia.org")
            self.assertEqual(rows[0]["topic"], "how high should a chicken coop sit")

    def test_untrusted_first_result_is_skipped_not_learned(self):
        # The trusted hit wins even when it is not first.
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            sources = _sources(tmp, [
                _approved("arXiv", "https://arxiv.org", "science")])
            mem = _memories(tmp)
            hits = [
                {"title": "Blog", "url": "https://blog.example/y",
                 "snippet": "untrusted", "source": "blog.example"},
                {"title": "Paper", "url": "https://arxiv.org/abs/1234",
                 "snippet": "trusted paper", "source": "arxiv.org"},
            ]
            r = learnmod.learn_from_research(
                "coop ventilation", today=D, sources_path=sources,
                memories_path=mem, search_fn=_search(hits))
            self.assertTrue(r["ok"])
            self.assertIn("arxiv.org", r["source"])
            self.assertEqual(len(_rows(mem)), 1)

    def test_refuses_when_no_result_is_trusted(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            sources = _sources(tmp, [
                _approved("Wikipedia", "https://en.wikipedia.org", "")])
            mem = _memories(tmp)
            hits = [{"title": "Blog", "url": "https://blog.example/y",
                     "snippet": "untrusted", "source": "blog.example"}]
            r = learnmod.learn_from_research(
                "coop ventilation", today=D, sources_path=sources,
                memories_path=mem, search_fn=_search(hits))
            self.assertFalse(r["ok"])
            self.assertEqual(r["status"], "untrusted")
            self.assertIn("Wikipedia", r["message"])
            self.assertEqual(_rows(mem), [])

    def test_refuses_when_nothing_is_approved(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            sources = _sources(tmp, [
                _proposed("Wikipedia", "https://en.wikipedia.org", "")])
            mem = _memories(tmp)
            hits = [{"title": "Wiki", "url": "https://en.wikipedia.org/wiki/X",
                     "snippet": "would-be trusted", "source": "en.wikipedia.org"}]
            r = learnmod.learn_from_research(
                "coop ventilation", today=D, sources_path=sources,
                memories_path=mem, search_fn=_search(hits))
            self.assertFalse(r["ok"])
            self.assertEqual(r["status"], "untrusted")
            self.assertIn("approve", r["message"])
            self.assertEqual(_rows(mem), [])

    def test_not_found_when_search_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            sources = _sources(tmp, [
                _approved("Wikipedia", "https://en.wikipedia.org", "")])
            mem = _memories(tmp)
            r = learnmod.learn_from_research(
                "nothing matches this", today=D, sources_path=sources,
                memories_path=mem, search_fn=_search([]))
            self.assertFalse(r["ok"])
            self.assertEqual(r["status"], "not_found")
            self.assertEqual(_rows(mem), [])

    def test_failed_search_never_invents(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            sources = _sources(tmp, [
                _approved("Wikipedia", "https://en.wikipedia.org", "")])
            mem = _memories(tmp)
            r = learnmod.learn_from_research(
                "coop ventilation", today=D, sources_path=sources,
                memories_path=mem,
                search_fn=_search([], ok=False, error="offline"))
            self.assertFalse(r["ok"])
            self.assertEqual(r["status"], "failed")
            self.assertEqual(_rows(mem), [])

    def test_empty_query(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            r = learnmod.learn_from_research(
                "   ", today=D, sources_path=_sources(tmp, []),
                memories_path=_memories(tmp), search_fn=_search([]))
            self.assertFalse(r["ok"])
            self.assertEqual(r["status"], "failed")


if __name__ == "__main__":
    unittest.main()
