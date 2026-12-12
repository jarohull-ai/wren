"""Tests for the UI-grounding wiring (Nov 14 sweep fix):
tools/grounding.py had no path in — no step tool, no chat
words, no CLI command. What is proven here:

  * the steps engine's "ground" tool lists the screen's
    numbered elements and picks one by NUMBER, never
    coordinates; the pick reaches the click with the right
    element (the OS hands are stubbed — a real click on a
    real screen is device-gated to her T430);
  * app_control OFF waits for the owner, never clicks;
  * the chat door answers "what is on the screen" and
    "click element 3" in both talk paths, and ordinary
    chat falls through;
  * the CLI parses `ground list` / `ground pick 3` and
    refuses plainly with App control off.

The screenshot is a known drawn one (three boxes, real text)
with a fake detector, copied from test_grounding.py — the
real OCR leg runs on it. The click and the verify are
stubbed at the module seam (click_element / verify_click),
so the test proves the number -> element -> click path
without pretending a click happened on this machine.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import grounding as gnd  # noqa: E402
from tools import steps_engine as eng  # noqa: E402
import main as mainmod  # noqa: E402

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": True, "background_jobs": True}
OFF = dict(ON, app_control=False)

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

BOXES = [
    {"kind": "Button", "name": "Save",
     "bbox": (60, 60, 220, 120)},
    {"kind": "Button", "name": "Cancel",
     "bbox": (300, 60, 480, 120)},
    {"kind": "TextBox", "name": "Search",
     "bbox": (60, 180, 360, 240)},
]


def _screenshot(tmp_path):
    path = tmp_path / "screen.png"
    img = Image.new("RGB", (800, 400), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(FONT, 32)
    except Exception:
        font = ImageFont.load_default()
    for box in BOXES:
        left, top, right, bottom = box["bbox"]
        draw.rectangle([left, top, right, bottom],
                       outline="#c0c0c0", width=2)
        draw.text((left + 12, top + 12), box["name"],
                  fill="black", font=font)
    img.save(str(path), "PNG")
    return str(path)


class FakeDetector:
    name = "fake-detector"

    def detect(self, screenshot_path):
        return {"ok": True,
                "elements": [dict(BOXES[2]), dict(BOXES[1]),
                             dict(BOXES[0])],
                "error": ""}


def _caption_stub(image_path, element):
    return {"ok": True,
            "text": "a %s called %s" % (
                element.get("kind", "element").lower(),
                element.get("name") or "thing"),
            "error": ""}


def _fake_built(tmp_path):
    return gnd.build_element_list(
        _screenshot(tmp_path), detector=FakeDetector(),
        caption_fn=_caption_stub)


def _fake_ground(monkeypatch, tmp_path):
    """ground() returns the known fake list, whatever the
    screen is."""
    built = _fake_built(tmp_path)
    assert built["ok"] is True
    monkeypatch.setattr(gnd, "ground", lambda *a, **k: built)
    return built


def _stub_click(monkeypatch, calls):
    """The OS hands, stubbed at the module seam: record the
    element the click was given, say it ran; the verify says
    it worked."""
    def fake_click(element, app=None, switches=None, **kw):
        calls.append(element)
        return {"ok": True, "centre": (150, 90),
                # The real executor's shape: a verified click
                # carries its own verification (K/S/M) — the
                # stub must mirror it, or the click is reported
                # as not done.
                "verified": True,
                "read_back": "stub clicked %s" % element.get("name"),
                "note": "stub clicked %s" % element.get("name")}
    monkeypatch.setattr(gnd, "click_element", fake_click)
    monkeypatch.setattr(
        gnd, "verify_click",
        lambda element, **kw: {
            "verified": True,
            "read_back": "the %s button is pressed"
                         % element.get("name")})


def _switches_file(tmp_path, on=True):
    path = tmp_path / "switches.json"
    path.write_text(json.dumps(
        {"master": True, "app_control": on}),
        encoding="utf-8")
    return path


# --- The pick parser -------------------------------------------------

def test_pick_parser_number_and_name():
    # _ground_pick_from_text (in the steps engine) returns
    # an int, a name string, or None — never a tuple. The name is lowercased with the
    # words as said ("save button"); pick_element strips a
    # trailing "button"/"element" when it matches the list.
    assert eng._ground_pick_from_text(
        "click element 3 in Notepad") == 3
    assert eng._ground_pick_from_text("pick 2") == 2
    assert eng._ground_pick_from_text(
        'click the "Save" button in Notepad',
        app="notepad") == "save button"
    assert eng._ground_pick_from_text(
        "press the Cancel button") == "cancel button"
    # "Sign in" keeps its "in": the trailing "in <app>" is only
    # stripped when it names the step's app.
    assert eng._ground_pick_from_text(
        'click "Sign in" in Discord', app="discord") == "sign in"
    # A bare number with no pick word is not a pick — but
    # "element 3" names the element, so it counts.
    assert eng._ground_pick_from_text("element 3") == 3
    assert eng._ground_pick_from_text("3") is None


def test_chat_request_parser():
    assert gnd.parse_ground_request(
        "what is on the screen") == ("list", None, None)
    assert gnd.parse_ground_request(
        "show me the screen") == ("list", None, None)
    assert gnd.parse_ground_request(
        "click element 2") == ("pick", 2, None)
    assert gnd.parse_ground_request(
        "click the Save button in Notepad") == (
        "pick", "save", "notepad")
    # "click here to download" is ordinary chat, not a pick.
    assert gnd.parse_ground_request(
        "click here to download the file") is None
    assert gnd.parse_ground_request(
        "tell me about the weather") is None


# --- The steps-engine tool -------------------------------------------

def test_steps_ground_lists_numbered_elements(tmp_path, monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    result = eng.default_execute_step(
        {"text": "What is on the screen?", "tool": "ground"},
        str(tmp_path), 1, switches=dict(ON))
    assert result["ok"] is True
    assert result["verified"] is True
    assert "1. Button 'Save'" in result["read_back"]
    assert "2. Button 'Cancel'" in result["read_back"]
    assert "3. TextBox 'Search'" in result["read_back"]
    # Numbers, never coordinates, in what the brain reads back.
    assert "(60, 60" not in result["read_back"]


def test_steps_ground_pick_by_number_clicks_the_right_element(
        tmp_path, monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    calls = []
    _stub_click(monkeypatch, calls)
    result = eng.default_execute_step(
        {"text": "Click element 2 in Notepad", "tool": "ground",
         "app": "notepad"},
        str(tmp_path), 1, switches=dict(ON))
    assert result["ok"] is True
    assert result["verified"] is True
    assert len(calls) == 1
    assert calls[0]["name"] == "Cancel"
    assert "Cancel" in (result.get("read_back") or "")


def test_steps_ground_pick_by_name(tmp_path, monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    calls = []
    _stub_click(monkeypatch, calls)
    result = eng.default_execute_step(
        {"text": 'Click the "Save" button in Notepad',
         "tool": "ground", "app": "notepad"},
        str(tmp_path), 1, switches=dict(ON))
    assert result["ok"] is True
    assert calls[0]["name"] == "Save"


def test_steps_ground_waits_when_app_control_off(tmp_path,
                                                 monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    result = eng.default_execute_step(
        {"text": "Click element 2 in Notepad", "tool": "ground",
         "app": "notepad"},
        str(tmp_path), 1, switches=dict(OFF))
    assert result["ok"] is False
    assert result["needs_you"] is True
    assert "app-control switch is OFF" in result["note"]


def test_steps_ground_pick_without_an_app_waits(tmp_path,
                                                monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    result = eng.default_execute_step(
        {"text": "Click element 2", "tool": "ground"},
        str(tmp_path), 1, switches=dict(ON))
    assert result["ok"] is False
    assert result["needs_you"] is True
    assert "don't know which app" in result["note"]


def test_steps_ground_list_without_a_screen_refuses_plainly(
        tmp_path, monkeypatch):
    # No fake screen: the real ground() has no screenshot and
    # no accessibility tree on this machine — a plain refusal,
    # never a guessed list.
    result = eng.default_execute_step(
        {"text": "What is on the screen?", "tool": "ground"},
        str(tmp_path), 1, switches=dict(ON))
    assert result["ok"] is False
    assert result["note"]


# --- The chat door ---------------------------------------------------

def test_chat_list_in_cli_path(tmp_path, monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    reply = mainmod._handle_command_turn(
        "what is on the screen", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(ON))
    assert reply is not None
    assert "1. Button 'Save'" in reply
    assert "2. Button 'Cancel'" in reply


def test_chat_pick_by_number_in_cli_path(tmp_path, monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    calls = []
    _stub_click(monkeypatch, calls)
    reply = mainmod._handle_command_turn(
        "click element 2 in Notepad", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(ON))
    assert reply is not None
    assert calls and calls[0]["name"] == "Cancel"
    assert "Cancel" in reply


def test_chat_pick_with_automation_off_reaches_the_click(
        tmp_path, monkeypatch):
    # K/S/M: a chat turn is an invoked command, not a plan — the
    # automation switch gates plan-running, not an owner's own
    # words. With automation OFF and app_control ON, the click
    # must still run (and verify), not refuse for automation.
    _fake_ground(monkeypatch, tmp_path)
    calls = []
    _stub_click(monkeypatch, calls)
    no_auto = dict(ON, automation=False)
    reply = mainmod._handle_command_turn(
        "click element 2 in Notepad", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        no_auto)
    assert reply is not None
    assert calls and calls[0]["name"] == "Cancel"
    assert "automation switch is OFF" not in reply
    assert "Cancel" in reply


def test_chat_pick_without_an_app_waits(tmp_path, monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    reply = mainmod._handle_command_turn(
        "click element 2", fm.empty_store(), fm.empty_people(),
        fm.empty_profile(), "2026-11-14", dict(ON))
    assert reply is not None
    assert "don't know which app" in reply


def test_chat_ground_blocked_when_app_control_off(tmp_path,
                                                  monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    reply = mainmod._handle_command_turn(
        "what is on the screen", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(OFF))
    assert reply is not None
    assert "App control is OFF" in reply


def test_chat_ordinary_turn_falls_through(tmp_path, monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    assert mainmod._handle_command_turn(
        "click here to download the file", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(ON)) is None
    assert mainmod._handle_command_turn(
        "tell me about the weather", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(ON)) is None


def test_chat_list_in_gui_path(tmp_path, monkeypatch):
    _fake_ground(monkeypatch, tmp_path)
    switches = _switches_file(tmp_path, on=True)
    reply = chatmod._handle_command_turn(
        "what is on the screen", fm.empty_store(),
        fm.empty_people(), "2026-11-14",
        paths={"switches": str(switches)})
    assert reply is not None
    assert "1. Button 'Save'" in reply


# --- The CLI ---------------------------------------------------------

def test_cli_ground_list_runs_in_process(tmp_path, monkeypatch,
                                        capsys):
    _fake_ground(monkeypatch, tmp_path)
    monkeypatch.setattr(mainmod, "switches", lambda: dict(ON))
    monkeypatch.setattr(sys, "argv", ["main.py", "ground", "list"])
    assert mainmod.main() == 0
    out = capsys.readouterr().out
    assert "1. Button 'Save'" in out
    assert "2. Button 'Cancel'" in out


def test_cli_ground_pick_runs_in_process(tmp_path, monkeypatch,
                                        capsys):
    _fake_ground(monkeypatch, tmp_path)
    calls = []
    _stub_click(monkeypatch, calls)
    monkeypatch.setattr(mainmod, "switches", lambda: dict(ON))
    monkeypatch.setattr(
        sys, "argv", ["main.py", "ground", "pick", "2",
                      "--app", "notepad"])
    assert mainmod.main() == 0
    assert calls and calls[0]["name"] == "Cancel"
    assert "Cancel" in capsys.readouterr().out


def test_cli_ground_pick_without_a_target_waits(tmp_path,
                                               monkeypatch, capsys):
    _fake_ground(monkeypatch, tmp_path)
    monkeypatch.setattr(mainmod, "switches", lambda: dict(ON))
    monkeypatch.setattr(sys, "argv", ["main.py", "ground", "pick"])
    assert mainmod.main() == 2
    assert "needs an element number" in capsys.readouterr().out


def test_cli_ground_refuses_plainly_with_app_control_off():
    # The live tree's app_control is OFF by default, so the
    # CLI gate speaks before any screen is looked at. Read
    # only — no switches file is touched.
    run = subprocess.run(
        [sys.executable, "main.py", "ground", "list"],
        cwd=str(BASE), capture_output=True, text=True,
        timeout=120)
    assert run.returncode == 1
    assert "App control is OFF" in run.stdout
