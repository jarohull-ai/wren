from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.reasoner_advisory import run_advisory, validate_atom
from tools import autonomous_loop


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
