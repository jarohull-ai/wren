"""Tests for Discord voice (Stage 4 S5) — voice only.

No real server, no token, no gateway: everything runs
against the fake transport. The live receive test is
device-gated (a real channel + a real person speaking);
what the sandbox proves is the refusal when the stack is
absent, the channel-down handling, the rate/length limits,
and the speak-pauses-inbound rule.
"""

import sys
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import discord_voice as voice_mod
from tools import discord_voice_receive_test as rtest

ON = {"master": True}

FRAMES = [
    {"user": "Bunny", "ssrc": 11, "pcm": b"\x01\x02",
     "speaking": True},
    {"user": "Violet", "ssrc": 22, "pcm": b"\x03\x04",
     "speaking": True},
    {"user": "Bunny", "ssrc": 11, "pcm": b"\x05\x06",
     "speaking": True},
]


def _stt(frame):
    return {"Bunny": "hello from Bunny",
            "Violet": "hello from Violet"}.get(
                frame.get("user"), "")


def _bridge(frames=None, **kwargs):
    transport = voice_mod.FakeVoiceTransport(frames)
    kwargs.setdefault("switches", dict(ON))
    bridge = voice_mod.VoiceBridge(
        transport, allowlist={"voice_channel": "test-voice"},
        stt_fn=_stt, **kwargs)
    return bridge, transport


def test_stack_absent_is_a_plain_refusal_not_a_crash():
    status = voice_mod.voice_stack_status()
    assert status["discord"] is False
    assert status["ready"] is False
    assert "not installed" in status["reason"]
    # A real transport (not the fake) refuses to start
    # without the stack.
    class _Real:
        def connect(self):
            return {"ok": True}

        def disconnect(self):
            return {"ok": True}

        def poll_frame(self):
            return None

    bridge = voice_mod.VoiceBridge(
        _Real(), allowlist={"voice_channel": "test-voice"},
        switches=dict(ON))
    ok, reason = bridge.start()
    assert ok is False
    assert "not installed" in reason


def test_scripted_receive_passes_with_the_right_accounts():
    transport = voice_mod.FakeVoiceTransport(list(FRAMES))
    result = rtest.run_receive_test(transport=transport)
    assert result["verdict"] == "pass"
    assert result["frames"] == 3
    assert result["users"] == ["Bunny", "Violet"]


def test_receive_test_without_token_or_channel_is_not_run():
    result = rtest.run_receive_test()
    assert result["verdict"] == "not-run"
    assert "real voice channel" in result["reason"]
    assert "No token" in result["reason"]


def test_listen_only_hears_each_user_labelled():
    heard = []
    bridge, _ = _bridge(
        list(FRAMES),
        on_transcript=lambda u, t: heard.append((u, t)))
    ok, _reason = bridge.start()
    assert ok is True
    for _ in range(3):
        tick = bridge.listen_tick()
        assert tick["heard"] is True
    assert heard == [("Bunny", "hello from Bunny"),
                     ("Violet", "hello from Violet"),
                     ("Bunny", "hello from Bunny")]
    assert len(bridge.transcripts) == 3
    assert bridge.transcripts[0]["user"] == "Bunny"
    bridge.stop()


def test_channel_drop_does_not_take_the_bridge_down():
    bridge, transport = _bridge(list(FRAMES))
    ok, _reason = bridge.start()
    assert ok is True
    tick = bridge.listen_tick()
    assert tick["heard"] is True
    transport.drop()
    tick = bridge.listen_tick()
    assert tick["heard"] is False
    assert tick["alive"] is True
    assert "went down" in tick["reason"]
    assert bridge.running is True
    assert bridge.status()["drops_seen"] == 1
    # Reconnecting resumes listening.
    transport.connect()
    tick = bridge.listen_tick()
    assert tick["heard"] is True
    bridge.stop()


def test_speaking_pauses_inbound_then_resumes():
    bridge, _ = _bridge(list(FRAMES))
    ok, _reason = bridge.start()
    assert ok is True
    result = bridge.speak("Hello, everyone.")
    assert result["sent"] is True
    assert bridge.speaking is True
    tick = bridge.listen_tick()
    assert tick["heard"] is False
    assert "paused while speaking" in tick["reason"]
    # Nothing of its own voice came back as input.
    assert bridge.transcripts == []
    bridge.end_speaking()
    assert bridge.speaking is False
    tick = bridge.listen_tick()
    assert tick["heard"] is True
    assert tick["user"] == "Bunny"
    bridge.stop()


def test_voice_adjacent_text_limits_hold():
    bridge, _ = _bridge([])
    ok, _reason = bridge.start()
    assert ok is True
    long = "x" * 2001
    result = bridge.speak(long)
    assert result["sent"] is False
    assert "Too long" in result["reason"]
    assert bridge.speaking is False
    first = bridge.speak("Hello.")
    assert first["sent"] is True
    bridge.end_speaking()
    second = bridge.speak("Hello again.")
    assert second["sent"] is False
    assert "Too soon" in second["reason"]
    bridge.stop()


def test_start_refuses_without_a_named_channel():
    transport = voice_mod.FakeVoiceTransport([])
    bridge = voice_mod.VoiceBridge(
        transport, allowlist={}, switches=dict(ON))
    ok, reason = bridge.start()
    assert ok is False
    assert "No voice channel is named" in reason


def test_start_proceeds():
    bridge, _ = _bridge([], switches=dict(ON))
    ok, _reason = bridge.start()
    assert ok is True


def test_no_audio_is_stored():
    bridge, _ = _bridge(list(FRAMES))
    ok, _reason = bridge.start()
    assert ok is True
    for _ in range(3):
        bridge.listen_tick()
    bridge.stop()
    # Transcripts are text, not audio — and no audio file
    # was written anywhere in the tree.
    assert all("pcm" not in str(t) for t in bridge.transcripts)
    assert list(BASE.glob("**/*.pcm")) == []
    assert list(BASE.glob("**/*.opus")) == []


def test_no_discord_voice_switch_until_first_proof():
    """The plan's line, guarded: the switch is not added
    until its channel's first proof exists — and there is
    no proof yet (no channel named, no live test run)."""
    import main as mainmod
    assert "discord_voice" not in mainmod._DEFAULT_SWITCHES
    from gui import switches_info
    assert "discord_voice" not in switches_info._DEFAULTS
    assert not any(s.get("key") == "discord_voice"
                   for s in switches_info.SWITCHES)
