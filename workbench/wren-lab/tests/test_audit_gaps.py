"""Tests for the capability-audit gap fixes (Nov 13, 2026):
W1 longrun gating, W2 vision gating, W4/W5 people-tracker
gating, W8 CLI skill-request gate, the alive_mode bundle fix,
and the W3/W6 GUI drivers (mocked).

Every switch here was decorative or missing a driver before
the fix — the tests prove the switch now does what its
explanation says. Test people are invented (Violet, Jordan,
Sam); faces are scripted boxes, never real people.
"""

import json
import sys
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from PIL import Image

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import main as mainmod  # noqa: E402
from gui import switches_info  # noqa: E402
from gui.app import WrenGui  # noqa: E402
from tools import alive as alivemod  # noqa: E402
from tools import longrun as lrmod  # noqa: E402
from tools import looker as lookmod  # noqa: E402
from tools import room_vision as rvmod  # noqa: E402
from tools import skill_learning as skillmod  # noqa: E402
from tools import thought_tray as traymod  # noqa: E402
from tools import vision as visionmod  # noqa: E402
from tools import watch_play as wpmod  # noqa: E402

NOW = 1_762_000_000
CENTRED = (400, 350, 200, 250)
LEFT = (100, 350, 150, 200)


# --- W1: long-run autonomous mode ----------------------------------


def test_longrun_enable_refused_when_switch_off(tmp_path):
    run = lrmod.LongRun(state_path=tmp_path / "lr.json",
                        switches={"longrun_autonomous": False})
    assert run.enable() is False
    assert run.state["enabled"] is False
    assert run.active() is False


def test_longrun_enable_and_tick_work_when_switch_on(tmp_path):
    run = lrmod.LongRun(state_path=tmp_path / "lr.json",
                        switches={"longrun_autonomous": True})
    assert run.enable() is True
    assert run.active() is True
    assert "long-run is off" not in run.tick()


def test_longrun_tick_refused_when_switch_off_even_if_enabled(tmp_path):
    state = tmp_path / "lr.json"
    run = lrmod.LongRun(state_path=state,
                        switches={"longrun_autonomous": True})
    assert run.enable() is True
    # Same state file, switch now off: the tick refuses even
    # though the stored state still says enabled.
    run2 = lrmod.LongRun(state_path=state,
                         switches={"longrun_autonomous": False})
    assert "longrun_autonomous switch is OFF" in run2.tick()


def test_longrun_cli_on_refuses_when_switch_off(monkeypatch, capsys):
    monkeypatch.setattr(lrmod, "_live_switches", lambda: {})
    a = SimpleNamespace(cmd="longrun", sub="on", text=[])
    assert mainmod.cmd_v15(a) == 1
    assert "longrun_autonomous switch is OFF" in capsys.readouterr().out


# --- W2: built-in vision --------------------------------------------


def _red_png(tmp_path):
    path = tmp_path / "red.png"
    Image.new("RGB", (40, 40), (255, 0, 0)).save(path)
    return path


def test_analyse_skips_builtin_when_switch_off(tmp_path):
    result = visionmod.analyse(
        _red_png(tmp_path), switches={"vision_builtin": False})
    assert result["colours"] == []
    assert result["ocr"] == ""
    assert any("vision_builtin switch is OFF" in n
               for n in result["notes"])


def test_analyse_reads_colours_when_switch_on(tmp_path):
    result = visionmod.analyse(
        _red_png(tmp_path), switches={"vision_builtin": True})
    assert "#ff0000" in result["colours"]


def test_describe_picture_off_says_so_plainly(tmp_path):
    text = visionmod.describe_picture(
        _red_png(tmp_path), use_vlm=False,
        switches={"vision_builtin": False})
    assert "vision_builtin switch is OFF" in text
    assert "Colours in the picture" not in text


def test_analyse_missing_file_still_says_so_when_off():
    result = visionmod.analyse(
        "/tmp/does-not-exist-xyz.png",
        switches={"vision_builtin": False})
    assert "not a picture I can open" in result["notes"][0]


# --- W4/W5: people tracker ------------------------------------------


def _vision(switches):
    vision = rvmod.RoomVision(switches=dict(switches))
    vision.start_session()
    return vision


def test_people_tracker_off_skips_tracking():
    vision = _vision({"camera": True, "people_tracker": False})
    fired = vision.feed_frame(boxes=[CENTRED, LEFT], at=NOW)
    assert fired == []
    assert vision.faces_now() == []
    assert vision.display_faces_now() == []


def test_people_tracker_on_tracks_faces():
    vision = _vision({"camera": True, "people_tracker": True})
    assert vision.feed_frame(boxes=[CENTRED], at=NOW) == []
    fired = vision.feed_frame(boxes=[CENTRED, LEFT], at=NOW + 10)
    assert fired and fired[0]["label"] == "Face 2"
    assert vision.faces_now() == ["Face 1", "Face 2"]


def test_people_tracker_off_for_one_frame_skips_update():
    vision = _vision({"camera": True, "people_tracker": True})
    vision.feed_frame(boxes=[CENTRED], at=NOW)
    assert vision.faces_now() == ["Face 1"]
    # One frame fed with the switch off: no update, no new label.
    vision.feed_frame(boxes=[CENTRED, LEFT], at=NOW + 10,
                      switches={"camera": True,
                                "people_tracker": False})
    assert vision.faces_now() == ["Face 1"]


# --- W8: CLI skill request gate --------------------------------------


def test_skill_request_refused_when_switch_off(monkeypatch, capsys):
    monkeypatch.setattr(mainmod, "switches",
                        lambda: {"skill_learning": False})
    a = SimpleNamespace(cmd="skill", sub="request",
                        text=["x", "|", "y", "|", "z"])
    assert mainmod.cmd_v15(a) == 1
    assert "skill_learning switch is OFF" in capsys.readouterr().out


def test_skill_request_works_when_switch_on(monkeypatch, capsys):
    monkeypatch.setattr(mainmod, "switches",
                        lambda: {"skill_learning": True})
    monkeypatch.setattr(skillmod, "request_skill",
                        lambda *a, **k: ({"id": 7}, None))
    a = SimpleNamespace(cmd="skill", sub="request",
                        text=["find owls", "|", "tool", "|", "src"])
    assert mainmod.cmd_v15(a) == 0
    assert "Skill request #7" in capsys.readouterr().out


# --- alive_mode: the bundle is actually applied ---------------------


def test_alive_set_switch_on_applies_bundle(tmp_path):
    path = tmp_path / "switches.json"
    path.write_text(json.dumps({"master": True}), encoding="utf-8")
    ok, msg = switches_info.set_switch(
        "alive_mode", True, switches_path=path)
    assert ok, msg
    stored = json.loads(path.read_text())
    assert stored["alive_mode"] is True
    for key in alivemod.BUNDLE_SWITCHES:
        assert stored[key] is True, key
    assert stored["master"] is True  # untouched


def test_alive_set_switch_off_removes_bundle(tmp_path):
    path = tmp_path / "switches.json"
    path.write_text(json.dumps(
        {"master": True, "alive_mode": True, "voice": True,
         "handsfree": True, "proactive_think_speak": True,
         "soak_digest": True}), encoding="utf-8")
    ok, msg = switches_info.set_switch(
        "alive_mode", False, switches_path=path)
    assert ok, msg
    stored = json.loads(path.read_text())
    assert stored["alive_mode"] is False
    for key in alivemod.BUNDLE_SWITCHES:
        assert stored[key] is False, key
    assert stored["master"] is True  # untouched


# --- W3/W6: GUI drivers (mocked) -------------------------------------


class FakeLooker:
    instances = []

    def __init__(self, describe_fn=None, on_look=None,
                 on_looking=None, is_busy=None, on_frame=None):
        self.describe_fn = describe_fn
        self.on_look = on_look
        self.on_looking = on_looking
        self.is_busy = is_busy
        self.on_frame = on_frame
        self.started = False
        self.ended = False
        self.looks = 0
        # Real-time vision (Nov 28, V40.2) added a continuous mode
        # to the real Looker; the fake mirrors it so _look_tick's
        # `.continuous` read (gui/app.py) works on the fake too.
        self.continuous = False
        FakeLooker.instances.append(self)

    def start_session(self):
        self.started = True
        return True, ""

    def end_session(self):
        self.ended = True
        self.started = False
        return True

    def start_continuous(self, on_boxes=None, describe_async_fn=None):
        self.continuous = True

    def stop_continuous(self):
        self.continuous = False

    def look_once(self, path="/tmp/wren_look.jpg", now=None):
        self.looks += 1
        return False, "not time yet"


class FakeLookerNoCamera(FakeLooker):
    def start_session(self):
        return False, "No camera was found — I cannot look."


class FakeWatcher:
    instances = []

    def __init__(self, game=None, capture_fn=None, on_cheer=None):
        self.capture_fn = capture_fn
        self.on_cheer = on_cheer
        self.active = False
        self.checks = 0
        FakeWatcher.instances.append(self)

    def start(self, game=None):
        self.active = True
        return True

    def stop(self):
        self.active = False
        return True

    def check(self):
        self.checks += 1
        return None


def _gui_app(tmp_path, monkeypatch):
    """A real WrenGui under Xvfb, with switches pointed at a
    tmp file so the real self/switches.json is never touched."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    root.withdraw()
    switches_path = tmp_path / "switches.json"
    switches_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(switches_info, "SWITCHES_FILE", switches_path)
    app = WrenGui(root)
    root.update_idletasks()
    return root, app


def _switches_on(monkeypatch, **over):
    base = {"master": True,
            "look_and_talk": False, "camera": False,
            "eyes_free": False, "watch_play": False,
            "screen": False, "vision_vlm": False,
            "vision_builtin": True}
    base.update(over)
    monkeypatch.setattr(switches_info, "read_switches",
                        lambda switches_path=None: dict(base))
    return base


def test_look_tick_starts_and_drives_looker(tmp_path, monkeypatch):
    FakeLooker.instances.clear()
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        _switches_on(monkeypatch, look_and_talk=True, camera=True)
        monkeypatch.setattr(lookmod, "Looker", FakeLooker)
        app._look_tick()
        assert len(FakeLooker.instances) == 1
        looker = FakeLooker.instances[0]
        assert looker.started is True
        assert looker.looks == 1
        assert app._looker is looker
        # Real-time vision (Nov 28, V40.2) wires the pictures-mode
        # still feed: _look_tick passes on_frame=_feed_look_still so
        # a still feeds the room pipeline (the gap the GUI had).
        # The old "on_frame is None" assertion predates that wiring.
        # (== not `is`: each attribute access makes a new bound
        # method object for the same underlying method.)
        assert looker.on_frame == app._feed_look_still
        app._look_tick()
        assert looker.looks == 2  # same session, driven again
    finally:
        root.destroy()


def test_look_tick_ends_session_when_switch_off(tmp_path, monkeypatch):
    FakeLooker.instances.clear()
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        _switches_on(monkeypatch, look_and_talk=True, camera=True)
        monkeypatch.setattr(lookmod, "Looker", FakeLooker)
        app._look_tick()
        looker = FakeLooker.instances[0]
        assert looker.started is True
        _switches_on(monkeypatch, look_and_talk=False, camera=True)
        app._look_tick()
        assert looker.ended is True
        assert app._looker is None
    finally:
        root.destroy()


def test_look_tick_does_nothing_without_camera(tmp_path, monkeypatch):
    FakeLooker.instances.clear()
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        _switches_on(monkeypatch, look_and_talk=True, camera=False)
        monkeypatch.setattr(lookmod, "Looker", FakeLooker)
        app._look_tick()
        assert FakeLooker.instances == []
        assert app._looker is None
    finally:
        root.destroy()


def test_look_tick_failed_start_is_not_retried(tmp_path, monkeypatch):
    FakeLookerNoCamera.instances.clear()
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        _switches_on(monkeypatch, look_and_talk=True, camera=True)
        monkeypatch.setattr(lookmod, "Looker", FakeLookerNoCamera)
        app._look_tick()
        app._look_tick()
        assert len(FakeLookerNoCamera.instances) == 1
        assert app._looker is None
        assert app._looker_failed is True
    finally:
        root.destroy()


def test_look_busy_reflects_speaking_listening_answering(
        tmp_path, monkeypatch):
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        assert app._look_busy() is False
        app._avatar_last_speaking = True
        assert app._look_busy() is True
        app._avatar_last_speaking = False
        app._avatar_last_listening = True
        assert app._look_busy() is True
        app._avatar_last_listening = False
        app._room_answering = True
        assert app._look_busy() is True
    finally:
        root.destroy()


def test_describe_look_passes_live_switches(tmp_path, monkeypatch):
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        seen = {}

        def fake_describe(path, prompt=None, models_dir=None,
                          use_vlm=True, switches=None):
            seen["switches"] = switches
            seen["use_vlm"] = use_vlm
            return "a red chair"

        _switches_on(monkeypatch, vision_vlm=False)
        monkeypatch.setattr(visionmod, "describe_picture",
                            fake_describe)
        assert app._describe_look("/tmp/x.png") == "a red chair"
        assert seen["switches"]["vision_builtin"] is True
        assert seen["use_vlm"] is False
    finally:
        root.destroy()


def test_feed_look_records_to_the_stream(tmp_path, monkeypatch):
    # A look feeds the senses stream — the thinker decides
    # when it is spoken. No tray, no button any more
    # (Bunny, Nov 13 ~21:44).
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        from tools import senses_stream as streammod
        fed = []
        monkeypatch.setattr(
            streammod, "record",
            lambda source, text, kind="event", at=None, path=None: (
                fed.append((source, text, kind)) or None))
        app._feed_look("I looked around: a red chair")
        assert fed == [("camera", "I looked around: a red chair",
                        "observation")]
    finally:
        root.destroy()


def test_watch_tick_starts_and_drives_watcher(tmp_path, monkeypatch):
    FakeWatcher.instances.clear()
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        _switches_on(monkeypatch, watch_play=True, screen=True)
        monkeypatch.setattr(wpmod, "GameWatcher", FakeWatcher)
        app._watch_play_tick()
        assert len(FakeWatcher.instances) == 1
        watcher = FakeWatcher.instances[0]
        assert watcher.active is True
        assert watcher.checks == 1
        assert app._watcher is watcher
        app._watch_play_tick()
        assert watcher.checks == 2
    finally:
        root.destroy()


def test_watch_tick_stops_when_switch_off(tmp_path, monkeypatch):
    FakeWatcher.instances.clear()
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        _switches_on(monkeypatch, watch_play=True, screen=True)
        monkeypatch.setattr(wpmod, "GameWatcher", FakeWatcher)
        app._watch_play_tick()
        watcher = FakeWatcher.instances[0]
        _switches_on(monkeypatch, watch_play=False, screen=True)
        app._watch_play_tick()
        assert watcher.active is False
        assert app._watcher is None
    finally:
        root.destroy()


def test_watch_tick_uses_eyes_free_for_screen(tmp_path, monkeypatch):
    FakeWatcher.instances.clear()
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        _switches_on(monkeypatch, watch_play=True, screen=False,
                     eyes_free=True)
        monkeypatch.setattr(wpmod, "GameWatcher", FakeWatcher)
        app._watch_play_tick()
        assert len(FakeWatcher.instances) == 1
    finally:
        root.destroy()


def test_watch_tick_does_nothing_without_screen(tmp_path, monkeypatch):
    FakeWatcher.instances.clear()
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        _switches_on(monkeypatch, watch_play=True, screen=False,
                     eyes_free=False)
        monkeypatch.setattr(wpmod, "GameWatcher", FakeWatcher)
        app._watch_play_tick()
        assert FakeWatcher.instances == []
    finally:
        root.destroy()


def test_watch_capture_reads_ocr_and_deletes_file(
        tmp_path, monkeypatch):
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        shot = tmp_path / "shot.png"
        shot.write_bytes(b"fake-png")
        monkeypatch.setattr(
            "tools.screen_watch.capture_screenshot",
            lambda path=None: (str(shot), ""))
        monkeypatch.setattr(
            "tools.vision.ocr_text",
            lambda path: "YOU WIN score: 500")
        assert app._watch_capture() == "YOU WIN score: 500"
        assert not shot.exists()
    finally:
        root.destroy()
