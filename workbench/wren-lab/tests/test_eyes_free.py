"""Stage 2 S0 — eyes_free switch: the shared predicate, the
defaults on both sides, the three gates, and the status lines.

The switch turns on screen watch, look-and-talk and spoken
replies together. Master OFF still stops all of it. The
predicate lives in tools/switches.py so the CLI and the GUI
cannot drift apart.
"""

import sys
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import main as mainmod  # noqa: E402
from gui import switches_info  # noqa: E402
from gui.app import format_voice_status  # noqa: E402
from tools import capabilities as capmod  # noqa: E402
from tools.switches import eyes_free_active  # noqa: E402


def test_eyes_free_active_truth_table():
    assert eyes_free_active({}) is False
    assert eyes_free_active({"eyes_free": False}) is False
    assert eyes_free_active({"eyes_free": True}) is True
    assert eyes_free_active(None) is False


def test_eyes_free_default_off_both_sides():
    assert mainmod._DEFAULT_SWITCHES["eyes_free"] is False
    assert switches_info._DEFAULTS["eyes_free"] is False


def test_eyes_free_has_switch_metadata():
    entries = [e for e in switches_info.SWITCHES
               if e["key"] == "eyes_free"]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["label"] == "Eyes-free mode"
    text = entry["explanation"]
    assert "screen watch" in text
    assert "look-and-talk" in text
    assert "spoken replies" in text
    assert "NVDA" in text


def test_capabilities_list_knows_eyes_free():
    # The brain's capability list is built from the same switch
    # metadata, so the new switch flows in automatically. The
    # full "what can you do?" answer lists every switch on or
    # off; the compact prompt summary only lists what is ON, so
    # the off case is checked on the full answer.
    off = capmod.capabilities_answer(
        {"eyes_free": False, "screen": False, "look_and_talk": False,
         "voice": False, "master": True})
    assert "Eyes-free mode" in off
    on = capmod.capabilities_answer(
        {"eyes_free": True, "screen": False, "look_and_talk": False,
         "voice": False, "master": True})
    assert "Eyes-free mode" in on


def _voice_status_dict(voice=False, eyes_free_active_value=False):
    return {"voice": voice,
            "eyes_free_active": eyes_free_active_value,
            "duplex_listening": False,
            "handsfree_mode": "5s",
            "tts_engine": "test engine", "tts_reason": "",
            "stt_reason": "", "vosk_model": "/none",
            "piper_voice": None}


def test_voice_status_shows_effective_voice():
    # Voice off, eyes-free off: OFF.
    assert _voice_status_dict()["voice"] is False
    text = format_voice_status(_voice_status_dict())
    assert text.splitlines()[0].startswith("Voice: OFF")
    # Voice off, eyes-free effective: ON (eyes-free).
    text = format_voice_status(
        _voice_status_dict(eyes_free_active_value=True))
    assert text.splitlines()[0].startswith("Voice: ON (eyes-free)")
    # Voice on: ON, no suffix — the switch is doing it.
    text = format_voice_status(_voice_status_dict(voice=True))
    assert text.splitlines()[0].startswith("Voice: ON;")
    assert "(eyes-free)" not in text.splitlines()[0]


def test_speak_gate_uses_eyes_free(monkeypatch):
    # The _speak gate: voice off + eyes-free off -> nothing
    # spoken; eyes-free effective -> spoken; voice on -> spoken.
    # The speaker is faked so no audio is ever attempted.
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI gate test (%s)" % e)
    from gui.app import WrenGui
    root.withdraw()
    app = WrenGui(root)
    try:
        calls = []
        monkeypatch.setattr(app, "_run_in_thread",
                            lambda *a, **k: calls.append(a[0]))
        states = {"switches": {}}
        monkeypatch.setattr(
            switches_info, "read_switches",
            lambda: dict(states["switches"]))
        states["switches"] = {"voice": False, "eyes_free": False}
        app._speak("hello")
        assert calls == []
        states["switches"] = {"voice": False, "eyes_free": True}
        app._speak("hello")
        assert calls == ["Speaking"]
        states["switches"] = {"voice": True, "eyes_free": False}
        app._speak("hello")
        assert calls == ["Speaking", "Speaking"]
    finally:
        root.destroy()


# ----------------------------------------------------------------
# Stage 3 S3-8 — eyes-free behaviour on the eyes_free switch
# ----------------------------------------------------------------

from tools import blind_modes as blindmod  # noqa: E402


def _history():
    return [
        {"who": "Owner", "text": "What time is it?"},
        {"who": "Wren", "text": "It is half past three."},
        {"who": "Owner", "text": "Remind me to call Violet."},
        {"who": "Wren", "text": "Done — I will remind you."},
    ]


def test_voice_nav_scripted_run_walks_the_whole_chat():
    # The full chat navigable by voice alone in a scripted
    # run: every action reachable by voice, no precise
    # gesture, no colour, no timer with no alternative.
    history = _history()
    # "read that again" repeats the last Wren reply.
    out = blindmod.voice_nav("read that again", history)
    assert out["action"] == "speak"
    assert "Done — I will remind you." in out["text"]
    assert out["index"] == 3
    # "previous" walks back one message at a time.
    out = blindmod.voice_nav("previous", history, out["index"])
    assert out["text"].startswith("Owner: Remind me")
    out = blindmod.voice_nav("previous", history, out["index"])
    assert "half past three" in out["text"]
    # "next" walks forward again.
    out = blindmod.voice_nav("next", history, out["index"])
    assert out["text"].startswith("Owner: Remind me")
    # "read everything" reads the whole chat.
    out = blindmod.voice_nav("read everything", history)
    assert "What time is it?" in out["text"]
    assert "Done — I will remind you." in out["text"]
    # "stop" stops.
    out = blindmod.voice_nav("stop", history, out["index"])
    assert out["action"] == "stop"
    assert out["text"] == "Stopped."
    # "what can I say" lists the commands.
    out = blindmod.voice_nav("what can i say", history)
    assert out["action"] == "list"
    assert "read that again" in out["text"]
    assert "next" in out["text"]
    # Past the end / before the start: a plain sentence, not
    # a crash and not a made-up message.
    out = blindmod.voice_nav("next", history, len(history) - 1)
    assert "end of the chat" in out["text"]
    out = blindmod.voice_nav("previous", history, 0)
    assert "start of the chat" in out["text"]


def test_voice_nav_ignores_non_navigation_turns():
    assert blindmod.voice_nav("what time is it?", _history()) is None
    assert blindmod.voice_nav("", _history()) is None
    assert blindmod.voice_nav("read that again", [])["text"] == \
        "Nothing has been said yet to read again."


def test_voice_nav_commands_are_all_named():
    for command in ("read that again", "repeat", "next",
                    "previous", "back", "stop", "read everything",
                    "what can i say"):
        assert command in blindmod.VOICE_NAV_COMMANDS


def test_speak_probe_is_honest_about_no_engine(monkeypatch):
    # V36 bundles the Piper voice, so this tree HAS an engine:
    # the probe reports Piper honestly — the library imports
    # and the voice model is in voices/. Without the voice
    # (or the library) it must say none, never fake a voice
    # test. Kokoro is the shipped voice by decision 28, but it
    # is not what the probe checks here.
    probe = blindmod.speak_probe()
    assert probe["can_speak"] is True
    assert probe["engine"].startswith("Piper")
    assert "Speaking with Piper" in probe["detail"]
    # And with no engine at all, the probe says so plainly.
    from tools import voice as voicemod
    monkeypatch.setattr(voicemod, "_piper_available",
                        lambda: False)
    monkeypatch.setattr(voicemod, "tts_engine_name",
                        lambda: "none")
    probe = blindmod.speak_probe()
    assert probe["can_speak"] is False
    assert probe["engine"] == "none"
    assert "No speech engine" in probe["detail"]


def test_reliability_budgets_are_changeable_numbers():
    assert blindmod.reliability_budget("ocr_clean_print") == 0.99
    assert blindmod.reliability_budget("currency") == 0.99
    assert blindmod.reliability_budget("vlm_safety") == 0.0
    assert blindmod.reliability_budget("not a budget") is None
    # Changeable in code: the owner can change any of them.
    blindmod.RELIABILITY_BUDGETS["currency"] = 0.995
    assert blindmod.reliability_budget("currency") == 0.995
    blindmod.RELIABILITY_BUDGETS["currency"] = 0.99


def test_touch_targets_are_48dp_minimum():
    assert blindmod.EYES_FREE_MIN_TOUCH_DP == 48
    assert blindmod.touch_target_ok(48) is True
    assert blindmod.touch_target_ok(64) is True
    assert blindmod.touch_target_ok(32) is False
    assert blindmod.touch_target_ok(None) is False


def test_voice_split_is_talkback_for_ui_wren_for_content():
    text = blindmod.voice_split_text()
    assert "TalkBack" in text
    assert "Wren" in text
    assert "content" in text.lower()


def test_eyes_free_speak_decision_follows_the_switch():
    assert blindmod.eyes_free_speak_decision(
        {"eyes_free": True}) is True
    assert blindmod.eyes_free_speak_decision({}) is False


def test_gui_describes_every_chat_control_with_a_spoken_label():
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI labels test (%s)" % e)
    from gui.app import WrenGui
    root.withdraw()
    app = WrenGui(root)
    try:
        controls = app.describe_controls()
        by_name = {c["control"]: c for c in controls}
        for needed in ("chat_log", "chat_entry", "send_button",
                       "listen_button"):
            assert needed in by_name, needed
            assert by_name[needed]["label"].strip()
            assert by_name[needed]["key"].strip()
        # Every label is words a screen reader can say — no
        # control is left unlabelled, and no action is
        # mouse-only (every key names Tab/Enter/Ctrl+Tab).
        assert all("Tab" in c["key"] or "type" in c["key"]
                   for c in controls)
        assert any(c["control"].startswith("tab_")
                   for c in controls)
    finally:
        root.destroy()


def test_gui_voice_nav_handles_commands_without_the_brain(
        monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI nav test (%s)" % e)
    from gui.app import WrenGui
    root.withdraw()
    app = WrenGui(root)
    try:
        states = {"switches": {"eyes_free": True, "voice": False}}
        monkeypatch.setattr(
            switches_info, "read_switches",
            lambda: dict(states["switches"]))
        spoken = []
        monkeypatch.setattr(app, "_speak",
                            lambda text: spoken.append(text))
        # The greeting is already in the history; add a turn.
        app._append_chat("Owner", "What time is it?")
        app._append_chat("Wren", "It is half past three.")
        assert app.handle_voice_nav("read that again") is True
        assert spoken[-1].startswith("Again: It is half past")
        # Not a navigation command: a normal turn, not handled.
        assert app.handle_voice_nav("what time is it?") is False
        # "stop" is handled and speaks nothing.
        spoken.clear()
        assert app.handle_voice_nav("stop") is True
        assert spoken == []
        # Eyes-free off: nothing is navigation.
        states["switches"] = {"eyes_free": False}
        assert app.handle_voice_nav("read that again") is False
    finally:
        root.destroy()


def test_gui_text_scale_sets_tk_scaling():
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the text scale test (%s)" % e)
    from gui.app import WrenGui
    root.withdraw()
    app = WrenGui(root)
    try:
        assert app.set_text_scale(1.25) == 1.25
        assert app.set_text_scale(0) is None
        assert app.set_text_scale(1.0) == 1.0
    finally:
        root.destroy()
