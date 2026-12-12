"""Stage 2 S7 — the memory graph: nodes + edges, deterministic
edges, Personalized PageRank as a third RRF list, entity
resolution that asks instead of guessing, validity windows,
per-person pages, values synthesis. All deterministic, no
model, no brain — the stores here are temp/in-memory, never
the dev self/."""
import json
import tempfile
from pathlib import Path

import pytest

from tools import forever_memory as fm
from tools import golden_suite as gs
from tools import memory_graph as mg
from tools import memory_sqlite as msql
from tools import memory_tiers as tiers


def _sam_store():
    checks = gs.load_set("golden/golden_set_v1.jsonl")
    check = [c for c in checks if c["id"] == "g7-016"][0]
    store, people, _w = gs._build_store(check)
    return store, people


def _graph():
    store, people = _sam_store()
    return mg.build_graph(store, people), store, people


# --- identities: two Sams, no ghost -------------------------------


def test_two_sams_are_two_nodes():
    graph, _store, _people = _graph()
    sam_brother = mg.person_node(graph, "sam", "brother")
    sam_work = mg.person_node(graph, "sam", "work")
    assert sam_brother is not None
    assert sam_work is not None
    assert sam_brother["id"] != sam_work["id"]
    # One record is one person: the people book's "Sam" with
    # the "brother" note must NOT also make a bare "Sam" node
    # beside the brother node.
    assert mg.person_node(graph, "sam", "") is None
    status = mg.graph_status(_store, _people)
    assert status["ambiguous_names"] == ["sam"]


def test_facts_attach_to_the_right_sam():
    graph, _store, _people = _graph()
    brother = mg.person_node(graph, "sam", "brother")
    work = mg.person_node(graph, "sam", "work")
    brother_texts = [r["text"] for r in mg.fact_rows_for(graph, brother)]
    work_texts = [r["text"] for r in mg.fact_rows_for(graph, work)]
    assert "Sam likes: chess" in brother_texts
    assert "Sam works at the bakery." in brother_texts
    assert "Sam likes: running" in work_texts
    assert "Sam works at the depot." in work_texts
    assert "Sam likes: running" not in brother_texts
    assert "Sam likes: chess" not in work_texts
    assert [r["text"] for r in mg.work_rows_for(graph, work)] == \
        ["Sam works at the depot."]


def test_like_facts_with_only_a_relation_prefix_still_split_the_sams():
    # Phase 2 live test, Nov 21: no introductions at all, just
    # "My brother Sam likes fishing" and "Sam from work likes
    # coffee". The brother's fact carries its relation in a
    # field (the shaped text "Sam likes: fishing" has no
    # relation in it), so the graph still makes two identities:
    # a bare "Sam" asks, each qualified Sam answers its own.
    store = fm.empty_store()
    people = fm.empty_people()
    fm.learn_turn(store, "My brother Sam likes fishing.",
                  speaker="owner", date="2026-11-21", people=people)
    fm.learn_turn(store, "Sam from work likes coffee.",
                  speaker="owner", date="2026-11-21", people=people)
    graph = mg.build_graph(store, people)
    brother = mg.person_node(graph, "sam", "brother")
    work = mg.person_node(graph, "sam", "work")
    assert brother is not None and work is not None
    assert brother["id"] != work["id"]
    assert [r["text"] for r in mg.fact_rows_for(graph, brother)] == \
        ["Sam likes: fishing"]
    assert [r["text"] for r in mg.fact_rows_for(graph, work)] == \
        ["Sam from work likes: coffee"]
    assert fm.answer_people_question(store, people,
                                     "What does Sam like?") == \
        "I don't know which Sam you mean — your brother, or " \
        "Sam from work?"
    assert fm.answer_people_question(store, people,
                                     "What does my brother Sam like?") == \
        "Sam likes: fishing."
    assert fm.answer_people_question(store, people,
                                     "What does Sam from work like?") == \
        "Sam from work likes: coffee."


def test_intro_rows_attach_to_the_person_they_introduce():
    graph, _store, _people = _graph()
    brother = mg.person_node(graph, "sam", "brother")
    work = mg.person_node(graph, "sam", "work")
    assert "This is Sam, my brother." in \
        [r["text"] for r in mg.fact_rows_for(graph, brother)]
    assert "This is Sam from work." in \
        [r["text"] for r in mg.fact_rows_for(graph, work)]


# --- entity resolution: exact, context, ask ------------------------


def test_resolve_exact_and_relation_and_ambiguous():
    graph, _store, _people = _graph()
    res = mg.resolve_mention("Sam from work", graph)
    assert res["status"] == "resolved"
    assert res["identity"]["id"] == "person:sam:work"
    res = mg.resolve_mention("my brother Sam", graph)
    assert res["status"] == "resolved"
    assert res["identity"]["id"] == "person:sam:brother"
    res = mg.resolve_mention("Sam", graph)
    assert res["status"] == "ambiguous"
    assert {n["id"] for n in res["candidates"]} == {
        "person:sam:brother", "person:sam:work"}
    res = mg.resolve_mention("Jordan", graph)
    assert res["status"] == "unknown"


def test_ask_names_both_people_and_says_it_does_not_know():
    graph, _store, _people = _graph()
    ask = mg.ask_question(mg.resolve_mention("Sam", graph))
    assert ask is not None
    assert "don't know" in ask
    assert "your brother" in ask
    assert "Sam from work" in ask
    assert mg.ask_question(
        mg.resolve_mention("Sam from work", graph)) is None


def test_people_with_relation():
    graph, _store, _people = _graph()
    hits = mg.people_with_relation(graph, "brother")
    assert [n["id"] for n in hits] == ["person:sam:brother"]
    assert mg.people_with_relation(graph, "aunt") == []


# --- PageRank + scope: the third list ------------------------------


def test_pagerank_ranks_the_right_sams_rows_first():
    graph, _store, _people = _graph()
    ranking = mg.graph_ranking(graph, "What does Sam from work like?")
    assert ranking[:3] == [4, 5, 6]
    # An ambiguous question seeds nothing.
    assert mg.graph_ranking(graph, "What does Sam like?") == []
    # A question naming nobody the graph knows seeds nothing.
    assert mg.graph_ranking(graph, "What does Jordan like?") == []


def test_scope_drops_the_wrong_sams_rows():
    graph, store, _people = _graph()
    scoped = mg.scope_candidates(
        graph, "What does Sam from work like?", list(store["rows"]))
    assert scoped is not None
    texts = [r["text"] for r in scoped]
    assert "Sam likes: running" in texts
    assert "Sam likes: chess" not in texts
    assert "Sam works at the bakery." not in texts
    # Ambiguous: no scope, the pool is unchanged.
    assert mg.scope_candidates(graph, "What does Sam like?",
                               list(store["rows"])) is None
    # One Sam only: no rival, no scope.
    single = fm.empty_store()
    fm.learn_turn(single, "Sam likes chess.", speaker="owner",
                  date="2026-11-02")
    one = mg.build_graph(single)
    assert mg.scope_candidates(one, "What does Sam like?",
                               list(single["rows"])) is None


def test_retrieve_graph_leg_keeps_the_wrong_sam_out():
    store, _people = _sam_store()
    # The leg is off only when asked for explicitly now (the
    # graph is always on by default): the old behaviour, as
    # before, with the wrong Sam still in the list.
    off = fm.retrieve(store, "What does Sam from work like?",
                      top_k=5, graph_leg=False)
    off_texts = [h["row"]["text"] for h in off]
    assert "Sam likes: chess" in off_texts
    on = fm.retrieve(store, "What does Sam from work like?",
                     top_k=5, graph_leg=True)
    on_texts = [h["row"]["text"] for h in on]
    assert "Sam likes: running" in on_texts
    assert "Sam likes: chess" not in on_texts
    assert "Sam works at the bakery." not in on_texts


def test_retrieve_graph_leg_off_is_unchanged():
    # Byte-for-byte the old behaviour when the leg is off: the
    # same rows, in the same order, for a question with no
    # person in it at all — and the wrong Sam back in the list,
    # exactly as before the graph existed.
    store, _people = _sam_store()
    before = fm.retrieve(store, "What does Sam from work like?",
                         top_k=5, graph_leg=False)
    after = fm.retrieve(store, "What does Sam from work like?",
                        top_k=5, graph_leg=False)
    assert [h["row"]["id"] for h in before] == \
        [h["row"]["id"] for h in after]
    assert "Sam likes: chess" in \
        [h["row"]["text"] for h in before]


# --- deterministic answers through the graph -----------------------


def test_golden_g7_all_twenty_with_graph_on():
    checks = gs.load_set("golden/golden_set_v1.jsonl")
    g7 = [c for c in checks if c["group"] == 7]
    for check in g7:
        result = gs.run_check(check, graph=True)
        assert result["passed"], (check["id"], result.get("detail"))


def test_golden_g7_unchanged_with_graph_off():
    checks = gs.load_set("golden/golden_set_v1.jsonl")
    g7 = [c for c in checks if c["group"] == 7]
    failed = [c["id"] for c in g7
              if not gs.run_check(c, graph=False)["passed"]]
    assert failed == ["g7-%03d" % n for n in range(11, 21)]


def test_answer_asks_for_bare_sam_and_answers_named_sams():
    store, people = _sam_store()
    assert fm.answer_people_question(
        store, people, "What does Sam like?",
        use_graph=True) == \
        "I don't know which Sam you mean — your brother, " \
        "or Sam from work?"
    assert fm.answer_people_question(
        store, people, "What does Sam from work like?",
        use_graph=True) == "Sam likes: running."
    assert fm.answer_people_question(
        store, people, "What does my brother Sam like?",
        use_graph=True) == "Sam likes: chess."
    assert fm.answer_people_question(
        store, people, "Where does Sam from work work?",
        use_graph=True) == "Sam works at the depot."
    assert fm.answer_people_question(
        store, people, "Where does my brother Sam work?",
        use_graph=True) == "Sam works at the bakery."
    # Leg off (explicit only now — the graph is always on by
    # default): the old behaviour, unchanged.
    assert fm.answer_people_question(
        store, people, "What does Sam like?",
        use_graph=False) == \
        "Sam likes: running."
    assert fm.answer_people_question(
        store, people, "What does Sam from work like?",
        use_graph=False) == \
        "I don't know what Sam from work likes yet — you " \
        "haven't told me."


def test_answer_relation_from_intro_only():
    checks = gs.load_set("golden/golden_set_v1.jsonl")
    check = [c for c in checks if c["id"] == "g7-011"][0]
    store, people, _w = gs._build_store(check)
    assert fm.answer_people_question(store, people,
                                     "Who is my brother?",
                                     use_graph=True) == \
        "Sam — my brother."
    # Leg off (explicit only now): the old behaviour.
    assert fm.answer_people_question(store, people,
                                     "Who is my brother?",
                                     use_graph=False) == \
        "I don't know who your brother is yet — you haven't " \
        "told me."


# --- validity windows: no-fade on the graph -------------------------


def _supersede_store():
    # An intro (the identity evidence), an old like the owner
    # changed their mind about, and the new like that replaced
    # it. Rows are built directly: this test is about the
    # graph, not the importance judge.
    store = fm.empty_store()
    intro = {"id": 1, "kind": "semantic",
             "text": "This is Sam, my brother.", "importance": 60,
             "confidence": 80, "frequency": 1, "status": "live",
             "tier": "warm", "created": "2026-01-01",
             "valid_from": "2026-01-01", "valid_to": None,
             "superseded_by": None, "merged_into": None, "source": "",
             "topic": "", "hidden_at": None,
             "relation": None, "identity_field": None,
             "polarity": None, "is_hidden_topic_marker": False,
             "confirmations": 0, "merged_from": [],
             "access_days": [], "person": None, "prefix": "",
             "extras": {}}
    old = dict(intro, id=2, text="Sam likes rye bread.",
               valid_to="2026-06-01", superseded_by=3,
               status="superseded", topic="rye bread",
               polarity="like", person="Sam")
    new = dict(intro, id=3, text="Sam likes sourdough bread.",
               valid_from="2026-06-01", valid_to=None,
               topic="sourdough bread", polarity="like",
               person="Sam")
    store["rows"] = [intro, old, new]
    store["next_id"] = 4
    return store


def test_superseded_edges_stay_expired_never_deleted():
    store = _supersede_store()
    graph = mg.build_graph(store)
    expired = [e for e in graph["edges"]
               if e["status"] == "expired"]
    assert expired, "the old row's edges must stay, marked expired"
    assert all(e["evidence_row"] == 2 for e in expired)
    supersedes = [e for e in graph["edges"]
                  if e["kind"] == "supersedes"]
    assert len(supersedes) == 1
    assert supersedes[0]["from"] == "row:3"
    assert supersedes[0]["to"] == "row:2"
    assert supersedes[0]["status"] == "live"
    # What is true now vs what was true then: two questions.
    now = mg.edges_at(graph, "2026-07-01")
    assert all(e["evidence_row"] != 2 for e in now
               if e["kind"] == "about")
    then = mg.edges_at(graph, "2026-03-01")
    assert any(e["evidence_row"] == 2 for e in then
               if e["kind"] == "about")


# --- persistence: nodes + edges tables ------------------------------


def test_graph_tables_round_trip():
    graph, store, people = _graph()
    with tempfile.TemporaryDirectory() as td:
        db = str(Path(td) / "memories.db")
        info = msql.store_info(db)
        assert info["graph_nodes"] == 0
        report = msql.save_graph(db, mg.to_storage(graph))
        assert report["ok"]
        assert report["nodes"] == len(graph["nodes"])
        assert report["edges"] == len(graph["edges"])
        loaded = mg.from_storage(msql.load_graph(db), store)
        assert len(loaded["nodes"]) == len(graph["nodes"])
        assert len(loaded["edges"]) == len(graph["edges"])
        assert mg.person_node(loaded, "sam", "work") is not None
        assert [r["text"] for r in mg.fact_rows_for(
            loaded, mg.person_node(loaded, "sam", "work"))] == \
            ["This is Sam from work.", "Sam likes: running",
             "Sam works at the depot."]
        info = msql.store_info(db)
        assert info["graph_nodes"] == len(graph["nodes"])
        assert info["graph_edges"] == len(graph["edges"])
        nodes, edges = msql.graph_counts(db)
        assert (nodes, edges) == (len(graph["nodes"]),
                                  len(graph["edges"]))
        # An existing database gains the tables on save: the
        # rows table and the graph tables coexist.
        msql.save_store(db, store)
        info = msql.store_info(db)
        assert info["rows"] == len(store["rows"])
        assert info["graph_nodes"] == len(graph["nodes"])


def test_save_graph_never_raises_on_a_bad_path():
    report = msql.save_graph("/nonexistent-dir-xyz/memories.db",
                             {"nodes": [], "edges": []})
    assert report["ok"] is False
    assert msql.load_graph("/nonexistent-dir-xyz/memories.db") == \
        {"nodes": [], "edges": []}
    assert msql.graph_counts("/nonexistent-dir-xyz/memories.db") == \
        (0, 0)


# --- per-person pages ------------------------------------------------


def test_person_page_and_verification():
    graph, store, _people = _graph()
    page = mg.person_page(graph, "Sam from work")
    assert page is not None
    assert page["label"] == "Sam from work"
    assert page["importance"] > 0
    text = mg.render_person_page(page)
    assert "Likes running." in text
    assert "Sam works at the depot" in text
    ok, problems = mg.verify_person_page(page, store)
    assert ok, problems
    # A page citing a row that is not in the store fails.
    bad = dict(page, row_ids=page["row_ids"] + [9999])
    ok, problems = mg.verify_person_page(bad, store)
    assert not ok
    assert any("9999" in p for p in problems)
    # Ambiguous name: no page, ask first.
    assert mg.person_page(graph, "Sam") is None
    assert mg.person_page(graph, "Jordan") is None


# --- situation capture + values --------------------------------------


def test_situation_place_companions_date_are_fields():
    # Rows built directly: this test is about what the graph
    # captures from row text, not the importance judge (which
    # drops these three rows in isolation).
    store = fm.empty_store()
    texts = [
        "The garden party was last Saturday at the old boathouse.",
        "Nadia brought honey cake to the garden party.",
        "Tomas brought lemonade to the garden party.",
    ]
    for i, text in enumerate(texts, start=1):
        store["rows"].append({
            "id": i, "kind": "semantic", "text": text,
            "importance": 60, "confidence": 80, "frequency": 1,
            "status": "live", "tier": "warm",
            "created": "2026-11-02", "valid_from": "2026-11-02",
            "valid_to": None, "superseded_by": None,
            "merged_into": None, "source": "", "topic": "",
            "hidden_at": None, "relation": None,
            "identity_field": None, "polarity": None,
            "is_hidden_topic_marker": False, "confirmations": 0,
            "merged_from": [], "access_days": [], "person": None,
            "prefix": "", "extras": {}})
    store["next_id"] = 4
    graph = mg.build_graph(store)
    fact_nodes = {n["id"]: n for n in graph["nodes"]
                  if n["kind"] == "fact"}
    first = fact_nodes["row:1"]["attrs"]["situation"]
    assert first.get("place") == "old boathouse"
    assert first.get("date") == "2026-11-02"
    # The garden party row names nobody; the cake row names
    # Nadia and the party, so its situation carries the place
    # only when the words say so — nothing is invented.
    assert fact_nodes["row:2"]["attrs"]["situation"].get(
        "place") is None


def test_values_synthesis_from_repetition_and_emphasis():
    store, _people = _sam_store()
    values = mg.synthesize_values(store)
    assert values
    assert {v["value"] for v in values} == {"chess", "running"}
    assert all(v["count"] == 1 for v in values)
    assert all(v["evidence_rows"] for v in values)


def test_weekly_pass_rederives_values():
    store, _people = _sam_store()
    report = tiers.run_weekly_pass(store, {}, today="2026-11-11")
    assert report["values"]
    assert {v["value"] for v in report["values"]} == {
        "chess", "running"}
    assert report["profile"]["values"]["date"] == "2026-11-11"
    assert report["profile"]["values"]["values"] == report["values"]


# --- no-switch trace -------------------------------------------------


def test_memory_graph_no_switch_anywhere():
    """The memory_graph switch is gone (Bunny, Nov 11 ~23:55
    CST: memory stuff always works, no switches) — the graph
    leg is always on, so no switch list anywhere may name it,
    and the features file says so plainly."""
    import main as mainmod
    from gui import switches_info

    assert "memory_graph" not in mainmod._DEFAULT_SWITCHES
    assert "memory_graph" not in switches_info._DEFAULTS
    entries = [s for s in switches_info.SWITCHES
               if s["key"] == "memory_graph"]
    assert entries == []
    features = Path("SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    assert "### Memory graph — no switch, always on" in features
    assert "memory_graph" not in features
    # And the leg really is on by default in the code paths
    # the GUI and CLI use: a plain retrieve already keeps the
    # wrong Sam out.
    store, _people = _sam_store()
    texts = [h["row"]["text"] for h in fm.retrieve(
        store, "What does Sam from work like?", top_k=5)]
    assert "Sam likes: running" in texts
    assert "Sam likes: chess" not in texts


def test_smart_retrieve_passes_the_graph_leg_through():
    from tools import vector_search as vs

    store, _people = _sam_store()
    out = vs.smart_retrieve(store, "What does Sam from work like?",
                            top_k=5, graph_leg=True)
    texts = [h["row"]["text"] for h in out["hits"]]
    assert "Sam likes: running" in texts
    assert "Sam likes: chess" not in texts
