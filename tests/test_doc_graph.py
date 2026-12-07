"""Tests for the document graph (Stage 4 S3).

Everything runs in tmp dirs — the real tree's graph file,
library, and memory store are never touched. The planted
supplier is invented ("Acme Supplies", Ohio/Texas), never a
real person or business.
"""

import hashlib
import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import doc_graph as dg

DOC1 = ("Acme Supplies is based in Ohio. "
        "Acme Supplies supplies steel bolts. "
        "Acme Supplies was founded in 2019.")
DOC2 = ("Acme Supplies supplies copper wire. "
        "The Acme Supplies depot is in Ohio.")
DOC3_WRONG = ("Acme Supplies is based in Texas.")
DOC3_MOVED = ("Acme Supplies moved its office to Texas.")


def _md5(path):
    p = Path(path)
    return hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else None


def _graph(tmp_path):
    return tmp_path / "document_graph.json"


def _ingest(graph_path, name, text, date="2026-11-01"):
    return dg.ingest_document(
        graph_path, "/tmp/library/%s" % name,
        [{"text": text, "page": None, "section": ""}],
        date=date)


def test_extracts_dates_amounts_names_and_relations():
    entities, relations = dg.extract_entities(
        "Acme Supplies is based in Ohio. "
        "Acme Supplies costs $1,250.00 a month, "
        "from 2026-03-04. "
        "The order costs $1,250.00.")
    kinds = {(e["kind"], e["label"]) for e in entities}
    assert ("company", "Acme Supplies") in kinds
    assert ("amount", "$1,250.00") in kinds
    assert ("date", "2026-03-04") in kinds
    rels = {(r["relation"], r["target_label"]) for r in relations}
    assert ("based-in", "Ohio") in rels
    assert ("costs", "$1,250.00") in rels
    # "The order costs ..." has no named subject, so no costs
    # relation is invented for it — the extractor never guesses
    # a subject.
    assert len([r for r in relations
                if r["relation"] == "costs"]) == 1


def test_extracts_supplies_and_founded():
    entities, relations = dg.extract_entities(DOC1)
    rels = {(r["subject"], r["relation"], r["target_label"])
            for r in relations}
    assert ("Acme Supplies", "based-in", "Ohio") in rels
    assert ("Acme Supplies", "supplies", "steel bolts") in rels
    assert ("Acme Supplies", "founded", "2019") in rels


def test_walk_answers_from_both_files(tmp_path):
    graph_path = _graph(tmp_path)
    _ingest(graph_path, "supplier-a.txt", DOC1)
    _ingest(graph_path, "supplier-b.txt", DOC2)
    answer = dg.answer_about(graph_path, "Acme Supplies")
    assert answer["found"] is True
    files = {c["file"] for c in answer["claims"]}
    assert "/tmp/library/supplier-a.txt" in files
    assert "/tmp/library/supplier-b.txt" in files
    # Every claim is traced to a passage.
    for claim in answer["claims"]:
        assert claim["quote"]
        assert claim["file"]
    assert "Ohio" in answer["answer"]
    assert "steel bolts" in answer["answer"]
    assert "copper wire" in answer["answer"]


def test_planted_wrong_entity_is_caught_not_believed(tmp_path):
    graph_path = _graph(tmp_path)
    _ingest(graph_path, "supplier-a.txt", DOC1)
    _ingest(graph_path, "supplier-b.txt", DOC2)
    report = _ingest(graph_path, "supplier-c.txt", DOC3_WRONG,
                     date="2026-11-02")
    assert len(report["catches"]) == 1
    catch = report["catches"][0]
    assert catch["old_value"] == "Ohio"
    assert catch["new_value"] == "Texas"
    assert "supplier-a.txt" in catch["old_file"]
    assert "supplier-c.txt" in catch["new_file"]
    answer = dg.answer_about(graph_path, "Acme Supplies")
    # The wrong value never appears as a claim. The Ohio
    # claim from the depot passage is a separate, true
    # statement — it stays, because the contest is Texas
    # against Ohio, not Ohio against itself.
    based = [c for c in answer["claims"]
             if c["relation"] == "based-in"]
    assert all(c["to"] != "Texas" for c in based), based
    assert any(c["to"] == "Ohio" and
               "supplier-b.txt" in c["file"] for c in based), based
    assert "Texas" not in answer["answer"]
    assert answer["disagreement"] is not None
    assert "supplier-c.txt" in str(
        answer["disagreement"]["files"])
    # The catch is in the graph file itself.
    graph = dg.load_graph(graph_path)
    assert len(graph["catches"]) == 1
    assert graph["catches"][0]["old_value"] == "Ohio"


def test_moved_language_supersedes_instead_of_contesting(tmp_path):
    graph_path = _graph(tmp_path)
    _ingest(graph_path, "supplier-a.txt", DOC1, date="2026-11-01")
    report = _ingest(graph_path, "supplier-c.txt", DOC3_MOVED,
                     date="2026-11-02")
    assert report["superseded"] == 1
    assert report["catches"] == []
    answer = dg.answer_about(graph_path, "Acme Supplies")
    based = [c for c in answer["claims"]
             if c["relation"] == "based-in"]
    assert len(based) == 1
    assert based[0]["to"] == "Texas"
    assert answer["disagreement"] is None
    graph = dg.load_graph(graph_path)
    old = [e for e in graph["edges"]
           if e["relation"] == "based-in"
           and e["status"] == "superseded"]
    assert len(old) == 1
    assert old[0]["valid_to"] == "2026-11-02"


def test_two_stage_check_defaults_false_without_judge():
    # Similar passages about the same claim, no judge: never
    # confirms a contradiction on a guess.
    result = dg.two_stage_passage_check(
        "Acme Supplies is based in Ohio, in the north.",
        "Acme Supplies is based in Ohio, in the north side.")
    assert result["contradicts"] is False
    assert result["stage"] == "judge"
    # A stub judge that confirms does confirm.
    result = dg.two_stage_passage_check(
        "Acme Supplies is based in Ohio, in the north.",
        "Acme Supplies is based in Texas, in the south.",
        judge=lambda a, b: True)
    assert result["contradicts"] is True
    # Below the pre-filter floor the judge is never called.
    called = []
    result = dg.two_stage_passage_check(
        "Acme Supplies is based in Ohio.",
        "The weather in Lisbon is warm and the trains run late.",
        judge=lambda a, b: called.append(True) or True)
    assert result["contradicts"] is False
    assert result["stage"] == "prefilter"
    assert called == []


def test_document_facts_never_touch_memory(tmp_path):
    before_mem = _md5(BASE / "self" / "memories.json")
    before_people = _md5(BASE / "self" / "people.json")
    graph_path = _graph(tmp_path)
    _ingest(graph_path, "supplier-a.txt", DOC1)
    _ingest(graph_path, "supplier-b.txt", DOC2)
    dg.answer_about(graph_path, "Acme Supplies")
    assert _md5(BASE / "self" / "memories.json") == before_mem
    assert _md5(BASE / "self" / "people.json") == before_people
    # And the module never imports the memory store at all —
    # the docstring may name the memory graph, but no import
    # of it (or of the memory store) exists.
    source = (BASE / "tools" / "doc_graph.py").read_text(
        encoding="utf-8")
    assert "import forever_memory" not in source
    assert "import memory_graph" not in source
    assert "from tools import memory_graph" not in source
    assert "load_memories" not in source


def test_switch_off_means_nothing_is_extracted(tmp_path):
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"knowledge_graph": False}),
                        encoding="utf-8")
    assert dg.knowledge_graph_enabled(switches) is False
    switches.write_text(json.dumps({"knowledge_graph": True}),
                        encoding="utf-8")
    assert dg.knowledge_graph_enabled(switches) is True
    # A missing switches file reads as off.
    assert dg.knowledge_graph_enabled(
        tmp_path / "no-such-file.json") is False


def test_most_connected_entity_ranks_first(tmp_path):
    graph_path = _graph(tmp_path)
    _ingest(graph_path, "a.txt", DOC1)
    _ingest(graph_path, "b.txt",
            "Acme Supplies supplies copper wire. "
            "Acme Supplies supplies brass fittings. "
            "Acme Supplies supplies steel bolts.")
    graph = dg.load_graph(graph_path)
    ranked = dg.pagerank_scores(
        graph, ["company:acme-supplies"])
    assert ranked, "nothing ranked"
    assert ranked[0][0] == "company:acme-supplies", ranked[:3]


def test_unknown_name_is_a_plain_answer(tmp_path):
    graph_path = _graph(tmp_path)
    _ingest(graph_path, "a.txt", DOC1)
    answer = dg.answer_about(graph_path, "Nobody Here")
    assert answer["found"] is False
    assert "don't have" in answer["answer"]


def test_corrupt_graph_file_is_a_fresh_graph_not_a_crash(
        tmp_path):
    graph_path = _graph(tmp_path)
    graph_path.write_text("{not json", encoding="utf-8")
    graph = dg.load_graph(graph_path)
    assert graph["entities"] == {}
    assert graph["edges"] == []
    report = _ingest(graph_path, "a.txt", DOC1)
    assert "Added" in report["status"]
    assert dg.load_graph(graph_path)["entities"]


def test_ask_graph_leg(tmp_path, monkeypatch):
    """The library's ask() gains a link-walked section when
    the graph leg is on and the question names an entity."""
    from tools import document_library as libmod
    folder = tmp_path / "library"
    folder.mkdir()
    (folder / "supplier-a.txt").write_text(DOC1, encoding="utf-8")
    (folder / "supplier-b.txt").write_text(DOC2, encoding="utf-8")
    db_path = tmp_path / "library.db"
    config = {"folders": [str(folder)], "max_file_bytes": 1000000}
    libmod.scan_library(db_path=db_path, config=config)
    graph_path = _graph(tmp_path)
    monkeypatch.setattr(
        dg, "knowledge_graph_enabled", lambda p=None: True)
    monkeypatch.setattr(
        libmod, "_graph_path_for_ask", lambda: graph_path)
    # Ingest through the same path the hook uses.
    for name in ("supplier-a.txt", "supplier-b.txt"):
        text = (folder / name).read_text(encoding="utf-8")
        dg.ingest_document(graph_path, str(folder / name),
                           [{"text": text}])
    result = libmod.ask(db_path, "What do we know about "
                        "Acme Supplies?", graph_path=graph_path,
                        graph_on=True)
    assert result["graph"] is not None
    assert result["graph"]["found"] is True
    graph_claims = [c for c in result["graph"]["claims"]
                    if c["relation"] == "based-in"]
    assert graph_claims and graph_claims[0]["to"] == "Ohio"
    assert "From the document graph" in result["answer"]


def test_ingest_hook_waits_on_the_switch(tmp_path, monkeypatch):
    """_index_file extracts into the graph only when the
    switch is on; with it off the library still indexes and
    the graph file is never created."""
    from tools import document_library as libmod
    folder = tmp_path / "library"
    folder.mkdir()
    (folder / "supplier-a.txt").write_text(DOC1, encoding="utf-8")
    db_path = tmp_path / "library.db"
    config = {"folders": [str(folder)], "max_file_bytes": 1000000}
    graph_path = _graph(tmp_path)
    monkeypatch.setattr(
        libmod, "_graph_path_for_ask", lambda: graph_path)
    monkeypatch.setattr(
        dg, "knowledge_graph_enabled", lambda p=None: False)
    report = libmod.scan_library(db_path=db_path, config=config)
    assert report["indexed"] == 1
    assert not graph_path.exists()
    # Switch on: a re-scan after touching the file extracts.
    monkeypatch.setattr(
        dg, "knowledge_graph_enabled", lambda p=None: True)
    (folder / "supplier-a.txt").write_text(
        DOC1 + " Acme Supplies is a supplier.", encoding="utf-8")
    report = libmod.scan_library(db_path=db_path, config=config)
    assert report["updated"] == 1
    assert graph_path.exists()
    answer = dg.answer_about(graph_path, "Acme Supplies")
    assert answer["found"] is True


def test_corrupt_graph_is_quarantined_with_a_note(tmp_path):
    """A corrupt graph file is moved aside (never deleted) and
    the load says so in the returned graph's note (audit D3)."""
    graph_path = _graph(tmp_path)
    graph_path.write_text("{not json", encoding="utf-8")
    graph = dg.load_graph(graph_path)
    assert graph["entities"] == {}
    assert graph["edges"] == []
    assert "note" in graph and "could not read" in graph["note"]
    assert not graph_path.exists()
    kept = list(tmp_path.glob("document_graph.json.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_text(encoding="utf-8") == "{not json"
    # The next ingest cannot overwrite the quarantined file: it
    # builds on the fresh graph instead.
    report = _ingest(graph_path, "supplier-a.txt", DOC1)
    assert report["entities_added"] > 0
    assert len(list(tmp_path.glob("document_graph.json.corrupt-*"))) == 1


def test_wrong_shape_graph_is_quarantined(tmp_path):
    graph_path = _graph(tmp_path)
    graph_path.write_text('{"entities": []}', encoding="utf-8")
    graph = dg.load_graph(graph_path)
    assert graph["entities"] == {}
    assert "note" in graph
    assert not graph_path.exists()
    assert len(list(tmp_path.glob("document_graph.json.corrupt-*"))) == 1


def test_missing_graph_is_fresh_and_silent(tmp_path):
    graph_path = _graph(tmp_path)
    graph = dg.load_graph(graph_path)
    assert graph["entities"] == {}
    assert graph["edges"] == []
    assert "note" not in graph
    assert not graph_path.exists()
    assert list(tmp_path.glob("*.corrupt-*")) == []


def test_save_graph_does_not_persist_the_note(tmp_path):
    graph_path = _graph(tmp_path)
    graph_path.write_text("{not json", encoding="utf-8")
    graph = dg.load_graph(graph_path)
    assert "note" in graph
    assert dg.save_graph(graph, graph_path) is True
    saved = json.loads(graph_path.read_text(encoding="utf-8"))
    assert "note" not in saved
    again = dg.load_graph(graph_path)
    assert "note" not in again
