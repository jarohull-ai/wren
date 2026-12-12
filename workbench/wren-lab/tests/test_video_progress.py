"""Tests for the video render progress display.

Bunny (Nov 13 ~05:54): while a video rendered, the GUI showed
nothing until it was done. Now the render runs in the
background, each stage lands in status.json as "stage", the
GUI's sync tick shows the stage in the status line, and the
finished video (or the plain failure) lands as a chat row,
whatever tab is showing. A second video ask while one renders
is refused plainly — one video at a time, never queued
silently.

What these tests prove, mocked only (fake script writer, fake
narrator, fake picture/tune slots, real ffmpeg for one tiny
render; the GUI methods run unbound on a stub app with a
recording status line and chat, and one test drives the real
GUI under xvfb): the stages reach status.json in order; the
background chat turn returns at once; a second ask is refused
plainly; stage changes reach the status line in order and only
on change; the completion row names the finished mp4 and the
`video list` hint; the failure row says plainly what went
wrong; a render finishing on another tab still lands in chat.
The one wiring these tests do NOT prove is a live render on
her T430: real narration, real picture/tune models, and the
T430's render speed. That needs her, and has not happened.

Never touches the live videos/ folder — every test uses
tmp_path as base (videomod.BASE monkeypatched).
"""

import json
import math
import struct
import sys
import time
import tkinter as tk
import types
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod  # noqa: E402
from gui.app import WrenGui  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import video_maker as videomod  # noqa: E402

FAKE_SCRIPT = (
    "Rainbows happen when sunlight hits raindrops. The light "
    "bends and splits into colours.\n\n"
    "Chart: Colours in a rainbow — red: 1, orange: 2, yellow: 3, "
    "green: 4, blue: 5.\n\n"
    "You see a rainbow when the sun is behind you and the rain "
    "is in front of you."
)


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


def _fake_script_fn(prompt):
    return FAKE_SCRIPT


def _allow_narration(monkeypatch):
    monkeypatch.setattr(videomod, "narration_available",
                        lambda: (True, "fake"))


class FakeNarrator:
    """Narrator fake: one sine WAV per scene, 1.0 s each."""

    def __call__(self, text, out_path):
        _sine_wav(out_path, seconds=1.0)
        return {"ok": True, "path": str(out_path), "seconds": 1.0,
                "error": ""}


class FakeImageRunner:
    def __init__(self, fail=False):
        self.fail = fail
        self.seeds = []

    def generate(self, prompt, output_path, seed=None, size=512):
        if self.fail:
            return {"ok": False, "path": None, "seconds": None,
                    "error": "the picture slot is off in this test"}
        self.seeds.append(seed)
        _solid_png(output_path)
        return {"ok": True, "path": str(output_path), "seconds": 0.1,
                "error": "", "size": 512}


class FakeMusicRunner:
    def __init__(self, fail=False, seconds=2.0):
        self.fail = fail
        self.seconds = seconds

    def generate(self, prompt, output_path, duration_s=10):
        if self.fail:
            return {"ok": False, "path": None, "seconds": None,
                    "error": "the music slot is off in this test"}
        _sine_wav(output_path, seconds=self.seconds, rate=32000,
                  freq=330.0)
        return {"ok": True, "path": str(output_path),
                "seconds": 0.1, "error": "",
                "duration_s": self.seconds, "sample_rate": 32000}


def _write_job(base, name, state, stage="", kind="explainer",
               topic="rainbows", detail="", error="", path=None,
               warnings=None):
    """Hand-write one job's status.json, as the render would."""
    job = Path(base) / "videos" / name
    job.mkdir(parents=True, exist_ok=True)
    videomod._write_status(job, {
        "ok": state == "done", "kind": kind, "topic": topic,
        "state": state, "stage": stage, "detail": detail,
        "warnings": list(warnings or []), "error": error,
        "path": path, "scenes": 3, "seconds": 9.0,
        "job_dir": str(job)})
    return job


@pytest.fixture
def video_tree(tmp_path, monkeypatch):
    """A scratch tree as the video tree (videomod.BASE)."""
    monkeypatch.setattr(videomod, "BASE", tmp_path)
    return tmp_path


# -- Stages in status.json -----------------------------------------

def test_stages_land_in_status_json_in_order(tmp_path, monkeypatch):
    _allow_narration(monkeypatch)
    seen = []

    def progress(line):
        # The stage in status.json is the line just reported.
        jobs = videomod.jobs_status(tmp_path)
        assert jobs, "no job yet at stage %r" % line
        assert jobs[0]["stage"] == line, (
            "status.json stage %r is not the stage just "
            "reported %r" % (jobs[0]["stage"], line))
        seen.append(line)

    res = videomod.make_video(
        "explainer", "rainbows", generate_fn=_fake_script_fn,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(seconds=2.0),
        narrator=FakeNarrator(), base=tmp_path, progress=progress)
    assert res["ok"] is True, res.get("error")
    assert seen == [
        "Writing the script for rainbows...",
        "Reading scene 1 of 3 aloud...",
        "Making the picture for scene 1 of 3...",
        "Reading scene 2 of 3 aloud...",
        "Making the picture for scene 2 of 3...",
        "Reading scene 3 of 3 aloud...",
        "Making the picture for scene 3 of 3...",
        "Making a quiet tune to go underneath...",
        "Mixing the voice, music and sounds...",
        "Putting the video together — this is the slow part on "
        "this machine, a few minutes for a short video.",
    ]


def test_running_job_and_jobs_status_carry_stage(tmp_path):
    job = _write_job(tmp_path, "rainbows-20260101-000000",
                     "running", stage="Making a quiet tune...")
    found = videomod.running_job(tmp_path)
    assert found is not None
    assert found["job_dir"] == str(job)
    assert found["stage"] == "Making a quiet tune..."
    assert found["state"] == "running"
    # Once it is done, nothing is running.
    _write_job(tmp_path, "rainbows-20260101-000000", "done",
               detail="Your explainer video about rainbows is ready.")
    assert videomod.running_job(tmp_path) is None


# -- Background turn + one at a time -------------------------------

def test_background_chat_turn_returns_at_once(tmp_path, monkeypatch):
    _allow_narration(monkeypatch)
    started_at = time.monotonic()
    reply = videomod.handle_chat_turn(
        "make a video explaining rainbows", base=tmp_path,
        generate_fn=_fake_script_fn, image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(seconds=2.0),
        narrator=FakeNarrator(), background=True)
    assert reply is not None
    assert "I'm making your" in reply
    assert "I'll tell you here when it's done" in reply
    # It returned at once — the render is still running.
    assert time.monotonic() - started_at < 5
    running = videomod.running_job(tmp_path)
    assert running is not None
    assert running["topic"] == "rainbows"
    # ...and it finishes on its own.
    deadline = time.time() + 90
    while time.time() < deadline:
        st = videomod.job_status(running["job_dir"])
        if st.get("state") == "done":
            break
        time.sleep(0.5)
    else:
        pytest.fail("background render did not finish: %s" % st)
    assert Path(st["path"]).is_file()


def test_second_video_ask_refused_plainly(tmp_path, monkeypatch):
    _write_job(tmp_path, "rainbows-20260101-000000",
               "running", stage="Reading scene 1 of 3 aloud...")
    before = sorted((tmp_path / "videos").iterdir())
    reply = videomod.handle_chat_turn(
        "make a slideshow of cats", base=tmp_path,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(fail=True), picture_count=2)
    assert reply is not None
    assert "already making" in reply
    assert "rainbows" in reply
    assert "one video at a time" in reply
    assert sorted((tmp_path / "videos").iterdir()) == before
    # Same refusal in background mode — no second render starts.
    reply = videomod.handle_chat_turn(
        "make a slideshow of cats", base=tmp_path, background=True,
        image_runner=FakeImageRunner(),
        music_runner=FakeMusicRunner(fail=True), picture_count=2)
    assert "already making" in reply
    assert sorted((tmp_path / "videos").iterdir()) == before


def test_gui_chat_turn_refuses_second_video(tmp_path, monkeypatch):
    _write_job(tmp_path, "rainbows-20260101-000000",
               "running", stage="Reading scene 1 of 3 aloud...")
    switches_path = tmp_path / "switches.json"
    switches_path.write_text(
        json.dumps({"master": True, "voice": True}),
        encoding="utf-8")
    store = tmp_path / "self" / "memories.json"
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text("{}", encoding="utf-8")
    reply = chatmod._handle_command_turn(
        "make a slideshow of cats", fm.empty_store(),
        fm.empty_people(), "2026-11-13",
        {"store": str(store), "switches": str(switches_path)})
    assert reply is not None
    assert "already making" in reply
    assert "rainbows" in reply


# -- The GUI watch, on a stub app (no display) ---------------------

class _StubApp(SimpleNamespace):
    """The few things the video-progress GUI methods touch: a
    recording _set_status and _append_chat, and the watch
    state. The real WrenGui methods run unbound on it."""

    def __init__(self):
        super().__init__(_video_watch=None, _video_last_poll=0.0)
        self.statuses = []
        self.chat = []
        # The poll calls _video_stage_status on self, so the
        # stub needs the real method bound — an unbound call
        # would raise AttributeError inside the poll, and the
        # poll's own never-raise guard would swallow it.
        self._video_stage_status = types.MethodType(
            WrenGui._video_stage_status, self)

    def _set_status(self, text):
        self.statuses.append(text)

    def _append_chat(self, who, text):
        self.chat.append((who, text))

    def _poll(self):
        """One poll, with the one-second throttle reset."""
        self._video_last_poll = 0.0
        WrenGui._poll_video_render(self)


def test_stage_updates_reach_status_line_in_order(video_tree):
    _write_job(video_tree, "rainbows-20260101-000000",
               "running", stage="Writing the script for rainbows...")
    stub = _StubApp()
    stub._poll()
    assert stub.statuses == [
        "Making your video — writing the script for rainbows..."]
    # Same stage again: no new status line.
    stub._poll()
    assert stub.statuses == [
        "Making your video — writing the script for rainbows..."]
    # Next stage: a new line, in order.
    _write_job(video_tree, "rainbows-20260101-000000",
               "running", stage="Reading scene 1 of 3 aloud...")
    stub._poll()
    assert stub.statuses == [
        "Making your video — writing the script for rainbows...",
        "Making your video — reading scene 1 of 3 aloud..."]
    assert stub.chat == []


def test_completion_row_names_file_and_hint(video_tree):
    job = _write_job(video_tree, "rainbows-20260101-000000",
                     "running", stage="Putting the video together...")
    stub = _StubApp()
    stub._poll()
    assert stub.statuses == [
        "Making your video — putting the video together..."]
    mp4 = job / "rainbows.mp4"
    _write_job(video_tree, "rainbows-20260101-000000", "done",
               detail=("Your explainer video about rainbows is "
                       "ready: %s (3 scenes, 9 seconds)." % mp4),
               path=str(mp4),
               warnings=["Picture 2 is a title card instead of a "
                         "picture — the picture slot is off."])
    stub._poll()
    assert len(stub.chat) == 1
    who, row = stub.chat[0]
    assert who == "Wren"
    assert str(mp4) in row
    assert "video list" in row
    assert "title card" in row
    assert stub.statuses[-1] == "Your video is ready."
    # Landed once — a further poll adds nothing.
    stub._poll()
    assert len(stub.chat) == 1


def test_failure_row_says_plainly(video_tree):
    _write_job(video_tree, "rainbows-20260101-000000",
               "running", stage="Making the tune for rainbows...")
    stub = _StubApp()
    stub._poll()
    assert stub.statuses == [
        "Making your video — making the tune for rainbows..."]
    _write_job(video_tree, "rainbows-20260101-000000", "failed",
               error=("I could not make the tune for this music "
                      "video — no video was made."))
    stub._poll()
    assert len(stub.chat) == 1
    who, row = stub.chat[0]
    assert who == "Wren"
    assert "could not make the tune" in row
    assert "is ready" not in row
    assert stub.statuses[-1] == "The video did not finish."
    stub._poll()
    assert len(stub.chat) == 1


def test_vanished_status_stops_watching_quietly(video_tree):
    job = _write_job(video_tree, "rainbows-20260101-000000",
                     "running", stage="Writing the script...")
    stub = _StubApp()
    stub._poll()
    assert stub.statuses
    (job / "status.json").unlink()
    stub._poll()
    assert stub.chat == []
    assert stub._video_watch is None


def test_stage_status_words_are_plain():
    stub = _StubApp()
    assert stub._video_stage_status(None) == "Making your video…"
    assert stub._video_stage_status("") == "Making your video…"
    assert stub._video_stage_status(
        "Writing the script for rainbows...") == \
        "Making your video — writing the script for rainbows..."
    assert stub._video_stage_status(
        "Putting the video together — this is the slow part.") == \
        "Making your video — putting the video together — " \
        "this is the slow part."


# -- The real GUI under xvfb ---------------------------------------

def test_completion_lands_in_chat_on_another_tab(
        tmp_path, monkeypatch):
    """The finished row lands in the chat list even when the
    Chat tab is not the one showing."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        monkeypatch.setattr(videomod, "BASE", tmp_path)
        app = WrenGui(root)
        root.update_idletasks()
        job = _write_job(tmp_path, "rainbows-20260101-000000",
                         "running",
                         stage="Writing the script for rainbows...")
        tabs = [app.notebook.tab(i, "text")
                for i in range(app.notebook.index("end"))]
        app.notebook.select(tabs.index("Guide"))
        root.update_idletasks()
        assert app.notebook.tab(
            app.notebook.select(), "text") == "Guide"
        app._video_last_poll = 0.0
        app._poll_video_render()
        assert "writing the script" in app._status_var.get()
        # It finishes while she is still on the Guide tab.
        mp4 = job / "rainbows.mp4"
        _write_job(tmp_path, "rainbows-20260101-000000", "done",
                   detail=("Your explainer video about rainbows is "
                           "ready: %s (3 scenes, 9 seconds)." % mp4),
                   path=str(mp4))
        app._video_last_poll = 0.0
        app._poll_video_render()
        assert app.notebook.tab(
            app.notebook.select(), "text") == "Guide"
        text = app.chat_log.get("1.0", "end")
        assert str(mp4) in text
        assert "video list" in text
        assert "Your video is ready." in app._status_var.get()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
