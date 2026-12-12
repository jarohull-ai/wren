"""HippoRAG-style graph memory (Nov 21, deeper understanding,
direction 4): multi-hop retrieval over the memory graph.

The gap: the graph leg seeded ONLY on the person the question
names, so a question naming nobody got no graph walk at all
(the golden-7 g2 multi-hop failures). The build: (a) "mentions"
edges — a fact links to a known person it names who is not its
subject; (b) "at_place" edges — a fact links to a place phrase
another row introduced; (c) graph_ranking_topic — Personalized
PageRank seeded on the facts the question's own words match.
The doc graph is untouched: its walk_about is a named-entity
lookup by design, and the two graphs are never merged.
Deterministic, no model, no embedder — the tests below run the
golden g2 cases through retrieve() with no embedder, exactly as
the golden harness does.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import forever_memory as fm
from tools import golden_suite as gs
from tools import memory_graph as mg


def _store_with(texts, people=None):
    store = fm.empty_store()
    book = {"people": {}}
    for name, note in (people or []):
        fm.remember_person(book, name, note)
    for text in texts:
        fm.learn_turn(store, text, speaker="owner",
                      date="2026-11-02", people=book)
    return store, book


def _edges(graph, kind):
    return [(e["from"], e["to"]) for e in graph.get("edges", [])
            if e.get("kind") == kind]


def test_mentions_edge_links_fact_to_named_person():
    store, book = _store_with(
        ["Book club is Thursday at Iris's.",
         "Iris lives in the flat above the corner shop "
         "on Elm Street."],
        people=[("Iris", "cousin")])
    graph = mg.build_graph(store, book)
    iris = mg.person_node(graph, "iris", "cousin")
    assert iris is not None
    mentions = _edges(graph, "mentions")
    # The book-club fact mentions Iris (it is not ABOUT her —
    # its subject is the book club), so it links to her.
    book_row = next(r for r in store["rows"]
                    if "Book club" in r["text"])
    assert ("row:%s" % book_row["id"], iris["id"]) in mentions
    # The lives-in fact is ABOUT Iris already — no duplicate
    # mentions edge to the same person.
    lives_row = next(r for r in store["rows"]
                     if "lives in the flat" in r["text"])
    assert ("row:%s" % lives_row["id"], iris["id"]) not in mentions


def test_mentions_edge_skips_ambiguous_first_name():
    # Two Sams: a row naming "Sam" links to neither — guessing
    # would be worse than silence.
    store, book = _store_with(
        ["This is Sam, my brother.",
         "This is Sam from work.",
         "Sam likes: chess."],
        people=[("Sam", "brother"), ("Sam", "work")])
    graph = mg.build_graph(store, book)
    mentions = _edges(graph, "mentions")
    chess_row = next(r for r in store["rows"]
                     if "chess" in r["text"])
    assert not [e for e in mentions
                if e[0] == "row:%s" % chess_row["id"]]


def test_at_place_edge_links_facts_sharing_a_place():
    store, book = _store_with(
        ["The garden party was last Saturday at the old boathouse.",
         "The old boathouse is by the river."])
    graph = mg.build_graph(store, book)
    place_nodes = [n for n in graph.get("nodes", [])
                   if n.get("kind") == "place"]
    assert any("old boathouse" in (n.get("label") or "")
               for n in place_nodes)
    at_place = _edges(graph, "at_place")
    assert len(at_place) == 2  # both facts link to the boathouse
    # A person's possessive is not a place.
    store2, book2 = _store_with(
        ["Book club is Thursday at Iris's."],
        people=[("Iris", "cousin")])
    graph2 = mg.build_graph(store2, book2)
    assert not [n for n in graph2.get("nodes", [])
                if n.get("kind") == "place"
                and "iris" in (n.get("label") or "").lower()]


def test_graph_ranking_topic_walks_two_hops():
    store, book = _store_with(
        ["Book club is Thursday at Iris's.",
         "Iris lives in the flat above the corner shop "
         "on Elm Street.",
         "The red toolbox is in the shed."],
        people=[("Iris", "cousin")])
    graph = mg.build_graph(store, book)
    ranking = mg.graph_ranking_topic(graph, "Where is book club?")
    rows_by_id = {r["id"]: r for r in store["rows"]}
    texts = [rows_by_id[rid]["text"] for rid in ranking]
    # The second hop (Iris lives...) — and ONLY the second
    # hop. The seed fact itself is the keyword leg's job, so
    # the walk does not repeat it: repeating it would
    # double-count it in the fusion. The distractor shares
    # no word and has no edge, so it ranks nowhere.
    assert any("corner shop" in t for t in texts)
    assert not any("Book club" in t for t in texts)
    assert not any("toolbox" in t for t in texts)


def test_graph_ranking_topic_returns_nothing_without_a_second_hop():
    # Five near-duplicate rows and one distinct row, all
    # isolated (no person, no place): the walk seeds on the
    # matching facts and reaches nothing new, so the graph
    # list is empty and the fusion is keyword-only — the
    # distinct row is not drowned out (regression test for
    # the MMR diversity failure this first caused).
    store, _book = _store_with(
        ["User likes coffee", "User likes coffee a lot",
         "User likes coffee very much", "User likes hot coffee",
         "User likes black coffee", "User likes tea"])
    graph = mg.build_graph(store)
    assert mg.graph_ranking_topic(graph, "likes coffee tea") == []
    hits = fm.retrieve(store, "likes coffee tea", top_k=3)
    texts = [h["row"]["text"] for h in hits]
    # learn_turn stores the like as "User likes: tea".
    assert "User likes: tea" in texts


def test_graph_ranking_topic_empty_without_shared_words():
    store, book = _store_with(
        ["Book club is Thursday at Iris's."],
        people=[("Iris", "cousin")])
    graph = mg.build_graph(store, book)
    assert mg.graph_ranking_topic(graph, "What about the moon?") == []


def _golden_retrieval_pass(check_id):
    checks = gs.load_set("golden/golden_set_v1.jsonl")
    check = [c for c in checks if c["id"] == check_id][0]
    store, people, _w = gs._build_store(check)
    hits = fm.retrieve(store, check["question"], top_k=5,
                       people=people)
    texts = [(h.get("row") or {}).get("text", "") for h in hits
             if isinstance(h, dict) and "row" in h]
    gold = check["gold"]
    return all(any(g.lower() in t.lower() for t in texts)
               for g in gold), texts, gold


def test_looks_like_place_rejects_non_places():
    # Nov 22, retrieval vector-leg build: the greedy "at X"
    # capture made place nodes out of measurements, time
    # expressions and quantifiers — and "all" then linked by
    # substring to every row containing "small", "wall" or
    # "called", one giant false component the topic walk
    # spread through for every question.
    assert not mg._looks_like_place("all")
    assert not mg._looks_like_place("1 metre")
    assert not mg._looks_like_place("30 centimetres")
    assert not mg._looks_like_place(
        "a time so nothing gets cut off")
    assert not mg._looks_like_place("a time")
    assert not mg._looks_like_place("the time")
    assert not mg._looks_like_place("night")
    # Real places still pass.
    assert mg._looks_like_place("old boathouse")
    assert mg._looks_like_place("Grand Isle")
    assert mg._looks_like_place("corner shop")
    assert mg._looks_like_place("shop")
    assert mg._looks_like_place("the flat above the corner shop")
    assert mg._looks_like_place("old mill on Cedar Road")


def test_no_place_all_hub():
    # "at all" must not become a place, and rows containing
    # "small", "wall" or "called" must not link to one.
    store, _book = _store_with(
        ["It didn't help at all.",
         "The small box is here.",
         "The wall is white.",
         "The sailor is called Tom."])
    graph = mg.build_graph(store)
    assert not [n for n in graph.get("nodes", [])
                if n.get("id") == "place:all"]
    assert not _edges(graph, "at_place")
    assert mg.graph_ranking_topic(
        graph, "Which colour do I like best?") == []


def test_at_place_linking_is_word_boundary():
    # "shop" must not link a row that merely contains
    # "workshop": the old substring match linked it.
    store, _book = _store_with(
        ["Meet at the shop.",
         "The workshop is closed."])
    graph = mg.build_graph(store)
    at_place = _edges(graph, "at_place")
    shop_row = next(r for r in store["rows"]
                    if "Meet at the shop" in r["text"])
    work_row = next(r for r in store["rows"]
                    if "workshop" in r["text"])
    assert ("row:%s" % shop_row["id"], "place:shop") in at_place
    assert not [e for e in at_place
                if e[0] == "row:%s" % work_row["id"]]


def test_golden_g2_016_book_club_retrieves_both_hops():
    ok, texts, gold = _golden_retrieval_pass("g2-016")
    assert ok, "gold %s not all in retrieved texts: %s" % (gold, texts)


def test_golden_g2_018_book_club_retrieves_both_hops():
    ok, texts, gold = _golden_retrieval_pass("g2-018")
    assert ok, "gold %s not all in retrieved texts: %s" % (gold, texts)


def test_golden_g2_019_garden_party_retrieves_both_hops():
    ok, texts, gold = _golden_retrieval_pass("g2-019")
    assert ok, "gold %s not all in retrieved texts: %s" % (gold, texts)


def test_golden_g2_021_garden_party_retrieves_both_hops():
    ok, texts, gold = _golden_retrieval_pass("g2-021")
    assert ok, "gold %s not all in retrieved texts: %s" % (gold, texts)


if __name__ == "__main__":
    import unittest
    unittest.main()
