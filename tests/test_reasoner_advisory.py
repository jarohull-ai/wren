from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.reasoner_advisory import run_advisory, validate_atom
from tools.reasoner_client import ReasonerClient
from tools import autonomous_loop


SNAPSHOT = """\
(fact :id "f-001" :subject "sensor-1" :relation "temperature" :object "high" :source "event-001")
(rule :id "r-001" :premises ((temperature "high")) :conclusion (fan "on"))
"""


def _plugin_path() -> Path:
    configured = os.environ.get("WREN_REASONER_PLUGIN")
    if configured:
        return Path(configured)
    return ROOT.parent / "lisp-reasoner" / "target" / "debug" / "reasoner_plugin"


def _write_snapshot(tmp_path: Path) -> Path:
    path = tmp_path / "self" / "reasoner" / "knowledge.snapshot"
    path.parent.mkdir(parents=True)
    path.write_text(SNAPSHOT, encoding="utf-8")
    return path


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def prove(self, atom):
        self.calls.append(atom)
        return self.response


def test_valid_atom_is_sent_to_reasoner():
    client = FakeClient({"status": "OK", "body": '(proof :conclusion (fan "on"))'})
    result = run_advisory('(fan "on")', client)

    assert result["status"] == "OK"
    assert client.calls == ['(fan "on")']
    assert "rekomendacja informacyjna" in result["message"]


def test_unknown_and_error_are_logged_as_no_recommendation():
    unknown = run_advisory(
        '(fan "off")', FakeClient({"status": "OK", "body": ":conclusion unknown"})
    )
    error = run_advisory(
        '(fan "off")', FakeClient({"status": "ERROR", "error": "plugin down"})
    )

    assert unknown == {
        "status": "UNKNOWN",
        "coverage": "unscoped",
        "message": "[reasoner] brak rekomendacji: unknown",
    }
    assert error["status"] == "ERROR"
    assert "brak rekomendacji" in error["message"]


def test_invalid_atom_is_rejected_before_client_call():
    client = FakeClient({"status": "OK", "body": "should not be used"})
    result = run_advisory('(fan "on"', client)

    assert validate_atom('(fan "on"')[0] is False
    assert result["status"] == "ERROR"
    assert "nieprawidłowy REASON" in result["message"]
    assert client.calls == []


def test_unknown_file_atom_reports_coverage():
    covered = run_advisory(
        '(file-exists "self/active_plan.md")',
        FakeClient({"status": "OK", "body": ":conclusion unknown"}),
    )
    outside = run_advisory(
        '(file-exists "workbench/wren_evo/tools/safe_patcher.py")',
        FakeClient({"status": "OK", "body": ":conclusion unknown"}),
    )

    assert covered["status"] == "UNKNOWN"
    assert covered["coverage"] == "covered"
    assert "brak dowodu w pokryciu" in covered["message"]
    assert outside["status"] == "UNKNOWN"
    assert outside["coverage"] == "out_of_coverage"
    assert "poza pokryciem" in outside["message"]


def test_dangerous_named_atom_is_data_only():
    for atom in ('(shell-command "rm -rf /")', '(delete-file "/tmp/x")'):
        client = FakeClient({"status": "OK", "body": ":conclusion unknown"})

        assert validate_atom(atom)[0] is True
        result = run_advisory(atom, client)

        assert result["status"] == "UNKNOWN"
        assert client.calls == [atom]
        assert "brak rekomendacji" in result["message"]


def test_nested_code_like_forms_are_rejected_before_reasoner():
    for atom in ('(with-temp-file "/tmp/x" (insert "y"))', '(eval (quote (fan "on")))'):
        client = FakeClient({"status": "OK", "body": "should not be used"})

        result = run_advisory(atom, client)

        assert result["status"] == "ERROR"
        assert client.calls == []


def test_autonomous_cycle_logs_advisory_without_blocking_action(tmp_path, monkeypatch):
    plan_path = tmp_path / "active_plan.md"
    plan_path.write_text("- [ ] Do one thing\n", encoding="utf-8")
    monkeypatch.setattr(autonomous_loop, "BASE", tmp_path)
    monkeypatch.setattr(autonomous_loop, "WORKBENCH_DIR", tmp_path / "workbench")
    monkeypatch.setattr(autonomous_loop, "PLAN_PATH", plan_path)
    monkeypatch.setattr(autonomous_loop, "SWITCHES_PATH", tmp_path / "switches.json")
    autonomous_loop.SWITCHES_PATH.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        autonomous_loop,
        "_call_planner_llm",
        lambda _prompt: (
            "PLAN:\n- [x] Do one thing\n"
            "REASON:\n(fan \"on\")\n"
            "ACTION:\nLEARN: one topic\n"
        ),
    )
    advisory_calls = []
    action_calls = []

    result = autonomous_loop.run_one_cycle(
        1,
        tmp_path,
        lambda task: action_calls.append(task) or {"reply": "done"},
        lambda topic: action_calls.append(topic) or {"reply": "learned"},
        advisory_fn=lambda atom: advisory_calls.append(atom) or {
            "message": "[reasoner] rekomendacja informacyjna: proof"
        },
    )

    assert result["ok"] is True
    assert advisory_calls == ['(fan "on")']
    assert action_calls == ["one topic"]


def test_review_mode_queues_covered_unknown_without_running_action(tmp_path, monkeypatch):
    plan_path = tmp_path / "active_plan.md"
    plan_path.write_text("- [ ] Do one thing\n", encoding="utf-8")
    monkeypatch.setattr(autonomous_loop, "BASE", tmp_path)
    monkeypatch.setattr(autonomous_loop, "WORKBENCH_DIR", tmp_path / "workbench")
    monkeypatch.setattr(autonomous_loop, "PLAN_PATH", plan_path)
    monkeypatch.setattr(autonomous_loop, "SWITCHES_PATH", tmp_path / "switches.json")
    autonomous_loop.SWITCHES_PATH.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        autonomous_loop,
        "_call_planner_llm",
        lambda _prompt: (
            "PLAN:\n- [x] Do one thing\n"
            "REASON:\n(file-exists \"self/active_plan.md\")\n"
            "ACTION:\nDO: test action\n"
        ),
    )
    actions = []
    result = autonomous_loop.run_one_cycle(
        2,
        tmp_path,
        lambda task: actions.append(task) or {"reply": "must not run"},
        lambda topic: actions.append(topic) or {"reply": "must not run"},
        advisory_fn=lambda atom: {
            "status": "UNKNOWN",
            "coverage": "covered",
            "message": "[reasoner] brak dowodu w pokryciu snapshotu",
        },
        review_required=True,
    )

    assert result["pending_review"] is True
    assert result["audit"] == "PENDING_REVIEW"
    assert actions == []
    assert "PENDING_REVIEW" in (tmp_path / "Wren-Knowledge" / "Autonomy-Journal.md").read_text()


def test_review_mode_allows_out_of_coverage_warning(tmp_path, monkeypatch):
    plan_path = tmp_path / "active_plan.md"
    plan_path.write_text("- [ ] Do one thing\n", encoding="utf-8")
    monkeypatch.setattr(autonomous_loop, "BASE", tmp_path)
    monkeypatch.setattr(autonomous_loop, "WORKBENCH_DIR", tmp_path / "workbench")
    monkeypatch.setattr(autonomous_loop, "PLAN_PATH", plan_path)
    monkeypatch.setattr(autonomous_loop, "SWITCHES_PATH", tmp_path / "switches.json")
    autonomous_loop.SWITCHES_PATH.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        autonomous_loop,
        "_call_planner_llm",
        lambda _prompt: (
            "PLAN:\n- [x] Do one thing\n"
            "REASON:\n(file-exists \"self/active_plan.md\")\n"
            "ACTION:\nDO: test action\n"
        ),
    )
    actions = []
    result = autonomous_loop.run_one_cycle(
        3,
        tmp_path,
        lambda task: actions.append(task) or {"reply": "done"},
        lambda topic: actions.append(topic) or {"reply": "done"},
        advisory_fn=lambda atom: {
            "status": "UNKNOWN",
            "coverage": "out_of_coverage",
            "message": "[reasoner] unknown: poza pokryciem snapshotu",
        },
        review_required=True,
    )

    assert result.get("pending_review") is not True
    assert actions == ["test action"]


def test_plan_only_records_thought_without_running_action(tmp_path, monkeypatch):
    plan_path = tmp_path / "active_plan.md"
    plan_path.write_text("- [ ] Think\n", encoding="utf-8")
    monkeypatch.setattr(autonomous_loop, "BASE", tmp_path)
    monkeypatch.setattr(autonomous_loop, "WORKBENCH_DIR", tmp_path / "workbench")
    monkeypatch.setattr(autonomous_loop, "PLAN_PATH", plan_path)
    monkeypatch.setattr(autonomous_loop, "SWITCHES_PATH", tmp_path / "switches.json")
    autonomous_loop.SWITCHES_PATH.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        autonomous_loop,
        "_call_planner_llm",
        lambda _prompt: (
            "PLAN:\n- [ ] Think\n"
            "REASON:\n(plan-ready \"true\")\n"
            "ACTION:\nDO: change files\n"
        ),
    )
    actions = []
    result = autonomous_loop.run_one_cycle(
        4,
        tmp_path,
        lambda task: actions.append(task) or {"reply": "must not run"},
        lambda topic: actions.append(topic) or {"reply": "must not run"},
        advisory_fn=lambda atom: {
            "status": "OK",
            "msg_id": "msg-test-ok",
            "message": "[reasoner] rekomendacja informacyjna: (proof :used-facts (\"f-1\") :used-rules (\"r-1\"))",
        },
        plan_only=True,
    )

    assert result["plan_only"] is True
    assert result["audit"] == "PLAN_ONLY"
    assert actions == []
    assert "ACTION:\nDO: change files" in result["summary"]
    journal = (tmp_path / "Wren-Knowledge" / "Autonomy-Journal.md").read_text()
    assert "[reasoner] MSG_ID=msg-test-ok STATUS=OK ATOM=(plan-ready \"true\")" in journal
    assert "PROOF: (proof :used-facts (\"f-1\") :used-rules (\"r-1\"))" in journal


def test_plan_only_journals_compact_unknown_advisory(tmp_path, monkeypatch):
    plan_path = tmp_path / "active_plan.md"
    plan_path.write_text("- [ ] Think\n", encoding="utf-8")
    monkeypatch.setattr(autonomous_loop, "BASE", tmp_path)
    monkeypatch.setattr(autonomous_loop, "WORKBENCH_DIR", tmp_path / "workbench")
    monkeypatch.setattr(autonomous_loop, "PLAN_PATH", plan_path)
    monkeypatch.setattr(autonomous_loop, "SWITCHES_PATH", tmp_path / "switches.json")
    autonomous_loop.SWITCHES_PATH.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        autonomous_loop,
        "_call_planner_llm",
        lambda _prompt: (
            "PLAN:\n- [ ] Think\n"
            "REASON:\n(file-exists \"synthetic.txt\")\n"
            "ACTION:\nDO: inspect one file\n"
        ),
    )

    result = autonomous_loop.run_one_cycle(
        5,
        tmp_path,
        lambda _task: {"reply": "must not run"},
        lambda _topic: {"reply": "must not run"},
        advisory_fn=lambda _atom: {
            "status": "UNKNOWN",
            "coverage": "out_of_coverage",
            "msg_id": "msg-test-unknown",
            "message": "[reasoner] unknown: poza pokryciem snapshotu",
        },
        plan_only=True,
    )

    assert result["plan_only"] is True
    journal = (tmp_path / "Wren-Knowledge" / "Autonomy-Journal.md").read_text()
    assert "[reasoner] MSG_ID=msg-test-unknown STATUS=UNKNOWN COVERAGE=out_of_coverage ATOM=(file-exists \"synthetic.txt\")" in journal


def test_review_journals_compact_error_advisory(tmp_path, monkeypatch):
    plan_path = tmp_path / "active_plan.md"
    plan_path.write_text("- [ ] Think\n", encoding="utf-8")
    monkeypatch.setattr(autonomous_loop, "BASE", tmp_path)
    monkeypatch.setattr(autonomous_loop, "WORKBENCH_DIR", tmp_path / "workbench")
    monkeypatch.setattr(autonomous_loop, "PLAN_PATH", plan_path)
    monkeypatch.setattr(autonomous_loop, "SWITCHES_PATH", tmp_path / "switches.json")
    autonomous_loop.SWITCHES_PATH.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        autonomous_loop,
        "_call_planner_llm",
        lambda _prompt: (
            "PLAN:\n- [ ] Think\n"
            "REASON:\n(plan-ready \"true\")\n"
            "ACTION:\nDO: inspect one file\n"
        ),
    )

    result = autonomous_loop.run_one_cycle(
        6,
        tmp_path,
        lambda _task: {"reply": "must not run"},
        lambda _topic: {"reply": "must not run"},
        advisory_fn=lambda _atom: {
            "status": "ERROR",
            "msg_id": "msg-test-error",
            "message": "[reasoner] brak rekomendacji: reasoner timeout",
        },
        review_required=True,
    )

    assert result["audit"] == "PENDING_REVIEW"
    journal = (tmp_path / "Wren-Knowledge" / "Autonomy-Journal.md").read_text()
    assert "[reasoner] MSG_ID=msg-test-error STATUS=ERROR ATOM=(plan-ready \"true\")" in journal
    assert "DETAIL=[reasoner] brak rekomendacji: reasoner timeout" in journal


def test_real_reasoner_advisory_is_observational_end_to_end(tmp_path, monkeypatch):
    plugin = _plugin_path()
    if not plugin.is_file():
        import pytest

        pytest.skip("reasoner_plugin is not built")
    snapshot = _write_snapshot(tmp_path)
    client = ReasonerClient(plugin=plugin, snapshot=snapshot)
    plan_path = tmp_path / "active_plan.md"
    plan_path.write_text("- [ ] Do one thing\n", encoding="utf-8")
    monkeypatch.setattr(autonomous_loop, "BASE", tmp_path)
    monkeypatch.setattr(autonomous_loop, "WORKBENCH_DIR", tmp_path / "workbench")
    monkeypatch.setattr(autonomous_loop, "PLAN_PATH", plan_path)
    monkeypatch.setattr(autonomous_loop, "SWITCHES_PATH", tmp_path / "switches.json")
    autonomous_loop.SWITCHES_PATH.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        autonomous_loop,
        "_call_planner_llm",
        lambda _prompt: (
            "PLAN:\n- [x] Do one thing\n"
            "REASON:\n(fan \"on\")\n"
            "ACTION:\nLEARN: one topic\n"
        ),
    )
    logs = []
    actions = []
    result = autonomous_loop.run_one_cycle(
        1,
        tmp_path,
        lambda task: actions.append(task) or {"reply": "done"},
        lambda topic: actions.append(topic) or {"reply": "learned"},
        advisory_fn=lambda atom: run_advisory(atom, client),
        log_fn=logs.append,
    )

    assert result["ok"] is True
    assert actions == ["one topic"]
    assert any("rekomendacja informacyjna" in line for line in logs)

    unknown = run_advisory('(fan "off")', client)
    error = run_advisory(
        '(fan "on")',
        ReasonerClient(plugin=plugin, snapshot=tmp_path / "missing.snapshot"),
    )
    assert unknown["status"] == "UNKNOWN"
    assert error["status"] == "ERROR"
    assert "brak rekomendacji" in error["message"]
