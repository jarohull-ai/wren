"""Stage 2 video stop tests (Nov 15, 2026): a video render
has a stop handle now. "stop that" in chat sets the event
through the cancel registry (tools/cancel.py), and the
render stops between steps — the step in progress finishes
first, then the status says "stopped" and no video file is
made. Same fakes as tests/test_video_maker.py (sine WAV,
solid PNG, real ffmpeg for the render step itself).
"""
import json
import math
import struct
import threading
import time
import wave
from pathlib import Path

from tools import cancel as cancelmod
from tools import video_maker as videomod


def _sine_wav(path, seconds=1.0, rate=22050, freq=440.0):
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    n = max(1, int(seconds * rate))
    frames = b"".join(struct.pack(
        "<h", int(0.4 * 32767 * math.sin(2 * math.pi * freq * i / rate)))
        for i in range(n))
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(frames)
    return out


def _solid_png(path, color=(40, 90, 140)):
    from PIL import Image
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1280, 720), color).save(str(out), format="PNG")
    return out


class SlowImageRunner:
    """One picture per 0.6 s, so a stop has a window to land in."""

    def __init__(self):
        self.made = 0

    def generate(self, prompt, output_path, seed=None, size=512):
        time.sleep(0.6)
        self.made += 1
        _solid_png(output_path)
        return {"ok": True, "path": str(output_path), "seconds": 0.1,
                "error": "", "size": 512}


class FakeMusicRunner:
    def generate(self, prompt, output_path, duration_s=10):
        _sine_wav(output_path, seconds=2.0, rate=32000, freq=330.0)
        return {"ok": True, "path": str(output_path),
                "seconds": 0.1, "error": "",
                "duration_s": 2.0, "sample_rate": 32000}


def _wait_state(job_dir, want, timeout=30):
    deadline = time.time() + timeout
    st = {}
    while time.time() < deadline:
        st = videomod.job_status(job_dir)
        if st.get("state") == want:
            return st
        time.sleep(0.2)
    return st


def test_preset_stop_event_stops_before_start(tmp_path):
    event = threading.Event()
    event.set()
    res = videomod.make_video(
        "slideshow", "cats", image_runner=SlowImageRunner(),
        music_runner=FakeMusicRunner(), base=tmp_path,
        picture_count=2, stop_event=event)
    assert res["ok"] is False
    assert res["error"].startswith("The video render was stopped")
    assert res["path"] is None
    st = videomod.job_status(res["job_dir"])
    assert st["state"] == "stopped"
    assert not list(Path(res["job_dir"]).glob("*.mp4"))


def test_background_render_stops_via_cancel_registry(tmp_path):
    started = videomod.make_video_background(
        "slideshow", "cats", image_runner=SlowImageRunner(),
        music_runner=FakeMusicRunner(), base=tmp_path,
        picture_count=5)
    assert started["started"] is True
    # The render registered its stop handle, exactly as the
    # cancel door reads it.
    assert "video render" in cancelmod.live_jobs()
    # Let the first picture finish, then stop it the way
    # "stop that" in chat does.
    time.sleep(1.0)
    stopped = cancelmod.stop_all_jobs()
    assert any("video render" in s for s in stopped)
    st = _wait_state(started["job_dir"], "stopped", timeout=30)
    assert st.get("state") == "stopped", st
    assert not list(Path(started["job_dir"]).glob("*.mp4"))
    # The finished job unregisters itself.
    assert "video render" not in cancelmod.live_jobs()


def test_cancel_door_reply_names_the_render(tmp_path):
    # "stop that" with a live render answers with the render
    # in the stopped list — the same path the talk path takes.
    started = videomod.make_video_background(
        "slideshow", "cats", image_runner=SlowImageRunner(),
        music_runner=FakeMusicRunner(), base=tmp_path,
        picture_count=5)
    time.sleep(1.0)
    reply = cancelmod.handle_chat_turn("stop that", base=tmp_path)
    assert reply is not None
    assert "video render" in reply
    st = _wait_state(started["job_dir"], "stopped", timeout=30)
    assert st.get("state") == "stopped", st
