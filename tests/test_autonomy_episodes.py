import json

from tools import autonomous_loop as al


def test_workbench_repo_root_scopes_gate_to_touched_subrepo(tmp_path, monkeypatch):
    repo = tmp_path / "workbench" / "hermes-qa"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(al, "WORKBENCH_DIR", tmp_path / "workbench")
    target = repo / "calculator.py"
    target.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    unrelated = tmp_path / "workbench" / "other-lab" / "test_bad.py"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("assert True\n", encoding="utf-8")
    assert al._workbench_repo_root(target) == repo
    assert al._workbench_repo_root(unrelated) is None


def test_checked_step_without_artifact_is_refused():
    ok, msg = al.verify_step_deterministic(
        "- [ ] write the thing",
        "- [x] write the thing",
        "DO: write the thing",
        "done",
    )
    assert not ok
    assert "no verifiable artifact" in msg


def test_unchanged_plan_without_artifact_is_rejected_as_noop():
    ok, msg = al.verify_step_deterministic(
        "- [ ] write the thing",
        "- [ ] write the thing",
        "DO: write the thing",
        "done",
    )
    assert not ok
    assert "no-op" in msg


def test_expired_pause_is_cleared_on_next_outcome(tmp_path, monkeypatch):
    health_path = tmp_path / "autonomy_health.json"
    monkeypatch.setattr(al, "HEALTH_PATH", health_path)
    health_path.write_text(json.dumps(
        {"consecutive_failures": 0, "pause_level": 1, "paused_until": 1.0}), encoding="utf-8")
    al.record_cycle_outcome("DO: something completely new", False, "REJECT")
    state = json.loads(health_path.read_text(encoding="utf-8"))
    assert state["paused_until"] == 0
    assert state["consecutive_failures"] == 1


def test_similar_failure_matches_by_target_path(tmp_path, monkeypatch):
    health_path = tmp_path / "autonomy_health.json"
    monkeypatch.setattr(al, "HEALTH_PATH", health_path)
    old = ("DO: Run pytest specifically on `workbench/wren-lab/tests/` to verify all "
           "local unit tests for the memory-indexer and wren-lab components pass cleanly")
    health_path.write_text(json.dumps({
        "consecutive_failures": 2, "paused_until": 0,
        "failed": [{"action": old, "tokens": sorted(al._action_tokens(old)),
                    "failures": 2, "last_ts": 1.0}]}), encoding="utf-8")
    new = ("DO: Run pytest on `workbench/wren-lab/tests/` with detailed verbosity "
           "to verify all local tests pass cleanly inside the sandbox")
    reason = al._skip_reason(new)
    assert "duplicate" in reason


def _health(tmp_path, monkeypatch, initial=None):
    health_path = tmp_path / "autonomy_health.json"
    monkeypatch.setattr(al, "HEALTH_PATH", health_path)
    health_path.write_text(json.dumps(initial or {}), encoding="utf-8")
    return health_path


def test_quota_defer_sets_pending_and_wait(tmp_path, monkeypatch):
    _health(tmp_path, monkeypatch)
    assert al.defer_task_for_retry("DO: build the thing", delay=600) is True
    assert al.retry_wait_remaining() > 0
    assert al._due_pending_action("DO: something else") == ""  # not due yet
    state = json.loads((tmp_path / "autonomy_health.json").read_text(encoding="utf-8"))
    assert state["pending_retry_action"] == "DO: build the thing"
    assert state["quota_streak"] == 1


def test_due_pending_action_only_when_due_and_different(tmp_path, monkeypatch):
    _health(tmp_path, monkeypatch, {
        "pending_retry_action": "DO: retry me", "pending_retry_after": 0})
    assert al._due_pending_action("DO: brand new task") == "DO: retry me"
    assert al._due_pending_action("DO: retry me") == ""


def test_quota_defer_exhausts_after_max(tmp_path, monkeypatch):
    hp = _health(tmp_path, monkeypatch)
    assert al.defer_task_for_retry("DO: x", delay=60) is True
    assert al.defer_task_for_retry("DO: x", delay=60) is True
    assert al.defer_task_for_retry("DO: x", delay=60) is False  # exhausted
    state = json.loads(hp.read_text(encoding="utf-8"))
    assert "pending_retry_action" not in state
    assert state["quota_streak"] == 0


def test_run_one_cycle_quota_defers_without_failure_bookkeeping(tmp_path, monkeypatch):
    from tools import lessons_memory as lm
    hp = _health(tmp_path, monkeypatch, {"consecutive_failures": 1})
    episodes, lessons = [], []
    monkeypatch.setattr(al, "record_episode",
                        lambda *a, **k: episodes.append(a))
    monkeypatch.setattr(lm, "record_from_outcome", lambda *a, **k: lessons.append((a, k)))
    monkeypatch.setattr(al, "_run_one_cycle_inner", lambda *a, **k: {
        "ok": False, "action": "DO: write the thing",
        "audit": "RATE_LIMITED — wykonawca zatrzymany limitem zapytań; zadanie odłożone do ponowienia po cooldownzie",
        "summary": "Limit zapytań do modelu wykonawcy przekroczony",
        "rate_limited": True})
    res = al.run_one_cycle(1, tmp_path, lambda t: {"reply": ""}, lambda t: {"reply": ""})
    assert res["rate_limited"] is True
    assert len(episodes) == 1  # episode still recorded, honestly
    assert lessons == []       # but no failure lesson for a task that never ran
    state = json.loads(hp.read_text(encoding="utf-8"))
    assert state["pending_retry_action"] == "DO: write the thing"
    assert state["consecutive_failures"] == 1  # breaker untouched
    assert not state.get("failed")           # dedup untouched


def test_run_one_cycle_quota_exhausted_records_one_failure(tmp_path, monkeypatch):
    from tools import lessons_memory as lm
    hp = _health(tmp_path, monkeypatch, {"quota_streak": 2})
    lessons = []
    monkeypatch.setattr(al, "record_episode", lambda *a, **k: None)
    monkeypatch.setattr(lm, "record_from_outcome", lambda *a, **k: lessons.append((a, k)))
    monkeypatch.setattr(al, "_run_one_cycle_inner", lambda *a, **k: {
        "ok": False, "action": "DO: write the thing",
        "audit": "RATE_LIMITED — x", "summary": "Limit zapytań", "rate_limited": True})
    al.run_one_cycle(1, tmp_path, lambda t: {"reply": ""}, lambda t: {"reply": ""})
    assert len(lessons) == 1 and lessons[0][0][1] is False  # one real failure, once
    state = json.loads(hp.read_text(encoding="utf-8"))
    assert "pending_retry_action" not in state


def test_record_episode_appends_json_lines(tmp_path):
    target = tmp_path / "episodes.jsonl"
    al.record_episode(1, "DO: a", True, "Deterministic PASS", "ok", path=target)
    al.record_episode(2, "DO: b", False, "REJECT — gate", "bad", path=target)
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert [r["step"] for r in rows] == [1, 2]
    assert rows[0]["ok"] is True
    assert rows[1]["ok"] is False
    assert rows[1]["audit"] == "REJECT — gate"


def test_record_episode_truncates_long_fields(tmp_path):
    target = tmp_path / "episodes.jsonl"
    al.record_episode(3, "x" * 1000, True, "", "y" * 1000, path=target)
    row = json.loads(target.read_text(encoding="utf-8").splitlines()[0])
    assert len(row["action"]) == 300
    assert len(row["summary"]) == 300
