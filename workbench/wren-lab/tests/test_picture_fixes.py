"""V40.2 (Dec 1): the eight Part 6 picture fixes — quick tests.

Each fix gets at least one test that runs without a picture
model, without a GPU, and without a brain server. Slow or
hardware-gated behaviour is faked with the same hooks the
production code already carries (a stand-in runner, a fake
_run_worker, a fake install function, a fake status file).
"""

import json
import sys
import threading
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import image_gen as imagemod
from tools import model_picker as pickmod


class FakeRunner:
    """A stand-in picture runner: writes a fake file, says ok."""

    def __init__(self, fail_with=None):
        self.calls = []
        self.fail_with = fail_with

    def generate(self, prompt, out, **kw):
        self.calls.append(prompt)
        Path(out).write_text("fake picture", encoding="utf-8")
        if self.fail_with:
            return {"ok": False, "error": self.fail_with}
        return {"ok": True, "path": out}


def _read_log(path):
    return [json.loads(x) for x in
            Path(path).read_text(encoding="utf-8").splitlines()
            if x.strip()]


# Fix 6 — bare drawing asks reach the picture door -------------

def test_bare_draw_reaches_picture_door(tmp_path, monkeypatch):
    monkeypatch.setattr(imagemod, "PICTURE_DECISION_LOG",
                        tmp_path / "picture-decisions.log")
    runner = FakeRunner()
    for text in ("draw a cat", "paint a sunset", "sketch a dog",
                 "draw me a cat", "Draw a red barn please"):
        reply = imagemod.handle_chat_turn(
            text, switches={"image_gen": True}, base=str(tmp_path),
            runner=runner)
        assert reply is not None and "Picture saved to" in reply, text
    assert runner.calls == ["cat", "sunset", "dog", "cat", "red barn"]
    lines = _read_log(tmp_path / "picture-decisions.log")
    assert [l["outcome"] for l in lines] == ["success"] * 5


def test_bare_draw_idioms_and_negations_stay_out(tmp_path):
    runner = FakeRunner()
    for text in ("draw a blank", "draw a conclusion",
                 "paint the town red",
                 "draw attention to the problem",
                 "draw a line under it", "draw a breath",
                 "don't draw a cat", "do not paint a sunset",
                 "never draw a cat"):
        assert imagemod.handle_chat_turn(
            text, switches={"image_gen": True}, base=str(tmp_path),
            runner=runner) is None, text
    assert runner.calls == []


def test_bare_draw_switch_off(tmp_path, monkeypatch):
    monkeypatch.setattr(imagemod, "PICTURE_DECISION_LOG",
                        tmp_path / "picture-decisions.log")
    assert "image_gen switch is OFF" in imagemod.handle_chat_turn(
        "draw a cat", switches={"image_gen": False},
        base=str(tmp_path))
    assert imagemod.handle_chat_turn(
        "draw a blank", switches={"image_gen": False},
        base=str(tmp_path)) is None
    lines = _read_log(tmp_path / "picture-decisions.log")
    assert [l["outcome"] for l in lines] == ["switch"]


def test_timeout_message_names_sd_turbo():
    msg = imagemod._plain_timeout_message(3600)
    assert "SD Turbo" in msg
    assert "Models tab" in msg
    assert "1-step picture" in msg


# Fix 2 — honest download sizes --------------------------------

def test_library_messages_state_honest_size(tmp_path, monkeypatch):
    monkeypatch.setattr(imagemod, "PICTURE_INSTALL_STATUS",
                        tmp_path / "picture-libs-install.json")
    monkeypatch.setattr(imagemod, "missing_libraries",
                        lambda *a: True)
    state, detail = imagemod.picture_libraries_state(start=False)
    assert state == "missing_library"
    assert "2-3 GB" in detail
    assert "200 MB" in detail
    assert "about 200 MB, a few minutes" not in detail


def test_library_install_message_honest_size(tmp_path, monkeypatch):
    monkeypatch.setattr(imagemod, "PICTURE_INSTALL_STATUS",
                        tmp_path / "picture-libs-install.json")
    monkeypatch.setattr(imagemod, "missing_libraries",
                        lambda *a: True)
    monkeypatch.setattr(imagemod, "install_picture_libraries",
                        lambda: (True, "fake done"))
    state, detail = imagemod.picture_libraries_state(start=True)
    assert state == "installing"
    assert "2-3 GB" in detail
    assert "200 MB" in detail
    for _ in range(50):
        if imagemod._read_picture_install_status().get(
                "status") == "done":
            break
        time.sleep(0.1)
    assert imagemod._read_picture_install_status().get(
        "status") == "done"


def test_model_message_says_wren_does_not_download(
        tmp_path, monkeypatch):
    monkeypatch.setattr(imagemod, "missing_libraries",
                        lambda *a: [])
    monkeypatch.setattr(imagemod, "hardware_gate",
                        lambda probe: (True, []))
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"image_gen": True,
                                    "master": True}),
                        encoding="utf-8")
    runner = imagemod.ImageRunner(
        model_dir=str(tmp_path / "models" / "stable-diffusion-v1-5"),
        switches_path=str(switches))
    st = runner.status()
    assert st["state"] == "missing_model"
    assert "does not download" in st["detail"]
    assert "you download it yourself" in st["detail"]
    assert "huggingface.co" in st["detail"]


def test_model_picker_says_you_download_it_yourself(tmp_path):
    (tmp_path / "self").mkdir(parents=True)
    (tmp_path / "self" / "model_picks.json").write_text(
        json.dumps({}), encoding="utf-8")
    detail = pickmod.pick_status("picture",
                                 base=str(tmp_path))["detail"]
    assert "you download this yourself" in detail
    assert "to download" not in detail
    (tmp_path / "self" / "model_picks.json").write_text(
        json.dumps({"picture": "sd-turbo"}), encoding="utf-8")
    detail = pickmod.pick_status("picture",
                                 base=str(tmp_path))["detail"]
    assert "you download this yourself" in detail
    assert "to download" not in detail
    (tmp_path / "self" / "model_picks.json").write_text(
        json.dumps({"picture": "sd-turbo-single"}), encoding="utf-8")
    detail = pickmod.pick_status("picture",
                                 base=str(tmp_path))["detail"]
    assert "you download this yourself" in detail
    assert "to download" not in detail


# Fix 8 — no phantom "still downloading" after a restart --------

def test_stale_installing_state_restarts(tmp_path, monkeypatch):
    monkeypatch.setattr(imagemod, "PICTURE_INSTALL_STATUS",
                        tmp_path / "picture-libs-install.json")
    monkeypatch.setattr(imagemod, "missing_libraries",
                        lambda *a: True)
    monkeypatch.setattr(imagemod, "install_picture_libraries",
                        lambda: (True, "fake done"))
    imagemod._INSTALL_RUNNING = False
    imagemod._write_picture_install_status("installing",
                                           "downloading")
    # A report-only probe says the install stopped, never
    # "still downloading" for a dead install.
    state, detail = imagemod.picture_libraries_state(start=False)
    assert state == "missing_library"
    assert "stopped" in detail
    # A real ask restarts the install instead of reporting the
    # stale state for 30 minutes.
    state, detail = imagemod.picture_libraries_state(start=True)
    assert state == "installing"
    assert "starting it again" in detail
    for _ in range(50):
        if imagemod._read_picture_install_status().get(
                "status") == "done":
            break
        time.sleep(0.1)
    assert imagemod._read_picture_install_status().get(
        "status") == "done"


# Fix 1 — one-line picture health check -------------------------

def test_picture_health_line_names_all_four_steps():
    line = imagemod.picture_health_line(
        switches={"image_gen": False, "master": True})
    assert line.startswith("Pictures:")
    assert "switch OFF" in line
    assert "libraries" in line
    assert "model" in line
    assert "graphics card" in line
    assert "\n" not in line
    line_on = imagemod.picture_health_line(
        switches={"image_gen": True, "master": True})
    assert "switch ON" in line_on


# Fix 3 — picture-decision log line -----------------------------

def test_decision_log_switch_and_success(tmp_path, monkeypatch):
    monkeypatch.setattr(imagemod, "PICTURE_DECISION_LOG",
                        tmp_path / "picture-decisions.log")
    imagemod.handle_chat_turn(
        "draw a cat", switches={"image_gen": False},
        base=str(tmp_path))
    runner = FakeRunner()
    imagemod.handle_chat_turn(
        "draw a cat", switches={"image_gen": True},
        base=str(tmp_path), runner=runner)
    lines = _read_log(tmp_path / "picture-decisions.log")
    assert [l["outcome"] for l in lines] == ["switch", "success"]
    assert lines[0]["prompt"] == "draw a cat"
    assert lines[0]["device"] == ""
    assert lines[1]["wait_s"] is None or lines[1]["wait_s"] >= 0


# Fix 4 — Stop actually stops a picture -------------------------

def test_request_picture_stop_kills_worker():
    imagemod._STOP_REQUESTED = False
    result = {}

    def run():
        result["res"] = imagemod._run_worker(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            60)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    time.sleep(0.5)
    assert imagemod.request_picture_stop() is True
    t.join(timeout=10)
    assert not t.is_alive()
    assert result["res"]["stopped"] is True
    imagemod._STOP_REQUESTED = False


def test_worker_without_stop_is_not_stopped():
    imagemod._STOP_REQUESTED = False
    res = imagemod._run_worker(
        [sys.executable, "-c", "print('hi')"], 30)
    assert res["stopped"] is False
    assert res["timed_out"] is False


# Fix 7 — re-check the card at generation time ------------------

def _card_test_runner(tmp_path, monkeypatch):
    """A real ImageRunner with its gates faked open, so only
    the card check is under test."""
    monkeypatch.setattr(imagemod, "PICTURE_DECISION_LOG",
                        tmp_path / "picture-decisions.log")
    monkeypatch.setattr(imagemod, "missing_libraries",
                        lambda *a: [])
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"image_gen": True,
                                    "master": True}),
                        encoding="utf-8")
    runner = imagemod.ImageRunner(
        model_dir=str(tmp_path / "models" / "stable-diffusion-v1-5"),
        switches_path=str(switches))
    monkeypatch.setattr(
        runner, "status",
        lambda: {"state": "not_loaded", "detail": "", "ok": False,
                 "model_repo": "", "model_name": "", "variant": "",
                 "model_dir": "", "error": "", "explain": ""})
    return runner


def test_card_unusable_refuses_plainly(tmp_path, monkeypatch):
    runner = _card_test_runner(tmp_path, monkeypatch)
    monkeypatch.setattr(imagemod, "_picture_device",
                        lambda: ("cpu", False))
    monkeypatch.setattr(
        imagemod, "detect_picture_gpu",
        lambda run=None: {"has_gpu": True, "name": "GeForce GTX 1050",
                          "vram_gb": 2.0, "reason": ""})

    def _never_run(argv, timeout_s):
        raise AssertionError("worker must not run when the card "
                             "is unusable")

    monkeypatch.setattr(imagemod, "_run_worker", _never_run)
    res = runner._generate_via_worker(
        "a cat", str(tmp_path / "out.png"), None, 512)
    assert res["ok"] is False
    assert "not usable" in res["error"]
    assert "driver" in res["error"]
    assert "GeForce GTX 1050" in res["error"]
    lines = _read_log(tmp_path / "picture-decisions.log")
    assert [l["outcome"] for l in lines] == ["hardware"]
    assert lines[0]["device"] == "cpu"


# Fix 5 — progress during generation ----------------------------

def test_picture_progress_while_worker_runs(tmp_path, monkeypatch):
    runner = _card_test_runner(tmp_path, monkeypatch)
    monkeypatch.setattr(imagemod, "_picture_device",
                        lambda: ("cuda", True))
    monkeypatch.setattr(
        imagemod, "detect_picture_gpu",
        lambda run=None: {"has_gpu": True, "name": "GeForce GTX 1050",
                          "vram_gb": 2.0, "reason": ""})

    def _slow_worker(argv, timeout_s):
        # argv is [python, "-m", "tools.image_gen_worker", job.json]
        # — the job file is the LAST argument.
        job = json.loads(Path(argv[-1]).read_text(encoding="utf-8"))
        time.sleep(2.0)
        Path(job["output_path"]).write_bytes(b"fake png")
        return {"timed_out": False, "returncode": 0, "pid": 1,
                "data": {"ok": True, "seconds": 2.0},
                "stderr_tail": "", "stopped": False}

    monkeypatch.setattr(imagemod, "_run_worker", _slow_worker)
    imagemod._STOP_REQUESTED = False
    result = {}

    def run():
        result["res"] = runner._generate_via_worker(
            "a cat", str(tmp_path / "out.png"), None, 512)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    for _ in range(30):
        if imagemod.picture_progress().get("active"):
            break
        time.sleep(0.05)
    prog = imagemod.picture_progress()
    assert prog["active"] is True
    assert prog["elapsed_s"] >= 0
    assert prog["prompt"] == "a cat"
    t.join(timeout=10)
    assert not t.is_alive()
    assert result["res"]["ok"] is True
    assert imagemod.picture_progress()["active"] is False
    lines = _read_log(tmp_path / "picture-decisions.log")
    assert [l["outcome"] for l in lines] == ["success"]
    assert lines[0]["device"] == "cuda"
    assert lines[0]["wait_s"] is not None and lines[0]["wait_s"] >= 0
