"""Tests for the ask-a-spreadsheet wiring (Nov 14 sweep fix):
tools/spreadsheet.py had no path in — no chat words, no step
tool. What is proven here:

  * the parser finds the file and the question in a step or a
    chat turn, and a bare filename resolves against the tree;
  * the steps-engine "spreadsheet" tool answers a real
    question against a real CSV with DuckDB, showing the SQL;
  * the chat door answers the same question in both talk
    paths, and a turn that only names a file ("open
    budget.csv") falls through to the brain;
  * the brain coder is the loaded brain in production — here
    a stub writes the SQL, and the read-only guard still
    refuses a writing query.

DuckDB and openpyxl are installed in the sandbox. All file
use is in temp dirs.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import spreadsheet as sheet  # noqa: E402
from tools import steps_engine as eng  # noqa: E402
import main as mainmod  # noqa: E402

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": False, "background_jobs": True}

CSV = ("product,revenue\n"
       "Widget,120\n"
       "Gadget,340\n"
       "Widget,80\n")


def _csv(tmp_path, name="budget.csv"):
    path = tmp_path / name
    path.write_text(CSV, encoding="utf-8")
    return path


def _stub_coder(question, columns):
    """The SQL writer, standing in for the loaded brain. The
    spreadsheet is exposed to the query as a view named data."""
    return ("SELECT product, SUM(revenue) AS total FROM data "
            "GROUP BY product ORDER BY total DESC LIMIT 1")


def _switches_file(tmp_path):
    path = tmp_path / "switches.json"
    path.write_text(json.dumps({"master": True}),
                    encoding="utf-8")
    return path


# --- The parser ------------------------------------------------------

def test_parse_step_finds_file_and_question(tmp_path):
    path = _csv(tmp_path)
    parsed = sheet.parse_step(
        "ask %s which product made the most money" % path)
    assert parsed["path"] == str(path)
    assert parsed["question"] == \
        "which product made the most money"
    assert parsed["error"] is None


def test_parse_step_strips_the_tool_marker():
    parsed = sheet.parse_step(
        "Ask budget.csv which product made the most money "
        "(tool: spreadsheet)")
    assert parsed["path"] == "budget.csv"
    assert "(tool:" not in parsed["question"]
    assert parsed["question"] == \
        "which product made the most money"


def test_parse_step_no_file_is_not_a_spreadsheet_turn():
    parsed = sheet.parse_step("tell me about the weather")
    assert parsed["path"] is None
    assert parsed["question"] is None


def test_parse_step_file_with_no_question_says_so():
    parsed = sheet.parse_step("budget.csv")
    assert parsed["path"] == "budget.csv"
    assert parsed["question"] is None
    assert parsed["error"]


def test_brain_coder_refuses_plainly_with_no_brain(monkeypatch):
    # No brain loaded: the coder says so plainly, never
    # invents SQL. The brain module is imported lazily inside
    # brain_coder, so its generate is stubbed to fail here.
    from tools import brain as brainmod

    def _no_model(*a, **k):
        raise RuntimeError("no model loaded")

    monkeypatch.setattr(brainmod, "switch_block", lambda: None)
    monkeypatch.setattr(brainmod, "generate", _no_model)
    assert sheet.brain_coder("which product?", ["product"]) == ""


# --- The steps-engine tool -------------------------------------------

def test_steps_spreadsheet_answers_with_real_duckdb(tmp_path):
    path = _csv(tmp_path)
    result = eng.default_execute_step(
        {"text": "Ask %s which product made the most money"
                 % path, "tool": "spreadsheet"},
        str(tmp_path), 1, switches=dict(ON),
        coder=_stub_coder)
    assert result["ok"] is True
    assert result["verified"] is True
    assert "Gadget" in result["read_back"]
    assert "340" in result["read_back"]
    # The SQL is shown, never hidden.
    assert "SELECT product" in result["read_back"]


def test_steps_spreadsheet_missing_file_refuses_plainly(tmp_path):
    result = eng.default_execute_step(
        {"text": "Ask nosuch.csv which product made the most "
                 "money", "tool": "spreadsheet"},
        str(tmp_path), 1, switches=dict(ON),
        coder=_stub_coder)
    assert result["ok"] is False
    assert "can't find" in result["note"].lower() \
        or "not found" in result["note"].lower()


def test_steps_spreadsheet_writing_sql_is_refused(tmp_path):
    path = _csv(tmp_path)
    result = eng.default_execute_step(
        {"text": "Ask %s delete everything" % path,
         "tool": "spreadsheet"},
        str(tmp_path), 1, switches=dict(ON),
        coder=lambda q, c: "DELETE FROM data")
    assert result["ok"] is False
    assert "read-only" in result["note"].lower()


# --- The chat door ---------------------------------------------------

def test_chat_answers_in_cli_path(tmp_path, monkeypatch):
    path = _csv(tmp_path)
    monkeypatch.setattr(sheet, "brain_coder", _stub_coder)
    reply = mainmod._handle_command_turn(
        "ask %s which product made the most money" % path,
        fm.empty_store(), fm.empty_people(), fm.empty_profile(),
        "2026-11-14", dict(ON))
    assert reply is not None
    assert "Gadget" in reply
    assert "340" in reply
    assert "SELECT product" in reply


def test_chat_file_only_turn_falls_through(tmp_path, monkeypatch):
    path = _csv(tmp_path)
    monkeypatch.setattr(sheet, "brain_coder", _stub_coder)
    # "open budget.csv" is a file turn, not a question — it
    # falls through to the brain (None here), never a guessed
    # spreadsheet answer. The file is named by its path: a
    # bare name that is not in the library fires the
    # missing-file door ("There is no file called
    # budget.csv.") before the turn ever reaches the
    # spreadsheet door, and the door is right — the file
    # really is not in Wren's file area. Named by its path,
    # the door sees the real file and stays quiet, and the
    # spreadsheet door still falls through: a file named
    # with nothing asked about it is a file turn, not a
    # spreadsheet question.
    assert mainmod._handle_command_turn(
        "open %s" % path, fm.empty_store(), fm.empty_people(),
        fm.empty_profile(), "2026-11-14", dict(ON)) is None


def test_chat_missing_file_says_so_in_cli_path(tmp_path,
                                               monkeypatch):
    monkeypatch.setattr(sheet, "brain_coder", _stub_coder)
    reply = mainmod._handle_command_turn(
        "ask nosuch.csv which product made the most money",
        fm.empty_store(), fm.empty_people(), fm.empty_profile(),
        "2026-11-14", dict(ON))
    assert reply is not None
    assert "can't find" in reply.lower() \
        or "not found" in reply.lower()


def test_chat_answers_in_gui_path(tmp_path, monkeypatch):
    path = _csv(tmp_path)
    monkeypatch.setattr(sheet, "brain_coder", _stub_coder)
    switches = _switches_file(tmp_path)
    reply = chatmod._handle_command_turn(
        "ask %s which product made the most money" % path,
        fm.empty_store(), fm.empty_people(), "2026-11-14",
        paths={"switches": str(switches)})
    assert reply is not None
    assert "Gadget" in reply


def test_chat_ordinary_turn_falls_through(tmp_path, monkeypatch):
    monkeypatch.setattr(sheet, "brain_coder", _stub_coder)
    assert mainmod._handle_command_turn(
        "tell me about the weather", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(ON)) is None
