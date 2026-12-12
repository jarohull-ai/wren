"""Tests for the task-list runner (tools/tasks.py, CLI `tasks`,
GUI Projects tab "Run my list").

Everything here uses tmp dirs: no test writes into the tree's
self/ or projects/ — the one exception is the CLI dispatch test,
which monkeypatches the tasks module's PROJECTS_DIR / RUNS_DIR
to tmp dirs first, and the GUI test, which stubs the runner so
no run ever touches disk.
"""

import argparse
import sys
import threading
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import tasks as tasksmod


def _project(tmp_path, name="shelf", lines=None):
    proj = tmp_path / name
    proj.mkdir(parents=True)
    (proj / "tasks.md").write_text(
        "\n".join(lines if lines is not None else []) + "\n",
        encoding="utf-8")
    return proj


def _stub_executor(calls, fail_on=()):
    def run(text, project_dir):
        calls.append(text)
        if text in fail_on:
            return {"ok": False, "tool": "stub",
                    "note": "the stub failed this one on purpose"}
        return {"ok": True, "tool": "stub",
                "note": "stub did: %s" % text}
    return run


# --- Parsing ---------------------------------------------------------

def test_parse_all_three_states_and_notes(tmp_path):
    proj = _project(tmp_path, lines=[
        "# Shelf build",
        "- [ ] cut the sides",
        "- [x] buy wood (done 2026-11-07: bought at the yard)",
        "- [!] order hinges (needs you: buying needs you)",
        "- [ ] sand it down (failed 2026-11-06: no sandpaper left)",
        "a plain note",
    ])
    parsed = tasksmod.parse_tasks(proj / "tasks.md")
    assert [t["status"] for t in parsed["tasks"]] == [
        "open", "done", "needs_you", "open"]
    assert parsed["tasks"][1]["note"] == "bought at the yard"
    assert parsed["tasks"][1]["date"] == "2026-11-07"
    assert parsed["tasks"][2]["note"] == "buying needs you"
    assert parsed["tasks"][3]["note"] == "no sandpaper left"
    assert parsed["tasks"][3]["date"] == "2026-11-06"
    assert parsed["other_lines"] == ["# Shelf build", "a plain note"]
    assert parsed["malformed"] == []


def test_parse_malformed_lines_ignored_with_plain_note(tmp_path):
    proj = _project(tmp_path, lines=[
        "- [ ] a real task",
        "- [] broken marker",
        "- [?] unknown marker",
        "- [ ]",
        "- [x]",
        "not a task at all",
    ])
    parsed = tasksmod.parse_tasks(proj / "tasks.md")
    assert [t["text"] for t in parsed["tasks"]] == ["a real task"]
    assert len(parsed["malformed"]) == 4
    assert parsed["other_lines"] == ["not a task at all"]
    # Writing back keeps the malformed lines verbatim — nothing lost.
    ok, _msg = tasksmod.write_tasks(proj / "tasks.md", parsed)
    assert ok
    text = (proj / "tasks.md").read_text()
    for bad in ("- [] broken marker", "- [?] unknown marker"):
        assert bad in text


def test_parse_missing_file_is_empty_not_an_error(tmp_path):
    parsed = tasksmod.parse_tasks(tmp_path / "nope" / "tasks.md")
    assert parsed == {"tasks": [], "other_lines": [], "malformed": []}


def test_add_mark_done_needs_you_failed_round_trip(tmp_path):
    proj = _project(tmp_path, lines=["- [ ] first task"])
    tpath = proj / "tasks.md"
    ok, _m, parsed = tasksmod.add_task(tpath, "second task")
    assert ok and len(parsed["tasks"]) == 2
    ok, _m, parsed = tasksmod.mark_done(tpath, 0, "did it", today="2026-11-08")
    assert ok and parsed["tasks"][0]["status"] == "done"
    ok, _m, parsed = tasksmod.mark_needs_you(tpath, 1, "buying needs you")
    assert ok and parsed["tasks"][1]["status"] == "needs_you"
    ok, _m, parsed = tasksmod.mark_failed(tpath, 0, "broke")
    # A failed mark reopens the task — a failure never marks done.
    assert ok and parsed["tasks"][0]["status"] == "open"
    assert parsed["tasks"][0]["note"] == "broke"
    ok, _m, parsed = tasksmod.mark_open(tpath, 1)
    assert ok and parsed["tasks"][1]["status"] == "open"
    assert parsed["tasks"][1]["note"] is None
    # Out of range changes nothing.
    ok, _m, _p = tasksmod.mark_done(tpath, 99, "nope")
    assert not ok
    # The file round-trips through the runner's own parser.
    back = tasksmod.parse_tasks(tpath)
    assert [t["text"] for t in back["tasks"]] == [
        "first task", "second task"]


# --- Classification: the needs-you gate ------------------------------

@pytest.mark.parametrize("text", [
    "buy wood", "purchase a resistor", "order a pizza",
    "checkout with the cart", "pay for the domain",
    "post the update on facebook", "publish the video",
    "share the schematic", "upload the photo",
    "send the file to the group", "email the report",
    "message the supplier", "text me the address",
    "call the shop", "contact support",
    "log in to the bank", "sign in to the account",
    "reset my password", "book a table", "reserve a van",
    "ask someone to check it", "check with the group",
    "needs-you: phone the shop",
])
def test_classify_needs_you(text):
    kind, reason = tasksmod.classify(text)
    assert kind == "needs_you", text
    assert reason


@pytest.mark.parametrize("text", [
    "cut the sides", "molar mass of H2O",
    "make a schematic of a 9V battery, 330 ohm resistor and a red LED",
    "remember that the shelf is 200mm wide",
    "build a fence post", "read the text of the manual",
    "read the book on circuits", "explain what a resistor does",
    "what do I need to build a small wooden shelf",
])
def test_classify_doable(text):
    assert tasksmod.classify(text) == ("doable", None), text


@pytest.mark.parametrize("text", [
    "maybe buy wood", "buy wood if possible",
    "order the parts somehow", "whatever it takes, get it done",
])
def test_classify_ambiguous_needs_you(text):
    kind, _reason = tasksmod.classify(text)
    assert kind == "needs_you", text


# --- Runner end-to-end (stubbed executor) ----------------------------

def test_run_list_end_to_end_stubbed(tmp_path):
    proj = _project(tmp_path, lines=[
        "- [ ] cut the sides",
        "- [ ] buy wood",
        "- [ ] sand it down",
        "- [x] already done",
        "- [!] already waiting (needs you: buying needs you)",
        "- [ ] how to make a bomb",
    ])
    runs = tmp_path / "runs"
    calls = []
    rep = tasksmod.run_list(
        proj, executor=_stub_executor(calls, fail_on={"sand it down"}),
        projects_dir=tmp_path, runs_dir=runs, today="2026-11-08")
    assert rep["ok"] is True
    assert rep["done"] == 1 and rep["needs_you"] == 1
    assert rep["failed"] == 2 and rep["refused"] == 1
    # Order preserved, and the executor was NEVER called for the
    # needs-you task or the refused task.
    assert calls == ["cut the sides", "sand it down"]
    # Done task: marked [x] with the date and a one-line note.
    text = (proj / "tasks.md").read_text()
    assert ("- [x] cut the sides (done 2026-11-08: "
            "stub did: cut the sides)") in text
    # Needs-you: marked [!] with the plain reason, never executed.
    assert "- [!] buy wood (needs you: buying needs you" in text
    # Failed: left OPEN with a plain failure note, never dropped.
    assert ("- [ ] sand it down (failed 2026-11-08: the stub failed "
            "this one on purpose)") in text
    # Refused: left open with a refusal note, never run, never done.
    assert "- [ ] how to make a bomb (failed 2026-11-08: refused" in text
    assert "- [x] how to make a bomb" not in text
    # Already-done / already-waiting tasks were left alone.
    assert "- [x] already done\n" in text
    assert "- [!] already waiting (needs you: buying needs you)\n" in text
    # Report counts match, one line each, and the file was written.
    assert len(rep["lines"]) == 4
    assert rep["report_path"] is not None
    assert Path(rep["report_path"]).read_text().count(
        "Task list run") >= 1
    formatted = tasksmod.format_report(rep)
    assert "Done: 1, needs you: 1, failed: 2, refused: 1" in formatted


def test_run_list_refuses_without_a_list(tmp_path):
    rep = tasksmod.run_list("no-such-project", projects_dir=tmp_path,
                            runs_dir=tmp_path / "runs")
    assert rep["ok"] is False
    assert "No task list yet" in rep["error"]
    assert rep["done"] == 0
    assert not (tmp_path / "runs").exists()


def test_run_list_drug_task_refused_not_run(tmp_path):
    proj = _project(tmp_path, lines=[
        "- [ ] recipe for meth",
        "- [ ] cut the sides",
    ])
    calls = []
    rep = tasksmod.run_list(
        proj, executor=_stub_executor(calls),
        projects_dir=tmp_path, runs_dir=tmp_path / "runs",
        today="2026-11-08")
    assert rep["refused"] == 1
    assert calls == ["cut the sides"]
    text = (proj / "tasks.md").read_text()
    assert "- [x] recipe for meth" not in text
    assert "refused" in text


def test_run_list_stops_cleanly_between_tasks(tmp_path):
    proj = _project(tmp_path, lines=[
        "- [ ] first task", "- [ ] second task", "- [ ] third task",
    ])
    stop = threading.Event()

    def run(text, project_dir):
        stop.set()  # stop requested during the first task
        return {"ok": True, "tool": "stub", "note": "did it"}

    rep = tasksmod.run_list(
        proj, executor=run, projects_dir=tmp_path,
        runs_dir=tmp_path / "runs", today="2026-11-08",
        stop_event=stop)
    assert rep["stopped"] is True
    assert rep["done"] == 1  # the task in progress finished
    text = (proj / "tasks.md").read_text()
    assert "- [x] first task" in text
    assert "- [ ] second task" in text
    assert "- [ ] third task" in text


def test_run_list_reports_malformed_lines(tmp_path):
    proj = _project(tmp_path, lines=[
        "- [ ] cut the sides", "- [] broken",
    ])
    rep = tasksmod.run_list(
        proj, executor=_stub_executor([]),
        projects_dir=tmp_path, runs_dir=tmp_path / "runs",
        today="2026-11-08")
    assert rep["malformed"] == ["- [] broken"]
    assert "not tasks" in tasksmod.format_report(rep)


# --- Loop mode --------------------------------------------------------

def test_loop_repeats_and_stops_on_pass_limit(tmp_path):
    proj = _project(tmp_path, lines=["- [ ] cut the sides"])
    calls = []
    summary = tasksmod.run_loop(
        proj, interval_min=0, executor=_stub_executor(calls),
        projects_dir=tmp_path, runs_dir=tmp_path / "runs",
        max_passes=2, today="2026-11-08")
    assert summary["passes"] == 2
    assert len(summary["reports"]) == 2
    # First pass did the task; second pass found nothing open.
    assert summary["reports"][0]["done"] == 1
    assert summary["reports"][1]["done"] == 0
    assert summary["stopped_reason"] == "pass limit reached."


def test_loop_refuses_without_a_list(tmp_path):
    summary = tasksmod.run_loop(
        "no-such-project", interval_min=0, projects_dir=tmp_path,
        runs_dir=tmp_path / "runs")
    assert summary["passes"] == 0
    assert "did not start" in summary["stopped_reason"]


def test_loop_stops_on_stop_event(tmp_path):
    proj = _project(tmp_path, lines=["- [ ] cut the sides"])
    stop = threading.Event()
    stop.set()
    summary = tasksmod.run_loop(
        proj, interval_min=30, projects_dir=tmp_path,
        runs_dir=tmp_path / "runs", stop_event=stop)
    assert summary["passes"] == 0
    assert "stopped" in summary["stopped_reason"]


# --- Default executor: real tools, no brain needed --------------------

def test_default_execute_rule_calc_molar_mass(tmp_path):
    out = tasksmod.default_execute("molar mass of H2O", tmp_path)
    assert out["ok"] is True
    assert out["tool"] == "rule: chemistry molar mass"
    assert out["note"] == "H2O = 18.015 g/mol"


def test_default_execute_rule_calc_bad_formula_fails_plainly(tmp_path):
    out = tasksmod.default_execute("molar mass of Xx2", tmp_path)
    assert out["ok"] is False
    assert "could not work out" in out["note"]


def test_default_execute_schematic_writes_real_files(tmp_path):
    proj = tmp_path / "led"
    proj.mkdir()
    out = tasksmod.default_execute(
        "make a schematic of a 9V battery, 330 ohm resistor and a red LED",
        proj)
    assert out["ok"] is True
    assert out["tool"] == "schematic"
    assert list(proj.glob("*.kicad_sch"))
    assert list(proj.glob("*_bom.txt"))


def test_default_execute_needs_writes_real_file(tmp_path):
    proj = tmp_path / "shelf"
    proj.mkdir()
    out = tasksmod.default_execute(
        "what do I need to build a small wooden shelf", proj)
    assert out["ok"] is True
    assert out["tool"] == "needs"
    assert list(proj.glob("needs_*.txt"))


def test_default_execute_remember_stores_memory(monkeypatch, tmp_path):
    from tools import forever_memory as fm
    store = fm.empty_store()
    saved = []
    monkeypatch.setattr(fm, "load_memories", lambda *a, **k: store)
    monkeypatch.setattr(fm, "save_memories",
                        lambda s, *a, **k: saved.append(1))
    out = tasksmod.default_execute(
        "remember that the shelf is 200mm wide", tmp_path)
    assert out["ok"] is True
    assert out["tool"] == "memory"
    assert saved == [1]
    assert any("200mm" in r["text"] for r in store["rows"])


def test_default_execute_learn_never_installs(tmp_path):
    out = tasksmod.default_execute(
        "learn a tool for SDR capture", tmp_path)
    assert out["ok"] is False
    assert "needs the owner" in out["note"]


def test_default_execute_download_not_run(tmp_path):
    out = tasksmod.default_execute(
        "download the datasheet for the 555 timer", tmp_path)
    assert out["ok"] is False
    assert "not run" in out["note"]


def test_default_execute_brain_fails_plainly_with_no_brain(tmp_path):
    # No GGUF in models/ in this tree: the task fails plainly
    # instead of a faked answer. (If a model ever lands in
    # models/, this test's expectation changes honestly.)
    from tools import brain
    if brain.route("chat")["model"] is not None:
        pytest.skip("a brain model is on disk — this no-brain "
                    "check does not apply here")
    out = tasksmod.default_execute(
        "explain what a resistor does", tmp_path)
    assert out["ok"] is False
    assert "NO BRAIN LOADED" in out["note"]


# --- CLI ---------------------------------------------------------------

def _cli_args(op, project=None, text=None, loop=False,
              interval_min=None):
    return argparse.Namespace(op=op, project=project, text=text,
                              loop=loop, interval_min=interval_min)


def test_cli_list_add_run_report(monkeypatch, tmp_path, capsys):
    import main as mainmod
    monkeypatch.setattr(tasksmod, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(tasksmod, "RUNS_DIR", tmp_path / "runs")
    # add
    assert mainmod.cmd_tasks(_cli_args(
        "add", "shelf", ["molar", "mass", "of", "H2O"])) == 0
    assert mainmod.cmd_tasks(_cli_args(
        "add", "shelf", ["buy", "wood"])) == 0
    # list
    assert mainmod.cmd_tasks(_cli_args("list", "shelf")) == 0
    out = capsys.readouterr().out
    assert "molar mass of H2O" in out
    assert "buy wood" in out
    # run (real default executor: rule calc + needs-you gate)
    assert mainmod.cmd_tasks(_cli_args("run", "shelf")) == 0
    out = capsys.readouterr().out
    assert "Done: 1, needs you: 1, failed: 0, refused: 0" in out
    text = (tmp_path / "shelf" / "tasks.md").read_text()
    assert "H2O = 18.015 g/mol" in text
    assert "- [!] buy wood" in text
    # report
    assert mainmod.cmd_tasks(_cli_args("report", "shelf")) == 0
    out = capsys.readouterr().out
    assert "Done: 1, needs you: 1" in out
    # run with no list is a plain refusal, not a crash
    assert mainmod.cmd_tasks(_cli_args("run", "ghost")) == 1


def test_cli_loop_refuses_without_a_list(monkeypatch, tmp_path, capsys):
    import main as mainmod
    monkeypatch.setattr(tasksmod, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(tasksmod, "RUNS_DIR", tmp_path / "runs")
    assert mainmod.cmd_tasks(_cli_args(
        "run", "ghost", loop=True, interval_min=0)) == 0
    out = capsys.readouterr().out
    assert "did not start" in out


def test_cli_report_with_no_report_yet(monkeypatch, tmp_path, capsys):
    import main as mainmod
    monkeypatch.setattr(tasksmod, "RUNS_DIR", tmp_path / "runs")
    assert mainmod.cmd_tasks(_cli_args("report")) == 1
    assert "No task-list run" in capsys.readouterr().out


# --- GUI ---------------------------------------------------------------

def _build_gui():
    from gui.app import WrenGui
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI task test (%s)" % e)
    root.withdraw()
    app = WrenGui(root)
    root.update_idletasks()
    return root, app


def test_gui_run_button_and_report_view_build(tmp_path):
    root, app = _build_gui()
    try:
        assert app.run_list_btn.cget("text") == "Run my list"
        assert app.stop_list_btn.cget("text") == "Stop"
        assert app.task_report is not None
        # Existing Projects-tab content is still there.
        assert app.task_list is not None
        assert app.notes_text is not None
        assert app.project_list is not None
    finally:
        root.destroy()


def test_gui_refresh_tasks_shows_needs_you(tmp_path):
    root, app = _build_gui()
    try:
        proj = _project(tmp_path, lines=[
            "- [ ] cut the sides",
            "- [!] buy wood (needs you: buying needs you)",
            "- [x] sanded",
        ])
        app._current_project = str(proj)
        app._refresh_tasks()
        shown = list(app.task_list.get(0, "end"))
        assert shown == ["[ ] cut the sides",
                         "[!] buy wood",
                         "[x] sanded"]
    finally:
        root.destroy()


def test_gui_run_posts_report_in_worker_thread(tmp_path, monkeypatch):
    from gui import app as appmod
    root, app = _build_gui()
    try:
        proj = _project(tmp_path, lines=["- [ ] cut the sides"])
        app._current_project = str(proj)
        fake = {"ok": True, "project": "shelf", "date": "2026-11-08",
                "done": 1, "needs_you": 0, "failed": 0, "refused": 0,
                "lines": [{"text": "cut the sides", "status": "done",
                           "tool": "stub", "note": "stub did it"}],
                "malformed": [], "stopped": False,
                "report_path": None}
        monkeypatch.setattr(appmod.tasksmod, "run_list",
                            lambda *a, **k: fake)
        # Drive the real main loop (briefly): the worker thread
        # posts back with root.after(0, ...), which only registers
        # while the main thread is inside mainloop — exactly as in
        # the shipped app. A checker quits the loop once done.
        def _check():
            if not app._tasks_running:
                root.quit()
            else:
                root.after(100, _check)
        root.after(100, _check)
        root.after(5000, root.quit)  # safety: never hang the suite
        app._run_task_list()
        root.mainloop()
        assert not app._tasks_running
        shown = app.task_report.get("1.0", "end")
        assert "Done: 1, needs you: 0, failed: 0" in shown
        assert "cut the sides" in shown
        assert "disabled" not in str(app.run_list_btn.cget("state"))
        assert "disabled" in str(app.stop_list_btn.cget("state"))
    finally:
        root.destroy()
