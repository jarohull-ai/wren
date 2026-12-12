"""Tests for the sandboxed runner (audit gap G2).

The sandbox runs Wren-written scripts from workbench/ or
projects/ with a static scan, a scratch working directory, an
isolated interpreter, a scrubbed environment, a timeout, and
capped output. Everything here runs against a tmp tree, never
the live one.
"""

import os
from pathlib import Path

import pytest

from tools import sandbox as sbmod


def _tree(tmp_path):
    """A tmp tree shaped like the real one."""
    for sub in ("workbench", "workbench/downloads", "projects",
                "tools", "self"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    return tmp_path


def _write(root, rel, text):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_plain_script_runs_and_writes_into_scratch(tmp_path):
    root = _tree(tmp_path)
    _write(root, "workbench/sort.py",
           "print('sorted 3 things')\n"
           "open('out.txt', 'w').write('done\\n')\n")
    result = sbmod.run_script("workbench/sort.py", base=root)
    assert result.get("returncode") == 0, result
    assert "sorted 3 things" in result.get("stdout", "")
    scratch = Path(result["sandbox_dir"])
    assert (scratch / "out.txt").read_text() == "done\n"
    # The original is never modified by the run, and no output
    # file lands next to it.
    assert (root / "workbench" / "sort.py").read_text() == (
        "print('sorted 3 things')\n"
        "open('out.txt', 'w').write('done\\n')\n")
    assert not (root / "workbench" / "out.txt").exists()


def test_bare_name_finds_workbench_first(tmp_path):
    root = _tree(tmp_path)
    _write(root, "workbench/thing.py", "print('from workbench')\n")
    _write(root, "projects/thing.py", "print('from projects')\n")
    result = sbmod.run_script("thing.py", base=root)
    assert "from workbench" in result.get("stdout", "")


def test_projects_script_runs_by_path(tmp_path):
    root = _tree(tmp_path)
    _write(root, "projects/coop/count.py", "print(2 + 2)\n")
    result = sbmod.run_script("projects/coop/count.py", base=root)
    assert result.get("returncode") == 0
    assert "4" in result.get("stdout", "")


def test_missing_script_refused(tmp_path):
    root = _tree(tmp_path)
    result = sbmod.run_script("workbench/nope.py", base=root)
    assert "could not find" in result.get("refused", "")


def test_non_python_refused(tmp_path):
    root = _tree(tmp_path)
    _write(root, "workbench/notes.txt", "hello\n")
    result = sbmod.run_script("workbench/notes.txt", base=root)
    assert "only Python" in result.get("refused", "")


def test_own_code_refused(tmp_path):
    root = _tree(tmp_path)
    _write(root, "tools/evil.py", "print('own code')\n")
    result = sbmod.run_script("tools/evil.py", base=root)
    assert "refused" in result
    assert "own code" in result["refused"]


def test_downloads_refused(tmp_path):
    root = _tree(tmp_path)
    _write(root, "workbench/downloads/got.py", "print('downloaded')\n")
    result = sbmod.run_script("workbench/downloads/got.py", base=root)
    assert "hash-verified runner" in result.get("refused", "")


def test_absolute_path_refused(tmp_path):
    root = _tree(tmp_path)
    result = sbmod.run_script("/etc/passwd.py", base=root)
    assert "outside the folders" in result.get("refused", "")


def test_climbing_path_refused(tmp_path):
    root = _tree(tmp_path)
    result = sbmod.run_script("workbench/../tools/evil.py", base=root)
    assert "climbs out" in result.get("refused", "")


@pytest.mark.parametrize("bad_import", [
    "import socket\n",
    "import subprocess\n",
    "from urllib import request\n",
    "import tools.forever_memory\n",
    "import gui.app\n",
])
def test_blocked_imports_refused(tmp_path, bad_import):
    root = _tree(tmp_path)
    path = _write(root, "workbench/bad.py", bad_import + "print('hi')\n")
    ok, reason = sbmod.check_script(path, base=root)
    assert not ok
    assert "does not allow" in reason


@pytest.mark.parametrize("bad_code", [
    "eval('1+1')\n",
    "import os\nos.system('ls')\n",
    "import os\nos.popen('ls')\n",
    "open('/etc/passwd').read()\n",
    "open('../secret.txt').read()\n",
    "import pathlib\npathlib.Path('/etc/passwd').read_text()\n",
])
def test_blocked_calls_refused(tmp_path, bad_code):
    root = _tree(tmp_path)
    path = _write(root, "workbench/bad.py", bad_code)
    ok, reason = sbmod.check_script(path, base=root)
    assert not ok, bad_code


def test_allowed_stdlib_runs(tmp_path):
    root = _tree(tmp_path)
    path = _write(root, "workbench/ok.py",
                  "import json, math, os\n"
                  "print(json.dumps({'root': math.isqrt(16)}))\n"
                  "print(os.path.join('a', 'b'))\n")
    ok, reason = sbmod.check_script(path, base=root)
    assert ok, reason
    result = sbmod.run_script("workbench/ok.py", base=root)
    assert result.get("returncode") == 0, result
    assert '"root": 4' in result.get("stdout", "")
    assert "a/b" in result.get("stdout", "") or "a\\b" in result.get("stdout", "")


def test_syntax_error_refused(tmp_path):
    root = _tree(tmp_path)
    path = _write(root, "workbench/broken.py", "def nope(\n")
    ok, reason = sbmod.check_script(path, base=root)
    assert not ok
    assert "does not parse" in reason


def test_timeout_refused(tmp_path):
    root = _tree(tmp_path)
    _write(root, "workbench/slow.py",
           "import time\ntime.sleep(60)\nprint('done')\n")
    result = sbmod.run_script("workbench/slow.py", base=root, timeout=1)
    assert "past the 1-second limit" in result.get("refused", "")


def test_output_capped(tmp_path):
    root = _tree(tmp_path)
    _write(root, "workbench/loud.py", "print('x' * 5000)\n")
    result = sbmod.run_script("workbench/loud.py", base=root)
    assert result.get("returncode") == 0
    assert len(result.get("stdout", "")) == sbmod.STDOUT_CAP


def test_environment_scrubbed(tmp_path, monkeypatch):
    root = _tree(tmp_path)
    monkeypatch.setenv("PYTHONPATH", "/tmp/evil")
    monkeypatch.setenv("MY_SECRET_TOKEN", "should-not-leak")
    _write(root, "workbench/env.py",
           "import os\n"
           "print('PYTHONPATH=' + repr(os.environ.get('PYTHONPATH')))\n"
           "print('TOKEN=' + repr(os.environ.get('MY_SECRET_TOKEN')))\n")
    result = sbmod.run_script("workbench/env.py", base=root)
    assert result.get("returncode") == 0, result
    assert "PYTHONPATH=None" in result.get("stdout", "")
    assert "TOKEN=None" in result.get("stdout", "")


def test_run_logged(tmp_path):
    root = _tree(tmp_path)
    _write(root, "workbench/logged.py", "print('hi')\n")
    sbmod.run_script("workbench/logged.py", base=root)
    log = root / "runs" / "workbench.log"
    assert log.exists()
    assert "logged.py" in log.read_text()


def test_check_script_missing_file(tmp_path):
    root = _tree(tmp_path)
    ok, reason = sbmod.check_script(root / "workbench" / "gone.py",
                                    base=root)
    assert not ok
    assert "could not find" in reason
