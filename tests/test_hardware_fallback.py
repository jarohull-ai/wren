"""Chip-crash fallback (Bunny's hardware-swap order): the fast
runner dies with an illegal instruction on a chip that cannot
run it, and Wren drops to the plain runner that runs on any CPU
— in the chat brain (tools/runner.py start_server), the
embedder (tools/vector_search.py) and the reranker
(tools/reranker.py). Only a chip-crash triggers the fallback:
any other exit keeps the fast failure, exactly as before.

No real server is started for the chat brain (Popen is mocked,
as in test_runner.py); the embedder and reranker run REAL stub
binaries in tmp_path — a Python script that kills itself with
SIGILL for the fast runner, and one that answers /health for
the plain runner. No test here touches the real bin/ or the
real self/hardware.json: the hardware writes are patched out.
"""

import json
import os
import stat
import tempfile
from pathlib import Path
from unittest import mock

import pytest

from tools import hardware as hw
from tools import reranker as rr
from tools import runner
from tools import vector_search as vs

# ----------------------------------------------------------------
# is_chip_crash: the discriminator. Only the chip thing falls
# back — a damaged file, no memory or a busy port must not.
# ----------------------------------------------------------------


@pytest.mark.parametrize("code,log,expected", [
    (-4, "", True),                       # SIGILL, Linux
    (132, "", True),                      # SIGILL through a shell
    (-1073741795, "", True),              # SIGILL, Windows
    (1, "illegal instruction", True),
    (1, "Illegal instruction (core dumped)", True),
    (1, "fatal: SIGILL received", True),
    (1, "bad CPU type in executable", True),
    (1, "this CPU does not support AVX512", False),
    (1, "out of memory", False),
    (-9, "", False),                      # OOM kill, not a chip crash
    (1, "no such file or directory", False),
    (1, "address already in use", False),
    (1, "cannot open shared object file", False),
    (1, "", False),
    (0, "illegal instruction", False),    # exited clean: not a crash
    (None, "illegal instruction", False),  # still alive: not a crash
])
def test_is_chip_crash(code, log, expected):
    assert runner.is_chip_crash(code, log) is expected


def test_is_chip_crash_never_raises():
    assert runner.is_chip_crash(None, None) is False
    assert runner.is_chip_crash("x", 123) is False


# ----------------------------------------------------------------
# find_generic_server: the plain runner, by name
# ----------------------------------------------------------------

def test_find_generic_server_missing_is_none(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "BASE", tmp_path)
    assert runner.find_generic_server() is None
    assert runner.find_server(variant="generic") is None


def test_find_generic_server_found(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    generic = bin_dir / "llama-server-generic"
    generic.write_bytes(b"fake")
    generic.chmod(0o755)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    found = runner.find_generic_server()
    assert found is not None
    assert found["path"] == str(generic)
    assert found["mode"] == "server"
    assert found["kind"] == "cpu"
    # find_server builds a fresh record each call: equal, not
    # the same object.
    assert runner.find_server(variant="generic") == found
    # The default lookup still finds the fast one when the CPU has
    # AVX-512 (unchanged behavior on capable machines).
    monkeypatch.setattr(runner, "_cpu_lacks_avx512", lambda: False)
    fast = bin_dir / "llama-server"
    fast.write_bytes(b"fake")
    fast.chmod(0o755)
    assert runner.find_server()["path"] == str(fast)


def test_find_server_prefers_generic_without_avx512(tmp_path, monkeypatch):
    # On AVX2-only CPUs the optimized build SIGILLs in ggml_cpu_init,
    # so the default lookup must prefer the generic build up front.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    generic = bin_dir / "llama-server-generic"
    generic.write_bytes(b"fake")
    generic.chmod(0o755)
    fast = bin_dir / "llama-server"
    fast.write_bytes(b"fake")
    fast.chmod(0o755)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    monkeypatch.setattr(runner, "_cpu_lacks_avx512", lambda: True)
    assert runner.find_server()["path"] == str(generic)


def test_generic_server_runs_needs_a_version(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "BASE", tmp_path)
    assert runner.generic_server_runs() is False
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "llama-server-generic"
    script.write_text("#!/bin/sh\necho 'llama-server version: 1.0'\n")
    script.chmod(0o755)
    assert runner.generic_server_runs() is True
    script.write_text("#!/bin/sh\nexit 1\n")
    assert runner.generic_server_runs() is False


# ----------------------------------------------------------------
# start_server: fast dies SIGILL -> plain runner serves
# ----------------------------------------------------------------

def _write_valid_gguf_header(path):
    """A tiny GGUF that passes check_model_file's header read
    (the same shape test_runner.py uses). The fingerprint pin
    is stubbed in setUp, as the scheduler suites do."""
    import struct
    data = bytearray()
    data += b"GGUF"
    data += struct.pack("<I", 3)
    data += struct.pack("<Q", 1)
    data += struct.pack("<Q", 1)
    key = b"general.architecture"
    data += struct.pack("<Q", len(key)) + key
    data += struct.pack("<I", 8)
    data += struct.pack("<Q", 5) + b"llama"
    tname = b"token_embd.weight"
    data += struct.pack("<Q", len(tname)) + tname
    data += struct.pack("<I", 1)
    data += struct.pack("<Q", 1_000_000)
    data += struct.pack("<I", 0)
    data += struct.pack("<Q", 0)
    pad = (-len(data)) % 32
    data += b"\x00" * pad
    data += b"\x00" * (1_000_000 * 4)
    Path(path).write_bytes(bytes(data))


class StartServerFallbackTestCase:
    """pytest-style class (not unittest): the setUp/teardown
    pattern mirrors test_runner.py's StartServerTestCase."""

    @pytest.fixture(autouse=True)
    def _setup(self, tmp_path, monkeypatch):
        self._tmp = tmp_path
        self.model = str(tmp_path / "TestBrain.gguf")
        _write_valid_gguf_header(self.model)
        real_check = runner.check_model_file

        def _fake_check(path):
            try:
                if Path(path).is_file():
                    return None
            except Exception:
                pass
            return real_check(path)

        monkeypatch.setattr(runner, "check_model_file",
                            side_effect=_fake_check)
        # The hardware writes are patched out: no test here
        # touches the real self/hardware.json.
        monkeypatch.setattr(hw, "note_runner_choice",
                            lambda *a, **k: True)
        monkeypatch.setattr(hw, "sync_cpu_dlls",
                            lambda *a, **k: ([], None))
        monkeypatch.setattr(hw, "fingerprint",
                            lambda *a, **k: {})
        monkeypatch.setattr(hw, "preferred_runner",
                            lambda *a, **k: "fast")
        self._saved_servers = dict(runner._ACTIVE_SERVERS)
        runner._ACTIVE_SERVERS.clear()
        yield
        runner._ACTIVE_SERVERS.clear()
        runner._ACTIVE_SERVERS.update(self._saved_servers)

    def test_sigill_falls_back_to_generic_and_serves(self):
        """The exact failure to fix: the fast runner dies with
        SIGILL at startup, the plain runner serves instead, the
        result names the plain runner and says so plainly."""
        fast = {"path": "/fake/bin/llama-server", "mode": "server"}
        generic = {"path": "/fake/bin/llama-server-generic",
                   "mode": "server"}
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = -4
        fake_proc.returncode = -4
        with mock.patch.object(runner, "find_server",
                               return_value=fast), \
             mock.patch.object(runner, "find_generic_server",
                               return_value=generic), \
             mock.patch.object(runner, "_runner_version_output",
                               return_value="llama-server 0.8.0"), \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc) as popen, \
             mock.patch.object(
                 runner, "_wait_until_healthy",
                 side_effect=["llama-server exited during startup",
                              None]):
            result = runner.start_server(self.model, 1024)
        assert result["ok"] is True
        assert result["server"] == generic["path"]
        assert "plain runner" in result["device_note"]
        assert "runs on any CPU" in result["device_note"]
        launches = [c for c in popen.call_args_list
                    if "llama-server" in str(c.args[0][0])]
        assert len(launches) == 2
        assert launches[0].args[0][0] == fast["path"]
        assert launches[1].args[0][0] == generic["path"]

    def test_sigill_with_no_generic_keeps_the_fast_failure(self):
        """No plain runner on disk: the SIGILL failure comes
        back with the fast diagnosis, not a crash and not a
        silent nothing."""
        fast = {"path": "/fake/bin/llama-server", "mode": "server"}
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = -4
        fake_proc.returncode = -4
        with mock.patch.object(runner, "find_server",
                               return_value=fast), \
             mock.patch.object(runner, "find_generic_server",
                               return_value=None), \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc), \
             mock.patch.object(
                 runner, "_wait_until_healthy",
                 return_value="llama-server exited during startup"):
            result = runner.start_server(self.model, 1024)
        assert result["ok"] is False
        assert "exit code -4" in result["error"]
        assert "illegal instruction" in result["error"].lower()
        assert "Retried once" not in result["error"]

    def test_non_chip_crash_does_not_fall_back(self):
        """Exit 1 (not a chip crash) retries the SAME fast
        server once, exactly as before — the plain runner is
        never consulted."""
        fast = {"path": "/fake/bin/llama-server", "mode": "server"}
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = 1
        fake_proc.returncode = 1
        with mock.patch.object(runner, "find_server",
                               return_value=fast), \
             mock.patch.object(runner, "find_generic_server",
                               wraps=runner.find_generic_server) \
                as generic_lookup, \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc) as popen, \
             mock.patch.object(
                 runner, "_wait_until_healthy",
                 return_value="llama-server exited during startup"):
            result = runner.start_server(self.model, 1024)
        assert result["ok"] is False
        assert "Retried once" in result["error"]
        assert generic_lookup.call_count == 0
        launches = [c for c in popen.call_args_list
                    if "llama-server" in str(c.args[0][0])]
        assert len(launches) == 2
        assert all(c.args[0][0] == fast["path"] for c in launches)

    def test_no_avx2_with_generic_goes_straight_to_generic(self):
        """A chip without AVX2 at all never probes the fast
        runner: when the plain runner is installed, the start
        goes straight to it, no crash, no refusal."""
        generic = {"path": "/fake/bin/llama-server-generic",
                   "mode": "server"}
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        with mock.patch.object(
                runner, "llama_avx2_refusal",
                return_value="This computer's processor does not "
                             "have AVX2."), \
             mock.patch.object(runner, "find_generic_server",
                               return_value=generic), \
             mock.patch.object(runner, "_runner_version_output",
                               return_value="llama-server 0.8.0"), \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc) as popen, \
             mock.patch.object(runner, "_wait_until_healthy",
                               return_value=None):
            result = runner.start_server(self.model, 1024)
        assert result["ok"] is True
        assert result["server"] == generic["path"]
        assert "does not have AVX2" in result["device_note"]
        launches = [c for c in popen.call_args_list
                    if "llama-server" in str(c.args[0][0])]
        assert len(launches) == 1
        assert launches[0].args[0][0] == generic["path"]

    def test_no_avx2_without_generic_keeps_the_refusal(self):
        """A chip without AVX2 and no plain runner installed:
        the old plain-words refusal stands (GPT4All is still
        the runner for such a machine then)."""
        with mock.patch.object(
                runner, "llama_avx2_refusal",
                return_value="This computer's processor does not "
                             "have AVX2."), \
             mock.patch.object(runner, "find_generic_server",
                               return_value=None), \
             mock.patch("subprocess.Popen") as popen:
            result = runner.start_server(self.model, 1024)
        assert result["ok"] is False
        assert "does not have AVX2" in result["error"]
        assert popen.call_count == 0

    def test_remembered_generic_starts_generic_first(self):
        """Never stuck slow: the record says this chip needs
        the plain runner, so the start goes straight to it —
        the fast binary is never launched, never probed."""
        generic = {"path": "/fake/bin/llama-server-generic",
                   "mode": "server"}
        fast = {"path": "/fake/bin/llama-server", "mode": "server"}
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        with mock.patch.object(runner, "find_server",
                               return_value=fast), \
             mock.patch.object(runner, "find_generic_server",
                               return_value=generic), \
             mock.patch.object(runner, "_runner_version_output",
                               return_value="llama-server 0.8.0"), \
             mock.patch.object(hw, "preferred_runner",
                               return_value="generic"), \
             mock.patch("subprocess.Popen",
                        return_value=fake_proc) as popen, \
             mock.patch.object(runner, "_wait_until_healthy",
                               return_value=None):
            result = runner.start_server(self.model, 1024)
        assert result["ok"] is True
        assert result["server"] == generic["path"]
        launches = [c for c in popen.call_args_list
                    if "llama-server" in str(c.args[0][0])]
        assert len(launches) == 1
        assert launches[0].args[0][0] == generic["path"]


# ----------------------------------------------------------------
# Embedder + reranker: real stub binaries in tmp_path
# ----------------------------------------------------------------

_FAST_STUB = """#!/usr/bin/env python3
\"\"\"A runner that dies the way the fast one did on the 9D64:
kills itself with SIGILL at startup.\"\"\"
import os
import signal

os.kill(os.getpid(), signal.SIGILL)
"""

_GENERIC_STUB = """#!/usr/bin/env python3
\"\"\"A plain runner: answers /health, /v1/embeddings and /rerank
with canned responses, and serves forever. Only --port is read;
the model path is ignored.\"\"\"
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(body.decode())
        except Exception:
            payload = {}
        if self.path == "/v1/embeddings":
            inputs = payload.get("input") or []
            data = {"data": [{"embedding": [0.1] * 384}
                             for _ in inputs]}
        elif self.path == "/rerank":
            docs = payload.get("documents") or []
            data = {"results": [
                {"index": i, "relevance_score": 0.9 - i * 0.1}
                for i in range(len(docs))]}
        else:
            self.send_response(404)
            self.end_headers()
            return
        raw = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


port = int(sys.argv[sys.argv.index("--port") + 1])
HTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


def _write_stub(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP
               | stat.S_IXOTH)
    return str(path)


def _write_fake_gguf(path):
    """>= 1 MB + GGUF magic: passes _is_gguf. The strict
    check_model_file is stubbed (a file on disk looks whole),
    as the scheduler suites do."""
    path.write_bytes(b"GGUF" + b"\x00" * (1024 * 1024))
    return path


@pytest.fixture
def _stub_servers(tmp_path, monkeypatch):
    """Fast stub (SIGILL), generic stub (/health), and the
    patches that point the fallback at them without touching
    the real tree."""
    fast = _write_stub(tmp_path / "llama-server-fast", _FAST_STUB)
    generic = _write_stub(tmp_path / "llama-server-generic",
                          _GENERIC_STUB)
    model = _write_fake_gguf(tmp_path / "MiniLM.gguf")
    real_check = runner.check_model_file

    def _fake_check(path):
        try:
            if Path(path).is_file():
                return None
        except Exception:
            pass
        return real_check(path)

    monkeypatch.setattr(runner, "check_model_file", _fake_check)
    monkeypatch.setattr(
        runner, "find_generic_server",
        lambda: {"path": generic, "mode": "server", "kind": "cpu"})
    monkeypatch.setattr(runner, "generic_server_runs",
                        lambda: True)
    monkeypatch.setattr(hw, "note_runner_choice",
                        lambda *a, **k: True)
    monkeypatch.setattr(hw, "sync_cpu_dlls",
                        lambda *a, **k: ([], None))
    monkeypatch.setattr(hw, "fingerprint",
                        lambda *a, **k: {})
    monkeypatch.setattr(hw, "preferred_runner",
                        lambda *a, **k: "fast")
    return {"fast": fast, "generic": generic, "model": model}


def test_embedder_sigill_falls_back_to_generic(_stub_servers):
    """The embedder's exact failure: the fast runner SIGILLs
    on the BERT load, the plain runner loads it instead."""
    with vs.VectorEmbedder(
            model_path=_stub_servers["model"],
            server_binary=_stub_servers["fast"],
            startup_timeout_s=30) as emb:
        assert emb.running
        vec = emb.embed("hello world")
        assert isinstance(vec, list)
        assert len(vec) == 384
        assert all(isinstance(x, float) for x in vec)


def test_embedder_sigill_without_generic_raises_plainly(
        _stub_servers, monkeypatch):
    monkeypatch.setattr(runner, "find_generic_server",
                        lambda: None)
    with pytest.raises(vs.EmbedderError) as excinfo:
        with vs.VectorEmbedder(
                model_path=_stub_servers["model"],
                server_binary=_stub_servers["fast"],
                startup_timeout_s=30):
            pass
    assert "exit code -4" in str(excinfo.value)
    assert "keywords only" in str(excinfo.value)


def test_reranker_sigill_falls_back_to_generic(_stub_servers):
    """The reranker's exact failure, same shape as the
    embedder: SIGILL on the fast runner, plain runner serves."""
    with rr.Reranker(
            model_path=_stub_servers["model"],
            server_binary=_stub_servers["fast"],
            startup_timeout_s=30) as ranker:
        assert ranker.running
        scores = ranker.rank("hello", ["hello world", "goodbye"])
        assert scores == [0.9, 0.8]


def test_reranker_sigill_without_generic_raises_plainly(
        _stub_servers, monkeypatch):
    monkeypatch.setattr(runner, "find_generic_server",
                        lambda: None)
    with pytest.raises(rr.RerankerError) as excinfo:
        with rr.Reranker(
                model_path=_stub_servers["model"],
                server_binary=_stub_servers["fast"],
                startup_timeout_s=30):
            pass
    assert "exit code -4" in str(excinfo.value)
    assert "fused order" in str(excinfo.value)
