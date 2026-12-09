"""Probe tests for the V30 runner diagnostics (Bunny's confirmed
live bug, Nov 16 ~21:12 CST): Wren V28 on her machine exits
llama-server at startup with exit code 1, and the old message
guessed "Check the model file and that enough RAM is free" —
with 11 GB free, RAM was never the cause, and --log-disable hid
the real error. Every cause gets a fake here, and the message
must name the REAL cause AND what to do — never a guess about
RAM, never a bare traceback.
"""

import os
import stat
import struct
import tempfile
from pathlib import Path

import pytest

from tools import runner


def _write_valid_gguf(path, params=1_000_000, version=3,
                      tensor_count=1, metadata_kv=1, key=b"general.architecture",
                      value_type=8, value=b"llama", tensor_offset=0):
    """A tiny GGUF file with a header that reads as a real
    model (magic, version, one metadata entry, one tensor).
    The keyword hooks break one piece of the header at a time,
    so each validation failure gets its own file. The tensor
    has ``params`` elements — 1,000,000 by default, the floor
    for a usable model file."""
    data = bytearray()
    data += b"GGUF"
    data += struct.pack("<I", version)
    data += struct.pack("<Q", tensor_count)
    data += struct.pack("<Q", metadata_kv)
    for _ in range(metadata_kv):
        data += struct.pack("<Q", len(key))
        data += key
        data += struct.pack("<I", value_type)
        if value_type == 8:
            data += struct.pack("<Q", len(value))
            data += value
        elif value_type in (0, 1, 7):
            data += b"\x01"
        elif value_type in (2, 3):
            data += b"\x01\x00"
        elif value_type in (4, 5, 6):
            data += b"\x01\x00\x00\x00"
        else:
            data += b"\x01\x00\x00\x00\x00\x00\x00\x00"
    for _ in range(tensor_count):
        tname = b"token_embd.weight"
        data += struct.pack("<Q", len(tname))
        data += tname
        data += struct.pack("<I", 1)
        data += struct.pack("<Q", params)
        data += struct.pack("<I", 0)
        data += struct.pack("<Q", tensor_offset)
    # V32: the tensor data itself, so the tail check (the last
    # tensor's data must end inside the file) passes for a
    # "valid" fake — a header that claims 4 MB of tensor data
    # in a 100-byte file is not valid. The data starts at the
    # next 32-byte boundary after the header (the default
    # alignment), then the tensor's bytes (type 0 = F32, 4
    # bytes per element). A fake with a deliberately bad offset
    # still fails: its data runs past the end of the file.
    if tensor_count:
        pad = (-len(data)) % 32
        data += b"\x00" * pad
        data += b"\x00" * (params * 4)
    Path(path).write_bytes(bytes(data))
    return Path(path)


# ----------------------------------------------------------------
# The model-file check (before anything is launched)
# ----------------------------------------------------------------

def test_missing_known_brain_names_the_download_link(tmp_path):
    missing = tmp_path / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"
    msg = runner.check_model_file(missing)
    assert msg is not None
    assert "missing" in msg
    assert "huggingface.co/bartowski/Dolphin3.0-Llama3.2-1B-GGUF" in msg
    assert "models/ folder" in msg


def test_missing_unknown_brain_says_put_it_back(tmp_path):
    missing = tmp_path / "SomeOtherModel.gguf"
    msg = runner.check_model_file(missing)
    assert msg is not None
    assert "missing" in msg
    assert "Put the model file back" in msg


def test_valid_header_wrong_size_is_a_warning_not_a_refusal(
        tmp_path, monkeypatch):
    # V31: a file whose magic is valid and whose header reads
    # fine is NEVER refused for its size — the server is the
    # judge of the rest, and the size is a warning only.
    # V32: this holds for a file with no pinned fingerprint;
    # a PINNED file with the wrong size is refused by its hash
    # instead (see tests/test_v32_fixes.py). Here the size table
    # is pointed at the fake's name so the warning fires for an
    # unpinned file.
    short = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(short)
    monkeypatch.setitem(runner.KNOWN_MODEL_BYTES,
                        "SomeOtherModel.gguf", 807697440)
    monkeypatch.setitem(runner.KNOWN_MODEL_URLS,
                        "SomeOtherModel.gguf",
                        "https://example.invalid/SomeOtherModel.gguf")
    assert runner.check_model_file(short) is None
    warning = runner.model_file_size_warning(short)
    assert warning is not None
    assert "unfinished" in warning
    assert "0.81 GB" in warning


def test_oversized_known_brain_is_a_warning(tmp_path, monkeypatch):
    big = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(big)
    monkeypatch.setitem(runner.KNOWN_MODEL_BYTES,
                        "SomeOtherModel.gguf", 807697440)
    monkeypatch.setitem(runner.KNOWN_MODEL_URLS,
                        "SomeOtherModel.gguf",
                        "https://example.invalid/SomeOtherModel.gguf")
    with open(big, "r+b") as f:
        f.truncate(900_000_000)
    assert runner.check_model_file(big) is None
    warning = runner.model_file_size_warning(big)
    assert warning is not None
    assert "wrong size" in warning
    assert "0.90 GB" in warning
    assert "0.81 GB" in warning


def test_error_page_saved_as_a_model_is_caught(tmp_path):
    # Slow internet's classic failure: the "download" is an
    # error page, not a model. (An unknown name, so the size
    # table does not apply — only the GGUF header check.)
    fake = tmp_path / "SomeOtherModel.gguf"
    fake.write_bytes(b"<html><head><title>404 Not Found</title>")
    msg = runner.check_model_file(fake)
    assert msg is not None
    assert "does not look like a brain model" in msg
    assert "error page" in msg


def test_unknown_brain_with_good_header_passes(tmp_path):
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model)
    assert runner.check_model_file(model) is None


def test_known_size_exact_match_passes(tmp_path, monkeypatch):
    # The exact-size pass: the recorded size is the file's own
    # size, so no warning either.
    model = tmp_path / "tiny.gguf"
    _write_valid_gguf(model)
    monkeypatch.setitem(runner.KNOWN_MODEL_BYTES, "tiny.gguf",
                        model.stat().st_size)
    assert runner.check_model_file(model) is None
    assert runner.model_file_size_warning(model) is None


# ----------------------------------------------------------------
# The header validation (V31): the check V30 was missing
# ----------------------------------------------------------------

def test_header_bad_version_is_refused(tmp_path):
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model, version=7)
    msg = runner.check_model_file(model)
    assert msg is not None
    assert "header" in msg and "damaged" in msg
    assert "version is 7" in msg


def test_header_empty_key_is_refused(tmp_path):
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model, key=b"")
    msg = runner.check_model_file(model)
    assert msg is not None
    assert "no name" in msg


def test_header_unknown_value_type_is_refused(tmp_path):
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model, value_type=99)
    msg = runner.check_model_file(model)
    assert msg is not None
    assert "does not know (99)" in msg


def test_header_zero_tensors_is_refused(tmp_path):
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model, tensor_count=0)
    msg = runner.check_model_file(model)
    assert msg is not None
    assert "0 tensors" in msg


def test_header_tensor_offset_past_eof_is_refused(tmp_path):
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model, tensor_offset=10_000_000)
    msg = runner.check_model_file(model)
    assert msg is not None
    assert "past the end" in msg


def test_header_too_few_parameters_is_refused(tmp_path):
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model, params=100)
    msg = runner.check_model_file(model)
    assert msg is not None
    assert "only 100 parameters" in msg


def test_header_damaged_file_names_the_download_link(tmp_path):
    # A known brain with a damaged header: the message names
    # the header AND the download link.
    model = tmp_path / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"
    _write_valid_gguf(model, key=b"")
    msg = runner.check_model_file(model)
    assert msg is not None
    assert "header" in msg and "damaged" in msg
    assert "huggingface.co/bartowski/Dolphin3.0-Llama3.2-1B-GGUF" in msg


# ----------------------------------------------------------------
# The diagnosis: one fake failure per cause
# ----------------------------------------------------------------

def test_diagnosis_model_load_failure_blames_the_file_not_ram():
    msg = runner.diagnose_server_exit(
        1, "llama_model_load: error: failed to load model from file "
           "'/m/model.gguf'\n", "/m/Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
    assert "could not be loaded" in msg
    assert "damaged or unfinished" in msg
    assert "Download it again" in msg
    assert "RAM" not in msg
    assert "enough RAM is free" not in msg


def test_diagnosis_good_file_blames_the_runner(tmp_path, monkeypatch):
    # V31: a known brain with the exact size and a header that
    # reads fine, which the server still cannot load — the
    # runner is the problem, not the file. (The tester's live
    # bug: two models failing the same way.) The server's own
    # words are shown, so the next diagnosis is never blind.
    # V32: the file is unpinned (a pinned file with the wrong
    # hash is refused before the server ever runs — see
    # tests/test_v32_fixes.py), so the size table is pointed at
    # its name.
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model)
    monkeypatch.setitem(runner.KNOWN_MODEL_BYTES,
                        "SomeOtherModel.gguf",
                        model.stat().st_size)
    msg = runner.diagnose_server_exit(
        1, "llama_model_load: error: failed to load model from file "
           "'/m/model.gguf'\n", str(model))
    assert "looks right" in msg
    assert "Reinstall the runner" in msg
    assert "damaged or unfinished" not in msg
    assert "The server's last words were:" in msg
    assert "failed to load model" in msg


def test_diagnosis_wrong_size_blames_the_file_with_sizes(tmp_path, monkeypatch):
    # A valid header but the wrong size: the file is still the
    # prime suspect, and the message names the sizes. V32: the
    # file is unpinned (a pinned file is refused by its hash),
    # so the size table is pointed at its name.
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model)
    monkeypatch.setitem(runner.KNOWN_MODEL_BYTES,
                        "SomeOtherModel.gguf", 807697440)
    monkeypatch.setitem(runner.KNOWN_MODEL_URLS,
                        "SomeOtherModel.gguf",
                        "https://example.invalid/SomeOtherModel.gguf")
    msg = runner.diagnose_server_exit(
        1, "llama_model_load: error: failed to load model from file "
           "'/m/model.gguf'\n", str(model))
    assert "could not be loaded" in msg
    assert "0.81 GB" in msg
    assert "Download it again" in msg
    assert "Reinstall the runner" not in msg


def test_diagnosis_missing_dll_by_exit_code_alone():
    # Windows, missing DLL: exit 0xC0000135, empty log — the
    # code alone says it. V32: the message names BOTH suspects
    # (a library file beside the runner, or the Visual C++
    # runtime) because the code alone cannot tell them apart —
    # the log line is what splits them (see the next two tests).
    # V40.1 (Nov 24, 2026, W7): the suspects are split by
    # platform — on Linux the second suspect is a system
    # library (with the apt line), not the Visual C++ runtime,
    # and the message names the runner without the .exe.
    msg = runner.diagnose_server_exit(
        -1073741515, "", "/m/model.gguf")
    assert "A part the runner needs is missing" in msg
    assert "reinstall the runner" in msg
    assert "llama-server" in msg
    assert "system library" in msg
    assert "sudo apt install libgomp1 libssl3" in msg
    assert "Visual C++ runtime" not in msg
    assert "RAM" not in msg


def test_diagnosis_missing_shared_library_by_log_line():
    # V32: a ggml/llama/cudart library named in the log says
    # "runner incomplete" (the fix is reinstalling the runner
    # with its library files) — not the Visual C++ runtime.
    # V40.1 (Nov 24, 2026, W7): on Linux the primary fix is
    # the system library (apt line first); reinstalling the
    # runner is the fallback, named in lower case.
    msg = runner.diagnose_server_exit(
        1, "error while loading shared libraries: libcublas.so.12: "
           "cannot open shared object file: No such file or "
           "directory\n",
        "/m/model.gguf")
    assert "The runner is incomplete" in msg
    assert "sudo apt install libgomp1 libssl3" in msg
    assert "reinstall the runner" in msg
    assert "Visual C++ runtime" not in msg
    assert "RAM" not in msg


def test_diagnosis_illegal_instruction_is_a_wrong_binary():
    msg = runner.diagnose_server_exit(
        -4, "Illegal instruction (core dumped)\n", "/m/model.gguf")
    assert "built for a newer computer" in msg
    assert "GPT4All" in msg
    assert "RAM" not in msg


def test_diagnosis_sigill_with_ggml_in_startup_chatter():
    # Deep-test (V37): the real SIGILL log is full of the word
    # "ggml" — the server's CORS warning links to ggml-org, and
    # the threadpool lines say "llama" — so the old missing-
    # library branch (bare "ggml"/"dll" needles) matched first
    # and every SIGILL was misdiagnosed as "runner incomplete"
    # (whose remedy — reinstall the runner — downloads the same
    # binary and fails the same way). Exit -4 must win.
    real_log = (
        "0.00.005.678 W srv  server_setup: security: no API key "
        "is set and CORS allows all origins (see "
        "https://github.com/ggml-org/llama.cpp/pull/25655)\n"
        "0.00.007.887 I srv    load_model: loading model "
        "'/m/ms-marco-MiniLM-L6-v2-Q8_0.gguf'\n"
        "0.00.220.734 I cmn          init: llama threadpool init, "
        "n_threads = 1\n")
    msg = runner.diagnose_server_exit(-4, real_log, "/m/model.gguf")
    assert "built for a newer computer" in msg
    assert "The runner is incomplete" not in msg
    assert "Reinstall the runner" not in msg


def test_diagnosis_missing_library_needs_real_load_failure_words():
    # Deep-test (V37): bare "ggml" in the log is startup chatter,
    # not a missing library. A crash (exit 1) whose log only
    # mentions ggml must NOT be called "runner incomplete".
    msg = runner.diagnose_server_exit(
        1, "llama_server: initializing ...\n"
           "see https://github.com/ggml-org/llama.cpp/pull/25655\n",
        "/m/model.gguf")
    assert "The runner is incomplete" not in msg


def test_diagnosis_port_in_use_names_the_port():
    msg = runner.diagnose_server_exit(
        1, "error: failed to listen on 127.0.0.1:65208: address "
           "already in use\n",
        "/m/model.gguf", port=65208)
    assert "Something else is already using port 65208" in msg
    assert "Close the other copy" in msg


def test_diagnosis_cuda_refusal_is_the_card():
    msg = runner.diagnose_server_exit(
        1, "CUDA error: no CUDA-capable device is detected\n",
        "/m/model.gguf")
    assert "graphics card refused" in msg
    assert "RAM" not in msg


def test_diagnosis_cuda_out_of_memory_is_vram_not_ram():
    msg = runner.diagnose_server_exit(
        1, "CUDA error: out of memory\n", "/m/model.gguf")
    assert "graphics card ran out of its own memory (VRAM)" in msg
    assert "Close other programs to free memory" not in msg


def test_diagnosis_oom_kill_with_short_ram_blames_ram(tmp_path, monkeypatch):
    # Free RAM (0.5 GB) is less than the brain file (2 GB):
    # RAM really is the cause here.
    model = tmp_path / "big.gguf"
    with open(model, "wb") as f:
        f.truncate(2_000_000_000)
    monkeypatch.setattr(runner, "_free_ram_gb", lambda: 0.5)
    msg = runner.diagnose_server_exit(-9, "", model)
    assert "ran out of free memory" in msg
    assert "0.5 GB free" in msg
    # V30: the diagnosis names the smaller brain to try, with
    # its size and download link — not a bare "smaller brain".
    # V40.10: the smallest RECOMMENDED brain is the 4B starter,
    # not the 1B — the 1B/3B are no longer recommended.
    assert "smallest brain" in msg
    assert "Qwen 4B abliterated (the starter)" in msg
    assert "2.71 GB" in msg


def test_diagnosis_oom_kill_with_plenty_ram_does_not_blame_ram(
        tmp_path, monkeypatch):
    # Bunny's case in shape: killed, but 11 GB free — memory
    # was probably NOT the cause, and the message must say so.
    model = tmp_path / "big.gguf"
    with open(model, "wb") as f:
        f.truncate(2_000_000_000)
    monkeypatch.setattr(runner, "_free_ram_gb", lambda: 11.0)
    msg = runner.diagnose_server_exit(-9, "", model)
    assert "ran out of free memory" not in msg
    assert "memory was probably not the cause" in msg
    assert "11.0 GB" in msg


def test_diagnosis_137_is_diagnosed_like_a_kill(tmp_path, monkeypatch):
    # 137 is the same SIGKILL as -9, as a shell reports it
    # (128+9): it used to fall through to "I do not know why".
    model = tmp_path / "big.gguf"
    with open(model, "wb") as f:
        f.truncate(2_000_000_000)
    monkeypatch.setattr(runner, "_free_ram_gb", lambda: 0.5)
    msg = runner.diagnose_server_exit(137, "", model)
    assert "ran out of free memory" in msg
    assert "0.5 GB free" in msg


def test_diagnosis_137_with_plenty_ram_does_not_blame_ram(
        tmp_path, monkeypatch):
    model = tmp_path / "big.gguf"
    with open(model, "wb") as f:
        f.truncate(2_000_000_000)
    monkeypatch.setattr(runner, "_free_ram_gb", lambda: 11.0)
    msg = runner.diagnose_server_exit(137, "", model)
    assert "memory was probably not the cause" in msg
    assert "exit code 137" in msg
    assert "exit code -9" not in msg


def test_diagnosis_start_snapshot_beats_post_death_measure(
        tmp_path, monkeypatch):
    # Free RAM at start was 0.5 GB (short); by the time the
    # server died its memory was freed and a fresh measurement
    # says 11 GB. The diagnosis must use the start figure —
    # otherwise an OOM kill reads as "probably not memory".
    model = tmp_path / "big.gguf"
    with open(model, "wb") as f:
        f.truncate(2_000_000_000)
    monkeypatch.setattr(runner, "_free_ram_gb", lambda: 11.0)
    msg = runner.diagnose_server_exit(
        -9, "", model, free_ram_gb_at_start=0.5)
    assert "ran out of free memory" in msg
    assert "0.5 GB free" in msg


def test_wait_until_healthy_honours_stop():
    # The owner's stop during startup ends the wait at once —
    # the old code waited out the whole deadline (600s floor)
    # before noticing.
    class FakeProc:
        def poll(self):
            return None

    runner.request_stop()
    try:
        err = runner._wait_until_healthy(
            FakeProc(), 59999, ["llama-server", "-m", "x"])
    finally:
        runner.clear_stop()
    assert err is not None
    assert "stopped" in err


def test_diagnosis_unknown_says_so_and_shows_last_words(tmp_path):
    log = tmp_path / "server.log"
    log.write_text("some line\nweird thing happened\nboom\n")
    msg = runner.diagnose_server_exit(
        1, "some line\nweird thing happened\nboom\n",
        "/m/model.gguf", log_path=str(log))
    assert "I do not know why the server stopped" in msg
    assert "Its last words were:" in msg
    assert "weird thing happened" in msg
    assert str(log) in msg
    assert "RAM" not in msg


def test_diagnosis_mmproj_failure_names_the_vision_file():
    msg = runner.diagnose_server_exit(
        1, "error: failed to load mmproj from file\n",
        "/m/model.gguf")
    assert "vision file (mmproj)" in msg


# ----------------------------------------------------------------
# The retry rule: only transient failures get a second try
# ----------------------------------------------------------------

def test_transient_rule_deterministic_failures_do_not_retry():
    assert runner._startup_failure_is_transient(
        1, "failed to load model from file") is False
    assert runner._startup_failure_is_transient(
        1, "error while loading shared libraries") is False
    assert runner._startup_failure_is_transient(
        -1073741515, "") is False
    assert runner._startup_failure_is_transient(
        -4, "") is False
    assert runner._startup_failure_is_transient(
        1, "CUDA error: no CUDA-capable device") is False


def test_transient_rule_oom_and_port_and_unknown_do_retry():
    # V32: an out-of-memory kill (exit -9) is NOT retried any
    # more — retrying blindly just repeats it, and the failure
    # message already tells the owner to close other programs
    # first, then try again. A taken port and an unknown cause
    # still get one retry.
    assert runner._startup_failure_is_transient(-9, "") is False
    assert runner._startup_failure_is_transient(137, "") is False
    assert runner._startup_failure_is_transient(
        1, "address already in use") is True
    assert runner._startup_failure_is_transient(1, "") is True


# ----------------------------------------------------------------
# The command no longer hides the server's own log
# ----------------------------------------------------------------

def test_server_command_has_no_log_disable():
    server = {"path": "/fake/bin/llama-server", "mode": "server",
              "kind": "cpu"}
    cmd = runner.build_server_command(
        server, "/m/model.gguf", 4096, 8080)
    assert "--log-disable" not in cmd


# ----------------------------------------------------------------
# start_server with a fake binary: the whole path, end to end
# ----------------------------------------------------------------

_FAKE_SERVER = '''#!/usr/bin/env python3
import os, sys
mode = os.environ.get("FAKE_SERVER_MODE", "healthy")
if mode == "fail-model":
    sys.stderr.write("error: failed to load model from file\\n")
    sys.stderr.flush()
    sys.exit(1)
if mode == "fail-dll":
    sys.stderr.write("error while loading shared libraries: "
                     "libcublas.so.12: cannot open shared object "
                     "file\\n")
    sys.stderr.flush()
    sys.exit(1)
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{\\"status\\":\\"ok\\"}")
        else:
            self.send_response(404)
            self.end_headers()
    def log_message(self, *a):
        pass
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''


@pytest.fixture()
def fake_server(tmp_path):
    path = tmp_path / "llama-server"
    path.write_text(_FAKE_SERVER)
    os.chmod(path, 0o755)
    return str(path)


@pytest.fixture()
def good_model(tmp_path):
    # A file that passes every check V31 makes (valid magic,
    # valid header) under a name no size table knows — so the
    # fake server is genuinely launched, and the diagnosis is
    # exercised end to end.
    model = tmp_path / "TestBrain.gguf"
    _write_valid_gguf(model)
    return model


def _new_logs():
    return {p for p in Path(tempfile.gettempdir()).glob(
        "wren-llama-server-*.log")}


def test_start_server_model_failure_is_diagnosed_not_retried(
        fake_server, tmp_path, monkeypatch):
    # A binary that dies saying the model could not load: the
    # message names the file, and there is NO retry — a second
    # launch would die the same way. The file here is a
    # valid-header model of the wrong size, so the diagnosis
    # blames the file and names the sizes. V32: the file is
    # unpinned (a pinned file is refused by its hash before
    # launch), so the size table is pointed at its name.
    monkeypatch.setenv("FAKE_SERVER_MODE", "fail-model")
    before = _new_logs()
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model)
    monkeypatch.setitem(runner.KNOWN_MODEL_BYTES,
                        "SomeOtherModel.gguf", 807697440)
    monkeypatch.setitem(runner.KNOWN_MODEL_URLS,
                        "SomeOtherModel.gguf",
                        "https://example.invalid/SomeOtherModel.gguf")
    result = runner.start_server(
        model, 1024,
        server={"path": fake_server, "mode": "server"})
    assert result["ok"] is False
    assert "could not be loaded" in result["error"]
    assert "damaged or unfinished" in result["error"]
    assert "0.81 GB" in result["error"]
    assert "Reinstall the runner" not in result["error"]
    assert "Retried once" not in result["error"]
    assert "RAM" not in result["error"]
    assert "No text was generated" in result["error"]
    # The server's own words were captured, not thrown away.
    new = _new_logs() - before
    assert len(new) == 1
    assert "failed to load model" in next(iter(new)).read_text()


def test_start_server_missing_dll_is_diagnosed(
        fake_server, good_model, monkeypatch):
    monkeypatch.setenv("FAKE_SERVER_MODE", "fail-dll")
    result = runner.start_server(
        good_model, 1024,
        server={"path": fake_server, "mode": "server"})
    assert result["ok"] is False
    # V32: a library named in the log says "runner incomplete".
    assert "The runner is incomplete" in result["error"]
    assert "Retried once" not in result["error"]


def test_start_server_missing_model_never_launches(
        fake_server, monkeypatch):
    # The pre-check fails before any launch: no log file, no
    # server start, just the plain missing-file message.
    monkeypatch.setenv("FAKE_SERVER_MODE", "fail-model")
    before = _new_logs()
    result = runner.start_server(
        "/no/such/model.gguf", 1024,
        server={"path": fake_server, "mode": "server"})
    assert result["ok"] is False
    assert "missing" in result["error"]
    assert "Put the model file back" in result["error"]
    assert _new_logs() - before == set()


def test_start_server_damaged_header_never_launches(
        tmp_path, fake_server, monkeypatch):
    # V31: a file whose header is damaged never launches — the
    # plain header message names the damage and the download
    # link, with no server start and no log file.
    monkeypatch.setenv("FAKE_SERVER_MODE", "fail-model")
    before = _new_logs()
    short = tmp_path / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"
    short.write_bytes(b"GGUF" + b"\x00" * 100)
    result = runner.start_server(
        short, 1024, server={"path": fake_server, "mode": "server"})
    assert result["ok"] is False
    assert "header" in result["error"]
    assert "damaged" in result["error"]
    assert "huggingface.co" in result["error"]
    assert _new_logs() - before == set()


def test_start_server_valid_header_wrong_size_launches(
        tmp_path, fake_server, monkeypatch):
    # V31: a valid header is launched even when the size looks
    # off — the server is the judge. The fake server dies
    # saying the model could not load, and the diagnosis
    # blames the file and names the sizes. V32: the file is
    # unpinned (a pinned file is refused by its hash before
    # launch), so the size table is pointed at its name.
    monkeypatch.setenv("FAKE_SERVER_MODE", "fail-model")
    before = _new_logs()
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model)
    monkeypatch.setitem(runner.KNOWN_MODEL_BYTES,
                        "SomeOtherModel.gguf", 807697440)
    monkeypatch.setitem(runner.KNOWN_MODEL_URLS,
                        "SomeOtherModel.gguf",
                        "https://example.invalid/SomeOtherModel.gguf")
    result = runner.start_server(
        model, 1024, server={"path": fake_server, "mode": "server"})
    assert result["ok"] is False
    assert "could not be loaded" in result["error"]
    assert "0.81 GB" in result["error"]
    assert "Reinstall the runner" not in result["error"]
    assert "Retried once" not in result["error"]
    new = _new_logs() - before
    assert len(new) == 1
    assert "failed to load model" in next(iter(new)).read_text()


def test_start_server_healthy_run_keeps_and_cleans_its_log(
        fake_server, good_model, monkeypatch):
    monkeypatch.setenv("FAKE_SERVER_MODE", "healthy")
    result = runner.start_server(
        good_model, 1024,
        server={"path": fake_server, "mode": "server"})
    assert result["ok"] is True, result
    handle = result["handle"]
    assert handle.get("log_path")
    log_path = handle["log_path"]
    assert Path(log_path).is_file()
    runner.stop_server(handle)
    assert not Path(log_path).exists()
    assert result["port"] not in runner._ACTIVE_SERVERS


def test_wait_until_healthy_exit_carries_the_diagnosis(tmp_path):
    from unittest import mock
    log = tmp_path / "server.log"
    log.write_text("llama_model_load: error: failed to load model "
                   "from file\n")
    proc = mock.Mock()
    proc.poll.return_value = 1
    proc.returncode = 1
    err = runner._wait_until_healthy(
        proc, 65208, ["/fake/llama-server", "-m", "/m/model.gguf"],
        log_path=str(log), model_path="/m/model.gguf")
    assert "exit code 1" in err
    assert "could not be loaded" in err
    assert "Command: /fake/llama-server" in err
    assert "enough RAM is free" not in err


def test_4b_pin_is_checked_not_just_present(tmp_path, monkeypatch):
    # The 4B test brain Bunny picked (Nov 21) is pinned by its
    # real SHA-256, taken from the file itself — a file with
    # that name but other bytes must be refused, not waved
    # through on header + size alone.
    monkeypatch.setattr(runner, "_HASH_CACHE_PATH",
                        str(tmp_path / "hashes.json"))
    pin = runner.KNOWN_MODEL_SHA256.get(
        "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf")
    assert pin == ("423f10b6ec2d99c3378143d7cd3b80eb4887b3ed"
                   "92103103ac59173b404f4f7c")
    fake = tmp_path / "Huihui-Qwen3.5-4B-abliterated.Q4_K_M.gguf"
    fake.write_bytes(b"not the 4B brain")
    ok, problem = runner.verify_model_hash(fake)
    assert ok is False
    assert "does not match" in problem


def test_hash_cache_write_failure_warns_once(
        tmp_path, monkeypatch, capsys):
    # A fingerprint cache that cannot be saved used to fail
    # silently, so every start re-hashed the big files and
    # looked like a slow start. Now it says so — once.
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(runner, "_HASH_CACHE_PATH",
                        str(blocker / "hashes.json"))
    monkeypatch.setattr(runner, "_HASH_CACHE_WARNED", False)
    try:
        runner._write_hash_cache({"a": 1})
        out1 = capsys.readouterr().out
        assert "could not save the model fingerprint cache" in out1
        assert "re-checked" in out1
        runner._write_hash_cache({"a": 1})
        assert capsys.readouterr().out == ""
    finally:
        runner._HASH_CACHE_WARNED = False
