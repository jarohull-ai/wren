"""Tests for audit gap 1: Ask my files reachable from chat and
from the Memory tab (Wren PC).

What is proven here:
  * detection is narrow — a question clearly about the owner's
    papers routes to the library; a statement, a teaching turn,
    a bare library operation, and a general question do not;
  * a question naming a file that is actually in the index
    routes too — but a short one-word file name never counts
    on its own;
  * the chat branch answers from the library with a real quote
    and citation, abstains plainly when the papers do not have
    it, and falls through to the brain (None) when the switch
    is off or the turn is not a document question;
  * the same branch runs in the CLI talk path and in the GUI
    chat path;
  * the Memory tab's Document library section asks, reports
    status, scans, and says plainly that the switch is off —
    driven through the real window under Xvfb.

All file use is in temp dirs. The real library index, the real
memory store, and the real switches file are never touched.
Every example is invented — never real personal data.
Genderless language throughout.
"""

import json
import sys
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod  # noqa: E402
from gui import switches_info  # noqa: E402
from gui.app import WrenGui  # noqa: E402
from tools import document_library as lib  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
import main as mainmod  # noqa: E402


def _build_library(tmp_path, files):
    """A small scanned library in a temp dir. Returns
    (db_path, config, docs_folder)."""
    docs = tmp_path / "docs"
    docs.mkdir()
    for name, text in files.items():
        (docs / name).write_text(text, encoding="utf-8")
    config = {"folders": [str(docs)],
              "max_file_bytes": lib.MAX_FILE_BYTES}
    db = tmp_path / "library.db"
    report = lib.scan_library(db_path=db, config=config,
                              folders=[str(docs)])
    assert report["indexed"] == len(files), report
    return db, config, docs


def _switches(tmp_path, ask_on=True):
    """A temp switches file with master on and ask_my_files as
    given. Returns the path."""
    path = tmp_path / "switches.json"
    path.write_text(json.dumps(
        {"master": True, "ask_my_files": ask_on}),
        encoding="utf-8")
    return path


# --- Detection: explicit library words ---------------------------

def test_detection_explicit_phrase_question_routes():
    assert lib.is_document_question(
        "what does my document say about the fence?")
    assert lib.is_document_question(
        "what do my notes say about the cleaner?")
    assert lib.is_document_question(
        "what is in my files about the roof?")
    assert lib.is_document_question(
        "according to my papers, when is the rent due?")


def test_detection_imperative_lookup_routes():
    assert lib.is_document_question(
        "check my files for the fence quote")
    assert lib.is_document_question(
        "look in my documents for the warranty")
    assert lib.is_document_question(
        "search my papers for the lease date")


def test_detection_statement_does_not_route():
    assert not lib.is_document_question(
        "I put the fence quote in my documents")
    assert not lib.is_document_question(
        "my files are a mess today")


def test_detection_general_question_does_not_route():
    assert not lib.is_document_question("what is the fence quote?")
    assert not lib.is_document_question("how are you?")
    assert not lib.is_document_question("")


def test_detection_teaching_turn_does_not_route():
    assert not lib.is_document_question(
        "remember that the fence quote is in my documents")
    assert not lib.is_document_question(
        "note that my files say the roof was fixed")


def test_detection_bare_operation_does_not_route():
    assert not lib.is_document_question("scan my library")
    assert not lib.is_document_question("please scan the library")
    assert not lib.is_document_question("list my folders")
    assert not lib.is_document_question("add a folder")


def test_detection_operation_with_a_question_routes():
    assert lib.is_document_question(
        "can you scan my documents for the fence quote?")


# --- Detection: naming a file that is in the index ---------------

def test_detection_named_file_in_index_routes(tmp_path):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    assert lib.is_document_question(
        "what does the fence quote say?",
        db_path=db, config=config)


def test_detection_short_one_word_file_name_never_routes(tmp_path):
    db, config, _docs = _build_library(
        tmp_path, {"tax.txt":
                   "The tax rate is 5 percent.\n"})
    assert not lib.is_document_question(
        "what is the tax rate?", db_path=db, config=config)


def test_detection_long_one_word_file_name_routes(tmp_path):
    db, config, _docs = _build_library(
        tmp_path, {"warranty.txt":
                   "The warranty lasts two years.\n"})
    assert lib.is_document_question(
        "what does the warranty say?",
        db_path=db, config=config)


def test_detection_named_file_not_in_index_does_not_route(tmp_path):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    assert not lib.is_document_question(
        "what does the shed roof say?",
        db_path=db, config=config)


# --- Chat branch: answers, abstention, fall-through --------------

def test_chat_branch_answers_from_library_with_quote(tmp_path):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    # The question shares two content words with the passage
    # (fence, quote). One shared word alone is not evidence by
    # the library's design — see _sentence_score — so a
    # one-word question would honestly abstain instead.
    reply = lib.handle_chat_turn(
        "what does the fence quote say?",
        db_path=db, config=config, switch_on=True)
    assert reply is not None
    assert "$1,200" in reply
    assert "fence quote" in reply


def test_chat_branch_abstains_plainly_when_papers_lack_it(tmp_path):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    reply = lib.handle_chat_turn(
        "what do my documents say about the shed roof?",
        db_path=db, config=config, switch_on=True)
    assert reply is not None
    assert reply.startswith("I don't have that in your documents.")


def test_chat_branch_switch_off_falls_through(tmp_path):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    assert lib.handle_chat_turn(
        "what does my document say about the fence?",
        db_path=db, config=config, switch_on=False) is None


def test_chat_branch_general_question_falls_through(tmp_path):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    assert lib.handle_chat_turn(
        "how are you?", db_path=db, config=config,
        switch_on=True) is None


def test_chat_branch_broken_library_is_a_plain_sentence(tmp_path):
    missing = tmp_path / "no-such-dir" / "library.db"
    reply = lib.handle_chat_turn(
        "what does my document say about the fence?",
        db_path=missing, switch_on=True)
    assert isinstance(reply, str)
    assert "could not check" in reply or \
        "don't have that in your documents" in reply


# --- The same branch in both chat paths ---------------------------

def test_cli_talk_path_routes_document_question(tmp_path,
                                              monkeypatch):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    monkeypatch.setattr(lib, "DEFAULT_DB_PATH", db)
    reply = mainmod._handle_command_turn(
        "what does the fence quote say?",
        fm.empty_store(), fm.empty_people(),
        fm.empty_profile(), "2026-11-11",
        {"ask_my_files": True})
    assert reply is not None
    assert "$1,200" in reply


def test_cli_talk_path_switch_off_falls_through(tmp_path,
                                               monkeypatch):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    monkeypatch.setattr(lib, "DEFAULT_DB_PATH", db)
    assert mainmod._handle_command_turn(
        "what does the fence quote say?",
        fm.empty_store(), fm.empty_people(),
        fm.empty_profile(), "2026-11-11",
        {"ask_my_files": False}) is None


def test_gui_chat_path_routes_document_question(tmp_path,
                                              monkeypatch):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    monkeypatch.setattr(lib, "DEFAULT_DB_PATH", db)
    switches = _switches(tmp_path, ask_on=True)
    reply = chatmod._handle_command_turn(
        "what does the fence quote say?",
        fm.empty_store(), fm.empty_people(), "2026-11-11",
        paths={"switches": str(switches)})
    assert reply is not None
    assert "$1,200" in reply


def test_gui_chat_path_switch_off_falls_through(tmp_path,
                                               monkeypatch):
    db, config, _docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    monkeypatch.setattr(lib, "DEFAULT_DB_PATH", db)
    switches = _switches(tmp_path, ask_on=False)
    assert chatmod._handle_command_turn(
        "what does the fence quote say?",
        fm.empty_store(), fm.empty_people(), "2026-11-11",
        paths={"switches": str(switches)}) is None


# --- Memory tab: Document library section (real window) ----------

def _window_with_library(tmp_path, monkeypatch, ask_on=True):
    """Build the real window with the library and switches
    pointed at temp dirs. Returns (root, app, docs)."""
    db, config, docs = _build_library(
        tmp_path, {"fence quote.txt":
                   "The fence quote is $1,200 for cedar.\n"})
    cfg_path = tmp_path / "library.json"
    cfg_path.write_text(json.dumps(config), encoding="utf-8")
    switches = _switches(tmp_path, ask_on=ask_on)
    monkeypatch.setattr(lib, "DEFAULT_DB_PATH", db)
    monkeypatch.setattr(lib, "DEFAULT_CONFIG_PATH", cfg_path)
    monkeypatch.setattr(lib, "SELF_DIR", tmp_path)
    monkeypatch.setattr(switches_info, "SWITCHES_FILE", switches)
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    root.withdraw()
    app = WrenGui(root)
    root.update_idletasks()
    return root, app, docs


def test_memory_tab_library_ask_answers_from_documents(
        tmp_path, monkeypatch):
    root, app, _docs = _window_with_library(
        tmp_path, monkeypatch, ask_on=True)
    try:
        app.lib_query.insert(0, "what does the fence quote say?")
        app._library_ask()
        shown = app.mem_out.get("1.0", "end")
        assert "$1,200" in shown
        assert "fence quote" in shown
        assert "Document library" in app.lib_status.cget("text") \
            or "files indexed" in app.lib_status.cget("text")
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_memory_tab_library_status_and_scan(tmp_path, monkeypatch):
    root, app, _docs = _window_with_library(
        tmp_path, monkeypatch, ask_on=True)
    try:
        app._library_status()
        shown = app.mem_out.get("1.0", "end")
        assert "1 files indexed" in shown
        assert "Ask my files switch: ON" in shown
        app._library_scan()
        shown = app.mem_out.get("1.0", "end")
        # A rescan of an unchanged library indexes nothing new —
        # the CLI's own wording says so, with the file unchanged.
        assert "1 unchanged" in shown
        app._library_list()
        shown = app.mem_out.get("1.0", "end")
        assert "docs" in shown
        app._library_embed()
        shown = app.mem_out.get("1.0", "end")
        assert "Embedded 1 chunks" in shown
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_memory_tab_library_ask_switch_off_says_so(
        tmp_path, monkeypatch):
    root, app, _docs = _window_with_library(
        tmp_path, monkeypatch, ask_on=False)
    try:
        app.lib_query.insert(0, "what does the fence quote say?")
        app._library_ask()
        shown = app.mem_out.get("1.0", "end")
        assert "Ask my files is OFF" in shown
        assert "$1,200" not in shown
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
