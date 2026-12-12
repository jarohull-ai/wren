"""Tests for the settled memory bridge (Stage 5 S3, decision 53).

Bunny, Nov 12 ~02:41: files stay files, Wren may look in them
for helpful info — passages-only forever. No file fact is ever
proposed to memory, not even for confirmation.

What is proven here:
  * a library answer in chat quotes the file — and leaves the
    memory store byte-identical (memories, people, corrections);
  * no new files appear in the memory tree after a library
    answer;
  * the library module carries no propose-to-memory path.

All file use is in temp dirs. The real memory store is never
touched. Every example is invented — never real personal data.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import document_library as lib  # noqa: E402
from tools import forever_memory as fm  # noqa: E402


def _build_library(tmp_path, files):
    """A small scanned library in a temp dir. Returns
    (db_path, config)."""
    docs = tmp_path / "docs"
    docs.mkdir()
    for name, text in files.items():
        (docs / name).write_text(text, encoding="utf-8")
    config = {"folders": [str(docs)],
              "max_file_bytes": lib.MAX_FILE_BYTES}
    db = tmp_path / "library.db"
    report = lib.scan_library(db_path=db, config=config,
                              folders=[str(docs)])
    assert report["indexed"] == len(files), report
    return db, config


@pytest.fixture
def memory_tree(tmp_path, monkeypatch):
    """A seeded memory store in a temp dir, patched in so no
    write could ever land in the real tree."""
    store = tmp_path / "self"
    store.mkdir()
    seeds = {
        "memories.json": {"rows": [
            {"text": "The owner likes strong tea.",
             "date": "2026-11-01"}]},
        "people.json": {"Mara": {"kind": "friend"}},
        "corrections.json": [],
    }
    for name, data in seeds.items():
        (store / name).write_text(
            json.dumps(data, sort_keys=True), encoding="utf-8")
    monkeypatch.setattr(fm, "MEMORIES_PATH", store / "memories.json")
    monkeypatch.setattr(fm, "PEOPLE_PATH", store / "people.json")
    monkeypatch.setattr(fm, "CORRECTIONS_PATH",
                        store / "corrections.json")
    return store


def _snapshot(store):
    """The bytes of every file in the store, by name."""
    return {p.name: p.read_bytes()
            for p in sorted(store.iterdir()) if p.is_file()}


def test_library_answer_leaves_memory_store_byte_identical(
        tmp_path, memory_tree):
    db, config = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    before = _snapshot(memory_tree)
    reply = lib.handle_chat_turn(
        "what does the fence quote say?",
        db_path=db, config=config, switch_on=True)
    assert reply is not None
    assert "$1,200" in reply
    assert "fence quote" in reply
    after = _snapshot(memory_tree)
    assert after == before


def test_library_abstention_leaves_memory_store_byte_identical(
        tmp_path, memory_tree):
    db, config = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    before = _snapshot(memory_tree)
    reply = lib.handle_chat_turn(
        "what do my documents say about the shed roof?",
        db_path=db, config=config, switch_on=True)
    assert reply is not None
    assert reply.startswith("I don't have that in your documents.")
    assert _snapshot(memory_tree) == before


def test_no_propose_to_memory_path_in_library(tmp_path):
    source = Path(lib.__file__).read_text(encoding="utf-8")
    assert "propose_to_memory" not in source
    assert "propose_memory" not in source
    assert "store_memory" not in source
    assert "remember_passage" not in source
    assert "passages-only forever" in source
