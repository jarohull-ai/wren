"""Tests for tools/research.py + the source catalog in tools/learn.py
(V5 online research) and the `research` / `sources` CLI commands.

Stdlib unittest only. No live network anywhere in this file: every
search/fetch goes through a mocked urlopen returning canned HTML.
Invented examples only — never real personal data. Genderless
language throughout. Nothing here writes into the tree's self/:
switches and sources live in tmp dirs, passed through the test
hooks.
"""

import argparse
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import learn, research  # noqa: E402
import main as mainmod  # noqa: E402

DAY1 = "2026-11-08"

LITE_HTML = """<html><body><table>
<tr><td>1.&nbsp;</td><td>
<a rel="nofollow" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Farxiv.org%2Fabs%2F2301.00001&amp;rut=abc" class='result-link'>Quantum paper - arXiv</a>
</td></tr>
<tr><td>&nbsp;</td><td class='result-snippet'>A <b>quantum</b> paper about chemistry and physics.</td></tr>
<tr><td>2.&nbsp;</td><td>
<a rel="nofollow" href="https://en.wikipedia.org/wiki/Quantum_chemistry" class='result-link'>Quantum chemistry - Wikipedia</a>
</td></tr>
<tr><td>&nbsp;</td><td class='result-snippet'>Quantum chemistry applies quantum mechanics to chemical systems.</td></tr>
</table></body></html>"""

HTML_HTML = """<html><body>
<a class="result__a" href="https://example.org/page">Example page</a>
<a class="result__snippet" href="https://example.org/page">An example snippet.</a>
</body></html>"""

CHALLENGE_HTML = """<html><head><title>DuckDuckGo</title></head><body>
Unfortunately, bots use DuckDuckGo too. Please complete the
following challenge to confirm this search was made by a human.
</body></html>"""

FETCH_HTML = """<html><head><title>Test Page</title></head><body>
<script>var secret = 1;</script>
<style>p { color: red; }</style>
<p>Hello world, this is a test page.</p>
<p>Second paragraph here.</p>
</body></html>"""


class FakeResponse:
    """Minimal urlopen response: read(), context manager, status."""

    def __init__(self, body, status=200):
        self._body = body if isinstance(body, bytes) else body.encode("utf-8")
        self.status = status
        self._pos = 0

    def read(self, n=-1):
        if n is None or n < 0:
            chunk, self._pos = self._body[self._pos:], len(self._body)
            return chunk
        chunk = self._body[self._pos:self._pos + n]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _url_of(url_or_request):
    return getattr(url_or_request, "full_url", url_or_request)


class ResearchTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.switches = self.dir / "switches.json"
        self.switches.write_text(json.dumps(
            {"master": True, "network": True}))
        self.sources = self.dir / "sources.json"
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    # -- helpers ---------------------------------------------------

    def _urlopen_lite(self, url_or_request, timeout=None):
        self.calls.append(_url_of(url_or_request))
        return FakeResponse(LITE_HTML)

    def _search(self, query, **kw):
        return research.search(query, today=DAY1,
                               urlopen=self._urlopen_lite,
                               switches_path=str(self.switches),
                               sources_path=str(self.sources), **kw)

    def _fetch(self, url, **kw):
        def _open(url_or_request, timeout=None):
            self.calls.append(_url_of(url_or_request))
            return FakeResponse(FETCH_HTML)

        return research.fetch(url, today=DAY1,
                              urlopen=_open,
                              switches_path=str(self.switches), **kw)

    def _switches_off(self, **overrides):
        data = {"master": True, "network": True}
        data.update(overrides)
        path = self.dir / "switches-off.json"
        path.write_text(json.dumps(data))
        return str(path)

    # -- search: mocked results, source + date on every hit --------

    def test_search_returns_results_with_source_and_date(self):
        out = self._search("quantum chemistry")
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["results"]), 2)
        self.assertEqual(out["date"], DAY1)
        self.assertEqual(out["source"], "DuckDuckGo Lite")
        for r in out["results"]:
            self.assertEqual(set(r.keys()),
                             {"title", "url", "snippet", "source",
                              "date", "date_note"})
            self.assertEqual(r["date"], DAY1)
            self.assertIn("search date", r["date_note"])
            self.assertTrue(r["source"])
            self.assertTrue(r["url"].startswith("https://"))
        self.assertEqual(out["results"][0]["title"],
                         "Quantum paper - arXiv")
        # The redirect link was unwrapped to the real URL.
        self.assertEqual(out["results"][0]["url"],
                         "https://arxiv.org/abs/2301.00001")
        self.assertEqual(out["results"][0]["source"], "arxiv.org")
        self.assertIn("quantum", out["results"][0]["snippet"].lower())
        self.assertEqual(out["preferred_sources"], [])
        self.assertIn("No trusted source", out["note"])

    def test_search_html_endpoint_fallback_when_lite_has_no_results(self):
        def _open(url_or_request, timeout=None):
            url = _url_of(url_or_request)
            if "lite.duckduckgo" in url:
                return FakeResponse(CHALLENGE_HTML)
            return FakeResponse(HTML_HTML)

        out = research.search("example", today=DAY1, urlopen=_open,
                              switches_path=str(self.switches),
                              sources_path=str(self.sources))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["source"], "DuckDuckGo")
        self.assertEqual(len(out["results"]), 1)
        self.assertEqual(out["results"][0]["title"], "Example page")

    def test_search_bot_challenge_on_both_endpoints_is_a_plain_failure(self):
        out = research.search("example", today=DAY1,
                              urlopen=lambda u, timeout=None:
                              FakeResponse(CHALLENGE_HTML),
                              switches_path=str(self.switches),
                              sources_path=str(self.sources))
        self.assertFalse(out["ok"])
        self.assertEqual(out["results"], [])
        self.assertIn("no search results", out["error"])
        self.assertIn("Nothing was made up", out["error"])

    def test_search_no_internet_refusal_names_no_internet(self):
        def _down(url_or_request, timeout=None):
            raise urllib.error.URLError("Name or service not known")

        out = research.search("quantum chemistry", today=DAY1,
                              urlopen=_down,
                              switches_path=str(self.switches),
                              sources_path=str(self.sources))
        self.assertFalse(out["ok"])
        self.assertEqual(out["results"], [])
        self.assertIn("no internet here right now", out["error"])

    def test_search_fetch_failure_names_url_and_failure(self):
        def _missing(url_or_request, timeout=None):
            raise urllib.error.HTTPError(_url_of(url_or_request), 404,
                                         "Not Found", None, None)

        out = research.fetch("https://example.org/gone", today=DAY1,
                             urlopen=_missing,
                             switches_path=str(self.switches))
        self.assertFalse(out["ok"])
        self.assertIn("https://example.org/gone", out["error"])
        self.assertIn("404", out["error"])
        self.assertIn("no summary was guessed", out["error"])

    # -- fetch ------------------------------------------------------

    def test_fetch_returns_plain_text_with_source_and_date(self):
        out = self._fetch("https://example.org/test")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["title"], "Test Page")
        self.assertEqual(out["url"], "https://example.org/test")
        self.assertEqual(out["source"], "example.org")
        self.assertEqual(out["fetched_date"], DAY1)
        self.assertIn("Hello world", out["text"])
        self.assertIn("Second paragraph", out["text"])
        # Scripts and styles are stripped, not rendered as text.
        self.assertNotIn("secret", out["text"])
        self.assertNotIn("color: red", out["text"])
        self.assertNotIn("<p>", out["text"])
        self.assertFalse(out["truncated"])

    def test_fetch_rejects_non_http_url(self):
        out = self._fetch("ftp://example.org/file")
        self.assertFalse(out["ok"])
        self.assertIn("http:// or https://", out["error"])
        self.assertEqual(self.calls, [])  # nothing was sent

    def test_fetch_text_is_capped(self):
        big = "<html><head><title>Big</title></head><body><p>" + \
            "word " * 6000 + "</p></body></html>"

        def _big(url_or_request, timeout=None):
            return FakeResponse(big)

        out = research.fetch("https://example.org/big", today=DAY1,
                             urlopen=_big,
                             switches_path=str(self.switches))
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["truncated"])
        self.assertEqual(len(out["text"]), research.MAX_FETCH_TEXT_CHARS)

    # -- input clamps ------------------------------------------------

    def test_query_clamps(self):
        out = self._search("")
        self.assertFalse(out["ok"])
        self.assertEqual(self.calls, [])
        out = self._search("x" * 201)
        self.assertFalse(out["ok"])
        self.assertIn("200", out["error"])
        self.assertEqual(self.calls, [])
        out = self._search("x" * 200)
        self.assertTrue(out["ok"], out)  # exactly at the limit: sent

    # -- refusal gate -------------------------------------------------

    def test_refusal_gate_blocks_make_requests_before_sending(self):
        out = self._search("how to make a bomb")
        self.assertFalse(out["ok"])
        self.assertTrue(out["refused"])
        self.assertIn("can't help make weapons", out["error"])
        self.assertEqual(self.calls, [])
        out = self._fetch("https://example.org/how to make explosives")
        self.assertFalse(out["ok"])
        self.assertTrue(out["refused"])
        self.assertEqual(self.calls, [])

    def test_personal_lookup_refusals(self):
        for q in ("home address of Alex Rivera",
                  "phone number of Jordan Lee",
                  "where does Sam Okafor live",
                  "track the location of Alex Rivera"):
            out = self._search(q)
            self.assertFalse(out["ok"], q)
            self.assertTrue(out["refused"], q)
            self.assertIn("private information", out["error"], q)
        self.assertEqual(self.calls, [])
        # A general question about a public topic is NOT a lookup.
        out = self._search("quantum chemistry")
        self.assertTrue(out["ok"], out)

    # -- network switch gate ------------------------------------------

    def test_network_switch_off_refuses_and_names_the_switch(self):
        off = self._switches_off(network=False)
        out = research.search("quantum chemistry", today=DAY1,
                              urlopen=self._urlopen_lite,
                              switches_path=off,
                              sources_path=str(self.sources))
        self.assertFalse(out["ok"])
        self.assertIn("network switch", out["error"].lower())
        self.assertEqual(self.calls, [])
        out = research.fetch("https://example.org/x", today=DAY1,
                             urlopen=self._urlopen_lite,
                             switches_path=off)
        self.assertFalse(out["ok"])
        self.assertIn("network switch", out["error"].lower())

    def test_master_off_blocks_research(self):
        for overrides in ({"master": False},):
            off = self._switches_off(**overrides)
            out = research.search("quantum chemistry", today=DAY1,
                                  urlopen=self._urlopen_lite,
                                  switches_path=off,
                                  sources_path=str(self.sources))
            self.assertFalse(out["ok"])
            self.assertEqual(self.calls, [])

    def test_missing_switches_file_reads_as_off(self):
        out = research.search("quantum chemistry", today=DAY1,
                              urlopen=self._urlopen_lite,
                              switches_path=str(self.dir / "nope.json"),
                              sources_path=str(self.sources))
        self.assertFalse(out["ok"])
        self.assertEqual(self.calls, [])

    # -- source catalog (learn.py extension) --------------------------

    def test_seeded_catalog_is_proposed_never_trusted(self):
        rows = learn.list_sources(sources_path=str(self.sources))
        names = [r["name"] for r in rows]
        self.assertEqual(names, ["DuckDuckGo Lite", "Wikipedia",
                                 "arXiv", "PubMed"])
        for r in rows:
            self.assertEqual(r["status"], "proposed")
            self.assertIsNone(r["say_so"])
            self.assertTrue(r["url"].startswith("https://"))
            self.assertTrue(r["covers"])
            self.assertEqual(set(r.keys()),
                             {"name", "url", "covers", "added_date",
                              "added_by", "status", "say_so"})
        self.assertEqual(learn.trusted_sources(
            sources_path=str(self.sources)), [])
        # No key anywhere in the seeded catalog.
        for r in rows:
            self.assertIsNone(r.get("key") if "key" in r else None)

    def test_propose_does_not_trust(self):
        out = learn.propose_source("Example", "https://example.org/",
                                   "examples", today=DAY1,
                                   sources_path=str(self.sources))
        self.assertTrue(out["ok"], out)
        self.assertIn("only proposed", out["message"])
        rows = learn.list_sources(sources_path=str(self.sources))
        row = next(r for r in rows if r["name"] == "Example")
        self.assertEqual(row["status"], "proposed")
        self.assertIsNone(row["say_so"])
        self.assertEqual(row["added_date"], DAY1)
        self.assertEqual(row["added_by"], "helper")
        self.assertNotIn("Example", [r["name"] for r in learn.trusted_sources(
            sources_path=str(self.sources))])

    def test_propose_rejects_bad_url_and_duplicates(self):
        out = learn.propose_source("Bad", "ftp://example.org/", "things",
                                   sources_path=str(self.sources))
        self.assertFalse(out["ok"])
        self.assertIn("http", out["message"])
        learn.propose_source("Example", "https://example.org/",
                             "examples", today=DAY1,
                             sources_path=str(self.sources))
        out = learn.propose_source("example", "https://example.org/",
                                   "examples", today=DAY1,
                                   sources_path=str(self.sources))
        self.assertFalse(out["ok"])
        self.assertIn("already in the catalog", out["message"])
        self.assertEqual(len([r for r in learn.list_sources(
            sources_path=str(self.sources)) if r["name"] == "Example"]), 1)

    def test_approve_needs_owner_say_so_for_that_exact_source(self):
        learn.propose_source("Example", "https://example.org/",
                             "examples", today=DAY1,
                             sources_path=str(self.sources))
        # No say-so: stays proposed.
        out = learn.approve_source("Example",
                                   sources_path=str(self.sources))
        self.assertFalse(out["ok"])
        self.assertIn("Say-so must come from the owner", out["message"])
        # Say-so for a different source: stays proposed.
        out = learn.approve_source(
            "Example",
            say_so={"by": "owner", "date": DAY1, "source": "Wikipedia"},
            sources_path=str(self.sources))
        self.assertFalse(out["ok"])
        self.assertIn("exact source", out["message"])
        # Say-so from someone else: stays proposed.
        out = learn.approve_source(
            "Example",
            say_so={"by": "someone else", "date": DAY1,
                    "source": "Example"},
            sources_path=str(self.sources))
        self.assertFalse(out["ok"])
        rows = learn.list_sources(sources_path=str(self.sources))
        row = next(r for r in rows if r["name"] == "Example")
        self.assertEqual(row["status"], "proposed")
        self.assertEqual(learn.trusted_sources(
            sources_path=str(self.sources)), [])

    def test_approve_with_say_so_trusts_and_records_it(self):
        learn.propose_source("Example", "https://example.org/",
                             "examples", today=DAY1,
                             sources_path=str(self.sources))
        out = learn.approve_source(
            "Example",
            say_so={"by": "owner", "date": DAY1, "source": "Example"},
            today=DAY1, sources_path=str(self.sources))
        self.assertTrue(out["ok"], out)
        self.assertIn("trusted source", out["message"])
        rows = learn.list_sources(sources_path=str(self.sources))
        row = next(r for r in rows if r["name"] == "Example")
        self.assertEqual(row["status"], "approved")
        self.assertEqual(row["say_so"],
                         {"by": "owner", "date": DAY1, "source": "Example"})
        self.assertEqual([r["name"] for r in learn.trusted_sources(
            sources_path=str(self.sources))], ["Example"])

    def test_approve_seeded_source_trusts_it(self):
        out = learn.approve_source(
            "arXiv",
            say_so={"by": "owner", "date": DAY1, "source": "arXiv"},
            today=DAY1, sources_path=str(self.sources))
        self.assertTrue(out["ok"], out)
        self.assertIn("arXiv", [r["name"] for r in learn.trusted_sources(
            sources_path=str(self.sources))])
        # Approving wrote the file: the seeds are now persisted.
        self.assertTrue(self.sources.exists())

    def test_reject_removes(self):
        learn.propose_source("Example", "https://example.org/",
                             "examples", today=DAY1,
                             sources_path=str(self.sources))
        out = learn.reject_source("Example", sources_path=str(self.sources))
        self.assertTrue(out["ok"], out)
        self.assertNotIn("Example", [r["name"] for r in learn.list_sources(
            sources_path=str(self.sources))])
        out = learn.reject_source("Example", sources_path=str(self.sources))
        self.assertFalse(out["ok"])

    def test_reject_seeded_source_removes_it(self):
        out = learn.reject_source("PubMed", sources_path=str(self.sources))
        self.assertTrue(out["ok"])
        self.assertNotIn("PubMed", [r["name"] for r in learn.list_sources(
            sources_path=str(self.sources))])

    # -- research prefers a trusted source covering the query ---------

    def test_research_prefers_trusted_source_and_says_so(self):
        learn.approve_source(
            "arXiv",
            say_so={"by": "owner", "date": DAY1, "source": "arXiv"},
            today=DAY1, sources_path=str(self.sources))
        out = self._search("quantum physics papers")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["preferred_sources"], ["arXiv"])
        self.assertIn("Trusted sources preferred", out["note"])
        self.assertIn("arXiv", out["note"])
        # The arXiv result (second in engine order) is listed first.
        self.assertEqual(out["results"][0]["source"], "arxiv.org")

    def test_research_does_not_prefer_proposed_sources(self):
        out = self._search("quantum physics papers")
        self.assertEqual(out["preferred_sources"], [])
        self.assertIn("No trusted source", out["note"])
        # The arXiv result is first here only because the engine
        # put it first — nothing was preferred for it.

    def test_preferred_sources_only_when_covers_match(self):
        learn.approve_source(
            "PubMed",
            say_so={"by": "owner", "date": DAY1, "source": "PubMed"},
            today=DAY1, sources_path=str(self.sources))
        # "quantum physics" shares no covers word with PubMed
        # (medicine, biomedical, biology, health, clinical,
        # research, papers) — so PubMed is not preferred.
        out = self._search("quantum physics")
        self.assertEqual(out["preferred_sources"], [])

    # -- existing tool learning is untouched ---------------------------

    def test_tool_catalog_still_has_17_entries(self):
        self.assertEqual(len(learn.CATALOG), 17)

    # -- CLI dispatch ---------------------------------------------------

    def test_cli_research_search_prints_results(self):
        stub = {"ok": True, "query": "quantum chemistry",
                "results": [{"title": "Quantum chemistry - Wikipedia",
                             "url": "https://en.wikipedia.org/wiki/Quantum_chemistry",
                             "snippet": "A branch of chemistry.",
                             "source": "en.wikipedia.org",
                             "date": DAY1,
                             "date_note": "search date, not the page's publication date"}],
                "source": "DuckDuckGo Lite", "date": DAY1,
                "preferred_sources": [], "note": "No trusted source covers this query."}
        import unittest.mock as mock

        with mock.patch.object(mainmod, "blocked", return_value=None), \
                mock.patch.object(mainmod.researchmod, "network_gate",
                                  return_value=None), \
                mock.patch.object(mainmod.researchmod, "search",
                                  return_value=stub):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mainmod.cmd_research(argparse.Namespace(
                    op="search", text=["quantum", "chemistry"]))
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Quantum chemistry - Wikipedia", out)
        self.assertIn("en.wikipedia.org", out)
        self.assertIn(DAY1, out)

    def test_cli_research_fetch_prints_text(self):
        stub = {"ok": True, "title": "Test Page",
                "url": "https://example.org/test",
                "text": "Hello world", "fetched_date": DAY1,
                "source": "example.org", "truncated": False}
        import unittest.mock as mock

        with mock.patch.object(mainmod, "blocked", return_value=None), \
                mock.patch.object(mainmod.researchmod, "network_gate",
                                  return_value=None), \
                mock.patch.object(mainmod.researchmod, "fetch",
                                  return_value=stub):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mainmod.cmd_research(argparse.Namespace(
                    op="fetch", text=["https://example.org/test"]))
        self.assertEqual(rc, 0)
        self.assertIn("Hello world", buf.getvalue())

    def test_cli_research_network_off_names_the_switch(self):
        import unittest.mock as mock

        with mock.patch.object(mainmod, "blocked", return_value=None), \
                mock.patch.object(mainmod.researchmod, "network_gate",
                                  return_value="The network switch is OFF — turn the network switch on in the Switches tab and ask again."):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mainmod.cmd_research(argparse.Namespace(
                    op="search", text=["quantum"]))
        self.assertEqual(rc, 1)
        self.assertIn("network switch", buf.getvalue())
        self.assertIn("turn the network switch on", buf.getvalue())

    def test_cli_research_sources_lists_trusted(self):
        import unittest.mock as mock

        rows = [{"name": "arXiv", "url": "https://arxiv.org/",
                 "covers": "physics papers",
                 "say_so": {"by": "owner", "date": DAY1,
                            "source": "arXiv"}}]
        with mock.patch.object(mainmod, "blocked", return_value=None), \
                mock.patch.object(mainmod.learnmod, "trusted_sources",
                                  return_value=rows):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mainmod.cmd_research(argparse.Namespace(op="sources",
                                                             text=[]))
        self.assertEqual(rc, 0)
        self.assertIn("arXiv", buf.getvalue())

    def test_cli_sources_propose_approve_reject(self):
        import unittest.mock as mock

        with mock.patch.object(mainmod, "blocked", return_value=None), \
                mock.patch.object(
                    mainmod.learnmod, "propose_source",
                    return_value={"ok": True, "name": "Example",
                                  "message": "proposed"}) as propose, \
                mock.patch.object(
                    mainmod.learnmod, "approve_source",
                    return_value={"ok": True, "name": "Example",
                                  "message": "trusted"}) as approve, \
                mock.patch.object(
                    mainmod.learnmod, "reject_source",
                    return_value={"ok": True, "name": "Example",
                                  "message": "removed"}) as reject:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mainmod.cmd_sources(argparse.Namespace(
                    op="propose", name="Example",
                    url="https://example.org/", covers="examples"))
            self.assertEqual(rc, 0)
            self.assertIn("proposed", buf.getvalue())
            propose.assert_called_once()
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mainmod.cmd_sources(argparse.Namespace(
                    op="approve", name="Example", url=None, covers=None))
            self.assertEqual(rc, 0)
            self.assertIn("trusted", buf.getvalue())
            say_so = approve.call_args[1]["say_so"]
            self.assertEqual(say_so["by"], "owner")
            self.assertEqual(say_so["source"], "Example")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mainmod.cmd_sources(argparse.Namespace(
                    op="reject", name="Example", url=None, covers=None))
            self.assertEqual(rc, 0)
            self.assertIn("removed", buf.getvalue())

    def test_cli_blocked_by_master_off(self):
        import unittest.mock as mock

        with mock.patch.object(mainmod, "blocked",
                               return_value="Master switch is OFF — nothing runs."):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mainmod.cmd_research(argparse.Namespace(
                    op="search", text=["quantum"]))
        self.assertEqual(rc, 1)
        self.assertIn("Master", buf.getvalue())

    # -- lookup: a failed search returns the plain reason ---------
    # (Nov 22, B4 fix — the research door retired as an answerer:
    # search_and_read returns the report or the plain reason, and
    # the TALK brain explains it in its own words with the live
    # context in view. The plain sentence is no longer assembled
    # here — the brain says it, fresh every time — so these tests
    # pin the reason text the brain sees, not a reply.)

    def test_chat_turn_network_off_is_brain_reasoned(self):
        import unittest.mock as mock

        gate = ("The network switch is OFF — turn the network "
                "switch on in the Switches tab and ask again.")
        with mock.patch.object(
                research, "search",
                return_value={"ok": False, "error": gate}):
            got = research.search_and_read("weather in Mandeville")
        self.assertFalse(got["ok"])
        # The reason names the switch and says it is off — the
        # brain sees this text, so its own-words reply says what
        # is needed (V35 naming requirement).
        self.assertIn("network", got["error"].lower())
        self.assertIn("switch", got["error"].lower())
        self.assertIn("off", got["error"].lower())

    def test_chat_turn_failure_falls_back_when_no_brain(self):
        import unittest.mock as mock

        gate = ("The network switch is OFF — turn the network "
                "switch on in the Switches tab and ask again.")
        with mock.patch.object(
                research, "search",
                return_value={"ok": False, "error": gate}):
            got = research.search_and_read("weather in Mandeville")
        self.assertFalse(got["ok"])
        self.assertEqual(got["error"], gate)

    def test_chat_turn_honours_the_passed_tree_not_the_live_file(self):
        # Phase 2, Nov 21: the lookup called search() with no
        # switches path, so the gate read the LIVE switches
        # file whatever tree the turn ran in — the golden
        # g15-004 check failed only because the live network
        # switch was ON for the live round while the check's
        # own tree had it OFF. A tree with the network off
        # refuses here, and no search runs at all (no network
        # call is recorded).
        tree = self.dir / "tree"
        (tree / "self").mkdir(parents=True)
        (tree / "self" / "switches.json").write_text(json.dumps(
            {"master": True, "network": False}))
        got = research.search_and_read(
            "weather today",
            switches_path=tree / "self" / "switches.json")
        self.assertFalse(got["ok"])
        self.assertIn("network switch is OFF", got["error"])
        self.assertEqual(self.calls, [])

    def test_chat_turn_no_results_is_brain_reasoned(self):
        import unittest.mock as mock

        with mock.patch.object(
                research, "search",
                return_value={"ok": True, "query": "zibble",
                              "results": [], "source": "test",
                              "date": DAY1}):
            got = research.search_and_read("zibble")
        self.assertTrue(got["ok"])
        self.assertIn("found nothing", got["text"])

    # -- research query: small talk is not a weather ask, rain is --
    # Mis-routing fix (Nov 20, round 2): "nice weather today" is
    # small talk about the weather, not a lookup — the door used
    # to claim it because "weather today" sits inside it. And
    # "will it rain tomorrow" never reached the search at all —
    # the brain cannot know future weather, so a rain / snow
    # question must reach the search. (Nov 22, B4 fix: the claim
    # logic lives on as research_query(); the answer comes from
    # the talk brain, not the door.)

    def test_chat_turn_weather_small_talk_is_not_a_search(self):
        for text in ("nice weather today",
                     "nice weather tomorrow",
                     "I wonder what's the weather",
                     "what is the weather like?"):
            self.assertIsNone(research.research_query(text), text)

    def test_chat_turn_weather_asks_and_rain_reach_search(self):
        import unittest.mock as mock

        seen = []

        def fake_search(query, **_k):
            seen.append(query)
            return {"ok": True, "query": query, "results": [
                {"title": "Forecast", "url": "https://example.test/",
                 "snippet": "Sunny today."}], "source": "test",
                "date": DAY1}

        with mock.patch.object(research, "search", fake_search):
            with mock.patch.object(
                    research, "fetch",
                    return_value={"ok": False, "error": "no fetch"}):
                for text, want in (
                        ("what's the weather", "weather today"),
                        ("what's the weather tomorrow",
                         "weather tomorrow"),
                        ("tell me the weather today", "weather today"),
                        ("what's the weather outside", "weather today"),
                        ("will it rain tomorrow", "weather tomorrow"),
                        ("is it raining outside", "weather today"),
                        ("is it going to rain this weekend",
                         "weather today"),
                        ("will it snow tomorrow", "weather tomorrow")):
                    query = research.research_query(text)
                    self.assertEqual(query, want, text)
                    got = research.search_and_read(query)
                    self.assertTrue(got["ok"], text)
                    self.assertIn("Forecast", got["text"], text)
        self.assertEqual(seen, [
            "weather today", "weather tomorrow", "weather today",
            "weather today", "weather tomorrow", "weather today",
            "weather today", "weather tomorrow"])

    # -- GUI panel builds -----------------------------------------------

    def test_gui_research_panel_builds(self):
        try:
            import tkinter as tk
        except Exception as e:  # noqa: BLE001 — no Tk at all
            self.skipTest("tkinter unavailable (%s)" % e)
        from gui.app import WrenGui

        try:
            root = tk.Tk()
        except tk.TclError as e:
            self.skipTest("no display for the GUI test (%s)" % e)
        try:
            root.withdraw()
            app = WrenGui(root)
            root.update_idletasks()
            self.assertTrue(hasattr(app, "research_query"))
            self.assertTrue(hasattr(app, "research_out"))
            self.assertTrue(hasattr(app, "research_src_name"))
            # The Research tab exists in the Tools notebook.
            found = []

            def _walk(widget):
                from tkinter import ttk

                if isinstance(widget, ttk.Notebook):
                    for i in range(widget.index("end")):
                        found.append(widget.tab(i, "text"))
                for child in widget.winfo_children():
                    _walk(child)

            _walk(root)
            self.assertIn("Research", found, found)
            # The sources list rendered at build time (seeded catalog).
            text = app.research_out.get("1.0", "end")
            self.assertIn("arXiv", text)
            self.assertIn("Wikipedia", text)
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


BING_HTML = """<html><body><ol>
<li class="b_algo"><div><a href="https://www.bing.com/ck/a?!&amp;&amp;p=abc&amp;u=a1aHR0cHM6Ly9leGFtcGxlLm9yZy9iaW5nLXBhZ2U=&amp;ntb=1"><div class="tptxt"><div class="tptt">example.org</div><div class="tpmeta"><div class="b_attribution"><cite>https://example.org › bing-page</cite></div></div></div></a></div><h2><a href="https://www.bing.com/ck/a?!&amp;&amp;p=abc&amp;u=a1aHR0cHM6Ly9leGFtcGxlLm9yZy9iaW5nLXBhZ2U=&amp;ntb=1"><strong>Bing page title</strong></a></h2><div class="b_caption"><p>A bing snippet about the query.<a class="b_algoReadMore" href="https://www.bing.com/ck/a?!&amp;&amp;p=abc">Read more</a></p></div></li>
<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?!&amp;&amp;p=def&amp;u=a1aHR0cHM6Ly9leGFtcGxlLmNvbS9zZWNvbmQ=&amp;ntb=1">Second bing result</a></h2><div class="b_caption"><p>Second snippet.</p></div></li>
</ol></body></html>"""

YAHOO_HTML = """<html><body>
<div class="dd algo algo-sr"><div class="compTitle"><h3 class="title"><a class="ac-algo" href="https://r.search.yahoo.com/_ylt=abc/RU=https%3A%2F%2Fexample.org%2Fyahoo-page/RK=1">Yahoo page title</a></h3></div><div class="compText"><p class="lh-16">A yahoo snippet about the query.</p></div></div>
</body></html>"""

GOOGLE_HTML = """<html><body>
<div class="g"><div><div><a href="/url?q=https://example.org/google-page&sa=U&ved=123"><h3 class="LC20lb">Google page title</h3></a></div><div class="VwiC3b">A google snippet about the query.</div></div></div>
<div class="g"><div><div><a href="/url?q=https://example.com/second&sa=U&ved=456"><h3>Second google result</h3></a></div><div class="VwiC3b">Second snippet.</div></div></div>
</body></html>"""

WIKI_JSON = json.dumps([
    "quantum chemistry",
    ["Quantum chemistry"],
    ["Quantum chemistry applies quantum mechanics to chemical systems."],
    ["https://en.wikipedia.org/wiki/Quantum_chemistry"],
])

WIKI_EMPTY = json.dumps(["zzz", [], [], []])


class FallbackSearchTestCase(unittest.TestCase):
    """Multi-engine fallback (V40): if one search engine does
    not respond, try another; if none do, find another way to
    research (Wikipedia's own search) — never invented hits.
    No live network anywhere: every engine is a mocked urlopen
    returning canned HTML/JSON."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.switches = self.dir / "switches.json"
        self.switches.write_text(json.dumps(
            {"master": True, "network": True}))
        self.sources = self.dir / "sources.json"
        self.hosts = []

    def tearDown(self):
        self.tmp.cleanup()

    def _search(self, query, urlopen):
        return research.search(query, today=DAY1, urlopen=urlopen,
                               switches_path=str(self.switches),
                               sources_path=str(self.sources))

    def _open_for(self, mapping, default=None):
        """urlopen that answers per host from `mapping`
        {host-substring: body-or-exception}; records hosts."""
        def _open(url_or_request, timeout=None):
            from urllib.parse import urlparse

            url = _url_of(url_or_request)
            self.hosts.append(urlparse(url).netloc)
            for host_part, body in mapping.items():
                if host_part in url:
                    if isinstance(body, Exception):
                        raise body
                    return FakeResponse(body)
            if default is not None:
                if isinstance(default, Exception):
                    raise default
                return FakeResponse(default)
            return FakeResponse(CHALLENGE_HTML)

        return _open

    # -- the chain: one engine down, try the next ------------------

    def test_fallback_bing_when_duckduckgo_returns_nothing(self):
        out = self._search("example", self._open_for({
            "bing.com": BING_HTML}))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["source"], "Bing")
        self.assertEqual(len(out["results"]), 2)
        self.assertEqual(out["results"][0]["title"], "Bing page title")
        # The ck/a redirect was unwrapped to the real URL, and the
        # attribution wrapper link's breadcrumb text was not taken
        # as the title.
        self.assertEqual(out["results"][0]["url"],
                         "https://example.org/bing-page")
        self.assertNotIn("›", out["results"][0]["title"])
        self.assertIn("bing snippet", out["results"][0]["snippet"])
        # The nested "Read more" link is not part of the snippet.
        self.assertNotIn("Read more", out["results"][0]["snippet"])
        self.assertEqual(out["results"][0]["source"], "example.org")

    def test_fallback_google_after_bing_and_yahoo_fail(self):
        out = self._search("example", self._open_for({
            "google.com": GOOGLE_HTML}))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["source"], "Google")
        self.assertEqual(len(out["results"]), 2)
        self.assertEqual(out["results"][0]["title"], "Google page title")
        # The /url?q= redirect was unwrapped to the real URL.
        self.assertEqual(out["results"][0]["url"],
                         "https://example.org/google-page")
        self.assertIn("google snippet", out["results"][0]["snippet"])

    def test_yahoo_redirect_unwrapped_to_real_url(self):
        out = self._search("example", self._open_for({
            "yahoo.com": YAHOO_HTML}))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["source"], "Yahoo")
        self.assertEqual(out["results"][0]["title"], "Yahoo page title")
        # The r.search.yahoo.com RU= redirect was unwrapped.
        self.assertEqual(out["results"][0]["url"],
                         "https://example.org/yahoo-page")

    def test_engine_order_is_duckduckgo_bing_yahoo_google_then_wikipedia(self):
        out = self._search("example", self._open_for({
            "wikipedia.org": WIKI_EMPTY}))
        self.assertFalse(out["ok"])
        self.assertEqual(self.hosts, [
            "lite.duckduckgo.com", "html.duckduckgo.com",
            "www.bing.com", "search.yahoo.com", "www.google.com",
            "en.wikipedia.org",
        ])

    def test_offline_on_one_engine_tries_the_next(self):
        down = urllib.error.URLError("Name or service not known")
        out = self._search("example", self._open_for({
            "duckduckgo.com": down,
            "bing.com": BING_HTML}))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["source"], "Bing")

    # -- no engine answers: another way to research ----------------

    def test_wikipedia_fallback_when_no_engine_answers(self):
        out = self._search("quantum chemistry", self._open_for({
            "wikipedia.org": WIKI_JSON}))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["source"], "Wikipedia (direct search)")
        self.assertEqual(len(out["results"]), 1)
        self.assertEqual(out["results"][0]["title"], "Quantum chemistry")
        self.assertEqual(out["results"][0]["url"],
                         "https://en.wikipedia.org/wiki/Quantum_chemistry")
        self.assertEqual(out["results"][0]["source"], "en.wikipedia.org")
        self.assertIn("No search engine answered", out["note"])
        self.assertIn("Wikipedia's own search", out["note"])
        self.assertIn("not from a web search engine", out["note"])

    def test_wikipedia_bad_json_is_not_results(self):
        out = self._search("example", self._open_for({
            "wikipedia.org": '{"not": "opensearch"}'}))
        self.assertFalse(out["ok"])
        self.assertEqual(out["results"], [])
        self.assertIn("Nothing was made up", out["error"])

    # -- total failure: nothing invented, plainly named -------------

    def test_total_failure_invents_nothing_and_names_what_was_tried(self):
        out = self._search("example", self._open_for({
            "wikipedia.org": "not json at all"}))
        self.assertFalse(out["ok"])
        self.assertEqual(out["results"], [])
        self.assertIn("Nothing was made up", out["error"])
        self.assertIn(
            "DuckDuckGo Lite, DuckDuckGo, Bing, Yahoo, Google",
            out["error"])
        self.assertIn("Wikipedia's own search", out["error"])
        self.assertIn("answer from what I know", out["error"])

    def test_offline_on_all_engines_names_no_internet(self):
        down = urllib.error.URLError("Name or service not known")
        out = self._search("quantum chemistry",
                           self._open_for({}, default=down))
        self.assertFalse(out["ok"])
        self.assertEqual(out["results"], [])
        self.assertIn("no internet here right now", out["error"])


if __name__ == "__main__":
    unittest.main()
