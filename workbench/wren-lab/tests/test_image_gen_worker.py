"""Hang guard for picture generation (V38, Nov 21): a stuck
picture is stopped instead of sitting there eating the computer
forever. _run_worker runs a one-shot worker process with a time
limit and SIGKILLs the whole process group on timeout;
ImageRunner.generate() uses the worker path for the real
pipeline and keeps the in-process path for injected factories.
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import image_gen


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------

MODERN_PROBE = {
    "cpu_flags": ["avx2", "avx", "sse4_1"], "has_avx2": True,
    "total_ram_bytes": 16 * 1024 ** 3, "cpu_count": 8,
    "machine": "x86_64", "system": "Linux",
}


def _switches_file(tmp_path, **overrides):
    path = Path(tmp_path) / "switches.json"
    data = {"master": True,
            "music_gen": False, "image_gen": False}
    data.update(overrides)
    path.write_text(json.dumps(data))
    return str(path)


def _complete_gen_dir(tmp_path):
    # A whole folder (V40.1): the wholeness gate refuses garbage
    # weight files as damaged, so each .safetensors fixture is a
    # valid header, sparse to the repo's recorded bytes — no disk
    # used. Configs stay plain text.
    d = Path(tmp_path) / "sd-turbo"
    sizes = image_gen.FOLDER_WEIGHT_SIZES["stabilityai/sd-turbo"]
    for name in image_gen.MODEL_FILES:
        p = d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if name in sizes:
            header = {"tensor": {"dtype": "F32", "shape": [2],
                                 "data_offsets": [0, 8]}}
            raw = json.dumps(header).encode("utf-8")
            p.write_bytes(len(raw).to_bytes(8, "little") + raw
                          + b"\x00" * 8)
            with open(p, "r+b") as fh:
                fh.truncate(sizes[name])
        else:
            p.write_bytes(b"fake weights, not a real model")
    return d


class _FakeImagePipe:
    """Injected picture pipeline: records the call, returns a
    small real PIL image."""

    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        img = Image.new("RGB", (64, 64), "purple")

        class _Result:
            images = [img]

        return _Result()


def _real_runner(tmp_path):
    """A runner on the REAL factory (no injection), with the
    pre-flight monkeypatched past the gates so the worker path
    itself is what gets exercised."""
    sw = _switches_file(tmp_path, image_gen=True)
    return image_gen.ImageRunner(
        model_dir=str(Path(tmp_path) / "sd-turbo"),
        switches_path=sw, hardware_probe=MODERN_PROBE)


# ----------------------------------------------------------------------
# (a) _run_worker kills a sleeping worker on timeout
# ----------------------------------------------------------------------

def test_run_worker_kills_sleeping_worker_on_timeout():
    argv = [sys.executable, "-c", "import time; time.sleep(30)"]
    t0 = time.perf_counter()
    res = image_gen._run_worker(argv, 1.0)
    elapsed = time.perf_counter() - t0
    assert res["timed_out"] is True
    assert res["returncode"] == -9  # SIGKILLed, not left running
    assert res["data"] is None
    assert elapsed < 10.0, "waited %.1fs for a 30s sleep" % elapsed
    # The process is really gone — not a zombie, not an orphan.
    with pytest.raises(ProcessLookupError):
        os.kill(res["pid"], 0)


# ----------------------------------------------------------------------
# (b) _run_worker returns parsed JSON from a quick worker
# ----------------------------------------------------------------------

def test_run_worker_returns_parsed_json():
    code = ("import json; print(json.dumps("
            "{'ok': True, 'path': '/tmp/x.png', 'seconds': 1.5}))")
    res = image_gen._run_worker([sys.executable, "-c", code], 30.0)
    assert res["timed_out"] is False
    assert res["returncode"] == 0
    assert res["data"] == {"ok": True, "path": "/tmp/x.png",
                           "seconds": 1.5}
    assert res["stderr_tail"] == ""


def test_run_worker_unparseable_stdout_reports_stderr_tail():
    code = "import sys; print('hello'); sys.stderr.write('boom\\n')"
    res = image_gen._run_worker([sys.executable, "-c", code], 30.0)
    assert res["timed_out"] is False
    assert res["returncode"] == 0
    assert res["data"] is None
    assert "boom" in res["stderr_tail"]


# ----------------------------------------------------------------------
# (c) generate() through the worker path: timeout / OOM / error
# ----------------------------------------------------------------------

def _patch_preflight(monkeypatch, runner):
    """Past the gates, so the worker path is what is tested."""
    monkeypatch.setattr(image_gen, "missing_libraries",
                        lambda *a: [])
    monkeypatch.setattr(runner, "status",
                        lambda: {"state": "not_loaded", "detail": ""})


def test_generate_worker_path_timeout_message(tmp_path, monkeypatch):
    runner = _real_runner(tmp_path)
    _patch_preflight(monkeypatch, runner)
    monkeypatch.setenv("WREN_PICTURE_TIMEOUT_S", "120")
    seen = {}

    def _hanging_worker(argv, timeout_s):
        seen["argv"] = argv
        seen["timeout_s"] = timeout_s
        return {"timed_out": True, "returncode": -9, "pid": 12345,
                "data": None, "stderr_tail": ""}

    monkeypatch.setattr(image_gen, "_run_worker", _hanging_worker)
    out = Path(tmp_path) / "out.png"
    result = runner.generate("a red balloon", out)
    assert result["ok"] is False
    assert result["path"] is None
    assert not out.exists()
    assert seen["argv"][1:3] == ["-m", "tools.image_gen_worker"]
    assert seen["argv"][3].endswith(".json")
    assert seen["timeout_s"] == 120.0
    # The job tempfile is cleaned up after the call.
    assert not Path(seen["argv"][3]).exists()
    assert "got stuck" in result["error"]
    assert "stopped it after 2 minutes" in result["error"]
    assert "Try a smaller picture" in result["error"]


def test_generate_worker_path_oom_message(tmp_path, monkeypatch):
    runner = _real_runner(tmp_path)
    _patch_preflight(monkeypatch, runner)
    monkeypatch.setattr(
        image_gen, "_run_worker",
        lambda argv, timeout_s: {"timed_out": False, "returncode": -9,
                                 "pid": 12346, "data": None,
                                 "stderr_tail": ""})
    result = runner.generate("a red balloon", Path(tmp_path) / "o.png")
    assert result["ok"] is False
    assert "out of memory" in result["error"]
    assert "Try a smaller picture" in result["error"]


def test_generate_worker_path_worker_error_passes_through(
        tmp_path, monkeypatch):
    runner = _real_runner(tmp_path)
    _patch_preflight(monkeypatch, runner)
    monkeypatch.setattr(
        image_gen, "_run_worker",
        lambda argv, timeout_s: {
            "timed_out": False, "returncode": 1, "pid": 12347,
            "data": {"ok": False,
                     "error": "Picture generation failed "
                              "(RuntimeError: boom) — no picture "
                              "was made."},
            "stderr_tail": "Traceback (most recent call last): ..."})
    result = runner.generate("a red balloon", Path(tmp_path) / "e.png")
    assert result["ok"] is False
    assert "boom" in result["error"]


# ----------------------------------------------------------------------
# (d) injected-factory generate() still works in-process
# ----------------------------------------------------------------------

def test_generate_injected_factory_still_in_process(tmp_path):
    sw = _switches_file(tmp_path, image_gen=True)
    d = _complete_gen_dir(tmp_path)
    pipe = _FakeImagePipe()
    runner = image_gen.ImageRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda _model_dir: pipe,
        hardware_probe=MODERN_PROBE)
    out = Path(tmp_path) / "pic.png"
    result = runner.generate("a purple rabbit", out, seed=7)
    assert result["ok"] is True, result
    assert result["error"] == ""
    assert out.exists()
    with Image.open(out) as img:
        assert img.format == "PNG"
        assert img.size == (512, 512)
    assert len(pipe.calls) == 1  # ran here, in this process
    assert runner.loaded is True


# ----------------------------------------------------------------------
# (e) timeout budget: formula + env override
# ----------------------------------------------------------------------

def test_picture_timeout_s_values(monkeypatch):
    monkeypatch.delenv("WREN_PICTURE_TIMEOUT_S", raising=False)
    # 300 load + 2*150*1 = 600 (the floor).
    assert image_gen._picture_timeout_s(2, 256) == 600.0
    # 300 + 4*150*4 = 2700.
    assert image_gen._picture_timeout_s(4, 512) == 2700.0
    # 300 + 20*150*16 = 48300 -> capped at one hour.
    assert image_gen._picture_timeout_s(20, 1024) == 3600.0


def test_picture_timeout_s_env_override(monkeypatch):
    monkeypatch.setenv("WREN_PICTURE_TIMEOUT_S", "42")
    assert image_gen._picture_timeout_s(2, 256) == 42.0
    # A bad value never breaks the budget — it falls back.
    monkeypatch.setenv("WREN_PICTURE_TIMEOUT_S", "nope")
    assert image_gen._picture_timeout_s(2, 256) == 600.0


# ----------------------------------------------------------------------
# (f) gate states are NOT cached as load failures (G2)
# ----------------------------------------------------------------------

def test_gate_state_not_cached_injected_load(tmp_path):
    """Switch off -> load() fails plainly; switch back on -> the
    SAME runner loads. Before the fix the first failure was
    cached as a "failed load" and the stale switch-off reason
    kept answering after the owner fixed the cause."""
    sw = _switches_file(tmp_path, image_gen=False)
    d = _complete_gen_dir(tmp_path)
    pipe = _FakeImagePipe()
    runner = image_gen.ImageRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda _model_dir: pipe,
        hardware_probe=MODERN_PROBE)
    ok, detail = runner.load()
    assert ok is False
    assert "switch" in detail.lower()
    assert runner._load_attempted is False
    # The owner turns the switch back on (same file, rewritten).
    _switches_file(tmp_path, image_gen=True)
    ok, _detail = runner.load()
    assert ok is True, _detail
    assert runner.loaded is True


def test_gate_state_not_cached_worker_path(tmp_path, monkeypatch):
    """Same trap through the worker path: switch off -> generate()
    fails plainly; switch on -> generate() reaches the worker and
    succeeds. Before the fix the second ask got the stale
    switch-off error and the worker was never called."""
    sw = _switches_file(tmp_path, image_gen=False)
    d = _complete_gen_dir(tmp_path)
    runner = image_gen.ImageRunner(
        model_dir=str(d), switches_path=sw,
        hardware_probe=MODERN_PROBE)
    monkeypatch.setattr(image_gen, "missing_libraries",
                        lambda *a: [])
    out = Path(tmp_path) / "pic.png"
    result = runner.generate("a red balloon", out)
    assert result["ok"] is False
    assert "switch" in result["error"].lower()
    assert runner._load_attempted is False
    _switches_file(tmp_path, image_gen=True)

    def _fake_worker(argv, timeout_s):
        job = json.loads(Path(argv[3]).read_text())
        Image.new("RGB", (64, 64), "purple").save(
            job["output_path"], format="PNG")
        return {"timed_out": False, "returncode": 0, "pid": 1,
                "data": {"ok": True, "path": job["output_path"],
                         "seconds": 1.0},
                "stderr_tail": ""}

    monkeypatch.setattr(image_gen, "_run_worker", _fake_worker)
    result = runner.generate("a red balloon", out)
    assert result["ok"] is True, result
    assert out.exists()


def test_worker_success_without_file_is_not_ok(tmp_path, monkeypatch):
    """A worker that reports ok but left no file must not be
    reported as success — the chat would name a file that is
    not there."""
    runner = _real_runner(tmp_path)
    _patch_preflight(monkeypatch, runner)
    monkeypatch.setattr(
        image_gen, "_run_worker",
        lambda argv, timeout_s: {"timed_out": False, "returncode": 0,
                                 "pid": 1,
                                 "data": {"ok": True,
                                          "path": "/tmp/nope.png",
                                          "seconds": 1.0},
                                 "stderr_tail": ""})
    out = Path(tmp_path) / "ghost.png"
    result = runner.generate("a red balloon", out)
    assert result["ok"] is False
    assert "no picture file" in result["error"]


def test_worker_timeout_drops_tmp_sibling(tmp_path, monkeypatch):
    """A worker killed mid-save leaves only a .tmp sibling (the
    worker saves atomically); generate() drops it so no
    half-written file lingers next to the pictures."""
    runner = _real_runner(tmp_path)
    _patch_preflight(monkeypatch, runner)
    monkeypatch.setattr(
        image_gen, "_run_worker",
        lambda argv, timeout_s: {"timed_out": True, "returncode": -9,
                                 "pid": 1, "data": None,
                                 "stderr_tail": ""})
    out = Path(tmp_path) / "pic.png"
    tmp = Path(str(out) + ".tmp")
    tmp.write_bytes(b"half a png")
    result = runner.generate("a red balloon", out)
    assert result["ok"] is False
    assert not tmp.exists()
    assert not out.exists()


class _FailingSaveImage:
    """An image whose save lands a partial file, then fails —
    a disk-full mid-write."""

    width, height = 512, 512

    def resize(self, size):
        return self

    def save(self, path, format=None):
        Path(path).write_bytes(b"partial png bytes")
        raise OSError("No space left on device")


class _FailingSavePipe:
    def __call__(self, **kwargs):
        class _Result:
            images = [_FailingSaveImage()]

        return _Result()


def test_generate_injected_factory_saves_atomically(tmp_path):
    """Audit D16: the in-process path saves via a temp sibling
    and moves it into place, like the worker — a success leaves
    no temp sibling behind."""
    sw = _switches_file(tmp_path, image_gen=True)
    d = _complete_gen_dir(tmp_path)
    pipe = _FakeImagePipe()
    runner = image_gen.ImageRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda _model_dir: pipe,
        hardware_probe=MODERN_PROBE)
    out = Path(tmp_path) / "pic.png"
    result = runner.generate("a purple rabbit", out, seed=7)
    assert result["ok"] is True, result
    assert out.exists()
    assert not Path(str(out) + ".tmp").exists()


def test_generate_injected_factory_failed_save_leaves_nothing(tmp_path):
    """Audit D16: a save failure leaves no partial PNG at the
    final path and no temp sibling behind."""
    sw = _switches_file(tmp_path, image_gen=True)
    d = _complete_gen_dir(tmp_path)
    pipe = _FailingSavePipe()
    runner = image_gen.ImageRunner(
        model_dir=d, switches_path=sw,
        pipeline_factory=lambda _model_dir: pipe,
        hardware_probe=MODERN_PROBE)
    out = Path(tmp_path) / "pic.png"
    result = runner.generate("a purple rabbit", out, seed=7)
    assert result["ok"] is False, result
    assert not out.exists()
    assert not Path(str(out) + ".tmp").exists()
