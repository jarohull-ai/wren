"""Project-note extraction switch (parity G1) + change-of-mind
line (parity G3).

G1: the extraction pass that files a project turn's decisions in
the project note must be gated behind the project_note_extract
switch (default OFF), like the other three builds. Before this
fix the pass ran on every project turn with no way to turn it off.
G3: the history block must close with the change-of-mind line —
the quoted words are what was said then, not a rule.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import main as mainmod  # noqa: E402
from gui import chat as chatmod  # noqa: E402
from gui import switches_info  # noqa: E402
from tools import history_search  # noqa: E402
from tools import project_note as projectmod  # noqa: E402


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


def _set_project(tmp_path):
    note = tmp_path / "current_project.md"
    projectmod.set_current("coop", "Chicken coop",
                           path=note,
                           projects_dir=tmp_path / "projects")
    return note


def test_extract_switch_off_by_default():
    assert mainmod._DEFAULT_SWITCHES["project_note_extract"] is False
    assert switches_info._DEFAULTS["project_note_extract"] is False
    keys = [s["key"] for s in switches_info.SWITCHES]
    assert "project_note_extract" in keys


def test_gui_chat_turn_skips_extraction_when_switch_off(
        monkeypatch, tmp_path):
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {"ok": True, "text": "canned reply"})
    note = _set_project(tmp_path)
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH", note)
    calls = []
    monkeypatch.setattr(
        chatmod.note_extract, "extract_updates",
        lambda *a, **kw: calls.append(1) or [])
    monkeypatch.setattr(
        chatmod.projectmod, "write_note_updates",
        lambda *a, **kw: [])
    paths = _chat_paths(tmp_path)
    # No switches file at all: the default (OFF) must apply.
    result = chatmod.chat_turn("the coop walls are plywood", paths)
    assert result["ok"] is True
    assert calls == []


def test_gui_chat_turn_runs_extraction_when_switch_on(
        monkeypatch, tmp_path):
    # A brain is routed (not just generated) — see test_gui.py:
    # chat_turn checks brain.route() first, and with no brain on
    # disk it takes the rule-only echo without ever calling
    # generate or running extraction.
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {"ok": True, "text": "canned reply"})
    note = _set_project(tmp_path)
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH", note)
    calls = []
    monkeypatch.setattr(
        chatmod.note_extract, "extract_updates",
        lambda *a, **kw: calls.append(1) or [])
    monkeypatch.setattr(
        chatmod.projectmod, "write_note_updates",
        lambda *a, **kw: [])
    paths = _chat_paths(tmp_path)
    Path(paths["switches"]).write_text(
        json.dumps({"project_note_extract": True}), encoding="utf-8")
    result = chatmod.chat_turn("the coop walls are plywood", paths)
    assert result["ok"] is True
    assert calls == [1]


def test_history_block_ends_with_change_of_mind_line():
    turns = [{"date": "2026-11-09", "speaker": "helper",
              "text": "I said the walls are plywood."}]
    block = history_search.format_history_block(turns)
    assert "say so plainly instead of guessing" in block
    assert "what was said then, not a rule you must keep" in block
    assert "You may change your mind when you have a better reason." \
        in block
