"""Tests for Stage 3 S3-3: the self-directed research loop,
attended form (tools/research_loop.py).

The design's gate, asserted on the ledger rows (not on chat
text): five questions worked alone, each finding stored with
source + date + confidence, each gap recorded with a retry
date, zero invented facts. Plus the hard rules: an
unverifiable claim ends removed, qualified, or recorded
unresolved — never presented as fact; a new source is
proposed, never added silently; findings are NEVER written
to memory; files may be read, but nothing from files is
proposed to memory.

Everything here uses invented data and tmp dirs: no test
writes into the tree's self/, no test touches the real
sources catalog, and no test makes a real web call — the
search and fetch functions are injected fakes.
"""

import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import research_loop as loop  # noqa: E402
from tools import think as thinkmod  # noqa: E402
from tools import learn as learnmod  # noqa: E402

DAY = date(2026, 11, 12)
DAY_S = "2026-11-12"


def _base(tmp_path):
    """A fake self/ dir: queue + ledger + sources catalog +
    a memories file whose bytes must never change."""
    base = tmp_path / "self"
    base.mkdir()
    (base / "still_dont_know.json").write_text(
        json.dumps({"questions": []}), encoding="utf-8")
    (base / "claim_ledger.json").write_text(
        json.dumps({"claims": []}), encoding="utf-8")
    sources = {"sources": [
        {"name": "Wikipedia", "url": "https://en.wikipedia.org/",
         "covers": "general knowledge, encyclopedia",
         "added_date": "2026-11-08", "added_by": "seeded catalog",
         "status": "approved",
         "say_so": {"by": "owner", "date": "2026-11-08",
                    "source": "Wikipedia"}},
        {"name": "arXiv", "url": "https://arxiv.org/",
         "covers": "physics, mathematics, computer science, papers",
         "added_date": "2026-11-08", "added_by": "seeded catalog",
         "status": "approved",
         "say_so": {"by": "owner", "date": "2026-11-08",
                    "source": "arXiv"}},
    ]}
    (base / "sources.json").write_text(
        json.dumps(sources), encoding="utf-8")
    (base / "memories.json").write_text(
        json.dumps({"rows": [{"id": 1, "text": "Bunny likes tea.",
                              "status": "live"}]}),
        encoding="utf-8")
    return base


def _sources_path(base):
    return base / "sources.json"


def _md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def _search_wikipedia(url):
    def search(query):
        return {"ok": True, "query": query, "results": [
            {"title": "Result", "url": url,
             "snippet": "a trusted result",
             "source": "en.wikipedia.org", "date": DAY_S}],
            "source": "DuckDuckGo Lite", "date": DAY_S}
    return search


def _fetch_text(text_by_url):
    def fetch(url):
        if url not in text_by_url:
            return {"ok": False, "error": "not found", "url": url}
        return {"ok": True, "title": url, "url": url,
                "text": text_by_url[url], "fetched_date": DAY_S,
                "source": "en.wikipedia.org", "truncated": False}
    return fetch


# --- the queue is a research queue, not a task note -------------------

def test_add_question_is_separate_from_tasks(tmp_path):
    base = _base(tmp_path)
    row = loop.add_question("What is a quark?", today=DAY, base=base)
    assert row["question"] == "What is a quark?"
    assert row["status"] == "open"
    assert row["last_attempt_date"] is None
    assert row["retry_date"] is None
    assert row["tried"] == []
    # The queue file holds it; no tasks file was created or touched.
    assert not (tmp_path / "tasks.md").exists()
    assert loop.list_open_questions(base) == [row]
    # Adding the same question twice changes nothing.
    again = loop.add_question("  what is a quark? ", today=DAY, base=base)
    assert again["id"] == row["id"]
    assert len(loop.load_questions(base)) == 1


def test_pick_is_one_blocking_most_then_oldest_and_skips_not_due(tmp_path):
    base = _base(tmp_path)
    loop.add_question("Old unblocking question", today=date(2026, 11, 10),
                      base=base, blocking=0)
    loop.add_question("Blocking question", today=DAY, base=base, blocking=3)
    loop.add_question("Newer question", today=DAY, base=base, blocking=0)
    picked = loop.pick_one_open_question(base=base, today=DAY)
    assert picked["question"] == "Blocking question"
    # A question whose retry date has not arrived is never picked.
    loop.record_attempt(picked["id"], "searched the web", today=DAY,
                        base=base, retry_days=7)
    assert loop.find_question(question_id=picked["id"], base=base)[
        "retry_date"] == "2026-11-19"
    picked2 = loop.pick_one_open_question(base=base, today=DAY)
    assert picked2["question"] == "Old unblocking question"
    # Nothing due at all: an empty queue picks nothing.
    assert loop.pick_one_open_question(
        base=tmp_path / "empty", today=DAY) is None


def test_think_tick_picks_the_same_one_question(tmp_path):
    base = _base(tmp_path)
    loop.add_question("What is a quark?", today=DAY, base=base)
    loop.add_question("What is a gluon?", today=DAY, base=base,
                      blocking=2)
    assert thinkmod.pick_research_question(base=base, today=DAY) == \
        "What is a gluon?"
    assert thinkmod.pick_research_question(
        base=tmp_path / "empty", today=DAY) is None


# --- the design's gate: five questions worked alone -------------------

FIVE = [
    ("What is a quark?",
     "https://en.wikipedia.org/wiki/Quark",
     "A quark is a type of elementary particle and a fundamental "
     "constituent of matter. Quarks combine to form composite "
     "particles called hadrons."),
    ("What is a gluon?",
     "https://en.wikipedia.org/wiki/Gluon",
     "A gluon is an elementary particle that acts as the exchange "
     "particle for the strong force between quarks."),
    ("What is a photon?",
     "https://en.wikipedia.org/wiki/Photon",
     "A photon is an elementary particle that is a quantum of the "
     "electromagnetic field and the force carrier for light."),
    ("What is a neutron?",
     "https://en.wikipedia.org/wiki/Neutron",
     "A neutron is a subatomic particle with no electric charge "
     "and a mass slightly greater than that of a proton."),
    ("What is an electron?",
     "https://en.wikipedia.org/wiki/Electron",
     "An electron is a subatomic particle with a negative electric "
     "charge and a mass much smaller than a proton."),
]


def _five_fakes():
    texts = {url: text for _q, url, text in FIVE}

    def search(query):
        for q, url, _text in FIVE:
            if q == query:
                return {"ok": True, "query": query, "results": [
                    {"title": q, "url": url, "snippet": "trusted",
                     "source": "en.wikipedia.org", "date": DAY_S}],
                    "source": "DuckDuckGo Lite", "date": DAY_S}
        return {"ok": True, "query": query, "results": [],
                "source": "DuckDuckGo Lite", "date": DAY_S}

    return search, _fetch_text(texts), texts


def test_five_questions_worked_alone_gate(tmp_path):
    base = _base(tmp_path)
    for q, _url, _text in FIVE:
        loop.add_question(q, today=DAY, base=base)
    search, fetch, texts = _five_fakes()
    memories_before = _md5(base / "memories.json")
    for _ in range(5):
        result = loop.tick(base=base, today=DAY, search_fn=search,
                           fetch_fn=fetch, file_search_fn=None,
                           sources_path=_sources_path(base))
        assert result["status"] == "found", result
        assert result["claims"], result
    # Nothing left due: a sixth tick researches nothing.
    assert loop.tick(base=base, today=DAY, search_fn=search,
                     fetch_fn=fetch, file_search_fn=None,
                     sources_path=_sources_path(base))["status"] == \
        "nothing_due"
    rows = loop.list_claims(base)
    assert len(rows) == 5
    for row in rows:
        # Each finding stored with source + date + confidence.
        assert row["source"].startswith("https://"), row
        assert row["date_checked"] == DAY_S, row
        assert isinstance(row["confidence"], int) and \
            0 < row["confidence"] <= 100, row
        assert row["unresolved_question"] in \
            [q for q, _u, _t in FIVE] or row["status"] == "verified", row
        # Zero invented facts, asserted on the ledger rows:
        # every claim's words are in the document it came from.
        source_text = texts[row["source"]]
        assert loop.verify_against_document(row["claim"], source_text), row
    assert len(loop.list_open_questions(base)) == 0
    # Findings are NEVER written to memory.
    assert _md5(base / "memories.json") == memories_before


def test_gap_records_retry_date_and_tries_nothing_up(tmp_path):
    base = _base(tmp_path)
    loop.add_question("What is a zorkmid?", today=DAY, base=base)

    def search(query):
        return {"ok": True, "query": query, "results": [],
                "source": "DuckDuckGo Lite", "date": DAY_S}

    result = loop.tick(base=base, today=DAY, search_fn=search,
                       fetch_fn=_fetch_text({}), file_search_fn=None,
                       sources_path=_sources_path(base))
    assert result["status"] == "gap"
    assert result["claims"] == []
    row = loop.load_questions(base)[0]
    assert row["status"] == "open"
    assert row["last_attempt_date"] == DAY_S
    assert row["tried"], row
    assert row["retry_date"] == "2026-11-19"
    assert "2026-11-19" in result["gap"]
    assert loop.list_claims(base) == []
    # The gap is not due again until its retry date.
    assert loop.pick_one_open_question(base=base, today=DAY) is None
    assert loop.pick_one_open_question(
        base=base, today=date(2026, 11, 19)) is not None


def test_tick_picks_exactly_one_open_question_per_tick(tmp_path):
    base = _base(tmp_path)
    loop.add_question("What is a quark?", today=DAY, base=base)
    loop.add_question("What is a gluon?", today=DAY, base=base)
    search, fetch, _texts = _five_fakes()
    first = loop.tick(base=base, today=DAY, search_fn=search,
                      fetch_fn=fetch, file_search_fn=None,
                      sources_path=_sources_path(base))
    assert first["question"] == "What is a quark?"
    assert len(loop.list_claims(base)) == 1
    remaining = loop.list_open_questions(base)
    assert [q["question"] for q in remaining] == ["What is a gluon?"]


# --- cross-check, disagreement, unverifiable --------------------------

def test_two_independent_sources_verify_but_same_domain_is_one(tmp_path):
    base = _base(tmp_path)
    loop.add_question("What is a quark?", today=DAY, base=base)
    text = FIVE[0][2]

    def search(query):
        return {"ok": True, "query": query, "results": [
            {"title": "Quark", "url": "https://en.wikipedia.org/wiki/Quark",
             "snippet": "", "source": "en.wikipedia.org", "date": DAY_S},
            {"title": "Quark paper",
             "url": "https://arxiv.org/abs/1234.5678",
             "snippet": "", "source": "arxiv.org", "date": DAY_S}],
            "source": "DuckDuckGo Lite", "date": DAY_S}

    fetch = _fetch_text({
        "https://en.wikipedia.org/wiki/Quark": text,
        "https://arxiv.org/abs/1234.5678": text})
    result = loop.tick(base=base, today=DAY, search_fn=search,
                       fetch_fn=fetch, file_search_fn=None,
                       sources_path=_sources_path(base))
    assert result["status"] == "found"
    row = loop.list_claims(base)[0]
    assert row["status"] == "verified"
    assert row["confidence"] == loop.CROSS_CHECKED_CONFIDENCE
    assert len(loop.independent_sources(row["sources"])) == 2
    # Two pages on the same domain count as one source.
    assert loop.independent_sources([
        {"source": "https://en.wikipedia.org/wiki/Quark"},
        {"source": "https://en.wikipedia.org/wiki/Gluon"}]) == \
        ["en.wikipedia.org"]


def test_single_source_is_qualified_not_verified(tmp_path):
    base = _base(tmp_path)
    loop.add_question("What is a quark?", today=DAY, base=base)
    result = loop.tick(base=base, today=DAY,
                       search_fn=_search_wikipedia(FIVE[0][1]),
                       fetch_fn=_fetch_text({FIVE[0][1]: FIVE[0][2]}),
                       file_search_fn=None,
                       sources_path=_sources_path(base))
    row = loop.list_claims(base)[0]
    assert row["status"] == "qualified"
    assert row["confidence"] == loop.SINGLE_SOURCE_CONFIDENCE
    assert "not yet cross-checked" in row["cross_check"]
    assert "not certain yet" in loop.format_claim(row)


def test_disagreement_described_never_averaged(tmp_path):
    base = _base(tmp_path)
    loop.add_question("What is a quark?", today=DAY, base=base)
    wiki = "A quark is a type of elementary particle and a " \
           "fundamental constituent of matter."
    arxiv = "A quark is a type of elementary particle that carries " \
            "a fractional electric charge and never appears alone."

    def search(query):
        return {"ok": True, "query": query, "results": [
            {"title": "Quark", "url": "https://en.wikipedia.org/wiki/Quark",
             "snippet": "", "source": "en.wikipedia.org", "date": DAY_S},
            {"title": "Quark paper",
             "url": "https://arxiv.org/abs/1234.5678",
             "snippet": "", "source": "arxiv.org", "date": DAY_S}],
            "source": "DuckDuckGo Lite", "date": DAY_S}

    fetch = _fetch_text({
        "https://en.wikipedia.org/wiki/Quark": wiki,
        "https://arxiv.org/abs/1234.5678": arxiv})
    result = loop.tick(base=base, today=DAY, search_fn=search,
                       fetch_fn=fetch, file_search_fn=None,
                       sources_path=_sources_path(base))
    assert result["status"] == "found"
    rows = loop.list_claims(base)
    # Each side keeps its own row and its own confidence —
    # the two confidences are not averaged into one number.
    assert len(rows) == 2
    assert all(r["confidence"] == loop.SINGLE_SOURCE_CONFIDENCE
               for r in rows)
    assert all("disagree" in r["disagreement"] for r in rows)
    assert all(r["status"] == "qualified" for r in rows)
    assert "Disagreement:" in loop.format_ledger(rows)


def test_unverifiable_claim_ends_removed_qualified_or_unresolved(tmp_path):
    base = _base(tmp_path)
    row = loop.record_finding(
        "Quarks taste of cinnamon.", "https://en.wikipedia.org/",
        today=DAY, base=base, confidence=60,
        unresolved_question="What is a quark?")
    assert row["status"] == "qualified"
    # Removed: kept as a record, never presented as a finding.
    removed = loop.resolve_unverifiable(row["id"], "removed", base=base)
    assert removed["status"] == "removed"
    assert loop.list_claims(base) == []
    assert loop.format_claim(removed) == ""
    assert "cinnamon" not in loop.format_ledger(base=base)
    assert len(loop.load_claims(base)) == 1  # the record stays
    # Qualified and unresolved are labelled, never stated as fact.
    row2 = loop.record_finding(
        "Quarks taste of cinnamon.", "https://en.wikipedia.org/",
        today=DAY, base=base, confidence=60,
        unresolved_question="What is a quark?")
    loop.resolve_unverifiable(row2["id"], "unresolved", base=base)
    text = loop.format_claim(loop.load_claims(base)[1])
    assert "unresolved, not a fact" in text
    assert loop.resolve_unverifiable(999, "removed", base=base) is None
    assert loop.resolve_unverifiable(
        row2["id"], "averaged", base=base) is None


def test_claim_not_in_document_is_never_stored(tmp_path):
    assert loop.verify_against_document(
        "A quark is a type of elementary particle.",
        "A quark is a type of elementary particle and a "
        "fundamental constituent of matter.")
    assert not loop.verify_against_document(
        "Quarks taste of cinnamon.",
        "A quark is a type of elementary particle and a "
        "fundamental constituent of matter.")
    assert loop.extract_claim(
        "Nothing here is about the question at all. Just weather.",
        "What is a quark?") is None
    base = _base(tmp_path)
    loop.add_question("What is a quark?", today=DAY, base=base)
    result = loop.research_one(
        question="What is a quark?", today=DAY, base=base,
        search_fn=_search_wikipedia(FIVE[0][1]),
        fetch_fn=_fetch_text(
            {FIVE[0][1]: "This page is about baking bread and ovens."}),
        file_search_fn=None, sources_path=_sources_path(base))
    assert result["status"] == "gap"
    assert loop.list_claims(base) == []


# --- new sources: proposed, never added silently ----------------------

def test_new_source_proposed_never_added_silently(tmp_path):
    base = _base(tmp_path)
    loop.add_question("What is a quark?", today=DAY, base=base)
    sources_before = (base / "sources.json").read_bytes()
    trusted_before = learnmod.trusted_sources(_sources_path(base))
    memories_before = _md5(base / "memories.json")

    def search(query):
        return {"ok": True, "query": query, "results": [
            {"title": "Quark", "url": "https://en.wikipedia.org/wiki/Quark",
             "snippet": "", "source": "en.wikipedia.org", "date": DAY_S},
            {"title": "Quark notes",
             "url": "https://quark-notes.example.com/quark",
             "snippet": "", "source": "quark-notes.example.com",
             "date": DAY_S}],
            "source": "DuckDuckGo Lite", "date": DAY_S}

    result = loop.tick(base=base, today=DAY, search_fn=search,
                       fetch_fn=_fetch_text({FIVE[0][1]: FIVE[0][2]}),
                       file_search_fn=None,
                       sources_path=_sources_path(base))
    assert result["status"] == "found"
    # The new source was proposed, not trusted.
    assert result["proposed_sources"] == ["quark-notes.example.com"]
    assert learnmod.trusted_sources(_sources_path(base)) == trusted_before
    # Byte-identical: the catalog file was not touched at all.
    assert (base / "sources.json").read_bytes() == sources_before
    # The proposal waits on the review list, for the owner's yes.
    from tools import permissions as perm
    open_reviews = perm.list_open_reviews(base)
    assert len(open_reviews) == 1
    assert "quark-notes.example.com" in open_reviews[0]["decision"]
    assert "Approve" in open_reviews[0]["decision"]
    assert _md5(base / "memories.json") == memories_before


def test_propose_new_source_does_not_touch_trusted_list(tmp_path):
    base = _base(tmp_path)
    sources_before = (base / "sources.json").read_bytes()
    trusted_before = learnmod.trusted_sources(_sources_path(base))
    prop = loop.propose_new_source(
        "Quark Notes", "https://quark-notes.example.com/",
        "quark research", base=base, sources_path=_sources_path(base))
    assert prop["ok"] is True
    assert (base / "sources.json").read_bytes() == sources_before
    assert learnmod.trusted_sources(_sources_path(base)) == trusted_before
    # Proposing the same source again, or one already trusted,
    # adds nothing and proposes nothing twice.
    assert loop.propose_new_source(
        "Quark Notes", "https://quark-notes.example.com/",
        "quark research", base=base,
        sources_path=_sources_path(base))["already_known"] is False
    # (The catalog was not written, so a second propose files
    # no duplicate review entry for the same decision.)
    from tools import permissions as perm
    assert len(perm.list_open_reviews(base)) == 1
    assert loop.propose_new_source(
        "Wikipedia", "https://en.wikipedia.org/", "general",
        base=base, sources_path=_sources_path(base))["already_known"] \
        is True


# --- files: read-only, never proposed to memory -----------------------

def test_file_passage_is_read_but_never_proposed_to_memory(tmp_path):
    base = _base(tmp_path)
    loop.add_question("What did the coop notes say about hinges?",
                      today=DAY, base=base)
    memories_before = _md5(base / "memories.json")

    def file_search(question):
        return {"abstained": False,
                "claims": [{"quote": "The coop notes say the hinges "
                                     "must hold 20kg.",
                            "file": "coop/notes.md", "section": "",
                            "page": None, "date": "2026-11-10",
                            "chunk_id": 1}],
                "citations": [], "disagreement": None}

    def search(query):
        return {"ok": False, "error": "offline", "results": []}

    result = loop.tick(base=base, today=DAY, search_fn=search,
                       fetch_fn=_fetch_text({}),
                       file_search_fn=file_search,
                       sources_path=_sources_path(base))
    assert result["status"] == "found_in_files"
    rows = loop.list_claims(base)
    assert len(rows) == 1
    assert rows[0]["source"] == "file: coop/notes.md"
    assert "hinges" in rows[0]["claim"]
    assert rows[0]["confidence"] == loop.FILE_PASSAGE_CONFIDENCE
    # Nothing from the files reached memory, in any form.
    assert _md5(base / "memories.json") == memories_before
    # And the module has no memory-writing path at all.
    source = (BASE / "tools" / "research_loop.py").read_text()
    assert "append_memory_row" not in source
    assert "forever_memory" not in source
    assert "learn_from_research" not in source


def test_no_trusted_source_is_a_gap_not_a_guess(tmp_path):
    base = _base(tmp_path)
    loop.add_question("What is a quark?", today=DAY, base=base)
    empty_sources = tmp_path / "empty-sources.json"
    empty_sources.write_text(json.dumps({"sources": []}),
                             encoding="utf-8")
    result = loop.tick(base=base, today=DAY,
                       search_fn=_search_wikipedia(FIVE[0][1]),
                       fetch_fn=_fetch_text({FIVE[0][1]: FIVE[0][2]}),
                       file_search_fn=None,
                       sources_path=empty_sources)
    assert result["status"] == "no_trusted_source"
    assert loop.list_claims(base) == []
    assert loop.load_questions(base)[0]["retry_date"] == "2026-11-19"


# --- Stage 4 decisions step: the thought-tray summary --------
# (Bunny, Nov 12 ~05:53 — research auto-runs on think ticks,
# and the result becomes a thought. The summary never presents
# an unverified thing as fact, and a gap stays a gap.)

def test_summarize_found_claim_names_source_and_date():
    claim = {"id": 1, "claim": "Goats eat hay.",
             "source": "wikipedia.org", "status": "verified",
             "confidence": 90, "date_checked": "2026-11-12",
             "cross_check": "two sources agree"}
    line = loop.summarize_for_chat(
        {"ok": True, "status": "found",
         "question": "What do goats eat?", "claims": [claim],
         "gap": None, "proposed_sources": [],
         "message": "found"})
    assert line is not None
    assert "What do goats eat?" in line
    assert "Goats eat hay." in line
    assert "wikipedia.org" in line
    assert "2026-11-12" in line


def test_summarize_qualified_claim_is_labelled_not_certain():
    claim = {"id": 1, "claim": "Goats eat hay.",
             "source": "wikipedia.org", "status": "qualified",
             "confidence": 60, "date_checked": "2026-11-12"}
    line = loop.summarize_for_chat(
        {"ok": True, "status": "found",
         "question": "What do goats eat?", "claims": [claim],
         "gap": None, "proposed_sources": [],
         "message": "found"})
    assert "not certain yet" in line


def test_summarize_found_in_files_says_so():
    claim = {"id": 1, "claim": "Hinges are brass.",
             "source": "file: coop/notes.md", "status": "verified",
             "confidence": 80, "date_checked": "2026-11-12"}
    line = loop.summarize_for_chat(
        {"ok": True, "status": "found_in_files",
         "question": "What hinges did we use?", "claims": [claim],
         "gap": None, "proposed_sources": [],
         "message": "found"})
    assert "in your files" in line
    assert "coop/notes.md" in line


def test_summarize_gap_stays_a_gap_with_retry_date():
    line = loop.summarize_for_chat(
        {"ok": False, "status": "gap",
         "question": "What is a quark?",
         "claims": [], "gap": "Still don't know: What is a quark?",
         "proposed_sources": [],
         "message": ("Still don't know: What is a quark? — no "
                     "trusted source had it. I will try again "
                     "on 2026-11-19.")})
    assert line is not None
    assert "Still don't know" in line
    assert "2026-11-19" in line
    assert "quark" in line.lower()


def test_summarize_nothing_due_and_unknown_are_silent():
    assert loop.summarize_for_chat(
        {"ok": False, "status": "nothing_due", "question": "",
         "claims": [], "gap": None, "proposed_sources": [],
         "message": "Nothing is due."}) is None
    assert loop.summarize_for_chat(
        {"ok": False, "status": "unknown_question",
         "question": "What?", "claims": [], "gap": None,
         "proposed_sources": [], "message": "Not in the queue."}
        ) is None
    assert loop.summarize_for_chat(None) is None
    assert loop.summarize_for_chat("not a dict") is None
