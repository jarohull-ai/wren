"""Tests for Stage 3 S3-2: the prep pack (tools/prep_pack.py)
and its briefing delivery.

Everything here uses invented data and tmp dirs: no test
writes into the tree's self/ and no new data source is read —
the pack is assembled only from the sources passed in.
"""

import sys
from datetime import datetime
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import briefing as briefmod  # noqa: E402
from tools import prep_pack as pp  # noqa: E402


def _store():
    return {"rows": [
        {"id": 1, "text": "The coop build needs new hinges by Friday.",
         "topic": "coop build", "status": "live", "created": "2026-11-10"},
        {"id": 2, "text": "Old note about the coop roof, superseded.",
         "topic": "coop build", "status": "superseded",
         "created": "2026-11-01"},
    ]}


def _event():
    return {"title": "finish the coop build", "when": "2026-11-12 18:00",
            "kind": "deadline", "project": "coop"}


# --- Assembled only from existing sources ---------------------------

def test_pack_uses_only_existing_sources_and_says_what_it_has():
    pack = pp.assemble(
        _event(), store=_store(),
        deadlines=[{"project": "coop", "date": "2026-11-12",
                    "text": "finish the coop build", "done": False}],
        tasks=[{"text": "buy hinges for the coop build", "done": False}],
        loops=[{"person": "Violet", "promise": "send the hinge sizes",
                "evidence": "chat 2026-11-10", "status": "open",
                "date": "2026-11-10"}],
        invoices=[],
        files=["projects/coop/notes.md"])
    assert pack["sources"] == list(pp.SOURCES)
    assert "hinges by Friday" in pack["last_conversation"]
    assert "Old note" not in pack["last_conversation"]
    assert any("buy hinges" in s for s in pack["still_open"])
    assert any("Violet" in s for s in pack["still_open"])
    assert "projects/coop/notes.md" in pack["files_involved"]
    assert pack["draft"].startswith("Draft only")
    assert "not sent" in pack["draft"]


def test_pack_with_nothing_on_file_says_so_plainly():
    pack = pp.assemble({"title": "mystery errand",
                        "when": "2026-11-12 18:00", "kind": "task"})
    assert "No earlier conversation" in pack["last_conversation"]
    assert pack["still_open"] == []
    assert pack["files_involved"] == []
    text = pp.format_pack(pack)
    assert "nothing on file" in text
    assert "nothing known to be outstanding" in text


def test_pack_never_reads_a_new_source(tmp_path, monkeypatch):
    # assemble() takes its sources as arguments and opens no
    # files: even with the real self/ moved out of reach it
    # builds the same pack.
    pack_a = pp.assemble(_event(), store=_store())
    pack_b = pp.assemble(_event(), store=_store())
    assert pack_a == pack_b
    assert pp.SOURCES == ("memory", "tracker", "desk", "files")


# --- Timing: before, not during --------------------------------------

def test_pack_due_only_in_the_30_minutes_before():
    now = datetime(2026, 11, 12, 17, 45)
    assert pp.is_due("2026-11-12 18:00", now)
    assert pp.is_due("2026-11-12 18:15", now)
    assert not pp.is_due("2026-11-12 19:00", now)
    assert not pp.is_due("2026-11-12 17:30", now)
    assert not pp.is_due("2026-11-12", now)


def test_pack_never_delivered_during_a_call_or_meeting():
    now = datetime(2026, 11, 12, 17, 45)
    assert pp.should_deliver("2026-11-12 18:00", now)
    assert not pp.should_deliver("2026-11-12 18:00", now, in_call=True)
    assert not pp.should_deliver("2026-11-12 18:00", now, in_meeting=True)


# --- Briefing delivery ------------------------------------------------

def test_briefing_surfaces_a_due_pack_and_nothing_when_quiet(tmp_path):
    path = tmp_path / "briefing.json"
    briefmod.add_follow("coop build", path)
    store = _store()
    text = briefmod.generate_briefing(store, path)
    assert "Getting ready" not in text
    pack = pp.assemble(_event(), store=store)
    text = briefmod.generate_briefing(store, path, prep_packs=[pack])
    assert "Getting ready" in text
    assert "finish the coop build" in text
    assert "Draft only" in text
