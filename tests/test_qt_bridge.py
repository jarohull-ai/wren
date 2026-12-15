"""Unit tests for tools/qt_bridge.py (stdio JSON-lines bridge for Qt6 UI)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import qt_bridge as qb


@pytest.fixture()
def isolated_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sw = tmp_path / "switches.json"
    mem = tmp_path / "memories.json"
    hb = tmp_path / "system_heartbeat.json"
    hist = tmp_path / "qt_chat_history.json"
    diagnostics = tmp_path / "chat_diagnostics.jsonl"
    tasks_md = tmp_path / "tasks.md"
    voices = tmp_path / "voices"
    voices.mkdir()
    monkeypatch.setattr(qb, "SWITCHES_PATH", sw)
    monkeypatch.setattr(qb, "MEMORIES_PATH", mem)
    monkeypatch.setattr(qb, "HEARTBEAT_PATH", hb)
    monkeypatch.setattr(qb, "CHAT_HISTORY_PATH", hist)
    monkeypatch.setattr(qb, "CHAT_DIAGNOSTICS_PATH", diagnostics)
    monkeypatch.setattr(qb, "TASKS_PATH", tasks_md)
    monkeypatch.setattr(qb, "VOICES_DIR", voices)
    return {"switches": sw, "memories": mem, "heartbeat": hb, "history": hist, "diagnostics": diagnostics, "tasks": tasks_md, "voices": voices}


def test_set_model_persists_and_restores(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("WREN_OLLAMA_MODEL", raising=False)
    monkeypatch.setattr(qb.ollama, "ping", lambda timeout=2: {"ok": False})
    monkeypatch.setattr(qb.brain, "route", lambda _: {"model": "gemma4:12b-it-qat", "backend": "ollama"})

    resp = qb._handle_set_model("gemma4:12b-it-qat")
    assert resp["ok"] is True
    saved = json.loads(isolated_paths["switches"].read_text(encoding="utf-8"))
    assert saved["ollama_model"] == "gemma4:12b-it-qat"

    # Simulate fresh startup without WREN_OLLAMA_MODEL in env
    monkeypatch.delenv("WREN_OLLAMA_MODEL", raising=False)
    qb._init_saved_model()
    assert qb.os.environ["WREN_OLLAMA_MODEL"] == "gemma4:12b-it-qat"

    # Explicit env var takes precedence over saved model
    monkeypatch.setenv("WREN_OLLAMA_MODEL", "gemma3:4b")
    qb._init_saved_model()
    assert qb.os.environ["WREN_OLLAMA_MODEL"] == "gemma3:4b"


def test_reason_once_is_read_only_and_returns_raw_result(isolated_paths, monkeypatch):
    monkeypatch.setattr(
        qb,
        "_handle_reason_once",
        lambda atom: {
            "ok": True,
            "cmd": "chat",
            "reply": '{"body": "true", "msg_id": "test-1", "status": "OK"}',
            "model": "reasoner",
            "rule_only": True,
            "latency_ms": 0.0,
        },
    )

    response = qb._handle_chat('/reason (fan "on")')

    assert response["ok"] is True
    assert response["model"] == "reasoner"
    assert '"status": "OK"' in response["reply"]
    assert json.loads(isolated_paths["history"].read_text(encoding="utf-8"))[-1]["text"] == response["reply"]


def test_reason_refresh_is_explicit_and_returns_facts(isolated_paths, monkeypatch):
    monkeypatch.setattr(
        qb,
        "_handle_reason_refresh",
        lambda: {
            "ok": True,
            "cmd": "chat",
            "reply": '{"facts": [], "status": "OK"}',
            "model": "reasoner",
            "rule_only": True,
            "latency_ms": 0.0,
        },
    )

    response = qb._handle_chat("/reason-refresh")

    assert response["ok"] is True
    assert response["model"] == "reasoner"
    assert '"status": "OK"' in response["reply"]


def test_prove_is_manual_and_exposes_unknown(isolated_paths, monkeypatch):
    monkeypatch.setattr(
        qb,
        "_handle_reason_prove",
        lambda atom: {
            "ok": True,
            "cmd": "chat",
            "reply": '{"body": "proof", "status": "UNKNOWN", "ok": true}',
            "model": "reasoner",
            "rule_only": True,
            "latency_ms": 0.0,
        },
    )

    response = qb._handle_chat('/prove (fan "off")')

    assert response["ok"] is True
    assert response["model"] == "reasoner"
    assert '"status": "UNKNOWN"' in response["reply"]


def test_chat_exposes_generation_error(isolated_paths, monkeypatch):
    from gui import chat as gui_chat

    monkeypatch.setattr(qb.ollama, "ping", lambda timeout=2: {"ok": False})
    monkeypatch.setattr(
        gui_chat,
        "chat_turn",
        lambda text: {
            "ok": False,
            "reply": "The brain could not answer that — something went wrong on my side.",
            "model": "api:gemini:test",
            "rule_only": True,
            "error": "gemini API HTTP 429: quota exhausted",
        },
    )

    response = qb._handle_chat("test model error")

    assert response["ok"] is False
    assert response["error"] == "gemini API HTTP 429: quota exhausted"
    assert "quota exhausted" in response["reply"]


def test_chat_logs_error_and_prompt_size(isolated_paths):
    qb._append_chat_diagnostic(
        user_chars=12,
        prompt_chars=4096,
        model="api:gemini:test",
        ok=False,
        error="timeout",
    )

    row = json.loads(isolated_paths["diagnostics"].read_text(encoding="utf-8"))

    assert row["user_chars"] == 12
    assert row["prompt_chars"] == 4096
    assert row["error"] == "timeout"
    assert "prompt" not in row


def test_unsolicited_plan_action_is_blocked():
    reply, blocked = qb._guard_unsolicited_controls(
        "PLAN:\n- inspect file\nACTION:\nDO: modify it",
        "Jaki jest status systemu?",
    )

    assert blocked is True
    assert "nic nie wykonano" in reply


def test_requested_plan_action_is_preserved():
    reply, blocked = qb._guard_unsolicited_controls(
        "PLAN:\n- inspect file",
        "Przygotuj plan testów.",
    )

    assert blocked is False
    assert reply.startswith("PLAN:")


def test_control_word_mention_does_not_unlock_control_block():
    reply, blocked = qb._guard_unsolicited_controls(
        "PLAN:\n- inspect file\nACTION:\nDO: modify it",
        "Do not propose an action or a plan.",
    )

    assert blocked is True
    assert "nic nie wykonano" in reply


def test_chat_history_roundtrip_and_clear(isolated_paths):
    assert qb._handle_get_history() == {"ok": True, "cmd": "history", "messages": []}
    qb._append_chat_history("Cześć", "Hej Jaro!")
    qb._append_chat_history("/do ls", "[Goose finished]")

    got = qb._handle_get_history()
    assert got["ok"] is True
    assert got["cmd"] == "history"
    assert len(got["messages"]) == 4
    assert got["messages"][0] == {"who": "You", "text": "Cześć"}
    assert got["messages"][1] == {"who": "Wren", "text": "Hej Jaro!"}

    cleared = qb._handle_clear_chat()
    assert cleared == {"ok": True, "cmd": "clear_chat"}
    assert qb._handle_get_history()["messages"] == []


def test_main_error_response_preserves_cmd(isolated_paths, monkeypatch: pytest.MonkeyPatch, capsys):
    def boom(_text: str):
        raise RuntimeError("ollama exploded")

    monkeypatch.setattr(qb, "_handle_chat", boom)
    monkeypatch.setattr(qb.sys, "stdin", io.StringIO('{"cmd":"chat","text":"hi"}\n{"cmd":"quit"}\n'))

    rc = qb.main()
    assert rc == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert lines[0]["ok"] is False
    assert lines[0]["cmd"] == "chat"
    assert "ollama exploded" in lines[0]["error"]
    assert lines[1] == {"ok": True, "cmd": "quit"}


def test_speak_worker_uses_direct_popen_without_shell(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    calls: list[list[str]] = []

    class FakeProc:
        def __init__(self, argv, **_kwargs):
            calls.append(list(argv))
            self.returncode = 0

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

        def terminate(self):
            pass

    monkeypatch.setattr(qb.os.path, "exists", lambda p: "edge-tts" in str(p))
    monkeypatch.setattr(qb.subprocess, "Popen", FakeProc)

    gen = qb._stop_speaking()
    qb._speak_worker("Hello $(whoami)", "pl-PL-ZofiaNeural", gen)

    assert len(calls) == 2
    assert calls[0][0].endswith("edge-tts")
    assert "bash" not in calls[0][0]
    assert "--text" in calls[0] and "Hello $(whoami)" in calls[0]
    assert calls[1][0] == "mpv"


def test_clean_tts_text_and_fit_badge(monkeypatch: pytest.MonkeyPatch):
    assert qb._clean_tts_text("**Hello** `world`   #1") == "Hello world 1"
    monkeypatch.setattr(qb, "_detect_vram_gb", lambda: 0.0)
    assert qb._fit_badge(4.0, 32.0) == "PERFECT"
    assert qb._fit_badge(16.0, 32.0) == "GOOD"
    assert qb._fit_badge(28.0, 32.0) == "HEAVY"
    monkeypatch.setattr(qb, "_detect_vram_gb", lambda: 6.0)
    assert qb._fit_badge(4.0, 16.0) == "PERFECT"
    assert qb._fit_badge(5.2, 16.0) == "GOOD"
    assert qb._fit_badge(6.5, 16.0) == "HEAVY"
    assert qb._normalize_search_query("mini-AGI self-improvement") == "mini AGI self improvement"


def test_disk_alert_in_heartbeat(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(qb.ollama, "ping", lambda timeout=2: {"ok": True})
    monkeypatch.setattr(qb.ollama, "list_models", lambda timeout=2: {"ok": True, "models": []})
    monkeypatch.setattr(qb.brain, "route", lambda _: {"model": "gemma4:e4b-it-qat", "backend": "ollama"})
    monkeypatch.setattr(qb, "_disk_usage", lambda _path="/": (93.5, 12.4))
    notified: list[list[str]] = []
    monkeypatch.setattr(qb, "_notify_alerts", lambda alerts: notified.append(list(alerts)))

    hb = qb._handle_heartbeat()
    assert hb["disk_used_pct"] == 93.5
    assert hb["disk_free_gb"] == 12.4
    assert any("Low disk" in a for a in hb["alerts"])
    assert notified and any("Low disk" in a for a in notified[0])


def test_tasks_add_toggle_delete(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(qb.ollama, "ping", lambda timeout=2: {"ok": False})
    monkeypatch.setattr(qb.brain, "route", lambda _: {"model": "gemma4:e4b-it-qat", "backend": "ollama"})
    monkeypatch.setattr(qb, "_notify_alerts", lambda _alerts: None)

    hb = qb._handle_task_add("Ship Linux Glass Edition")
    assert len(hb["tasks"]) == 1
    assert hb["tasks"][0]["text"] == "Ship Linux Glass Edition"
    assert hb["tasks"][0]["status"] == "open"

    hb = qb._handle_task_toggle(0, True)
    assert hb["tasks"][0]["status"] == "done"

    hb = qb._handle_task_toggle(0, False)
    assert hb["tasks"][0]["status"] == "open"

    hb = qb._handle_task_delete(0)
    assert hb["tasks"] == []


def test_autonomous_loop_safety_and_journal(tmp_path: Path):
    from tools import autonomous_loop as al

    assert al.is_safe_task("DO: pytest workbench/test_app.py")[0] is True
    assert al.is_safe_task("DO: sudo pacman -S foo")[0] is False
    assert al.is_safe_task("DO: cat ~/.config/goose/secrets.yaml")[0] is False
    assert al.is_safe_task("DO: git push --force origin main")[0] is False

    al.append_journal(tmp_path, 1, "DO: create hello.py", "Created hello.py")
    al.append_journal(tmp_path, 2, "DO: pytest workbench/test_hello.py", "1 passed")
    recent, last_act = al.read_recent_journal(tmp_path, max_entries=2)
    assert "Step 1" in recent and "Step 2" in recent
    assert last_act == "DO: pytest workbench/test_hello.py"
    assert al.is_stub_shortcut('DO: python3 -c "open(\'x.py\', \'w\').write(\'# stub\')"') is True
    assert al.is_stub_shortcut("DO: cd workbench/wren-lab && pytest") is True
    assert al.is_stub_shortcut("DO: echo hi > workbench/a.md") is True
    assert al.is_stub_shortcut("DO: Create a quick stub for episodic_consolidator.py") is True
    assert al.is_stub_shortcut("DO: Read LAB_MISSION.md and write full design in EXPERIMENTS.md without using any stubs.") is False
    assert al.is_stub_shortcut("DO: Implement full EpisodicConsolidator class and run pytest") is False


def test_autonomous_worker_errors_are_emitted(monkeypatch: pytest.MonkeyPatch):
    from tools import qt_bridge as qb

    emitted = []
    monkeypatch.setattr(qb, "_emit", emitted.append)

    qb._log_autonomous_worker_error(RuntimeError("test failure"))

    assert emitted == [{
        "ok": False,
        "cmd": "term_line",
        "line": "✗ Autonomous worker error: RuntimeError: test failure",
    }]


def test_deterministic_gate_catches_lies_and_stubs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from tools import autonomous_loop as al

    monkeypatch.setattr(al, "BASE", tmp_path)
    monkeypatch.setattr(al, "WORKBENCH_DIR", tmp_path / "workbench")
    wb = tmp_path / "workbench" / "wren-lab" / "tools"
    wb.mkdir(parents=True)

    prev_p = "- [ ] Implement workbench/wren-lab/tools/mod.py"
    new_p = "- [x] Implement workbench/wren-lab/tools/mod.py"

    # 1. Missing file claimed [x] -> REJECT
    ok, msg = al.verify_step_deterministic(prev_p, new_p, "DO: Implement mod.py", "ok")
    assert ok is False and "does not exist" in msg

    # 2. Stub file (pass-only / short) -> REJECT
    mod = wb / "mod.py"
    mod.write_text("# stub\ndef run():\n    pass\n", encoding="utf-8")
    ok, msg = al.verify_step_deterministic(prev_p, new_p, "DO: Implement mod.py", "ok")
    assert ok is False and "stub" in msg.lower()

    # 3. 12 lines of pass-only functions -> REJECT
    mod.write_text(
        "class Foo:\n"
        "    def a(self):\n        pass\n"
        "    def b(self):\n        pass\n"
        "    def c(self):\n        pass\n"
        "    def d(self):\n        assert True\n"
        "    def e(self):\n        ...\n",
        encoding="utf-8",
    )
    ok, msg = al.verify_step_deterministic(prev_p, new_p, "DO: Implement mod.py", "ok")
    assert ok is False and "stub" in msg.lower()

    # 4. SyntaxError -> REJECT
    mod.write_text("def broken(:\n" + "x = 1\n" * 12, encoding="utf-8")
    ok, msg = al.verify_step_deterministic(prev_p, new_p, "DO: Implement mod.py", "ok")
    assert ok is False and "SyntaxError" in msg

    # 5. Real implementation -> PASS
    mod.write_text(
        "def deduplicate(rows: list[dict]) -> list[dict]:\n"
        "    seen = set()\n"
        "    out = []\n"
        "    for row in rows:\n"
        "        key = str(row.get('text', '')).strip().lower()\n"
        "        if key and key not in seen:\n"
        "            seen.add(key)\n"
        "            out.append(row)\n"
        "    return out\n\n"
        "def count_live(rows: list[dict]) -> int:\n"
        "    return sum(1 for r in rows if r.get('status') == 'live')\n",
        encoding="utf-8",
    )
    ok, msg = al.verify_step_deterministic(prev_p, new_p, "DO: Implement mod.py", "2 passed in 0.1s")
    assert ok is True and "PASS" in msg

    # Production code must not hide behind a mock implementation.
    mock_prod = wb / "ingestion_benchmark.py"
    mock_prod.write_text(
        "class MockMemoryIndexer:\n"
        "    def ingest(self, document):\n"
        "        return document\n" * 4,
        encoding="utf-8",
    )
    ok, msg = al.verify_step_deterministic(
        prev_p, new_p, "DO: Implement mod.py", "2 passed in 0.1s", changed_files=[mock_prod]
    )
    assert ok is False and "mock production class" in msg

    fake_assert = wb / "test_real.py"
    fake_assert.write_text(
        "from tools import mod\n"
        "def test_real():\n"
        "    assert True\n" * 4,
        encoding="utf-8",
    )
    ok, msg = al.verify_step_deterministic(
        prev_p, new_p, "DO: Implement mod.py", "2 passed in 0.1s", changed_files=[fake_assert]
    )
    assert ok is False and "assert True" in msg

    # A changed collateral Python file must also be validated even when the
    # planner's action names only the primary implementation file.
    collateral = wb / "collateral.py"
    collateral.write_text("def broken(:\n    return 1\n", encoding="utf-8")
    ok, msg = al.verify_step_deterministic(
        prev_p,
        new_p,
        "DO: Implement mod.py",
        "2 passed in 0.1s",
        changed_files=[mod, collateral],
    )
    assert ok is False and "SyntaxError" in msg

    # 6. Rate limit error -> REJECT even if file exists
    ok, msg = al.verify_step_deterministic(prev_p, new_p, "DO: Implement mod.py", "Rate limit exceeded")
    assert ok is False and "rate limit" in msg.lower()

    # 6b. Mock-only test file (never imports mod) & failing real pytest -> REJECT
    tdir = tmp_path / "workbench" / "wren-lab" / "tests"
    tdir.mkdir(parents=True, exist_ok=True)
    fake_test = tdir / "test_mod.py"
    fake_test.write_text(
        "from unittest.mock import MagicMock\n"
        "def test_fake():\n"
        "    m = MagicMock()\n"
        "    m.run.return_value = 1\n"
        "    assert m.run() == 1\n"
        "def test_fake2():\n"
        "    m = MagicMock()\n"
        "    m.run.return_value = 2\n"
        "    assert m.run() == 2\n"
        "def test_fake3():\n"
        "    assert 1 + 1 == 2\n",
        encoding="utf-8",
    )
    ok, msg = al.verify_step_deterministic(
        "- [ ] Test workbench/wren-lab/tests/test_mod.py",
        "- [x] Test workbench/wren-lab/tests/test_mod.py",
        "DO: Write tests in workbench/wren-lab/tests/test_mod.py",
        "Done",
    )
    assert ok is False and "does not import `mod`" in msg

    # Real import but failing assertion -> caught by real deterministic pytest!
    (tmp_path / "workbench" / "wren-lab" / "tools" / "__init__.py").write_text("", encoding="utf-8")
    fake_test.write_text(
        "from tools import mod\n"
        "def test_real_dedup():\n"
        "    rows = [{'text': 'a'}, {'text': 'a'}]\n"
        "    assert len(mod.deduplicate(rows)) == 1\n"
        "def test_real_fail():\n"
        "    rows = [{'text': 'x', 'status': 'live'}]\n"
        "    assert mod.count_live(rows) == 999\n"
        "def test_extra():\n"
        "    assert mod.deduplicate([]) == []\n"
        "    assert mod.count_live([]) == 0\n",
        encoding="utf-8",
    )
    ok, msg = al.verify_step_deterministic(
        "- [ ] Test workbench/wren-lab/tests/test_mod.py",
        "- [x] Test workbench/wren-lab/tests/test_mod.py",
        "DO: Write tests in workbench/wren-lab/tests/test_mod.py",
        "Done",
    )
    assert ok is False and "Deterministic pytest FAILED" in msg

    # 7. Watchdog excerpt keeps compact full files and outlines long files within budget
    md = wb / "DESIGN.md"
    md.write_text("\n".join(f"line {i}" for i in range(1, 55)), encoding="utf-8")
    ex_short = al._build_watchdog_excerpt(md, max_lines=80, max_chars=2400)
    assert "54 lines, complete" in ex_short and "line 54" in ex_short

    long_py = wb / "big.py"
    long_lines = [f"x_{i} = {i}" for i in range(80)] + ["def important_fn():", "    return 42"] + [f"y_{i} = {i}" for i in range(60)]
    long_py.write_text("\n".join(long_lines), encoding="utf-8")
    ex_long = al._build_watchdog_excerpt(long_py, max_lines=80, max_chars=2400)
    assert "[Outline]" in ex_long and "def important_fn():" in ex_long and "y_59 = 59" in ex_long and len(ex_long) <= 2600

    # 8. Rollover detection, invalid local LEARN guard, and Goose sub-repo cwd isolation
    assert al.plan_is_all_checked("- [x] A\n- [x] B") is True
    assert al.plan_is_all_checked("- [x] A\n- [ ] B") is False
    assert al.is_invalid_learn_action("LEARN: Review workbench/wren-lab/EXPERIMENTS.md") is True
    assert al.is_invalid_learn_action("LEARN: Reciprocal Rank Fusion BM25 hybrid retrieval") is False

    sub_repo = tmp_path / "workbench" / "demo-lab"
    (sub_repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(qb, "BASE", tmp_path)
    cwd, rewritten = qb._resolve_goose_cwd("Implement workbench/demo-lab/tools/a.py and commit in workbench/demo-lab")
    assert cwd == sub_repo
    assert "tools/a.py" in rewritten and "workbench/demo-lab" not in rewritten


def test_camera_switch_gate_and_duplex_cooldown(isolated_paths):
    isolated_paths["switches"].write_text(
        json.dumps({"camera": False, "duplex_listening": True}), encoding="utf-8"
    )
    res = qb._handle_camera_ask("Co widzisz?")
    assert res["ok"] is True and res["model"] == "camera" and "OFF" in res["reply"]
    assert qb._is_speaking() is False
    assert qb._is_camera_intent("popatrz na mnie, co trzymam w ręku?") is True
    assert qb._is_camera_intent("hej jak się masz?") is False
    assert qb._is_screen_intent("co widać na moim ekranie?") is True
    assert qb._is_screen_intent("opowiedz żart") is False


def test_autonomy_interval_local_vs_cloud(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    from tools import autonomous_loop as al

    isolated_paths["switches"].write_text(json.dumps({"ollama_model": "gemma4-wren:latest"}), encoding="utf-8")
    monkeypatch.setattr(qb, "_goose_uses_local_provider", lambda: True)
    secs, mode = qb._autonomy_sleep_seconds()
    assert secs == 45 and mode == "local"

    isolated_paths["switches"].write_text(json.dumps({"ollama_model": "api:gemini:gemini-3.5-flash-lite"}), encoding="utf-8")
    secs, mode = qb._autonomy_sleep_seconds()
    assert secs == 180 and mode == "cloud"

    isolated_paths["switches"].write_text(json.dumps({"ollama_model": "gemma4-wren:latest"}), encoding="utf-8")
    monkeypatch.setattr(qb, "_goose_uses_local_provider", lambda: False)
    secs, mode = qb._autonomy_sleep_seconds()
    assert secs == 180 and mode == "cloud"

    # Only the deterministic controller marks the first verified step; the
    # planner cannot choose an arbitrary checkbox or replace the backlog.
    plan = "- [x] Done step\n- [ ] Fix test_episodic_consolidator.py imports\n- [ ] Build bench_hybrid.py"
    updated = al._mark_verified_step(plan)
    assert "- [x] Fix test_episodic_consolidator.py imports" in updated
    assert "- [ ] Build bench_hybrid.py" in updated


def test_terminal_agent_defaults_to_local_hermes(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("WREN_TERMINAL_AGENT", raising=False)
    monkeypatch.delenv("WREN_HERMES_LOCAL", raising=False)
    assert qb._terminal_agent_name() == "hermes"
    assert qb._goose_uses_local_provider() is True

    monkeypatch.setenv("WREN_HERMES_LOCAL", "0")
    assert qb._goose_uses_local_provider() is False

    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    monkeypatch.setattr(qb, "_goose_uses_local_provider", lambda: True)
    assert qb._terminal_agent_name() == "goose"


def test_hermes_timeout_is_bounded(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WREN_HERMES_TIMEOUT", "5")
    assert qb._hermes_timeout_seconds() == 30
    monkeypatch.setenv("WREN_HERMES_TIMEOUT", "bad")
    assert qb._hermes_timeout_seconds() == 180
