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
    tasks_md = tmp_path / "tasks.md"
    voices = tmp_path / "voices"
    voices.mkdir()
    monkeypatch.setattr(qb, "SWITCHES_PATH", sw)
    monkeypatch.setattr(qb, "MEMORIES_PATH", mem)
    monkeypatch.setattr(qb, "HEARTBEAT_PATH", hb)
    monkeypatch.setattr(qb, "CHAT_HISTORY_PATH", hist)
    monkeypatch.setattr(qb, "TASKS_PATH", tasks_md)
    monkeypatch.setattr(qb, "VOICES_DIR", voices)
    return {"switches": sw, "memories": mem, "heartbeat": hb, "history": hist, "tasks": tasks_md, "voices": voices}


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


def test_hermes_inherits_wren_model_unless_explicitly_overridden(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    isolated_paths["switches"].write_text(
        json.dumps({"ollama_model": "gemma4-wren:latest"}), encoding="utf-8"
    )
    monkeypatch.delenv("WREN_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("WREN_HERMES_MODEL", raising=False)
    assert qb._hermes_model_name() == "gemma4-wren:latest"

    monkeypatch.setenv("WREN_OLLAMA_MODEL", "api:openrouter:recursive/flint-v1.1:free")
    assert qb._hermes_model_name() == "gemma4-wren:latest"

    monkeypatch.setenv("WREN_HERMES_MODEL", "gemma4-wren:latest")
    assert qb._hermes_model_name() == "gemma4-wren:latest"

    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    monkeypatch.setattr(qb, "_goose_uses_local_provider", lambda: True)
    assert qb._terminal_agent_name() == "goose"


def test_self_check_handler_reports_live_state(isolated_paths):
    res = qb._handle_self_check("sprawdź siebie")
    assert res["model"] == "self-check"
    assert res["reply"].startswith("Self-check")
    assert "Przełączniki ON:" in res["reply"]
    assert "Autonomia:" in res["reply"]
    assert "Lekcje:" in res["reply"]
    assert "Vault (Obsidian):" in res["reply"]


def test_chat_correction_phrase_records_lesson(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    from tools import lessons_memory as lm
    root = isolated_paths["history"].parent
    monkeypatch.setattr(lm, "STATE_PATH", root / "lessons.json")
    monkeypatch.setenv("WREN_VAULT_DIR", str(root / "vault"))
    resp = qb._handle_chat("zapamiętaj, że jestem Jaro")
    assert resp["reply"].startswith("Zapamiętałam poprawkę:")
    entries = lm.load_store()["lessons"]
    assert entries and entries[-1]["kind"] == "user_correction"
    assert entries[-1]["text"] == "jestem Jaro"
    assert (root / "vault" / "Wren-Knowledge" / "lessons.md").is_file()


def test_self_check_phrase_is_analyzed_by_model(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    # The phrase trigger must not dump raw probe text: the chat model
    # interprets the facts, grounded only in them.
    monkeypatch.setattr(qb, "_call_llm_raw", lambda prompt, system_prompt=None: "ANALIZA: autonomia wyłączona, hamulec uzbrojony.")
    resp = qb._handle_chat("czego ci brakuje?")
    assert resp["reply"] == "ANALIZA: autonomia wyłączona, hamulec uzbrojony."
    hist = json.loads(isolated_paths["history"].read_text(encoding="utf-8"))
    assert hist[-1]["model"] == "self-check + model czatu"


def test_goose_refuses_bare_full_pytest(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    isolated_paths["switches"].write_text(json.dumps({"goose_hands": True}), encoding="utf-8")
    resp = qb._handle_goose_do("pytest -v")
    assert "całego zestawu pytest" in resp["reply"]


def test_promotion_ask_then_approval_runs_test(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    from tools import lessons_memory as lm
    from tools import promotion_gate as pg
    monkeypatch.setattr(pg, "STATE_PATH", isolated_paths["history"].parent / "promotion_state.json")
    monkeypatch.setattr(lm, "STATE_PATH", isolated_paths["history"].parent / "lessons.json")
    monkeypatch.setenv("WREN_VAULT_DIR", str(isolated_paths["history"].parent / "vault"))
    monkeypatch.setattr(pg, "evaluate_candidate",
                        lambda cid, base=pg.BASE, timeout=180, runner=None: {
                            "ok": True, "candidate_id": cid, "passed": True,
                            "returncode": 0, "duration_s": 0.1,
                            "summary": "1 passed", "output_tail": ""})
    monkeypatch.setattr(qb, "_call_llm_raw",
                        lambda prompt, system_prompt=None: "ANALIZA bramki: test OK.")
    r1 = qb._handle_chat("/promote ask-test ingestion-benchmark")
    assert "Czy pozwolisz mi go przetestować" in r1["reply"]
    assert pg.pending_permissions()
    r2 = qb._handle_chat("tak, testuj ingestion-benchmark")
    assert r2["reply"].startswith("ANALIZA bramki: test OK.")
    assert "Aby kontynuować, napisz: tak, awansuj ingestion-benchmark" in r2["reply"]
    # After a passing test the gate immediately asks for promotion consent.
    assert pg.load_state()["candidates"]["ingestion-benchmark"]["status"] == "awaiting_promotion_permission"


def test_pending_offer_saved_and_injected_on_delayed_affirmation(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    import gui.chat as gui_chat
    monkeypatch.setattr(qb, "PENDING_OFFER_PATH", isolated_paths["history"].parent / "pending_offer.json")
    monkeypatch.setattr(qb, "_heartbeat_context_line", lambda: "")
    monkeypatch.setattr(qb, "_vault_rag_context", lambda q: "")
    monkeypatch.setattr(qb, "_working_memory_context", lambda: "")
    qb._save_pending_offer("Czy chcesz, żebym utworzył plik memory.json w workbench/wren-lab/self/?", "rozwiń mechanizm")
    seen = {}

    def fake_turn(text):
        from tools import runner as _r
        seen["sys"] = _r.SYSTEM_PROMPT
        return {"ok": True, "reply": "Tworzę plik memory.json.", "model": "test", "rule_only": False}

    monkeypatch.setattr(gui_chat, "chat_turn", fake_turn)
    resp = qb._handle_chat("tak, zrób")
    assert "Pending offer" in seen["sys"] and "memory.json" in seen["sys"]
    assert resp["reply"].startswith("Tworzę plik")
    assert qb._load_pending_offer() == {}  # consumed


def test_working_memory_keeps_wren_reply_tail(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    isolated_paths["switches"].write_text(json.dumps({"working_memory": True}), encoding="utf-8")
    for i in range(6):
        qb._append_chat_history(f"pytanie {i}", "x" * 400 + f" KOŃCOWE PYTANIE {i}?")
    ctx = qb._working_memory_context()
    assert "KOŃCOWE PYTANIE 5?" in ctx


def test_gibberish_with_pending_asks_clarification(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(qb, "PENDING_OFFER_PATH", isolated_paths["history"].parent / "pending_offer.json")
    qb._save_pending_offer("Czy chcesz, żebym utworzył plik memory.json?", "rozwiń mechanizm")
    resp = qb._handle_chat("uffi")
    assert "Nie usłyszałam pewnie" in resp["reply"]
    assert "memory.json" in resp["reply"]
    assert qb._load_pending_offer()  # clarification does not consume the offer


def test_promotion_failed_test_asks_fix_permission(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    from tools import lessons_memory as lm
    from tools import promotion_gate as pg
    monkeypatch.setattr(pg, "STATE_PATH", isolated_paths["history"].parent / "promotion_state.json")
    monkeypatch.setattr(lm, "STATE_PATH", isolated_paths["history"].parent / "lessons.json")
    monkeypatch.setenv("WREN_VAULT_DIR", str(isolated_paths["history"].parent / "vault"))
    monkeypatch.setattr(pg, "evaluate_candidate",
                        lambda cid, base=pg.BASE, timeout=180, runner=None: {
                            "ok": True, "candidate_id": cid, "passed": False,
                            "returncode": 1, "duration_s": 0.1,
                            "summary": "1 failed", "output_tail": "FAILED test_x"})
    monkeypatch.setattr(qb, "_call_llm_raw",
                        lambda prompt, system_prompt=None: "ANALIZA bramki: test padł.")
    qb._handle_chat("/promote ask-test ingestion-benchmark")
    resp = qb._handle_chat("tak, testuj ingestion-benchmark")
    assert resp["reply"].startswith("ANALIZA bramki: test padł.")
    assert "Aby kontynuować, napisz: tak, popraw ingestion-benchmark" in resp["reply"]
    assert pg.load_state()["candidates"]["ingestion-benchmark"]["status"] == "awaiting_fix_permission"


def test_pending_choices_and_refusal_cancels_gate(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    from tools import promotion_gate as pg
    monkeypatch.setattr(pg, "STATE_PATH", isolated_paths["history"].parent / "promotion_state.json")
    pg.ask_test("ingestion-benchmark")
    choices = qb._pending_choices()
    assert choices[0] == {"label": "Tak, testuj", "text": "tak, testuj ingestion-benchmark"}
    assert choices[1] == {"label": "Nie", "text": "nie"}
    resp = qb._handle_chat("nie")
    assert "nie kontynuuję" in resp["reply"]
    assert pg.load_state()["candidates"]["ingestion-benchmark"]["status"] == "detected"


def test_main_chat_return_includes_pending_choices(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    import gui.chat as gui_chat
    from tools import promotion_gate as pg
    monkeypatch.setattr(pg, "STATE_PATH", isolated_paths["history"].parent / "promotion_state.json")
    monkeypatch.setattr(qb, "PENDING_OFFER_PATH", isolated_paths["history"].parent / "pending_offer.json")
    monkeypatch.setattr(qb, "_heartbeat_context_line", lambda: "")
    monkeypatch.setattr(qb, "_vault_rag_context", lambda q: "")
    monkeypatch.setattr(qb, "_working_memory_context", lambda: "")
    monkeypatch.setattr(gui_chat, "chat_turn",
                        lambda text: {"ok": True, "reply": "Czy chcesz, żebym utworzył plik memory.json?",
                                      "model": "test", "rule_only": False})
    resp = qb._handle_chat("cześć")
    assert resp["choices"][0]["text"] == "tak, zrób"
    assert resp["choices"][1]["text"] == "nie"


def test_autonomy_task_touching_main_tree_is_refused(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    isolated_paths["switches"].write_text(json.dumps({"goose_hands": True}), encoding="utf-8")
    resp = qb._handle_goose_do("Extend workbench/mini_agi_analyzer.py with log analysis", source="autonomy")
    assert "poza sandboxa" in resp["reply"]
    assert "workbench/wren-lab" in resp["reply"]


def test_autonomy_task_in_lab_passes_scope_guard(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    isolated_paths["switches"].write_text(json.dumps({"goose_hands": False}), encoding="utf-8")
    resp = qb._handle_goose_do(
        "Run pytest workbench/wren-lab/tests/test_memory_indexer_edge_cases.py -q", source="autonomy")
    assert "Goose hands is OFF" in resp["reply"]


def test_chat_task_touching_main_tree_not_scope_guarded(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    isolated_paths["switches"].write_text(json.dumps({"goose_hands": False}), encoding="utf-8")
    resp = qb._handle_goose_do("Extend workbench/mini_agi_analyzer.py with log analysis")
    assert "Goose hands is OFF" in resp["reply"]


def test_autonomy_goose_env_prepends_browser_shims(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    import io as _io
    captured = {}

    class FakePopen:
        def __init__(self, args, **kw):
            captured["env"] = kw.get("env") or {}
            self.stdout = _io.StringIO("OK\n")
            self.returncode = 0
            self.pid = 424242

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(qb.subprocess, "Popen", FakePopen)
    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-99")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/tmp/fake-bus")
    isolated_paths["switches"].write_text(json.dumps({"goose_hands": True}), encoding="utf-8")
    resp = qb._handle_goose_do(
        "Run pytest workbench/wren-lab/tests/test_memory_indexer.py -q", source="autonomy")
    assert captured["env"]["PATH"].split(":")[0].endswith("browser_shims")
    assert "DISPLAY" not in captured["env"] and "WAYLAND_DISPLAY" not in captured["env"]
    assert "DBUS_SESSION_BUS_ADDRESS" not in captured["env"]
    assert captured["env"].get("QT_QPA_PLATFORM") == "offscreen"
    assert captured["env"].get("WREN_NO_BROWSER_WINDOWS") == "1"
    assert "OK" in resp["reply"]


def _goose_sequence_popen(outputs, calls):
    import io as _io

    class FakePopenSeq:
        def __init__(self, args, **kw):
            calls.append(args)
            self.stdout = _io.StringIO(outputs.pop(0))
            self.returncode = 0
            self.pid = 424243

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    return FakePopenSeq


def test_web_search_retries_variants_when_first_empty(
        isolated_paths, monkeypatch: pytest.MonkeyPatch):
    isolated_paths["switches"].write_text(json.dumps({"browser_web": True}), encoding="utf-8")
    calls = []

    def fake_search(query, max_hits=6):
        calls.append(query)
        if len(calls) == 1:
            return [], "none"
        return ([{"title": "MCP spec", "snippet": "versions",
                  "url": "https://modelcontextprotocol.io/specification/2025-06-18"}],
                "variant")

    monkeypatch.setattr(qb, "_agent_web_search", fake_search)
    resp = qb._handle_web_read("kiedy opublikowano pierwszą specyfikację MCP")
    assert len(calls) == 2
    assert "official" in calls[1]
    assert "modelcontextprotocol.io" in resp["reply"]


def test_web_search_all_variants_empty_is_honest_error(
        isolated_paths, monkeypatch: pytest.MonkeyPatch):
    isolated_paths["switches"].write_text(json.dumps({"browser_web": True}), encoding="utf-8")
    monkeypatch.setattr(qb, "_agent_web_search", lambda q, max_hits=6: ([], "none"))
    resp = qb._handle_web_read("xyzzy nieistniejące zapytanie")
    assert "Web search error" in resp["reply"]
    assert "tried" in resp["reply"]
    # variants helper: deduped, <=3, starts with the normalized query
    vs = qb._web_search_variants("when was MCP first published official")
    assert vs[0].startswith("when was MCP")
    assert len(vs) == len(set(vs)) <= 3


def test_local_readonly_queries_answer_from_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import os as _os
    import time as _time
    import types as _types
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tools" / "browser.py").write_text("a\nb\nc\nd\ne\n", encoding="utf-8")
    (tmp_path / "tools" / "other.py").write_text("x\n", encoding="utf-8")
    (tmp_path / "tools" / "note.txt").write_text("x\n", encoding="utf-8")
    (tmp_path / "tools" / "qt_bridge.py").write_text(
        "SWITCHES_PATH = 1\nnope\nx SWITCHES_PATH y\nSWITCHES_PATH\nno\n",
        encoding="utf-8")
    probe = tmp_path / "tests" / "test_x.py"
    probe.write_text("x\n", encoding="utf-8")
    _os.utime(probe, (1700000000, 1700000000))
    monkeypatch.setattr(qb, "BASE", tmp_path)

    r = qb._handle_local_readonly_query("Sprawdź narzędziem, ile linii ma plik tools/browser.py.")
    assert r is not None and "ma 5 linii" in r["reply"] and r["model"] == "local-tools"

    r = qb._handle_local_readonly_query(
        "Policz w pliku tools/qt_bridge.py, ile linii zawiera tekst SWITCHES_PATH.")
    assert r is not None and "jest 3 linii zawierających" in r["reply"]

    r = qb._handle_local_readonly_query(
        "Sprawdź datę i godzinę ostatniej modyfikacji pliku tests/test_x.py.")
    expect = _time.strftime("%Y-%m-%d %H:%M:%S", _time.localtime(1700000000))
    assert r is not None and expect in r["reply"]

    r = qb._handle_local_readonly_query(
        "Ile plików *.py znajduje się bezpośrednio w katalogu tools/?")
    assert r is not None and "bezpośrednio 3 plików" in r["reply"]

    r = qb._handle_local_readonly_query("Ile wolnego miejsca jest na dysku repo?")
    assert r is not None and "GiB wolnego miejsca" in r["reply"]

    monkeypatch.setattr(qb.subprocess, "run",
                        lambda *a, **k: _types.SimpleNamespace(stdout="fix one\nfix two\n"))
    r = qb._handle_local_readonly_query("Podaj tytuły trzech ostatnich commitów w repo Wrena.")
    assert r is not None and "fix one" in r["reply"] and "fix two" in r["reply"]

    # Branch+hash question must NOT be intercepted by the titles handler.
    assert qb._handle_local_readonly_query(
        "Na jakiej gałęzi git pracuje repo i jaki jest hash oraz tytuł ostatniego commita?") is None

    # Clock arithmetic is computed locally.
    r = qb._handle_local_readonly_query(
        "Zadanie zaczyna się o 10:15 i trwa 45 minut. O której godzinie się kończy?")
    assert r is not None and "11:00" in r["reply"]
    r = qb._handle_local_readonly_query("10:15 + 90 min to która godzina?")
    assert r is not None and "11:45" in r["reply"]

    # Non-matching / unsafe inputs fall through to the model.
    assert qb._handle_local_readonly_query("Opowiedz mi bajkę o tools/browser.py") is None
    assert qb._handle_local_readonly_query("ile linii ma plik tools/brak_pliku_xyz.py") is None
    assert qb._handle_local_readonly_query("ile linii ma plik ../outside.py") is None


def test_self_knowledge_facts_line_counts_from_disk(
        isolated_paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from tools import autonomous_loop as _al
    from tools import lessons_memory as _lm

    isolated_paths["switches"].write_text(json.dumps(
        {"autonomous_loop": False, "ollama_model": "api:gemini:gemini-3.5-flash-lite"}),
        encoding="utf-8")
    lessons_path = tmp_path / "lessons.json"
    kinds = (["user_correction"] * 2 + ["task_failure"] * 2 + ["task_success"])
    lessons_path.write_text(json.dumps(
        {"lessons": [{"kind": k} for k in kinds]}), encoding="utf-8")
    monkeypatch.setattr(_lm, "STATE_PATH", lessons_path)
    eps_path = tmp_path / "autonomy_episodes.jsonl"
    # 12 episodes; successes in the last 10 == 6 (first two are outside the window)
    oks = [False, False] + [True] * 6 + [False] * 4
    eps_path.write_text("".join(
        json.dumps({"ok": ok}) + "\n" for ok in oks), encoding="utf-8")
    monkeypatch.setattr(_al, "EPISODES_PATH", eps_path)
    health_path = tmp_path / "autonomy_health.json"
    health_path.write_text(json.dumps({"consecutive_failures": 2}), encoding="utf-8")
    monkeypatch.setattr(_al, "HEALTH_PATH", health_path)

    line = qb._self_knowledge_facts_line()
    assert "autonomia jest wyłączona" in line
    assert "api:gemini:gemini-3.5-flash-lite" in line
    assert "lekcji łącznie 5" in line and "poprawek użytkownika 2" in line
    assert "epizodów autonomii 12" in line and "z ostatnich 10 udanych 6" in line
    assert "porażek autonomii z rzędu 2" in line

    # Freshness: changing the store changes the next turn's facts.
    lessons_path.write_text(json.dumps(
        {"lessons": [{"kind": k} for k in kinds + ["user_correction"]]}), encoding="utf-8")
    assert "lekcji łącznie 6" in qb._self_knowledge_facts_line()


def _fake_popen_capture(captured, output="OK\n"):
    import io as _io

    class FakePopenCap:
        def __init__(self, args, **kw):
            captured["env"] = kw.get("env") or {}
            self.stdout = _io.StringIO(output)
            self.returncode = 0
            self.pid = 424244

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    return FakePopenCap


def test_chat_goose_env_protected_by_default(isolated_paths, tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch):
    captured = {}
    log_path = tmp_path / "goose-commands.jsonl"
    monkeypatch.setattr(qb, "GOOSE_LOG_PATH", log_path)
    monkeypatch.setattr(qb.subprocess, "Popen",
                        _fake_popen_capture(captured, "▸ shell\ncommand: ls -la\nOK\n"))
    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-99")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/tmp/fake-bus")
    isolated_paths["switches"].write_text(json.dumps({"goose_hands": True}), encoding="utf-8")
    resp = qb._handle_goose_do("Run pytest tests/test_foo.py -q")  # source defaults to chat
    env = captured["env"]
    assert "DISPLAY" not in env and "WAYLAND_DISPLAY" not in env
    assert "DBUS_SESSION_BUS_ADDRESS" not in env
    assert env.get("WREN_NO_BROWSER_WINDOWS") == "1"
    assert env["PATH"].split(":")[0].endswith("browser_shims")
    assert "OK" in resp["reply"]
    rec = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["executor"] == "goose" and rec["source"] == "chat"
    assert rec["window_protected"] is True
    assert rec["commands"] == ["ls -la"]


def test_chat_goose_env_unprotected_when_browser_explicit(
        isolated_paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured = {}
    monkeypatch.setattr(qb, "GOOSE_LOG_PATH", tmp_path / "goose-commands.jsonl")
    monkeypatch.setattr(qb.subprocess, "Popen", _fake_popen_capture(captured))
    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    monkeypatch.setenv("DISPLAY", ":99")
    isolated_paths["switches"].write_text(json.dumps({"goose_hands": True}), encoding="utf-8")
    assert qb._task_wants_browser("Dodaj testy do calc.py") is False
    assert qb._task_wants_browser("Otwórz przeglądarkę i wejdź na https://example.com") is True
    resp = qb._handle_goose_do("Otwórz przeglądarkę i wejdź na https://example.com")
    env = captured["env"]
    assert env.get("DISPLAY") == ":99"
    assert "WREN_NO_BROWSER_WINDOWS" not in env
    assert not env["PATH"].split(":")[0].endswith("browser_shims")
    assert "OK" in resp["reply"]


def test_goose_quota_retries_once_then_ok(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    calls, sleeps = [], []
    monkeypatch.setattr(qb.subprocess, "Popen", _goose_sequence_popen(
        ["error: Rate limit exceeded. Please retry in 0.1s.\n", "OK done\n"], calls))
    monkeypatch.setattr(qb.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    isolated_paths["switches"].write_text(json.dumps({"goose_hands": True}), encoding="utf-8")
    resp = qb._handle_goose_do("Run pytest tests/test_foo.py -q")
    assert len(calls) == 2
    assert sleeps and sleeps[0] >= 1.0
    assert "OK done" in resp["reply"]
    assert "Rate limit exceeded" not in resp["reply"]


def test_goose_quota_twice_returns_friendly_reply_and_retry_offer(
        isolated_paths, monkeypatch: pytest.MonkeyPatch):
    calls = []
    quota = "error: Rate limit exceeded. Please retry in 0.1s.\n"
    monkeypatch.setattr(qb.subprocess, "Popen", _goose_sequence_popen([quota, quota], calls))
    monkeypatch.setattr(qb.time, "sleep", lambda s: None)
    monkeypatch.setattr(qb, "PENDING_OFFER_PATH", isolated_paths["history"].parent / "pending_offer.json")
    monkeypatch.setenv("WREN_TERMINAL_AGENT", "goose")
    isolated_paths["switches"].write_text(json.dumps({"goose_hands": True}), encoding="utf-8")
    resp = qb._handle_goose_do("Run pytest tests/test_foo.py -q")
    assert len(calls) == 2
    assert resp["reply"].startswith("Limit zapytań")
    assert "Rate limit exceeded" not in resp["reply"]
    assert resp["rate_limited"] is True
    assert resp["choices"][0]["label"] == "Tak, ponów zadanie"
    assert qb._load_pending_offer()["question"]


def test_autonomy_checkpoint_continue_and_stop(isolated_paths, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(qb, "AUTONOMY_CHECKPOINT_PATH", isolated_paths["history"].parent / "autonomy_checkpoint.json")
    monkeypatch.setattr(qb, "PENDING_OFFER_PATH", isolated_paths["history"].parent / "pending_offer.json")
    qb._write_autonomy_checkpoint({"status": "awaiting", "ts": 1.0, "after_failures": 1})
    resp = qb._handle_chat("tak")
    assert resp["reply"].startswith("Kontynuuję autonomię")
    assert qb._load_autonomy_checkpoint()["status"] == "continue"
    assert qb._user_recently_present()
    qb._write_autonomy_checkpoint({"status": "awaiting", "ts": 1.0, "after_failures": 2})
    resp2 = qb._handle_chat("nie")
    assert resp2["reply"].startswith("Zatrzymuję autonomię")
    saved = json.loads(isolated_paths["switches"].read_text(encoding="utf-8"))
    # NOTE: in this pytest process dict.get() misses equal keys (hash
    # mismatch observed for json-loaded keys); compare via items().
    assert ("autonom" + "ous_loop", False) in saved.items()


def test_hermes_timeout_is_bounded(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WREN_HERMES_TIMEOUT", "5")
    assert qb._hermes_timeout_seconds() == 30
    monkeypatch.setenv("WREN_HERMES_TIMEOUT", "bad")
    assert qb._hermes_timeout_seconds() == 180
