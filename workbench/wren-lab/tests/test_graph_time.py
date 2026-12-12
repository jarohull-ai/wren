"""Stage 3 S3-8 — memory-time graph half.

(a) The two-stage contradiction check (tools/forever_memory.py):
loose pre-filter >= 0.35, then one small yes/no call, default
False on failure or timeout. (b) Date-aware recall wired
through the graph (tools/memory_graph.py dated_recall): a
dated memory becomes a reminder that knows which person and
which time it belongs to. (c) The graph leg in the thinker
read path (tools/thinker_memory.py): the thinker consults
the graph on its own initiative, under the same master-off
gate and forget-marker handling.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import forever_memory as fm  # noqa: E402
from tools import memory_graph as mg  # noqa: E402
from tools import thinker_memory as tmem  # noqa: E402

D = "2026-11-12"


def _store_with(a_text, b_text):
    store = fm.empty_store()
    a = fm.store_row(store, a_text, kind="fact", importance=50,
                     confidence=90, source="owner turn",
                     topic="test", date=D)
    b = fm.store_row(store, b_text, kind="fact", importance=50,
                     confidence=90, source="owner turn",
                     topic="test", date=D)
    return store, a, b


# --- Two-stage contradiction check -------------------------------

def test_prefilter_below_threshold_never_calls_the_judge():
    store, a, b = _store_with("I like tea.",
                              "The cat sleeps all day.")
    calls = []

    def _judge(x, y):
        calls.append((x, y))
        return True

    out = fm.two_stage_check(store, a, b, judge=_judge)
    assert out["supersedes"] is False
    assert out["stage"] == "prefilter"
    assert out["similarity"] < fm.TWO_STAGE_PREFILTER
    assert calls == []


def test_prefilter_threshold_is_035():
    assert fm.TWO_STAGE_PREFILTER == 0.35


def test_judge_yes_confirms_similar_pair():
    store, a, b = _store_with("Sam lives in York.",
                              "Sam lives in Leeds.")
    out = fm.two_stage_check(store, a, b,
                             judge=lambda x, y: True)
    assert out["stage"] == "judged"
    assert out["supersedes"] is True
    assert out["similarity"] >= 0.35


def test_judge_no_is_a_plain_no():
    store, a, b = _store_with("Sam lives in York.",
                              "Sam lives in Leeds.")
    out = fm.two_stage_check(store, a, b,
                             judge=lambda x, y: False)
    assert out["supersedes"] is False


def test_judge_failure_defaults_false():
    store, a, b = _store_with("Sam lives in York.",
                              "Sam lives in Leeds.")

    def _boom(x, y):
        raise RuntimeError("model fell over")

    out = fm.two_stage_check(store, a, b, judge=_boom)
    assert out["supersedes"] is False
    assert "failed" in out["reason"]


def test_judge_timeout_defaults_false():
    store, a, b = _store_with("Sam lives in York.",
                              "Sam lives in Leeds.")

    def _slow(x, y):
        raise TimeoutError("judge timed out")

    out = fm.two_stage_check(store, a, b, judge=_slow)
    assert out["supersedes"] is False
    assert "timed out" in out["reason"] or "failed" in out["reason"]


def test_judge_non_bool_defaults_false():
    store, a, b = _store_with("Sam lives in York.",
                              "Sam lives in Leeds.")
    out = fm.two_stage_check(store, a, b,
                             judge=lambda x, y: "maybe")
    assert out["supersedes"] is False


def test_no_judge_defaults_false_without_superseding():
    store, a, b = _store_with("Sam lives in York.",
                              "Sam lives in Leeds.")
    out = fm.two_stage_check(store, a, b, judge=None)
    assert out["supersedes"] is False
    assert "no judge" in out["reason"].lower()


def test_embedding_prefilter_uses_cosine():
    store, a, b = _store_with("Sam lives in York.",
                              "Sam lives in Leeds.")

    def _embed(text):
        # Near-identical vectors: cosine ~1.0.
        return [1.0, 0.0] if "York" in text else [0.99, 0.14]

    out = fm.two_stage_check(store, a, b, embedder=_embed,
                             judge=lambda x, y: True)
    assert out["measure"] == "embedding"
    assert out["supersedes"] is True

    def _far(text):
        return [1.0, 0.0] if "York" in text else [0.0, 1.0]

    out = fm.two_stage_check(store, a, b, embedder=_far,
                             judge=lambda x, y: True)
    assert out["measure"] == "embedding"
    assert out["supersedes"] is False
    assert out["stage"] == "prefilter"


def test_scan_is_report_only_by_default():
    store, a, b = _store_with("Sam lives in York.",
                              "Sam lives in Leeds.")
    out = fm.two_stage_scan(store, judge=lambda x, y: True)
    assert out["checked"] >= 1
    assert (a["id"], b["id"]) in out["confirmed"] or \
        (b["id"], a["id"]) in out["confirmed"]
    assert out["superseded"] == []
    # Nothing superseded: both rows still live.
    assert a["id"] in [r["id"] for r in fm.live_rows(store)]
    assert b["id"] in [r["id"] for r in fm.live_rows(store)]


def test_scan_apply_supersedes_the_older_row_keeps_history():
    store, a, b = _store_with("Sam lives in York.",
                              "Sam lives in Leeds.")
    out = fm.two_stage_scan(store, judge=lambda x, y: True,
                            apply=True)
    assert out["superseded"] != []
    live_ids = [r["id"] for r in fm.live_rows(store)]
    assert b["id"] in live_ids
    assert a["id"] not in live_ids
    # The older row is still in the store, as superseded
    # history — never deleted.
    old = fm.get_row(store, a["id"])
    assert old is not None
    assert old["status"] == "superseded"


# --- Date-aware recall through the graph -------------------------

def _sam_store_dated():
    store = fm.empty_store()
    people = fm.empty_people()
    fm.learn_turn(store, "This is Sam, my brother.",
                  speaker="owner", date=D, people=people)
    fm.learn_turn(store, "Sam likes chess.",
                  speaker="owner", date=D, people=people)
    fm.store_row(store, "Call Sam about the trip on 2026-11-20",
                 kind="episodic", importance=80, confidence=90,
                 source="owner turn", topic="Sam trip", date=D)
    graph = mg.build_graph(store, people)
    return store, people, graph


def test_dated_recall_knows_which_person_and_which_time():
    store, _people, graph = _sam_store_dated()
    recall = mg.dated_recall(graph, store, "2026-11-20")
    assert len(recall) == 1
    entry = recall[0]
    assert "Call Sam" in entry["text"]
    assert entry["date"] == "2026-11-20"
    assert entry["person"] is not None
    assert "Sam" in entry["person"]
    assert entry["person_node"] is not None
    assert entry["valid_edges"] >= 0


def test_dated_recall_empty_on_a_day_with_no_dated_rows():
    store, _people, graph = _sam_store_dated()
    assert mg.dated_recall(graph, store, "2026-11-21") == []


def test_dated_recall_row_about_nobody_still_recalls():
    store = fm.empty_store()
    people = fm.empty_people()
    fm.store_row(store, "Pay the rent on 2026-11-20",
                 kind="episodic", importance=80, confidence=90,
                 source="owner turn", topic="rent", date=D)
    graph = mg.build_graph(store, people)
    recall = mg.dated_recall(graph, store, "2026-11-20")
    assert len(recall) == 1
    assert recall[0]["person"] is None
    assert "Pay the rent" in recall[0]["text"]


# --- Graph leg in the thinker read path --------------------------

def test_thinker_graph_leg_names_the_person_and_their_facts():
    store, people, _graph = _sam_store_dated()
    out = tmem.read_for_thinker(thought="What does Sam like?",
                                store=store, people=people)
    assert "graph" in out
    assert len(out["graph"]) == 1
    entry = out["graph"][0]
    assert "Sam" in entry["person"]
    assert any("chess" in f for f in entry["facts"])
    assert entry["valid_now"] in (True, False)
    # The graph leg also reaches the thinker's context text.
    context = tmem.format_context(out)
    assert "Sam" in context
    assert "chess" in context


def test_thinker_graph_leg_empty_when_nobody_named():
    store, people, _graph = _sam_store_dated()
    out = tmem.read_for_thinker(thought="What is the weather?",
                                store=store, people=people)
    assert out["graph"] == []


def test_thinker_graph_leg_runs():
    store, people, _graph = _sam_store_dated()
    out = tmem.read_for_thinker(
        thought="What does Sam like?", store=store, people=people,
        switches={"master": True})
    assert out["graph"] != []
    assert out["memories"] != []
    assert not out["killed_by"]


def test_thinker_graph_leg_hides_forgotten_topics():
    store, people, _graph = _sam_store_dated()
    fm._add_hidden_topic_marker(store, "chess", D, None,
                                "forget everything about chess")
    out = tmem.read_for_thinker(thought="What does Sam like?",
                                store=store, people=people)
    assert out["graph"] == [] or all(
        "chess" not in " ".join(e["facts"])
        for e in out["graph"])
    assert all("chess" not in m["text"]
               for m in out["memories"])
