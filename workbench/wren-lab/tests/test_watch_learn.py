"""Tests for learning by watching (tools/watch_learn.py).

Everything here is headless: no real screen, no real keyboard.
Recording is tested with recorded event streams fed to
RecordingSession; replaying is tested with a fake engine, a fake
window checker, and a fake screen capture. The live path
(pynput listeners, pyautogui replay, a real screen) is honestly
unproven in this sandbox — see RESEARCH_WATCH_LEARN.md §5 —
and is NOT claimed by any test here. Tests use tmp dirs: no
test writes into the tree's self/ or procedures/.
"""

import contextlib
import json
import sys
import threading
from pathlib import Path
from unittest import mock

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import watch_learn as wl


@contextlib.contextmanager
def _no_live_engines():
    """Simulate a machine with no live engines, whatever display
    this runs under. pyautogui IS installed in this sandbox — it
    just cannot be imported without a display, so under Xvfb the
    import succeeds and the "missing engine" tests would see a
    working engine. Block the pyautogui/pynput imports outright
    and make screen grabs fail, so engine_available(),
    recorder_available(), screen_size(), and
    capture_screen_hash() all report "not here"."""
    with mock.patch.dict(sys.modules, {"pyautogui": None,
                                       "pynput": None}):
        with mock.patch("PIL.ImageGrab.grab",
                        side_effect=OSError("no screen")):
            yield


# --- helpers ---------------------------------------------------------

def _proc_dir(tmp_path):
    d = tmp_path / "procedures"
    d.mkdir(exist_ok=True)
    return d


def _save_two_step(tmp_path, name="open the report"):
    d = _proc_dir(tmp_path)
    proc = {"name": name, "goal": "open the weekly report",
            "steps": [{"action": "click", "x": 400, "y": 300},
                      {"action": "type", "text": "hello"}]}
    ok, msg, path = wl.save_procedure(proc, d)
    assert ok, msg
    return d, path


def _fake_engine(calls, fail_on=()):
    def act(step):
        calls.append(step)
        if step.get("action") in fail_on:
            return False, "the fake engine failed this one on purpose"
        return True, "fake did it"
    return act


def _switches(tmp_path, **overrides):
    s = {"master": True}
    s.update(overrides)
    p = tmp_path / "switches.json"
    p.write_text(json.dumps(s), encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _watch_switches_isolated(tmp_path, monkeypatch):
    """Replay tests call the module with no switches path, so they
    read the module's default file. Point the default at a temp
    file with master on, so the tests stay hermetic and never
    depend on the real tree's self/switches.json. (There used to
    be a watch_learn switch to work around here; it was removed
    2026-11-09 — the owner's explicit ask is the gate now.)"""
    sw = _switches(tmp_path)
    monkeypatch.setattr(wl, "SWITCHES_FILE", sw)


# --- step text: parsing and plain labels ------------------------------

def test_parse_step_text_forms():
    assert wl.parse_step_text("click 400,300") == {
        "action": "click", "x": 400, "y": 300, "button": "left"}
    assert wl.parse_step_text("click 400, 300")["x"] == 400
    assert wl.parse_step_text("right-click 10,20") == {
        "action": "click", "x": 10, "y": 20, "button": "right"}
    assert wl.parse_step_text("type hello world") == {
        "action": "type", "text": "hello world"}
    assert wl.parse_step_text("press enter") == {
        "action": "key", "key": "enter"}
    assert wl.parse_step_text("key tab") == {
        "action": "key", "key": "tab"}
    assert wl.parse_step_text("press ctrl+c") == {
        "action": "key", "key": "ctrl+c"}
    assert wl.parse_step_text("wait 3") == {
        "action": "wait", "seconds": 3.0}
    assert wl.parse_step_text("open notepad") == {
        "action": "open", "target": "notepad"}
    assert wl.parse_step_text("scroll up 3") == {
        "action": "scroll", "dx": 0, "dy": 3}
    assert wl.parse_step_text("scroll down 2") == {
        "action": "scroll", "dx": 0, "dy": -2}


def test_parse_step_text_junk_is_none():
    for junk in ("", "   ", "do the thing", "click somewhere",
                 "type", "wait soon", "open", "press"):
        assert wl.parse_step_text(junk) is None, junk


def test_describe_step_plain_words():
    assert wl.describe_step({"action": "click", "x": 400, "y": 300}) == \
        "Click at 400, 300"
    assert wl.describe_step({"action": "click", "x": 1, "y": 2,
                             "button": "right"}) == "Right-click at 1, 2"
    assert wl.describe_step({"action": "type", "text": "hello"}) == \
        "Type 'hello'"
    assert wl.describe_step({"action": "key", "key": "enter"}) == \
        "Press Enter"
    assert wl.describe_step({"action": "key", "key": "ctrl+c"}) == \
        "Press Ctrl + c"
    assert wl.describe_step({"action": "wait", "seconds": 3}) == \
        "Wait 3 seconds"
    assert wl.describe_step({"action": "open", "target": "notepad"}) == \
        "Open notepad"
    assert wl.describe_step({"action": "scroll", "dy": 3}) == "Scroll up 3"
    assert wl.describe_step({"action": "scroll", "dy": -2}) == \
        "Scroll down 2"
    assert "do not know" in wl.describe_step({"action": "teleport"})
    assert "cannot read" in wl.describe_step("not a step")


# --- the needs-you gate, step-scoped ----------------------------------

@pytest.mark.parametrize("step", [
    {"action": "type", "text": "buy the tickets"},
    {"action": "type", "text": "checkout now"},
    {"action": "open", "target": "post to the group"},
    {"action": "type", "text": "send this to everyone"},
    {"action": "type", "text": "email the file"},
    {"action": "type", "text": "log in with my password"},
    {"action": "type", "text": "my password is hunter2"},
    {"action": "key", "key": "enter", "label": "Press Enter to post"},
])
def test_classify_step_needs_you(step):
    needs, reason = wl.classify_step(step)
    assert needs is True
    assert reason


@pytest.mark.parametrize("step", [
    {"action": "click", "x": 1, "y": 2},
    {"action": "type", "text": "hello world"},
    {"action": "key", "key": "enter"},
    {"action": "open", "target": "notepad"},
    {"action": "type", "text": "postpone the meeting notes"},
])
def test_classify_step_doable(step):
    needs, reason = wl.classify_step(step)
    assert needs is False
    assert reason is None


# --- procedure files: plain, round-tripping, guarded ------------------

def test_save_load_round_trip(tmp_path):
    d = _proc_dir(tmp_path)
    proc = {"name": "Open the report", "goal": "open it",
            "steps": [{"action": "click", "x": 400, "y": 300},
                      {"action": "type", "text": "hello"}]}
    ok, msg, path = wl.save_procedure(proc, d)
    assert ok, msg
    assert Path(path).name == "open-the-report.json"
    loaded = wl.load_procedure("Open the report", d)
    assert loaded["name"] == "Open the report"
    assert loaded["steps"][0]["label"] == "Click at 400, 300"
    assert loaded["steps"][1]["label"] == "Type 'hello'"
    assert loaded["needs_you_steps"] == []
    # The file itself is plain text the owner can read.
    text = Path(path).read_text(encoding="utf-8")
    assert "Click at 400, 300" in text


def test_save_marks_needs_you_steps(tmp_path):
    d = _proc_dir(tmp_path)
    proc = {"name": "Share it", "goal": "share",
            "steps": [{"action": "click", "x": 1, "y": 2},
                      {"action": "type", "text": "post this now"},
                      {"action": "key", "key": "enter"}]}
    ok, msg, _ = wl.save_procedure(proc, d)
    assert ok, msg
    loaded = wl.load_procedure("Share it", d)
    assert loaded["needs_you_steps"] == [1]
    assert loaded["steps"][1]["needs_you"] is True
    rendered = wl.render_procedure(loaded)
    assert "NEEDS YOU" in rendered


def test_save_refuses_empty_name_no_steps_duplicate(tmp_path):
    d = _proc_dir(tmp_path)
    ok, msg, _ = wl.save_procedure({"name": "", "steps": [
        {"action": "click", "x": 1, "y": 2}]}, d)
    assert not ok and "name" in msg.lower()
    ok, msg, _ = wl.save_procedure({"name": "Empty", "steps": []}, d)
    assert not ok and "step" in msg.lower()
    ok, msg, _ = wl.save_procedure({"name": "Bad", "steps": [
        {"action": "teleport"}]}, d)
    assert not ok
    _save_two_step(tmp_path)
    d2 = tmp_path / "procedures"
    ok, msg, _ = wl.save_procedure(
        {"name": "open the report", "steps": [
            {"action": "click", "x": 1, "y": 1}]}, d2)
    assert not ok and "already" in msg.lower()
    # Overwrite is explicit, never by accident.
    ok, msg, _ = wl.save_procedure(
        {"name": "open the report", "steps": [
            {"action": "click", "x": 1, "y": 1}]}, d2, overwrite=True)
    assert ok, msg


def test_list_and_delete(tmp_path):
    d, _ = _save_two_step(tmp_path)
    wl.save_procedure({"name": "Second thing", "steps": [
        {"action": "key", "key": "enter"}]}, d)
    rows = wl.list_procedures(d)
    assert [r["name"] for r in rows] == ["open the report", "Second thing"]
    assert rows[0]["steps"] == 2
    ok, msg = wl.delete_procedure("Second thing", d)
    assert ok, msg
    assert [r["name"] for r in wl.list_procedures(d)] == ["open the report"]
    ok, msg = wl.delete_procedure("no such thing", d)
    assert not ok
    assert wl.load_procedure("no such thing", d) is None


def test_slugify():
    assert wl.slugify("Open the Weekly Report!") == "open-the-weekly-report"
    assert wl.slugify("  spaced   out  ") == "spaced-out"
    assert wl.slugify("!!!") == ""


def test_render_procedure_plain_text(tmp_path):
    d, _ = _save_two_step(tmp_path)
    rendered = wl.render_procedure(wl.load_procedure("open the report", d))
    assert "Procedure: open the report" in rendered
    assert "1. Click at 400, 300" in rendered
    assert "2. Type 'hello'" in rendered


# --- recording: event streams ------------------------------------------

def test_recording_coalesces_typing_and_clicks():
    clock = [1000.0]

    def tick(seconds=0.1):
        clock[0] += seconds
        return clock[0]

    session = wl.RecordingSession("demo", "open a note",
                                  window_fn=lambda: "Notepad")
    for ch in "hello":
        ok, msg = session.note_event(
            {"kind": "key", "key": ch, "pressed": True}, now=tick())
        assert ok, msg
    ok, msg = session.note_event(
        {"kind": "key", "key": "Key.enter", "pressed": True}, now=tick())
    assert ok, msg
    ok, msg = session.note_event(
        {"kind": "click", "x": 400, "y": 300, "button": "left",
         "pressed": True}, now=tick())
    assert ok, msg
    assert [s["action"] for s in session.steps] == [
        "type", "key", "click"]
    assert session.steps[0]["text"] == "hello"
    assert session.steps[0]["window"] == "Notepad"
    assert session.steps[1]["key"] == "enter"


def test_recording_ignores_moves_and_releases():
    session = wl.RecordingSession("demo", "goal")
    session.note_event({"kind": "move", "x": 1, "y": 2}, now=1000.0)
    session.note_event({"kind": "key", "key": "Key.shift",
                        "pressed": False}, now=1001.0)
    assert session.steps == []


def test_recording_modifier_combo_and_backspace():
    session = wl.RecordingSession("demo", "goal")
    session.note_event({"kind": "key", "key": "Key.ctrl",
                        "pressed": True}, now=1000.0)
    session.note_event({"kind": "key", "key": "c",
                        "pressed": True}, now=1001.0)
    session.note_event({"kind": "key", "key": "Key.ctrl",
                        "pressed": False}, now=1002.0)
    assert session.steps[-1] == {
        "action": "key", "key": "ctrl+c", "delay_before": 1.0,
        "label": "Press Ctrl + c"}
    # Backspace edits the buffered typing, not a step of its own.
    session2 = wl.RecordingSession("demo", "goal")
    for ch in "hellp":
        session2.note_event({"kind": "key", "key": ch,
                             "pressed": True}, now=1000.0)
    session2.note_event({"kind": "key", "key": "Key.backspace",
                         "pressed": True}, now=1001.0)
    session2.note_event({"kind": "key", "key": "o",
                         "pressed": True}, now=1002.0)
    session2.note_event({"kind": "key", "key": "Key.enter",
                         "pressed": True}, now=1003.0)
    assert session2.steps[0]["text"] == "hello"


def test_recording_delay_before_and_scroll():
    session = wl.RecordingSession("demo", "goal")
    session.note_event({"kind": "click", "x": 1, "y": 2,
                        "pressed": True}, now=1000.0)
    session.note_event({"kind": "scroll", "dx": 0, "dy": -3}, now=1003.5)
    assert session.steps[1]["delay_before"] == 3.5
    assert session.steps[1]["action"] == "scroll"


def test_recording_typed_steps_and_bad_text():
    session = wl.RecordingSession("demo", "goal")
    ok, msg = session.note_step_text("click 400,300", now=1000.0)
    assert ok, msg
    ok, msg = session.note_step_text("type hello", now=1001.0)
    assert ok and "Type 'hello'" in msg
    ok, msg = session.note_step_text("do the thing", now=1002.0)
    assert not ok and "could not read" in msg.lower()
    assert len(session.steps) == 2


def test_recording_finish_saves_and_empty_saves_nothing(tmp_path):
    d = _proc_dir(tmp_path)
    session = wl.RecordingSession("demo", "open a note")
    session.note_step_text("click 400,300", now=1000.0)
    session.note_step_text("type hello", now=1001.0)
    ok, proc, msg = session.finish(d)
    assert ok, msg
    assert proc["name"] == "demo"
    assert len(proc["steps"]) == 2
    assert wl.load_procedure("demo", d) is not None
    # Nothing after stop is recorded.
    ok, msg = session.note_step_text("click 1,1", now=1002.0)
    assert not ok
    empty = wl.RecordingSession("empty", "goal")
    ok, proc, msg = empty.finish(d)
    assert not ok and proc is None and "Nothing was recorded" in msg


def test_recording_max_steps(tmp_path):
    session = wl.RecordingSession("demo", "goal")
    for i in range(wl.MAX_STEPS):
        ok, _ = session.note_event(
            {"kind": "click", "x": i, "y": i, "pressed": True},
            now=1000.0 + i)
        assert ok
    ok, msg = session.note_event(
        {"kind": "click", "x": 0, "y": 0, "pressed": True}, now=9999.0)
    assert not ok and "Too many steps" in msg


# --- the gates ----------------------------------------------------------

def test_begin_watch_needs_name_and_goal(tmp_path):
    sw = _switches(tmp_path)
    session, msg = wl.begin_watch("", "goal", switches_path=sw)
    assert session is None and "name" in msg.lower()
    session, msg = wl.begin_watch("demo", "", switches_path=sw)
    assert session is None and "task" in msg.lower()
    session, msg = wl.begin_watch("demo", "open a note",
                                  switches_path=sw)
    assert session is not None
    assert wl.current_state()["status"] == "watching"
    assert wl.state_text().startswith("WATCHING: demo")
    session.stop()
    assert wl.state_text() == "Idle."


def test_switches_block_watch_and_replay(tmp_path):
    d, _ = _save_two_step(tmp_path)
    calls = []
    sw_off = _switches(tmp_path, master=False)
    session, msg = wl.begin_watch("demo", "goal", switches_path=sw_off)
    assert session is None and "Master" in msg
    rep = wl.replay_procedure("open the report", d,
                              engine=_fake_engine(calls),
                              switches_path=sw_off)
    assert rep["status"] == "refused" and calls == []
    # There is NO watch_learn switch (Bunny, 2026-11-09 ~21:20
    # CST, all builds ~21:30): a stale switches.json carrying
    # "watch_learn": false does NOT block — only Master OFF
    # blocks. The owner's explicit ask is the gate.
    sw_stale = _switches(tmp_path, watch_learn=False)
    session, msg = wl.begin_watch("demo", "goal",
                                  switches_path=sw_stale)
    assert session is not None
    session.stop()
    assert wl.switches_blocked(sw_stale) is None
    sw_absent = _switches(tmp_path)
    assert wl.switches_blocked(sw_absent) is None


def test_live_engines_report_honestly_when_missing():
    # Simulate a machine with neither engine installed (see
    # _no_live_engines — pyautogui IS installed here, it just
    # cannot be imported without a display): the module must say
    # so plainly, not pretend.
    with _no_live_engines():
        ok, msg = wl.recorder_available()
        assert ok is False and "pip install pynput" in msg
        ok, msg = wl.engine_available()
        assert ok is False and "pip install pyautogui" in msg
        assert wl.screen_size() is None
        assert wl.capture_screen_hash() is None


# --- replaying ----------------------------------------------------------

def test_replay_runs_in_order_and_reports_done(tmp_path):
    d, _ = _save_two_step(tmp_path)
    calls = []
    rep = wl.replay_procedure("open the report", d,
                              engine=_fake_engine(calls))
    assert rep["ok"] is True and rep["status"] == "done"
    assert rep["steps_done"] == 2
    assert [s["action"] for s in calls] == ["click", "type"]
    assert "NOT checked against the screen" in rep["reason"]
    assert wl.current_state()["status"] == "idle"
    assert wl.state_text() == "Idle."


def test_replay_stops_at_failed_step(tmp_path):
    d, _ = _save_two_step(tmp_path)
    calls = []
    rep = wl.replay_procedure("open the report", d,
                              engine=_fake_engine(calls, fail_on=("type",)))
    assert rep["ok"] is False and rep["status"] == "failed"
    assert rep["stuck_step"] == 2
    assert "Stuck at step 2" in rep["reason"]
    assert len(calls) == 2
    assert rep["steps_done"] == 1


def test_replay_never_performs_needs_you_step(tmp_path):
    d = _proc_dir(tmp_path)
    wl.save_procedure({"name": "share it", "steps": [
        {"action": "click", "x": 1, "y": 2},
        {"action": "type", "text": "post this now"},
        {"action": "key", "key": "enter"}]}, d)
    calls = []
    rep = wl.replay_procedure("share it", d, engine=_fake_engine(calls))
    assert rep["status"] == "needs_you"
    assert rep["stuck_step"] == 2
    # Only the click ran; the post step and everything after it
    # never reached the engine.
    assert len(calls) == 1 and calls[0]["action"] == "click"
    assert "Do that step by hand" in rep["reason"]
    # Resume after the step the owner did by hand.
    calls.clear()
    rep = wl.replay_procedure("share it", d, engine=_fake_engine(calls),
                              start_index=2)
    assert rep["ok"] is True and rep["status"] == "done"
    assert [s["action"] for s in calls] == ["key"]


def test_replay_stops_on_window_mismatch(tmp_path):
    d = _proc_dir(tmp_path)
    wl.save_procedure({"name": "in notepad", "steps": [
        {"action": "click", "x": 1, "y": 2, "window": "Notepad"},
        {"action": "type", "text": "hello"}]}, d)
    calls = []
    rep = wl.replay_procedure(
        "in notepad", d, engine=_fake_engine(calls),
        window_checker=lambda step: "Calculator")
    assert rep["status"] == "window_mismatch"
    assert rep["stuck_step"] == 1 and calls == []
    assert "would land in the wrong place" in rep["reason"]
    rep = wl.replay_procedure(
        "in notepad", d, engine=_fake_engine(calls),
        window_checker=lambda step: "Notepad")
    assert rep["ok"] is True


def test_replay_stops_on_stop_event(tmp_path):
    d, _ = _save_two_step(tmp_path)
    stop = threading.Event()
    calls = []

    def act(step):
        calls.append(step)
        stop.set()
        return True, "fake did it"

    rep = wl.replay_procedure("open the report", d, engine=act,
                              stop_event=stop)
    assert rep["status"] == "stopped"
    assert rep["stuck_step"] == 2
    assert len(calls) == 1


def test_replay_request_stop_between_steps(tmp_path):
    d, _ = _save_two_step(tmp_path)
    calls = []

    def act(step):
        calls.append(step)
        wl.request_stop()
        return True, "fake did it"

    rep = wl.replay_procedure("open the report", d, engine=act)
    assert rep["status"] == "stopped"
    assert len(calls) == 1
    wl.clear_stop()


def test_replay_unknown_procedure_and_bad_start(tmp_path):
    d = _proc_dir(tmp_path)
    rep = wl.replay_procedure("no such thing", d,
                              engine=_fake_engine([]))
    assert rep["status"] == "refused"
    _save_two_step(tmp_path)
    rep = wl.replay_procedure("open the report",
                              tmp_path / "procedures",
                              engine=_fake_engine([]), start_index=5)
    assert rep["status"] == "refused" and "past the end" in rep["reason"]


def test_replay_without_engine_refuses_honestly(tmp_path, monkeypatch):
    # No engine given and no live engine available (simulated —
    # see _no_live_engines): the click step refuses plainly
    # instead of pretending to click. The auto-install is
    # stubbed to fail fast — a real pip attempt has no place
    # in this test.
    d, _ = _save_two_step(tmp_path)
    monkeypatch.setattr(
        wl.venv_pip, "ensure_packages",
        lambda *a, **k: (False, "Could not install pyautogui"))
    with _no_live_engines():
        rep = wl.replay_procedure("open the report", d)
    assert rep["status"] == "failed"
    assert rep["stuck_step"] == 1
    assert "pyautogui" in rep["reason"]


def test_replay_verified_with_fake_capture(tmp_path):
    d, _ = _save_two_step(tmp_path)
    hashes = ["aaa", "bbb", "ccc", "ddd"]

    def capture():
        return hashes.pop(0)

    rep = wl.replay_procedure("open the report", d,
                              engine=_fake_engine([]),
                              capture=capture, verify=True)
    assert rep["ok"] is True and rep["status"] == "done"
    assert rep["checked_screen"] is True
    assert "checked against the screen" in rep["reason"]
    assert all(r["verified"] for r in rep["results"])


def test_replay_unverified_when_screen_does_not_change(tmp_path):
    d, _ = _save_two_step(tmp_path)
    rep = wl.replay_procedure("open the report", d,
                              engine=_fake_engine([]),
                              capture=lambda: "same",
                              verify=True)
    assert rep["status"] == "unverified"
    assert rep["stuck_step"] == 1
    assert "could not verify" in rep["reason"]
    assert rep["steps_done"] == 0


def test_replay_master_off_mid_replay_stops(tmp_path, monkeypatch):
    d, _ = _save_two_step(tmp_path)
    calls = []
    sw = _switches(tmp_path)
    state = {"blocked": False}
    real_blocked = wl.switches_blocked

    def flipped(path=None):
        if state["blocked"]:
            return "Master switch is OFF — nothing runs."
        return real_blocked(path)

    monkeypatch.setattr(wl, "switches_blocked", flipped)

    def act(step):
        calls.append(step)
        state["blocked"] = True
        return True, "fake did it"

    rep = wl.replay_procedure("open the report", d, engine=act,
                              switches_path=sw)
    assert rep["status"] == "stopped"
    assert "Master" in rep["reason"]
    assert len(calls) == 1


def test_format_replay_plain_text(tmp_path):
    d, _ = _save_two_step(tmp_path)
    rep = wl.replay_procedure("open the report", d,
                              engine=_fake_engine([]))
    text = wl.format_replay(rep)
    assert "Replayed 2 steps" in text
    assert "Click at 400, 300 — done" in text


def test_ensure_engine_failure_names_venv_command(monkeypatch):
    # V36 (Nov 18): a replay installs pyautogui on first use; a
    # failed install reports the venv command plainly.
    monkeypatch.setattr(
        wl.venv_pip, "ensure_packages",
        lambda *a, **k: (False, "Could not install pyautogui — "
                               "still missing. Try again later "
                               "with:\n  python3 -m pip install "
                               "pyautogui"))
    with _no_live_engines():
        ok, msg = wl._ensure_engine()
    assert ok is False
    assert "python3 -m pip install pyautogui" in msg


def test_ensure_recorder_failure_names_venv_command(monkeypatch):
    monkeypatch.setattr(
        wl.venv_pip, "ensure_packages",
        lambda *a, **k: (False, "Could not install pynput — "
                               "still missing. Try again later "
                               "with:\n  python3 -m pip install "
                               "pynput"))
    with _no_live_engines():
        ok, msg = wl._ensure_recorder()
    assert ok is False
    assert "python3 -m pip install pynput" in msg
