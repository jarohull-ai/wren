"""V31 tests: the brain-never-loads fix (Bunny's tester, Nov 16 ~23:53 CST).

Two bugs, one root: V30's file check looked only at a file's
size and its first four bytes, so a right-sized file with a
damaged header passed the check and died in the server — and
V30's diagnosis blamed the file while hiding the server's own
words, so a bad runner looked exactly like a bad file. And the
brain-slot picker offered every .gguf on disk, including the
memory helper (all-MiniLM) and the vision projector, which can
never be brains.

The runner half of the fix is covered in
test_runner_diagnostics.py (header validation, size warning,
runner-vs-file diagnosis). This file covers the picker half,
the warning travelling with a start, and the real model files
on disk (skipped when they are not there).
"""

import json
import os
import struct
import tempfile
from pathlib import Path

import pytest

from tools import model_picker, runner
from tools import two_model

EMBEDDER = "all-MiniLM-L6-v2-Q4_K_M.gguf"
RERANKER = "ms-marco-MiniLM-L6-v2-Q8_0.gguf"
MMPROJ = "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf"
BRAIN_1B = "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"
BRAIN_3B = "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf"


def _make_fake_gguf(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"GGUF")
        f.write(struct.pack("<IQQ", 3, 1, 1))


@pytest.fixture()
def models_dir(tmp_path):
    d = tmp_path / "models"
    for name in (BRAIN_1B, BRAIN_3B, EMBEDDER, RERANKER, MMPROJ):
        _make_fake_gguf(d / name)
    return d


# ----------------------------------------------------------------
# The picker: only real chat brains are offered or stored
# ----------------------------------------------------------------

def test_list_choices_excludes_helpers_and_projector(models_dir):
    choices = model_picker.list_choices(models_dir)
    assert choices[0] == "auto"
    assert choices[1:] == sorted([BRAIN_1B, BRAIN_3B])
    assert EMBEDDER not in choices
    assert RERANKER not in choices
    assert MMPROJ not in choices


def test_is_brain_model_names_each_kind():
    assert model_picker.is_brain_model(BRAIN_1B) is True
    assert model_picker.is_brain_model(BRAIN_3B) is True
    assert model_picker.is_brain_model(EMBEDDER) is False
    assert model_picker.is_brain_model(RERANKER) is False
    assert model_picker.is_brain_model(MMPROJ) is False
    assert model_picker.is_brain_model(
        "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf") is True


def test_set_pick_refuses_the_embedder_as_brain2(models_dir, tmp_path):
    result = model_picker.set_pick("brain2", EMBEDDER, models_dir,
                                   base=tmp_path)
    assert result["ok"] is False
    assert "memory helper" in result["error"]
    assert "cannot talk" in result["error"]
    assert model_picker.get_pick("brain2", models_dir,
                                 base=tmp_path) == ""


def test_set_pick_refuses_the_projector_as_brain(models_dir, tmp_path):
    result = model_picker.set_pick("brain", MMPROJ, models_dir,
                                   base=tmp_path)
    assert result["ok"] is False
    assert "vision projector" in result["error"]
    assert model_picker.get_pick("brain", models_dir,
                                 base=tmp_path) == ""


def test_set_pick_refuses_a_browsed_embedder(models_dir, tmp_path):
    # A Browse… pick of the helper from anywhere on the PC.
    # V32: the real helper file is used (a fake header is now
    # refused by the launch verdict before the helper check
    # ever runs), copied elsewhere so the browse path is real.
    real = (Path(__file__).resolve().parent.parent / "models"
            / EMBEDDER)
    if not real.is_file():
        pytest.skip("no real embedder file on disk")
    elsewhere = tmp_path / "elsewhere" / EMBEDDER
    elsewhere.parent.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.copyfile(real, elsewhere)
    result = model_picker.set_pick("brain2", str(elsewhere),
                                   models_dir, base=tmp_path)
    assert result["ok"] is False
    assert "memory helper" in result["error"]


def test_set_pick_still_stores_a_real_brain(models_dir, tmp_path):
    result = model_picker.set_pick("brain2", BRAIN_1B, models_dir,
                                   base=tmp_path)
    assert result["ok"] is True, result
    assert result["pick"] == BRAIN_1B


def test_stale_embedder_pick_is_named_not_missing(models_dir, tmp_path):
    # A pick stored before V31: the status must say what the
    # file IS (the memory helper), not claim it is "not on
    # disk" when it is right there — and the route falls
    # through to the chain.
    self_dir = tmp_path / "self"
    self_dir.mkdir()
    (self_dir / "model_picks.json").write_text(
        json.dumps({"brain2": EMBEDDER}))
    status = model_picker.pick_status("brain2", models_dir,
                                      base=tmp_path)
    assert "memory helper" in status["detail"]
    assert "not on disk" not in status["detail"]
    assert "set the slot back to auto" in status["detail"]
    assert model_picker.picked_route("brain2", models_dir) is None


# ----------------------------------------------------------------
# The thinker: same rule
# ----------------------------------------------------------------

def test_thinker_candidates_exclude_helpers(models_dir):
    candidates = two_model.list_thinker_candidates(models_dir)
    assert candidates == sorted([BRAIN_1B, BRAIN_3B])
    assert EMBEDDER not in candidates
    assert MMPROJ not in candidates


def test_set_thinker_model_refuses_the_embedder(models_dir, tmp_path):
    switches = tmp_path / "switches.json"
    result = two_model.set_thinker_model(
        EMBEDDER, models_dir, switches_path=switches)
    assert result["ok"] is False
    assert "memory helper" in result["error"]


def test_thinker_choice_ignores_a_stale_embedder_pick(models_dir):
    # A stored thinker pick from before V31 naming the helper:
    # it is ignored and the critic pick is used instead — the
    # helper is never run as a thinker.
    choice = two_model.thinker_model_choice(
        models_dir, {"thinker_model": EMBEDDER})
    assert choice["model"] is None
    assert "the owner's thinker_model pick" not in choice["reason"]


# ----------------------------------------------------------------
# The size warning travels with a start
# ----------------------------------------------------------------

_FAKE_HEALTHY_SERVER = '''#!/usr/bin/env python3
import sys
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


def _write_valid_gguf(path):
    data = bytearray()
    data += b"GGUF"
    data += struct.pack("<I", 3)
    data += struct.pack("<Q", 1)
    data += struct.pack("<Q", 1)
    key = b"general.architecture"
    data += struct.pack("<Q", len(key))
    data += key
    data += struct.pack("<I", 8)
    data += struct.pack("<Q", 5)
    data += b"llama"
    tname = b"token_embd.weight"
    data += struct.pack("<Q", len(tname))
    data += tname
    data += struct.pack("<I", 1)
    data += struct.pack("<Q", 1_000_000)
    data += struct.pack("<I", 0)
    data += struct.pack("<Q", 0)
    # V32: the tensor data itself, so the tail check passes —
    # the header claims 1,000,000 F32 elements (4 MB), and the
    # data starts at the next 32-byte boundary after the header.
    pad = (-len(data)) % 32
    data += b"\x00" * pad
    data += b"\x00" * (1_000_000 * 4)
    Path(path).write_bytes(bytes(data))
    return Path(path)


def test_start_server_carries_the_size_warning(tmp_path, monkeypatch):
    # A valid-header model of the wrong size starts fine — and
    # the result carries the size warning for the caller. V32:
    # the file is unpinned (a pinned file is refused by its
    # hash before launch), so the size table is pointed at its
    # name.
    server = tmp_path / "llama-server"
    server.write_text(_FAKE_HEALTHY_SERVER)
    os.chmod(server, 0o755)
    model = tmp_path / "SomeOtherModel.gguf"
    _write_valid_gguf(model)
    monkeypatch.setitem(runner.KNOWN_MODEL_BYTES,
                        "SomeOtherModel.gguf", 807697440)
    monkeypatch.setitem(runner.KNOWN_MODEL_URLS,
                        "SomeOtherModel.gguf",
                        "https://example.invalid/SomeOtherModel.gguf")
    result = runner.start_server(
        model, 1024, server={"path": str(server), "mode": "server"})
    assert result["ok"] is True, result
    assert result.get("warning") is not None
    assert "0.81 GB" in result["warning"]
    runner.stop_server(result["handle"])


# ----------------------------------------------------------------
# The real model files on disk (skipped when they are not there)
# ----------------------------------------------------------------

def test_real_model_files_pass_the_check():
    base = Path(__file__).resolve().parent.parent / "models"
    names = ["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
             "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf",
             "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"]
    missing = [n for n in names if not (base / n).is_file()]
    if missing:
        pytest.skip("model files not on disk: %s" % ", ".join(missing))
    for name in names:
        assert runner.check_model_file(base / name) is None
        assert runner.model_file_size_warning(base / name) is None
