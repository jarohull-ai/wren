"""Tests for the write-and-test place (Nov 14).

Wren writes a whole program to workbench/, tests it in the
sandbox, fixes it and tests again, until ONE clean run proves
it — and only then is it used for real. Everything here runs
against a tmp tree, never the live one.
"""

import json
from pathlib import Path

from tools import steps_engine as eng
from tools import write_and_test as wtmod

ON = {"master": True, "workbench": True}


def _tree(tmp_path):
    """A tmp tree shaped like the real one."""
    for sub in ("workbench", "workbench/downloads", "projects",
                "tools", "self"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    return tmp_path


def _record(root):
    path = root / "self" / "proven_programs.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _writer(*codes):
    """A stub writer: returns each code in turn, then "" (gives
    up). The failure argument is recorded for the test."""
    calls = {"n": 0, "failures": []}

    def write(purpose, failure=None):
        calls["failures"].append(failure)
        if calls["n"] < len(codes):
            code = codes[calls["n"]]
        else:
            code = ""
        calls["n"] += 1
        return code

    write.calls = calls
    return write


def test_loop_write_fail_fix_pass_proves(tmp_path):
    root = _tree(tmp_path)
    broken = "print(1 / 0)\n"
    fixed = "print('sorted 3 things')\n"
    writer = _writer(broken, fixed)
    result = wtmod.run_place("workbench/sort.py",
                             "sort things", writer=writer,
                             switches=ON, base=root)
    assert result.get("ok") is True, result
    assert result.get("outcome") == "proven", result
    assert result.get("attempts") == 2, result
    assert "proven" in result.get("report", "")
    # The failure went back to the writer, so the fix had
    # something to fix from.
    assert writer.calls["failures"][1], writer.calls
    assert "ZeroDivisionError" in str(writer.calls["failures"][1])
    proven, entry = wtmod.is_proven("workbench/sort.py", base=root)
    assert proven is True
    assert entry.get("proven_sha256")
    assert (root / "workbench" / "sort.py").read_text() == fixed
    assert _record(root)["workbench/sort.py"]["attempts"] == 2


def test_clean_first_try_proves_at_once(tmp_path):
    root = _tree(tmp_path)
    result = wtmod.run_place(
        "workbench/hello.py", "print hello",
        writer=_writer("print('hello')\n"),
        switches=ON, base=root)
    assert result.get("outcome") == "proven", result
    assert result.get("attempts") == 1, result
    proven, _entry = wtmod.is_proven("workbench/hello.py",
                                     base=root)
    assert proven is True


def test_proven_clears_when_the_program_changes(tmp_path):
    root = _tree(tmp_path)
    wtmod.run_place("workbench/hello.py", "print hello",
                    writer=_writer("print('hello')\n"),
                    switches=ON, base=root)
    assert wtmod.is_proven("workbench/hello.py", base=root)[0] is True
    wtmod.write_program("workbench/hello.py",
                        "print('hello again')\n", base=root)
    assert wtmod.is_proven("workbench/hello.py", base=root)[0] is False


def test_unchanged_give_up_names_the_sandbox_reason(tmp_path):
    # V36 (doing test, Nov 18): the writer writes the same
    # socket program twice — the sandbox refuses the import,
    # and the loop stops. The reply must say WHY it stopped
    # (the sandbox rule), not just "not proven".
    root = _tree(tmp_path)
    code = ("import socket\n"
            "print(socket.create_connection(('example.com', 80), 5))\n")
    result = wtmod.run_place(
        "workbench/check.py", "check whether example.com is up",
        writer=_writer(code, code), switches=ON, base=root)
    assert result.get("outcome") == "unchanged", result
    assert "socket" in result.get("report", ""), result
    assert "not proven" in result.get("report", ""), result


def test_sandbox_still_enforced_inside_the_place(tmp_path):
    root = _tree(tmp_path)
    for bad in ("import socket\nprint('x')\n",
                "import subprocess\nprint('x')\n",
                "eval('1+1')\n"):
        wtmod.write_program("workbench/bad.py", bad, base=root)
        result = wtmod.test_program("workbench/bad.py", base=root,
                                    switches=ON)
        assert result.get("refused"), (bad, result)
        assert result.get("proven") is not True
        assert wtmod.is_proven("workbench/bad.py", base=root)[0] \
            is False


def test_identical_rerun_is_refused_not_run_silently(tmp_path):
    root = _tree(tmp_path)
    wtmod.write_program("workbench/broken.py", "print(1 / 0)\n",
                        base=root)
    first = wtmod.test_program("workbench/broken.py", base=root,
                               switches=ON)
    assert first.get("returncode") != 0, first
    second = wtmod.test_program("workbench/broken.py", base=root,
                                switches=ON)
    assert second.get("refused"), second
    assert "already tested" in second["refused"]
    # The loop stops on the same program, it does not spin.
    result = wtmod.run_place(
        "workbench/broken.py", "do the thing",
        writer=_writer("print(1 / 0)\n"), switches=ON, base=root)
    assert result.get("outcome") == "unchanged", result
    assert "already tested" in result.get("report", "")


def test_give_up_is_said_plainly(tmp_path):
    root = _tree(tmp_path)
    writer = _writer("print(1 / 0)\n", "")
    result = wtmod.run_place("workbench/hard.py", "do the thing",
                             writer=writer, switches=ON, base=root)
    assert result.get("ok") is False, result
    assert result.get("outcome") == "gave-up", result
    assert "gave up" in result.get("report", "")
    assert wtmod.is_proven("workbench/hard.py", base=root)[0] \
        is False


def test_gates_refuse_plainly(tmp_path):
    root = _tree(tmp_path)
    wtmod.write_program("workbench/hello.py", "print('hi')\n",
                        base=root)
    for switches in ({"master": False, "workbench": True},
                     {"master": True, "workbench": False}):
        result = wtmod.test_program("workbench/hello.py", base=root,
                                    switches=switches)
        assert result.get("refused"), (switches, result)
        assert wtmod.is_proven("workbench/hello.py", base=root)[0] \
            is False
    # A gate refusal stops the loop at once — nothing the
    # writer can fix, so no second attempt.
    result = wtmod.run_place(
        "workbench/hello.py", "print hello",
        writer=_writer("print('hi')\n"),
        switches={"master": True, "workbench": False}, base=root)
    assert result.get("outcome") == "refused", result


def test_write_validation(tmp_path):
    root = _tree(tmp_path)
    for bad in ("/tmp/evil.py", "../escape.py", "notes.txt",
                "workbench/downloads/x.py", "tools/x.py",
                "self/x.py"):
        result = wtmod.write_program(bad, "print('x')\n", base=root)
        assert result.get("ok") is False, (bad, result)
    ok = wtmod.write_program("workbench/good.py", "print('x')\n",
                             base=root)
    assert ok.get("ok") is True, ok
    assert ok.get("ref") == "workbench/good.py"
    ok = wtmod.write_program("projects/sub/good.py",
                             "print('x')\n", base=root)
    assert ok.get("ref") == "projects/sub/good.py", ok


def test_attempt_summary_says_what_happened(tmp_path):
    root = _tree(tmp_path)
    assert "no program called" in wtmod.attempt_summary(
        "workbench/new.py", base=root)
    wtmod.write_program("workbench/fresh.py", "print('x')\n",
                        base=root)
    assert "not been tested" in wtmod.attempt_summary(
        "workbench/fresh.py", base=root)
    wtmod.write_program("workbench/broken.py", "print(1 / 0)\n",
                        base=root)
    wtmod.test_program("workbench/broken.py", base=root,
                       switches=ON)
    summary = wtmod.attempt_summary("workbench/broken.py",
                                    base=root)
    assert "not proven" in summary
    assert "ZeroDivisionError" in summary


def test_chat_door_test_status_and_write(tmp_path):
    root = _tree(tmp_path)
    assert wtmod.handle_chat_turn("what time is it", switches=ON,
                                  base=root) is None
    assert wtmod.handle_chat_turn("run workbench/x.py",
                                  switches=ON, base=root) is None
    wtmod.write_program("workbench/hello.py", "print('hi')\n",
                        base=root)
    reply = wtmod.handle_chat_turn("test workbench/hello.py",
                                   switches=ON, base=root)
    assert reply is not None and "proven" in reply, reply
    reply = wtmod.handle_chat_turn("is workbench/hello.py proven",
                                   switches=ON, base=root)
    assert "is proven" in reply, reply
    reply = wtmod.handle_chat_turn(
        "write a program to print hello and test it first",
        switches=ON, base=root,
        writer=_writer("print('hello')\n"))
    assert reply is not None and "proven" in reply, reply


def test_chat_door_parses_name_and_purpose(tmp_path):
    root = _tree(tmp_path)
    ref, purpose = wtmod.parse_write_request(
        "write a program to sort my photos into folders by date")
    assert ref == "workbench/sort_photos_folders_date.py", ref
    assert purpose == "sort my photos into folders by date", purpose
    ref, purpose = wtmod.parse_write_request(
        "make a program called tidy that tidies the downloads")
    assert ref == "workbench/tidy.py", ref
    ref, purpose = wtmod.parse_write_request(
        "write a program to count files and test it first")
    assert purpose == "count files", purpose
    assert wtmod.parse_write_request("write an article about dogs") \
        == (None, None)
    # V36 (doing test, Nov 18): "write a little script that..."
    # is the way she asks it — the door must hear the little
    # words in between, not only "write a program to ...".
    ref, purpose = wtmod.parse_write_request(
        "write a little script that checks whether example.com "
        "is up")
    assert ref is not None and ref.endswith(".py"), ref
    assert "example.com" in purpose, purpose
    ref, purpose = wtmod.parse_write_request(
        "write me a little program to add two numbers")
    assert ref is not None and ref.endswith(".py"), ref
    ref, purpose = wtmod.parse_write_request(
        "write a python script that lists files")
    assert ref is not None and ref.endswith(".py"), ref
    kind, ref = wtmod.parse_test_request("test workbench/x.py")
    assert (kind, ref) == ("test", "workbench/x.py")
    kind, ref = wtmod.parse_test_request(
        "is workbench/x.py proven")
    assert (kind, ref) == ("status", "workbench/x.py")


def test_steps_engine_tool_writes_and_tests(tmp_path, monkeypatch):
    root = _tree(tmp_path)
    # The executor runs against the live tree, like the
    # workbench tool — point the place at the tmp tree.
    monkeypatch.setattr(wtmod, "BASE", root)
    step = {"text": "Write and test a program that prints hello, "
                    "workbench/hello.py (tool: write_and_test)",
            "tool": "write_and_test"}
    result = eng.default_execute_step(
        step, str(root), switches=ON,
        writer=_writer("print('hello')\n"))
    assert result.get("ok") is True, result
    assert result.get("tool") == "write_and_test"
    assert result.get("verified") is True, result
    assert wtmod.is_proven("workbench/hello.py", base=root)[0] \
        is True


def test_steps_engine_tool_names_the_program(tmp_path, monkeypatch):
    root = _tree(tmp_path)
    monkeypatch.setattr(wtmod, "BASE", root)
    step = {"text": "Write and test a program that does the thing "
                    "(tool: write_and_test)",
            "tool": "write_and_test"}
    result = eng.default_execute_step(step, str(root), switches=ON,
                                      writer=_writer("print(1)\n"))
    assert result.get("ok") is False, result
    assert "no program was named" in result.get("note", "")


def test_capabilities_teach_when_to_use_it():
    from tools import capabilities as capmod
    summary = capmod.build_capabilities_summary()
    assert "write-and-test place" in summary
    assert "one clean run proves it" in summary
    answer = capmod.capabilities_answer()
    assert "write-and-test place" in answer
    assert "giving it up" in answer or "give it up" in answer


def test_no_new_switch():
    from gui import switches_info
    keys = [e["key"] for e in switches_info.SWITCHES]
    assert "write_and_test" not in keys
    # 58, not 57: the Machine learning switch (Nov 15, Stage 2)
    # added one since this count was written.
    assert len(switches_info.SWITCHES) == 62
    assert "write_and_test" in eng.KNOWN_TOOLS
