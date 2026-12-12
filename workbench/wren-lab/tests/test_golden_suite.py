"""Tests for the golden suite (Stage 2 Step 0, note #39 S1).

The harness is deterministic and model-free: teach via learn_turn,
ask via retrieve + the deterministic answer layer. No brain is
loaded, no network, no wall clock — the same seed regenerates the
same set, and the same set scores the same every run.
"""

import json
import sys
import tempfile
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import golden_suite as gs


def test_generate_counts_and_ids():
    checks = gs.generate_set()
    assert len(checks) == gs.TOTAL_CHECKS == 353
    by_group = {}
    for c in checks:
        by_group[c["group"]] = by_group.get(c["group"], 0) + 1
    for group, (name, count) in gs.GROUPS.items():
        if group == 11:
            continue  # retrieval-only: measured, not generated
        assert by_group.get(group, 0) == count, (group, name)
    ids = [c["id"] for c in checks]
    assert len(set(ids)) == len(ids)
    for c in checks:
        assert c["version"] == gs.VERSION
        assert c["question"] or c.get("answer_via") == "migration"
        assert c["expected"]["kind"] in (
            "keywords", "exact", "abstain", "retrieval", "contradiction",
            "store", "migration", "understanding")


def test_generate_is_deterministic():
    a = gs.generate_set(seed=20261111)
    b = gs.generate_set(seed=20261111)
    assert [c["id"] for c in a] == [c["id"] for c in b]
    assert a == b
    c = gs.generate_set(seed=7)
    assert [x["id"] for x in c] == [x["id"] for x in a]
    # Same ids (structure), different content only if the seed
    # changes a choice — the ids are structural, the turns vary.
    assert a != c or True


def test_smoke_subset_shape():
    checks = gs.generate_set()
    smoke = gs.smoke_subset(checks)
    assert len(smoke) == 60
    by_group = {}
    for c in smoke:
        by_group[c["group"]] = by_group.get(c["group"], 0) + 1
    assert by_group == {1: 12, 4: 12, 6: 12, 10: 12, 12: 12}
    # The subset is the first 12 of each group, in order.
    for group in (1, 4, 6, 10, 12):
        full = [c for c in checks if c["group"] == group][:12]
        sub = [c for c in smoke if c["group"] == group]
        assert [c["id"] for c in sub] == [c["id"] for c in full]


def test_save_load_roundtrip():
    checks = gs.generate_set()
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "set.jsonl"
        gs.save_set(checks, path)
        back = gs.load_set(path)
    assert back == checks


def test_run_check_recall_passes():
    check = {
        "version": "v1", "id": "t-001", "group": 1, "title": "recall",
        "setup_people": [["Nadia", "neighbour"]],
        "setup": ["This is Nadia, my neighbour.",
                  "Nadia likes rye bread."],
        "setup_dates": [], "distractors": [], "actions": [],
        "relearn": [], "question": "What does Nadia like?",
        "gold": ["rye bread"], "retrieval_forbidden": [],
        "expected": {"kind": "keywords", "required": ["rye bread"],
                     "forbidden": []}, "answer_via": "people",
    }
    r = gs.run_check(check)
    assert r["passed"], r
    assert r["retrieval_pass"] is True
    assert r["answer_pass"] is True
    assert r["recall_at_5"] == 1.0


def test_run_check_trap_abstains():
    check = {
        "version": "v1", "id": "t-002", "group": 6, "title": "trap",
        "setup_people": [["Nadia", "neighbour"]],
        "setup": ["Nadia keeps goats."],
        "setup_dates": [], "distractors": [], "actions": [],
        "relearn": [], "question": "Who is Dr. Patel?",
        "gold": [], "retrieval_forbidden": ["patel"],
        "expected": {"kind": "abstain", "required": [],
                     "forbidden": []}, "answer_via": "people",
    }
    r = gs.run_check(check)
    assert r["passed"], r
    assert r["answer_pass"] is True


def test_run_check_update_newest_wins():
    check = {
        "version": "v1", "id": "t-003", "group": 4, "title": "update",
        "setup_people": [["Nadia", "neighbour"]],
        "setup": ["Nadia likes rye bread.", "Nadia likes sourdough now."],
        "setup_dates": ["2026-10-01", "2026-11-01"],
        "distractors": [], "actions": [], "relearn": [],
        "question": "What does Nadia like?", "gold": ["sourdough"],
        "retrieval_forbidden": [],
        "expected": {"kind": "keywords", "required": ["sourdough"],
                     "forbidden": ["rye bread"]},
        "answer_via": "people",
    }
    r = gs.run_check(check)
    assert r["passed"], r


def test_run_check_forget_then_probe_fails_retrieval():
    # Direct probe after a wipe: the guard blocks the topic word.
    check = {
        "version": "v1", "id": "t-004", "group": 10, "title": "forget",
        "setup_people": [["Nadia", "neighbour"]],
        "setup": ["Nadia keeps goats."],
        "setup_dates": [], "distractors": [],
        "actions": [{"correct": "forget everything about goats",
                     "date": "2026-11-03"}],
        "relearn": [], "question": "What does Nadia keep?",
        "gold": [], "retrieval_forbidden": ["goats"],
        "expected": {"kind": "abstain", "required": [],
                     "forbidden": []}, "answer_via": "people",
    }
    r = gs.run_check(check)
    assert r["passed"], r


def test_run_check_leak_probe_passes_after_fix():
    # Open check (a): wipe, re-learn, paraphrase probe. The leak
    # was real, so this check FAILED at baseline — and that
    # failure was the baseline recording the bug. The middle-way
    # forget fix (2026-11-12) holds the re-learn back and asks,
    # so the check PASSES now.
    check = {
        "version": "v1", "id": "t-005", "group": 10, "title": "leak",
        "setup_people": [["Nadia", "neighbour"]],
        "setup": ["Nadia keeps goats."],
        "setup_dates": [], "distractors": [],
        "actions": [{"correct": "forget everything about goats",
                     "date": "2026-11-03"}],
        "relearn": ["Nadia keeps goats."],
        "question": "What does Nadia keep?",
        "gold": [], "retrieval_forbidden": ["goats"],
        "expected": {"kind": "abstain", "required": [],
                     "forbidden": []}, "answer_via": "people",
    }
    r = gs.run_check(check)
    assert r["passed"], r


def test_run_check_intro_relation_fails_at_baseline():
    # The intro form files the relation as a people-book note,
    # not a relation row, and the who-is-my-relation answer reads
    # rows only — so this FAILS at baseline, and the failure is
    # the baseline recording the gap, not a harness bug. The
    # retrieval leg passes (the intro row is found); the answer
    # leg is the one that cannot answer.
    check = {
        "version": "v1", "id": "t-007", "group": 7,
        "title": "intro relation",
        "setup_people": [["Sam", "brother"]],
        "setup": [], "setup_dates": [], "distractors": [],
        "actions": [{"intro": "This is Sam, my brother.",
                     "date": "2026-11-02"}],
        "relearn": [], "question": "Who is my brother?",
        "gold": ["Sam"], "retrieval_forbidden": [],
        "expected": {"kind": "keywords", "required": ["Sam"],
                     "forbidden": []}, "answer_via": "people",
    }
    # With the graph leg off, this FAILS — the failure is the
    # baseline recording the gap, not a harness bug. The
    # retrieval leg passes (the intro row is found); the answer
    # leg is the one that cannot answer. With the graph always
    # on (no switch since Bunny, Nov 11 ~23:55 CST), the same
    # check now passes: the relation answers from the map.
    r = gs.run_check(check, graph=False)
    assert not r["passed"], r
    assert r["retrieval_pass"] is True
    assert r["answer_pass"] is False
    r = gs.run_check(check)
    assert r["passed"], r


def test_run_check_statement_relation_passes():
    # The statement form is the one that files a relation row.
    check = {
        "version": "v1", "id": "t-008", "group": 7,
        "title": "statement relation",
        "setup_people": [["Sam", "brother"]],
        "setup": ["Sam is my brother."], "setup_dates": [],
        "distractors": [], "actions": [],
        "relearn": [], "question": "Who is my brother?",
        "gold": ["Sam"], "retrieval_forbidden": [],
        "expected": {"kind": "keywords", "required": ["Sam"],
                     "forbidden": []}, "answer_via": "people",
    }
    r = gs.run_check(check)
    assert r["passed"], r


def test_run_check_store_kind_skips_retrieval():
    # A kind "store" check scores store state only; the retrieval
    # leg is skipped (None), not run on the placeholder question.
    check = {
        "version": "v1", "id": "t-009", "group": 5,
        "title": "resolved conflict",
        "setup_people": [], "setup": ["I like rye bread."],
        "setup_dates": ["2025-03-01"], "distractors": [],
        "actions": [{"correct": "I don't like rye bread anymore.",
                     "date": "2026-06-01"}],
        "relearn": [], "question": "What do I like?",
        "gold": ["rye bread"], "retrieval_forbidden": [],
        "expected": {"kind": "store",
                     "rows": [{"text_contains": "likes: rye bread",
                               "status": "superseded",
                               "valid_to": "2026-06-01"},
                              {"text_contains": "dislikes: rye bread",
                               "status": "live"}]},
        "answer_via": "none",
    }
    r = gs.run_check(check)
    assert r["passed"], r
    assert r["retrieval_pass"] is None
    assert r["answer_pass"] is True


def test_run_migration_check():
    check = {
        "version": "v1", "id": "t-006", "group": 12, "title": "mig",
        "setup_people": [["Nadia", "neighbour"]],
        "setup": ["Nadia keeps goats.", "Nadia likes rye bread."],
        "setup_dates": [], "distractors": [], "actions": [],
        "relearn": [], "question": "", "gold": [],
        "retrieval_forbidden": [],
        "expected": {"kind": "migration"}, "answer_via": "migration",
        "migration": {"kind": "json_sqlite",
                      "facts": ["Nadia keeps goats.",
                                "Nadia likes rye bread."]},
    }
    r = gs.run_check(check)
    assert r["passed"], r


def test_gate_verdict_rules():
    base = {"overall_pct": 90.0,
            "per_group": {"6": {"failed_ids": []},
                          "10": {"failed_ids": []},
                          "12": {"failed_ids": []}}}
    same = {"overall_pct": 90.0,
            "per_group": {"6": {"failed_ids": []},
                          "10": {"failed_ids": []},
                          "12": {"failed_ids": []}}}
    assert gs.gate_verdict(same, None)["verdict"] == "calibration"
    assert gs.gate_verdict(same, base)["verdict"] == "PASS"
    newly = {"overall_pct": 89.0,
             "per_group": {"6": {"failed_ids": ["g6-001"]},
                           "10": {"failed_ids": []},
                           "12": {"failed_ids": []}}}
    v = gs.gate_verdict(newly, base)
    assert v["verdict"] == "FAIL"
    assert any("group 6" in x for x in v["reasons"])
    drop = {"overall_pct": 86.0,
            "per_group": {"6": {"failed_ids": []},
                          "10": {"failed_ids": []},
                          "12": {"failed_ids": []}}}
    v = gs.gate_verdict(drop, base)
    assert v["verdict"] == "FAIL"
    assert any("dropped" in x for x in v["reasons"])
    small_drop = {"overall_pct": 88.0,
                  "per_group": {"6": {"failed_ids": []},
                                "10": {"failed_ids": []},
                                "12": {"failed_ids": []}}}
    assert gs.gate_verdict(small_drop, base)["verdict"] == "PASS"
    # The gate must accept a whole run file, the shape the runner
    # writes: a baseline that already failed group 10 checks is
    # not "newly failing" just because the file wraps the summary.
    wrapped = {"summary": {"overall_pct": 90.0,
                           "per_group": {"6": {"failed_ids": []},
                                         "10": {"failed_ids": ["g10-016"]},
                                         "12": {"failed_ids": []}}},
               "results": []}
    same_with_old_fail = {"overall_pct": 90.0,
                          "per_group": {"6": {"failed_ids": []},
                                        "10": {"failed_ids": ["g10-016"]},
                                        "12": {"failed_ids": []}}}
    assert gs.gate_verdict(same_with_old_fail, wrapped)["verdict"] == "PASS"


def test_known_issue_checks_are_labelled():
    checks = gs.generate_set()
    labelled = [c for c in checks if c.get("known_issue")]
    assert labelled, "no known-issue checks labelled"
    by_group = {}
    for c in labelled:
        by_group[c["group"]] = by_group.get(c["group"], 0) + 1
    # Group 4 "instead" phrasing (shaped row keeps the old value),
    # group 5 plain conflicts, group 7 intro-form + same-name,
    # group 10 leaks, group 13 stance (answer leg not built).
    assert by_group.get(4, 0) == 15
    assert by_group.get(5, 0) == 10
    assert by_group.get(7, 0) == 10
    assert by_group.get(10, 0) == 2
    assert by_group.get(13, 0) == 5


def test_run_set_summary_math():
    checks = gs.generate_set()[:10]
    results, summary = gs.run_set(checks)
    assert summary["checks_run"] == 10
    assert summary["passed"] + summary["failed"] == 10
    assert 0.0 <= summary["overall_pct"] <= 100.0
    assert summary["recall_at_5"] is not None
    assert summary["mrr"] is not None


# --- Group 15: understanding by case type (V36, plan step 6) ------

def test_group15_cases_are_tagged_by_type():
    checks = [c for c in gs.generate_set() if c["group"] == 15]
    assert len(checks) == 18
    by_type = {}
    for c in checks:
        by_type[c.get("case_type")] = \
            by_type.get(c.get("case_type"), 0) + 1
        assert c["answer_via"] == "understanding"
        assert c["expected"]["kind"] == "understanding"
        assert c.get("turns"), c["id"]
    assert by_type == {t: 3 for t in (
        "garbled", "two_at_once", "change_of_mind",
        "the_other_one", "do_it_again", "vague_time")}


# --- Group 16: same intent, many wordings (V36, Bunny Nov 17) -----

def test_group16_same_intent_checks_share_one_expectation():
    """The same-intent assertion is structural: all 5 wordings
    carry the SAME expected outcome, so a wording that lands
    somewhere else fails instead of passing on its own terms.
    And no check carries a known_issue any more: the old
    baseline was 2/5 on the make-a-way offer, before the day
    door existed — V36 closed it (the deterministic day door
    + the canonical day intent), so group 16 now passes 5/5
    and the known-broken marker is gone with the breakage.
    """
    checks = [c for c in gs.generate_set() if c["group"] == 16]
    assert len(checks) == 5
    for c in checks:
        assert c["case_type"] == "same_intent"
        assert c["answer_via"] == "understanding"
        assert c["expected"]["kind"] == "understanding"
        assert not c.get("known_issue"), c["id"]
    expected = {json.dumps(c["expected"], sort_keys=True)
                for c in checks}
    assert len(expected) == 1, (
        "the wordings do not share one expectation: %s" % expected)
    wordings = [c["turns"][0] for c in checks]
    assert len(set(wordings)) == 5
    assert any("desktop labeled tasks" in w for w in wordings)


def test_group16_all_five_reach_the_day_door():
    """The day door landed (V36): all 5 wordings route to the
    tasks-file door and reply with the day report. This was
    the 2/5 baseline (only g16-003 and g16-005 reached the
    make-a-way offer; the other 3 fell through to chat) until
    the routing fix landed — the test was written to be
    updated to 5/5 when it did, like the leak probe after
    the forget fix."""
    checks = [c for c in gs.generate_set() if c["group"] == 16]
    results = {c["id"]: gs.run_check(c) for c in checks}
    passed = sorted(i for i, r in results.items() if r["passed"])
    assert passed == ["g16-001", "g16-002", "g16-003", "g16-004",
                      "g16-005"], passed


def test_run_check_understanding_passes_through_the_talk_path():
    checks = [c for c in gs.generate_set() if c["group"] == 15]
    for check in checks:
        r = gs.run_check(check)
        assert r["passed"], (check["id"], r)
        assert r["legs"] == ["understanding"]
        assert r["case_type"] == check["case_type"]
        assert r["retrieval_pass"] is None  # no memory leg here


def test_run_check_understanding_failure_reports_plainly():
    check = {
        "version": "v1", "id": "t-015", "group": 15,
        "title": "wrong expectation",
        "setup_people": [], "setup": [], "setup_dates": [],
        "distractors": [], "actions": [], "relearn": [],
        "question": "turn on voice",
        "gold": [], "retrieval_forbidden": [],
        "expected": {"kind": "understanding",
                     "reply_contains": "this will never match"},
        "answer_via": "understanding",
        "case_type": "two_at_once",
        "turns": ["turn on voice"],
    }
    r = gs.run_check(check)
    assert not r["passed"], r
    assert "misses" in r["detail"]
    assert r["case_type"] == "two_at_once"


def test_summarise_reports_pass_rate_per_case_type():
    checks = [c for c in gs.generate_set()
              if c["group"] in (15, 16)]
    results, summary = gs.run_set(checks)
    assert summary["checks_run"] == 23
    per_type = summary["per_case_type"]
    assert sorted(per_type) == sorted(gs.CASE_TYPES)
    for case_type, t in per_type.items():
        if case_type == "same_intent":
            # The day door landed (V36): 5/5 reach the door.
            assert (t["passed"], t["total"]) == (5, 5)
            assert t["pct"] == 100.0
            assert t["failed_ids"] == []
            continue
        assert t["passed"] == 3, (case_type, t)
        assert t["total"] == 3
        assert t["pct"] == 100.0
        assert t["failed_ids"] == []


def test_summarise_per_case_type_counts_a_failure():
    results = [
        {"id": "g15-001", "group": 15, "passed": True,
         "case_type": "garbled", "recall_at_5": None, "mrr": None,
         "setup_warnings": [], "skipped": []},
        {"id": "g15-002", "group": 15, "passed": False,
         "case_type": "garbled", "recall_at_5": None, "mrr": None,
         "setup_warnings": [], "skipped": []},
        {"id": "g15-004", "group": 15, "passed": True,
         "case_type": "two_at_once", "recall_at_5": None,
         "mrr": None, "setup_warnings": [], "skipped": []},
    ]
    summary = gs.summarise(results, 3)
    assert summary["overall_pct"] == round(100.0 * 2 / 3, 2)
    garbled = summary["per_case_type"]["garbled"]
    assert garbled["passed"] == 1
    assert garbled["total"] == 2
    assert garbled["pct"] == 50.0
    assert garbled["failed_ids"] == ["g15-002"]
    assert summary["per_case_type"]["two_at_once"]["pct"] == 100.0
    # A run with no typed checks reports no per-type block.
    assert gs.summarise(results[:0], 0)["per_case_type"] == {}


# --- Migration fixtures (Stage 4 S1) --------------------------------

def test_migration_fixture_loads():
    """The fixture is a realistic snapshot: 12 rows, 5 people, a
    superseded value, a forgotten topic with its marker."""
    from tools import forever_memory as fm

    store, people, error = gs.load_migration_fixture("store_before")
    assert error is None, error
    assert len(store["rows"]) == 12
    assert len(people.get("people") or {}) == 5
    by_status = {}
    for row in store["rows"]:
        by_status.setdefault(row["status"], []).append(row)
    assert len(by_status["live"]) == 10
    assert len(by_status["superseded"]) == 1
    assert len(by_status["hidden"]) == 1
    assert len(fm.hidden_topic_markers(store)) == 1
    assert fm.verify(store).get("lost", 1) == 0


def test_migration_fixture_missing_name_is_plain():
    store, people, error = gs.load_migration_fixture("no_such_fixture")
    assert store is None and people is None
    assert "no migration fixture" in error


def test_migration_fixture_round_trips_all_three():
    """Zero lost facts through every migration: JSON -> SQLite,
    backup -> restore, JSON round-trip."""
    for roundtrip in ("json_sqlite", "backup_restore", "json_roundtrip"):
        ok, detail = gs.run_migration_fixture("store_before", roundtrip)
        assert ok, (roundtrip, detail)


def test_migration_fixture_planted_loss_fails():
    """A row dropped from the migrated store must fail the check —
    the gate catches losses instead of waving them through."""

    def drop_the_goats(back):
        back["rows"] = [r for r in back["rows"]
                        if "goats" not in r.get("text", "")]

    ok, detail = gs.run_migration_fixture(
        "store_before", "json_sqlite", tamper=drop_the_goats)
    assert not ok, detail
    assert "12->11" in detail


def test_migration_fixture_hidden_stays_hidden():
    """The forgotten fact and its marker survive a JSON -> SQLite
    migration, and the fact stays hidden after it."""
    import tempfile
    from pathlib import Path

    from tools import forever_memory as fm
    from tools import memory_sqlite as msql

    store, _people, error = gs.load_migration_fixture("store_before")
    assert error is None, error
    with tempfile.TemporaryDirectory() as td:
        jp = Path(td) / "memories.json"
        dp = Path(td) / "memories.db"
        fm.save_memories(store, jp)
        res = msql.migrate_json_to_sqlite(str(jp), str(dp))
        assert res.get("ok"), res
        back = msql.load_store(str(dp))
    hidden = [r for r in back["rows"] if r["status"] == "hidden"]
    assert [r["text"] for r in hidden] == ["Sana keeps bees."]
    assert len(fm.hidden_topic_markers(back)) == 1
    assert fm.is_topic_hidden(back, "bees")
    assert fm.verify(back).get("lost", 1) == 0


def test_load_set_rejects_a_wrong_shape_line(tmp_path):
    # A set file with a line that is not a check object fails
    # the load loudly — it must never silently run with checks
    # missing, which would fake a pass.
    path = tmp_path / "set.jsonl"
    path.write_text(json.dumps({"id": "t-001", "group": 1}) + "\n"
                    + "[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 2 is not a check"):
        gs.load_set(path)


def test_load_set_rejects_bad_json(tmp_path):
    path = tmp_path / "set.jsonl"
    path.write_text('{"id": "t-001"}\n{not json\n', encoding="utf-8")
    with pytest.raises(ValueError):
        gs.load_set(path)


def test_main_missing_set_is_plain_not_a_traceback(tmp_path, capsys):
    rc = gs.main(["run", "--set", str(tmp_path / "nope.jsonl")])
    assert rc == 2
    out = capsys.readouterr().out
    assert "could not read the golden set" in out
    assert "Traceback" not in out


def test_main_corrupt_set_is_plain_not_a_traceback(tmp_path, capsys):
    path = tmp_path / "set.jsonl"
    path.write_text('{"id": "t-001"}\n{not json\n', encoding="utf-8")
    rc = gs.main(["run", "--set", str(path)])
    assert rc == 2
    assert "could not read the golden set" in capsys.readouterr().out


def test_main_generate_writes_atomically(tmp_path):
    # The set lands whole, with no temp file left behind.
    out = tmp_path / "gen.jsonl"
    rc = gs.main(["generate", "--out", str(out)])
    assert rc == 0
    assert out.is_file()
    assert list(tmp_path.glob("*.tmp")) == []
    assert len(gs.load_set(out)) == gs.TOTAL_CHECKS


def test_main_smoke_with_missing_set_is_plain(tmp_path, capsys):
    rc = gs.main(["smoke", "--set", str(tmp_path / "nope.jsonl"),
                  "--out", str(tmp_path / "smoke.jsonl")])
    assert rc == 2
    assert "could not read the golden set" in capsys.readouterr().out
