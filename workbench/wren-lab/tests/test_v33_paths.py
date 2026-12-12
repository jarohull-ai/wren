"""V33 gap 12 probes: paths with spaces and non-ASCII characters.

install.py already asserts spaces are fine ("every call passes
paths as arguments, never through a shell") — these tests prove
it instead of trusting the comment, through the real paths a
Wren install actually takes:

- build_server_command() builds a list (no shell=True anywhere)
  and the built command really runs a fake server with a spaced,
  non-ASCII model path arriving as ONE argument.
- find_server() finds a binary under a spaced, non-ASCII base
  and through a spaced, non-ASCII HELPER_LLAMA_SERVER.
- The background-download spawn command (tools/auto_install.py
  start_model_download) keeps a spaced, non-ASCII script path
  as one list element, and running that script with --status
  under such a base works.
- The daemon object itself holds a spaced, non-ASCII base.

Plus the TEMP non-ASCII check in tools/dependency_check.py
(V33): a non-ASCII temporary folder warns in plain words;
spaces alone do not warn.

Everything here is local — a fake server script, no network,
no real model, no real download.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import auto_install as automod
from tools import dependency_check as depmod
from tools import runner as runnermod
from tools.daemon import Daemon

SPACED = "wren test héllo wörld"


def _make_fake_server(path, argv_log):
    """An executable fake llama-server: --version exits 0, any
    other run writes its argv (after the program name) as JSON
    to ``argv_log`` and exits 0. Never raises."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "log = os.environ.get('FAKE_SERVER_ARGV_LOG', '')\n"
        "if '--version' in sys.argv[1:]:\n"
        "    print('llama-server fake 1.0')\n"
        "    sys.exit(0)\n"
        "if log:\n"
        "    with open(log, 'w', encoding='utf-8') as f:\n"
        "        json.dump(sys.argv[1:], f, ensure_ascii=False)\n"
        "sys.exit(0)\n",
        encoding="utf-8")
    os.chmod(path, 0o755)
    return str(path)


# ----------------------------------------------------------------
# build_server_command: a list, and the real argv proves it
# ----------------------------------------------------------------

def test_build_server_command_keeps_spaced_non_ascii_paths_whole(tmp_path):
    spaced_base = tmp_path / SPACED
    server_path = _make_fake_server(
        spaced_base / "bin" / "llama-server",
        spaced_base / "argv.json")
    model = spaced_base / "my models" / "Dölphin 1B.gguf"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"fake")
    mmproj = spaced_base / "vision files" / "mmproj file.gguf"
    mmproj.parent.mkdir(parents=True, exist_ok=True)
    mmproj.write_bytes(b"fake")
    server = {"path": server_path, "mode": "server", "kind": "cpu"}
    cmd = runnermod.build_server_command(
        server, str(model), 512, 18080, mmproj=str(mmproj))
    assert isinstance(cmd, list)
    assert cmd[0] == server_path
    assert "serve" not in cmd
    assert cmd.count(str(model)) == 1
    assert cmd.count(str(mmproj)) == 1
    # No element was split on a space: every element is either
    # a flag, a number, or one of the paths we passed in whole.
    for part in cmd:
        assert part == str(model) or part == str(mmproj) \
            or part == server_path or " " not in part \
            or part in ("127.0.0.1",), \
            "command element split on a space: %r" % part
    env = dict(os.environ)
    env["FAKE_SERVER_ARGV_LOG"] = str(spaced_base / "argv.json")
    r = subprocess.run(cmd, capture_output=True, timeout=60, env=env)
    assert r.returncode == 0
    got = json.loads((spaced_base / "argv.json").read_text(
        encoding="utf-8"))
    assert str(model) in got
    assert str(mmproj) in got
    # The model path arrived as ONE argument, not two halves.
    assert got.count(str(model)) == 1


def test_build_server_command_serve_mode_with_spaced_path(tmp_path):
    spaced_base = tmp_path / SPACED
    server_path = _make_fake_server(
        spaced_base / "bin" / "llama.exe",
        spaced_base / "argv.json")
    model = spaced_base / "my models" / "Dölphin 1B.gguf"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"fake")
    server = {"path": server_path, "mode": "serve", "kind": "cpu"}
    cmd = runnermod.build_server_command(server, str(model), 512, 18081)
    assert cmd[0] == server_path
    assert cmd[1] == "serve"
    assert cmd.count(str(model)) == 1
    env = dict(os.environ)
    env["FAKE_SERVER_ARGV_LOG"] = str(spaced_base / "argv.json")
    r = subprocess.run(cmd, capture_output=True, timeout=60, env=env)
    assert r.returncode == 0
    got = json.loads((spaced_base / "argv.json").read_text(
        encoding="utf-8"))
    assert got[0] == "serve"
    assert str(model) in got


# ----------------------------------------------------------------
# find_server: spaced, non-ASCII base and env var
# ----------------------------------------------------------------

def test_find_server_finds_binary_under_spaced_non_ascii_base(
        tmp_path, monkeypatch):
    spaced_base = tmp_path / SPACED
    server_path = _make_fake_server(
        spaced_base / "bin" / "llama-server",
        spaced_base / "argv.json")
    monkeypatch.setattr(runnermod, "BASE", spaced_base)
    monkeypatch.delenv("HELPER_LLAMA_SERVER", raising=False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    runnermod._ENV_SERVER_OK.clear()
    found = runnermod.find_server()
    assert found is not None
    assert found["path"] == server_path
    assert found["mode"] == "server"


def test_find_server_env_var_with_spaces_and_non_ascii(
        tmp_path, monkeypatch):
    spaced_base = tmp_path / SPACED
    server_path = _make_fake_server(
        spaced_base / "bin" / "llama-server",
        spaced_base / "argv.json")
    monkeypatch.setenv("HELPER_LLAMA_SERVER", server_path)
    monkeypatch.setattr(runnermod, "BASE", tmp_path / "empty base")
    monkeypatch.setattr("shutil.which", lambda name: None)
    runnermod._ENV_SERVER_OK.clear()
    found = runnermod.find_server()
    assert found is not None
    assert found["path"] == server_path


def test_find_server_skips_missing_spaced_env_path(
        tmp_path, monkeypatch):
    # A HELPER_LLAMA_SERVER that names nothing (spaces and
    # all) is skipped, not trusted — find_server keeps looking
    # and says None when there is nothing else.
    monkeypatch.setenv(
        "HELPER_LLAMA_SERVER",
        str(tmp_path / SPACED / "bin" / "llama-server"))
    monkeypatch.setattr(runnermod, "BASE", tmp_path / "empty base")
    monkeypatch.setattr("shutil.which", lambda name: None)
    runnermod._ENV_SERVER_OK.clear()
    assert runnermod.find_server() is None


# ----------------------------------------------------------------
# The background-download spawn command + the daemon base
# ----------------------------------------------------------------

def test_start_model_download_spawn_keeps_spaced_path_whole(
        tmp_path, monkeypatch):
    # The detached downloader is spawned as a list, never
    # through a shell: a spaced, non-ASCII base must stay one
    # element, and the script must actually run under it.
    spaced_base = tmp_path / SPACED
    (spaced_base / "tools").mkdir(parents=True)
    (spaced_base / "models").mkdir(parents=True)
    import shutil as _shutil
    _shutil.copy(BASE / "tools" / "fetch_model.py",
                 spaced_base / "tools" / "fetch_model.py")
    seen = {}

    def fake_spawn(cmd, cwd):
        seen["cmd"] = list(cmd)
        seen["cwd"] = str(cwd)
        return True

    state, msg = automod.start_model_download(
        spaced_base, spawn=fake_spawn)
    assert state == "started", msg
    cmd = seen["cmd"]
    assert isinstance(cmd, list)
    assert cmd[0] == sys.executable
    assert cmd[1] == str(spaced_base / "tools" / "fetch_model.py")
    assert seen["cwd"] == str(spaced_base)
    # And the script itself runs under that base: --status
    # prints plain words instead of failing on the path.
    r = subprocess.run(
        [sys.executable, cmd[1], "--status", "--base", str(spaced_base)],
        capture_output=True, timeout=60)
    assert r.returncode == 0
    assert b"No starter-model download" in r.stdout


def test_daemon_holds_spaced_non_ascii_base(tmp_path):
    spaced_base = tmp_path / SPACED
    spaced_base.mkdir(parents=True)
    d = Daemon(base=spaced_base, switches={
        "master": True, "background_jobs": True,
        "unattended": True})
    assert d.base == spaced_base
    status = d.status()
    assert isinstance(status, dict)
    ok, reason = d.stop()
    assert ok is True  # never started: a plain answer, no crash
    assert "not running" in reason


# ----------------------------------------------------------------
# TEMP non-ASCII check (tools/dependency_check.py)
# ----------------------------------------------------------------

def test_temp_dir_plain_path_is_fine():
    ok, detail = depmod._check_temp_dir("/tmp/wren plain")
    assert ok is True
    assert "Temporary folder" in detail


def test_temp_dir_spaces_alone_do_not_warn():
    ok, _detail = depmod._check_temp_dir(
        r"C:\Users\Mary Jane\AppData\Local\Temp")
    assert ok is True


def test_temp_dir_non_ascii_warns_plainly():
    ok, detail = depmod._check_temp_dir(
        "/tmp/wren héllo")
    assert ok is None  # optional: warns, never fails the check
    assert "temporary folder" in detail.lower()
    assert "plain" in detail.lower()
    assert "héllo" in detail or "characters outside plain" in detail


def test_temp_dir_non_ascii_windows_user_warns_with_fix():
    ok, detail = depmod._check_temp_dir(
        r"C:\Users\Zoë\AppData\Local\Temp")
    assert ok is None
    assert "characters outside plain English letters" in detail
    assert "Temp" in detail


def test_temp_dir_check_runs_inside_check(tmp_path, monkeypatch):
    monkeypatch.setattr(
        depmod.tempfile, "gettempdir",
        lambda: str(tmp_path / SPACED))
    report = depmod.check(tmp_path, auto_repair=False)
    # The check list is pinned (V32): the TEMP warning travels
    # as a note, never as a new check entry — and notes are what
    # main.py and the GUI print at startup. V36 adds three
    # checks (clap, ffmpeg, chromium — the bundled pieces).
    names = [c["name"] for c in report["checks"]]
    assert names == ["runner", "vc_runtime", "linux_runner_libs",
                     "voice_wheels",
                     "vosk_model", "small_models", "starter_model",
                     "piper_voice", "titanet", "clap", "ffmpeg",
                     "chromium"]
    assert set(report) == {"ok", "checks", "missing", "notes"}
    assert any("temporary folder" in n.lower()
               for n in report["notes"])
    # A warning is a note, never a missing requirement.
    assert all("temporary folder" not in m.lower()
               for m in report["missing"])
