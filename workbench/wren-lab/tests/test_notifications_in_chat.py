"""Notifications into chat: every message Wren sends the owner
unasked must ALSO be in the chat history (runs/chat.jsonl), not
only on screen or in a popup — the V11 pattern: store the chat
row first, then show the message.

Covered here, all against tmp dirs (nothing writes into the
tree's real runs/ or self/):

- a voice-note confirmation reply from chat_turn (the "remember
  this: ..." path used to log only the owner's turn);
- a curiosity offered after a chat turn (used to be screen-only;
  V40.7: phrased by the brain, silent without one);
- a launch reminder (reminder_lines -> chat row);
- a task-list runner report (format_report -> chat row);
- log_chat_row itself, including its False return on a failed
  write — a failed write must still show the message, never
  silently drop it (proved at the GUI level below).

The two GUI tests need a display and skip plainly without one
(the test_gui.py smoke-test pattern: tk.Tk() raising TclError).
They patch gui.chat.log_chat_row BEFORE building the window so
the launch-time reminder/backup paths in WrenGui.__init__ also
write to the tmp log, never to the real runs/chat.jsonl.

Scrub-safe invented names only (Robin Hale); no personal names.
"""

import json
import sys
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod
from gui.app import WrenGui
from tools import tasks as tasksmod
from tools import tracker as trackermod


def _chat_paths(tmp_path):
    d = tmp_path / "wren"
    d.mkdir()
    return {
        "store": str(d / "memories.json"),
        "corrections": str(d / "corrections.json"),
        "people": str(d / "people.json"),
        "profile": str(d / "profile.json"),
        "switches": str(d / "switches.json"),
        "soak_state": str(d / "soak-state.json"),
        "chat_log": str(d / "chat.jsonl"),
        "last_cited": str(d / "last_cited.json"),
        "curiosities": str(d / "curiosities.json"),
        "processed": str(d / "processed.json"),
    }


def _log_rows(path):
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in
            p.read_text(encoding="utf-8").splitlines() if line.strip()]


# --- chat_turn: helper replies that used to vanish ---------------

def test_chat_turn_voice_note_reply_is_logged(tmp_path):
    """A "remember this: ..." turn: the owner's turn AND Wren's
    "Noted." reply are both in the chat log. Before the fix the
    reply was returned (and shown on screen) but never logged,
    so it vanished when the window closed."""
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn(
        "remember this: Robin Hale likes tea", paths)
    assert result["ok"] is True
    assert result["reply"] == "Noted."
    rows = _log_rows(paths["chat_log"])
    assert [r["speaker"] for r in rows] == ["owner", "helper"]
    assert rows[1]["text"] == "Noted."


def _write_curiosity(paths):
    Path(paths["curiosities"]).write_text(json.dumps({
        "curiosities": [{
            "id": 1, "topic": "woodworking",
            "question": "What wood does Robin Hale prefer?",
            "source": "test", "status": "open",
            "created": "2026-11-08", "cooldown_until": None,
            "answer": None, "last_asked": None}]}),
        encoding="utf-8")


def test_chat_turn_curiosity_offer_is_logged(tmp_path, monkeypatch):
    """A curiosity offered after a turn gets its own helper row,
    in the exact words the Chat tab shows. Before the fix it was
    screen-only. V40.7 Slice 2: the words are the BRAIN's — the
    curiosity row supplies the topic/fact, never the sentence —
    so the row is the brain's phrasing, and the row is marked
    asked only when the brain actually said something."""
    # No brain in this test env: the route call itself probes for
    # a model and can hang, so pin it to "no brain" (the existing
    # chat-turn tests do the same). The main reply is the plain
    # no-brain message; the curiosity phrasing is stubbed here.
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": None})
    brain_words = ("By the way — do you know what wood "
                   "Robin Hale likes best?")
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {"ok": True, "text": brain_words})
    paths = _chat_paths(tmp_path)
    _write_curiosity(paths)
    result = chatmod.chat_turn("hello there", paths)
    assert result["ok"] is True
    assert result["curiosity"] is not None
    assert result["curiosity"]["spoken"] == brain_words
    rows = _log_rows(paths["chat_log"])
    assert rows[-1]["speaker"] == "helper"
    assert rows[-1]["text"] == brain_words
    # No duplicate, and no fixed frame anywhere: the brain's
    # words, not "Something I am curious about".
    assert sum(1 for r in rows
               if "curious about" in r["text"].lower()) == 0
    assert sum(1 for r in rows if r["text"] == brain_words) == 1


def test_chat_turn_curiosity_silent_without_a_brain(tmp_path,
                                                    monkeypatch):
    """With no brain, a curiosity is NOT offered and NOT marked
    asked — the brain's silence is a decision, not a loss, and
    the curiosity stays to be offered again when a brain is
    loaded (V40.7 Slice 2)."""
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": None})
    paths = _chat_paths(tmp_path)
    _write_curiosity(paths)
    result = chatmod.chat_turn("hello there", paths)
    assert result["ok"] is True
    assert result["curiosity"] is None
    rows = _log_rows(paths["chat_log"])
    assert not any("Robin Hale" in r["text"] and
                   "wood" in r["text"] for r in rows)


# --- log_chat_row itself ------------------------------------------

def test_log_chat_row_writes_helper_row(tmp_path):
    log = tmp_path / "chat.jsonl"
    assert chatmod.log_chat_row("helper", "Backed up.", str(log)) is True
    rows = _log_rows(log)
    assert len(rows) == 1
    assert rows[0]["speaker"] == "helper"
    assert rows[0]["text"] == "Backed up."
    assert rows[0]["date"]


def test_log_chat_row_reports_failure_plainly(tmp_path):
    """A write that cannot happen returns False instead of
    raising or pretending — the caller still shows the message
    and says the chat write failed."""
    assert chatmod.log_chat_row(
        "helper", "Backed up.", str(tmp_path)) is False


# --- reminder notification path -----------------------------------

def test_reminder_notification_writes_chat_row(tmp_path):
    """The real reminder path: reminder_lines() finds a deadline
    due today, and that reminder text is stored as a helper chat
    row (the GUI launch path stores it first, then shows it —
    see the GUI test below for the wired-up version)."""
    projects = tmp_path / "projects"
    proj = projects / "shelf"
    proj.mkdir(parents=True)
    (proj / "deadlines.md").write_text(
        "- [ ] 2026-11-08: finish the shelf\n", encoding="utf-8")
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps(
        {"master": True,
         "reminders": True}), encoding="utf-8")
    lines = trackermod.reminder_lines(
        projects_dir=projects, today="2026-11-08",
        switches_path=switches)
    assert lines, "no reminder line for a deadline due today"
    log = tmp_path / "chat.jsonl"
    text = "Reminders:\n" + "\n".join(lines)
    assert chatmod.log_chat_row("helper", text, str(log)) is True
    rows = _log_rows(log)
    assert len(rows) == 1
    assert rows[0]["text"] == text
    assert "finish the shelf" in rows[0]["text"]


def test_reminder_surfaces(tmp_path):
    """A due reminder is surfaced — the tracker shows what is due."""
    projects = tmp_path / "projects"
    proj = projects / "shelf"
    proj.mkdir(parents=True)
    (proj / "deadlines.md").write_text(
        "- [ ] 2026-11-08: finish the shelf\n", encoding="utf-8")
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps(
        {"master": True, "reminders": True}), encoding="utf-8")
    lines = trackermod.reminder_lines(
        projects_dir=projects, today="2026-11-08",
        switches_path=switches)
    assert lines != []
    assert any("finish the shelf" in line for line in lines)


# --- task-list runner report path ---------------------------------

def test_task_runner_report_writes_chat_row(tmp_path):
    """The real runner path: run_list() on a tmp project, and the
    formatted report text is stored as a helper chat row (the GUI
    _task_list_done stores this same text first, then shows it —
    see the GUI test below)."""
    proj = tmp_path / "shelf"
    proj.mkdir(parents=True)
    (proj / "tasks.md").write_text(
        "- [ ] cut the sides\n- [ ] sand it down\n",
        encoding="utf-8")
    runs = tmp_path / "runs"
    runs.mkdir()
    report = tasksmod.run_list(
        "shelf", executor=lambda text, _d: {
            "ok": True, "tool": "stub", "note": "stub did it"},
        projects_dir=tmp_path, runs_dir=runs, today="2026-11-08")
    assert report["done"] == 2
    text = tasksmod.format_report(report)
    log = tmp_path / "chat.jsonl"
    assert chatmod.log_chat_row("helper", text, str(log)) is True
    rows = _log_rows(log)
    assert len(rows) == 1
    assert rows[0]["text"] == text
    assert "Done: 2" in rows[0]["text"]


# --- GUI wiring (needs a display; skips without one) --------------

def _patched_gui(tmp_path, monkeypatch):
    """Build WrenGui with log_chat_row redirected to a tmp log.
    Patched BEFORE construction, so the launch-time reminder /
    backup paths in __init__ also write to the tmp log, never to
    the real runs/chat.jsonl. Returns (root, app, log_path) or
    None when there is no display."""
    log = tmp_path / "chat.jsonl"
    real_log = chatmod.log_chat_row

    def _to_tmp(speaker, text, _path=None):
        return real_log(speaker, text, str(log))

    monkeypatch.setattr(chatmod, "log_chat_row", _to_tmp)
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        return root, app, log
    except Exception:
        try:
            root.destroy()
        except tk.TclError:
            pass
        raise


def test_notify_chat_stores_row_then_shows_it(tmp_path, monkeypatch):
    """_notify_chat (the V11 helper the GUI uses for every
    companion-initiated message): the row is in runs/chat.jsonl
    AND the same text is on screen in the Chat tab."""
    built = _patched_gui(tmp_path, monkeypatch)
    if built is None:
        return
    root, app, log = built
    try:
        assert app._notify_chat(
            "Wren", "Reminders:\nDue today — shelf: finish the shelf"
        ) is True
        rows = _log_rows(log)
        assert rows, "no chat row was stored"
        assert rows[-1]["speaker"] == "helper"
        assert "finish the shelf" in rows[-1]["text"]
        shown = app.chat_log.get("1.0", "end")
        assert "Due today — shelf: finish the shelf" in shown
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_task_list_done_writes_report_to_chat(tmp_path, monkeypatch):
    """_task_list_done with a finished run: the full report text
    is in the chat log AND in the Projects tab report box."""
    built = _patched_gui(tmp_path, monkeypatch)
    if built is None:
        return
    root, app, log = built
    try:
        rep = {"ok": True, "project": "shelf", "date": "2026-11-08",
               "started": "2026-11-08", "done": 1, "needs_you": 1,
               "failed": 0, "refused": 0,
               "lines": [{"text": "cut the sides", "status": "done",
                          "tool": "stub", "note": "stub did it"},
                         {"text": "order hinges", "status": "needs-you",
                          "tool": None,
                          "note": "buying needs you"}],
               "malformed": [], "stopped": False, "stop_reason": None,
               "error": None, "report_path": None}
        app._task_list_done(rep)
        root.update_idletasks()
        rows = _log_rows(log)
        assert rows, "no chat row was stored for the task run"
        assert rows[-1]["speaker"] == "helper"
        assert "Task list run — shelf — 2026-11-08" in rows[-1]["text"]
        assert "Done: 1, needs you: 1" in rows[-1]["text"]
        shown = app.task_report.get("1.0", "end")
        assert rows[-1]["text"] in shown
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
