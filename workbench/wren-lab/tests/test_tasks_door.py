"""Tasks in chat (Phase 2 live test, Nov 21, 2026).

"Add a task: buy milk" and "What is on my task list?" had no
deterministic handler: the add fell to the brain (which cannot
write tasks.md — the task was never added) and the list
question was answered with how-to steps instead of the list.
Both are answered here, deterministically, against a temp
tree — never the dev self/ or projects/.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import tasks_door as td  # noqa: E402


def _tree(tmp_path):
    (tmp_path / "projects" / "personal").mkdir(parents=True)
    (tmp_path / "projects" / "chicken-coop").mkdir(parents=True)
    return tmp_path


def test_add_goes_on_the_personal_list(tmp_path):
    base = _tree(tmp_path)
    reply = td.handle_chat_turn("Add a task: buy milk", base=base)
    assert reply == "Added to your personal list: buy milk.", reply
    text = (base / "projects" / "personal" / "tasks.md").read_text()
    assert "buy milk" in text


def test_add_names_a_project(tmp_path):
    base = _tree(tmp_path)
    reply = td.handle_chat_turn(
        "add buy plywood to the chicken-coop task list", base=base)
    assert reply == ("Added to your chicken coop list: buy plywood."), \
        reply
    assert "buy plywood" in (
        base / "projects" / "chicken-coop" / "tasks.md").read_text()
    assert not (base / "projects" / "personal" / "tasks.md").exists()


def test_add_to_my_tasks_and_to_my_task_list(tmp_path):
    base = _tree(tmp_path)
    assert td.handle_chat_turn("add buy milk to my tasks",
                               base=base) is not None
    assert td.handle_chat_turn("add buy eggs to my task list",
                               base=base) is not None
    text = (base / "projects" / "personal" / "tasks.md").read_text()
    assert "buy milk" in text and "buy eggs" in text


def test_add_with_no_task_asks_what(tmp_path):
    base = _tree(tmp_path)
    assert td.handle_chat_turn("Add a task:", base=base) == \
        "What should I put on the list?"
    assert td.handle_chat_turn("add a task to my project",
                               base=base) == \
        "What should I put on the list?"
    assert not (base / "projects" / "personal" / "tasks.md").exists()


def test_add_negated_adds_nothing(tmp_path):
    base = _tree(tmp_path)
    assert td.handle_chat_turn(
        "don't add buy milk to my task list", base=base) is None
    assert not (base / "projects" / "personal" / "tasks.md").exists()


def test_list_empty_then_full(tmp_path):
    base = _tree(tmp_path)
    assert td.handle_chat_turn("What is on my task list?",
                               base=base) == \
        "No tasks on your personal list yet."
    td.handle_chat_turn("Add a task: buy milk", base=base)
    td.handle_chat_turn("Add a task: buy eggs", base=base)
    reply = td.handle_chat_turn("What is on my task list?",
                                base=base)
    assert reply == ("On your personal list:\n"
                     "0. [ ] buy milk\n1. [ ] buy eggs"), reply
    assert td.handle_chat_turn("list my tasks", base=base) == reply


def test_list_names_a_project(tmp_path):
    base = _tree(tmp_path)
    td.handle_chat_turn("add buy plywood to the chicken-coop "
                        "task list", base=base)
    reply = td.handle_chat_turn(
        "What is on the chicken-coop task list?", base=base)
    assert reply == ("On your chicken coop list:\n"
                     "0. [ ] buy plywood"), reply
    assert td.handle_chat_turn("What is on my task list?",
                               base=base) == \
        "No tasks on your personal list yet."


def test_done_marks_it_done(tmp_path):
    base = _tree(tmp_path)
    td.handle_chat_turn("Add a task: buy milk", base=base)
    td.handle_chat_turn("Add a task: buy eggs", base=base)
    reply = td.handle_chat_turn("task 1 is done", base=base)
    assert reply == ("Done — task 1 is marked done on your "
                     "personal list."), reply
    listed = td.handle_chat_turn("What is on my task list?",
                                 base=base)
    assert "buy milk" in listed and "buy eggs" not in listed


def test_day_asks_and_help_fall_through(tmp_path):
    base = _tree(tmp_path)
    for text in ("what's on my list today",
                 "run my tasks for today",
                 "How do I add a task?",
                 "Teach me how to use the Tasks screen",
                 "what is the capital of France",
                 "hello there"):
        assert td.handle_chat_turn(text, base=base) is None, text


def test_never_raises(tmp_path, monkeypatch):
    assert td.handle_chat_turn(None, base=tmp_path) is None
    assert td.handle_chat_turn("", base=tmp_path) is None
    # No base passed means the live tree (the GUI calls chat_turn
    # with no paths, and _tree_base returns None for exactly that)
    # — the door defaults to the module's own tree, exactly like
    # the agenda door (D16). The test pins that tree to tmp so
    # the live list is never touched.
    import tools.tasks as _tasksmod
    monkeypatch.setattr(_tasksmod, "BASE", tmp_path)
    reply = td.handle_chat_turn("add a task: buy milk", base=None)
    assert reply == "Added to your personal list: buy milk."
    assert (tmp_path / "projects" / "personal" / "tasks.md").exists()
