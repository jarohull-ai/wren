"""Tests for the voice doors (V28, item 6): a voice turn runs
the same do-the-thing doors as typed chat, with the same
owner/guest gating — plus the screen question answered from
the loopback lines actually heard."""

import json
from pathlib import Path

from tools import always_listening as almod
from tools import loopback_listen as lblmod
from tools import voice_doors as vdoors


# --- the screen question ----------------------------------------------

def test_screen_question_needs_the_screen_named():
    assert vdoors._is_screen_question(
        "what did he just say in the video?") is True
    assert vdoors._is_screen_question(
        "what was she saying on the screen?") is True
    assert vdoors._is_screen_question(
        "repeat what he said on YouTube") is True
    assert vdoors._is_screen_question(
        "what did the video say?") is True
    # About a person in the room, not the screen: falls through
    # to the brain.
    assert vdoors._is_screen_question("what did Violet say?") is False
    assert vdoors._is_screen_question("what did he say?") is False
    assert vdoors._is_screen_question("what song is this?") is False
    assert vdoors._is_screen_question("") is False


def test_screen_question_answered_from_pc_lines():
    def _must_not_run(*args, **kwargs):
        raise AssertionError("the doors must not run")

    listener = lblmod.LoopbackListener(
        transcribe_fn=lambda samples: ("he said the code is 42", ""))
    lblmod.register_live(listener)
    try:
        listener.feed([0.05] * 64000, {
            "master": True, "voice": True,
            "voice_session": True, "watch_and_listen": True})
        reply = vdoors.handle_voice_turn(
            "what did he just say in the video?",
            command_turn_fn=_must_not_run)
        assert reply is not None
        assert "he said the code is 42" in reply
        assert "In the video" in reply
    finally:
        lblmod.unregister_live(listener)


def test_screen_question_when_not_listening():
    reply = vdoors.handle_voice_turn(
        "what did he say in the video?",
        command_turn_fn=lambda *a, **k: None)
    assert reply is not None
    assert "not listening to the screen" in reply


def test_screen_question_when_nothing_heard_lately():
    listener = lblmod.LoopbackListener(
        transcribe_fn=lambda samples: ("", ""))
    lblmod.register_live(listener)
    try:
        reply = vdoors.handle_voice_turn(
            "what did he say in the video?",
            command_turn_fn=lambda *a, **k: None)
        assert "haven't heard any words" in reply
    finally:
        lblmod.unregister_live(listener)


# --- the door chain ------------------------------------------------------

def test_handle_voice_turn_calls_the_same_chain(tmp_path):
    seen = {}

    def _fake(text, store, people, day, paths, speaker="owner"):
        seen.update(text=text, store=store, people=people, day=day,
                    paths=paths, speaker=speaker)
        return "door reply"

    reply = vdoors.handle_voice_turn(
        "remind me at five", speaker="owner",
        base=str(tmp_path), command_turn_fn=_fake)
    assert reply == "door reply"
    assert seen["text"] == "remind me at five"
    assert seen["speaker"] == "owner"
    assert seen["day"]
    # The tmp tree base, not the live record.
    assert str(tmp_path) in str(seen["paths"].get("store"))
    assert str(tmp_path) in str(seen["paths"].get("people"))


def test_handle_voice_turn_falls_through_to_the_brain():
    reply = vdoors.handle_voice_turn(
        "tell me about the moon", speaker="guest",
        command_turn_fn=lambda *a, **k: None)
    assert reply is None


def test_handle_voice_turn_never_raises():
    assert vdoors.handle_voice_turn(
        "", command_turn_fn=lambda *a, **k: None) is None
    assert vdoors.handle_voice_turn(
        "remind me", command_turn_fn=_boom) is None
    assert vdoors.handle_voice_turn(
        "hello", command_turn_fn=None) is None


def _boom(*args, **kwargs):
    raise RuntimeError("the chain exploded")


def test_real_chain_is_the_one_typed_chat_calls():
    fn = vdoors._default_command_turn_fn()
    assert fn is not None
    from gui import chat as chatmod
    assert fn is chatmod._handle_command_turn


# --- the loop wiring -----------------------------------------------------

class _FakeSession:
    def __init__(self, reports):
        self.reports = list(reports)
        self.refs_seen = []
        self.ended = 0

    def hear_turn(self, streams, ref_stream, clues):
        self.refs_seen.append(ref_stream is not None)
        if self.reports:
            return self.reports.pop(0)
        return {"label": "uncertain", "is_owner": False,
                "addressee": "uncertain", "direction": "unknown",
                "mode": "cancelled", "per_mic": [],
                "status_line": "", "reason": ""}

    def end_session(self):
        self.ended += 1
        return 0


def _report(addressee="for Wren", is_owner=True):
    return {"label": "owner", "is_owner": is_owner,
            "addressee": addressee, "direction": "person",
            "mode": "cancelled", "per_mic": [],
            "status_line": "", "reason": ""}


def _switches_file(tmp_path, **overrides):
    data = {"master": True, "voice": True,
            "voice_session": True}
    data.update(overrides)
    path = tmp_path / "switches.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def _make_loop(session, hear_fn, texts, replies=None, prompts=None,
               history=None, displayed=None, spoken=None,
               switches_path=None, voice_doors_fn=None):
    replies = list(replies) if replies is not None else []
    prompts = prompts if prompts is not None else []
    history = history if history is not None else []
    displayed = displayed if displayed is not None else []
    spoken = spoken if spoken is not None else []
    trust_base = (str(Path(switches_path).parent)
                  if switches_path else None)

    def _reply(prompt):
        prompts.append(prompt)
        return replies.pop(0) if replies else "Heard you."

    loop = almod.AlwaysListeningLoop(
        session, hear_fn,
        transcribe_fn=lambda samples: (texts.pop(0), "")
        if texts else ("", ""),
        reply_fn=_reply,
        speak_fn=lambda text: spoken.append(text),
        stop_speak_fn=lambda: None,
        history_fn=lambda speaker, text: history.append((speaker, text)),
        mark_processed_fn=lambda speaker, text: None,
        on_display=lambda who, text: displayed.append((who, text)),
        switches_path=switches_path,
        trust_base=trust_base,
        voice_doors_fn=voice_doors_fn)
    return loop


def test_loop_runs_the_doors_instead_of_the_brain(tmp_path):
    calls = []
    prompts = []
    history = []
    displayed = []
    spoken = []

    def _doors(text, speaker="owner", base=None, switches_path=None):
        calls.append((text, speaker))
        return "Reminder set for five."

    session = _FakeSession([_report()])
    switches = _switches_file(tmp_path)
    loop = _make_loop(
        session,
        lambda: ([[0.1] * 4000], None, ""),
        ["Wren, remind me at five to call mum"],
        prompts=prompts, history=history, displayed=displayed,
        spoken=spoken, switches_path=switches,
        voice_doors_fn=_doors)
    summary = loop.run(max_turns=1)
    assert calls == [("Wren, remind me at five to call mum", "owner")]
    # The brain was never asked — the door answered instead.
    assert prompts == []
    assert summary["turns_answered"] == 0
    assert ("helper", "Reminder set for five.") in history
    assert ("Wren", "Reminder set for five.") in displayed


def test_loop_falls_through_to_the_brain_when_no_door_claims(tmp_path):
    prompts = []
    session = _FakeSession([_report()])
    switches = _switches_file(tmp_path)
    loop = _make_loop(
        session,
        lambda: ([[0.1] * 4000], None, ""),
        ["Wren, what time is it?"], replies=["It is morning."],
        prompts=prompts, switches_path=switches,
        voice_doors_fn=lambda *a, **k: None)
    summary = loop.run(max_turns=1)
    assert summary["turns_answered"] == 1
    assert prompts
    assert "what time is it" in prompts[0]


def test_loop_passes_guest_speaker_to_the_doors(tmp_path):
    calls = []
    session = _FakeSession([_report(is_owner=False)])
    switches = _switches_file(tmp_path)
    loop = _make_loop(
        session,
        lambda: ([[0.1] * 4000], None, ""),
        ["Wren, open Chrome"], switches_path=switches,
        voice_doors_fn=lambda text, speaker="owner", **k: (
            calls.append(speaker), None)[1])
    loop.run(max_turns=1)
    assert calls == ["guest"]


def test_loop_stop_command_still_stops(tmp_path):
    session = _FakeSession([_report()])
    switches = _switches_file(tmp_path)
    loop = _make_loop(
        session,
        lambda: ([[0.1] * 4000], None, ""),
        ["stop listening"], switches_path=switches,
        voice_doors_fn=lambda *a, **k: None)
    summary = loop.run(max_turns=1)
    assert summary["stopped_reason"] == "stopped by voice"


# --- the real doors, end to end ---------------------------------------
#
# The loop with the REAL handler (no fake): a voice turn that asks
# Wren to do something is done by the same door typed chat would
# run — in a tmp tree, so nothing touches the live record.

def test_loop_real_doors_set_a_reminder(tmp_path):
    (tmp_path / "self").mkdir()
    prompts = []
    session = _FakeSession([_report()])
    switches = _switches_file(tmp_path)
    loop = _make_loop(
        session,
        lambda: ([[0.1] * 4000], None, ""),
        ["Wren, remind me in 5 minutes to stretch"],
        prompts=prompts, switches_path=switches,
        voice_doors_fn=None)
    summary = loop.run(max_turns=1)
    # The brain was never asked — the reminder door answered.
    assert prompts == []
    assert summary["turns_answered"] == 0
    from tools import tracker as trackermod
    lines = trackermod.reminder_lines(
        projects_dir=str(tmp_path / "projects"))
    assert any("stretch" in line for line in lines), lines


def test_loop_real_doors_flip_a_switch(tmp_path):
    (tmp_path / "self").mkdir()
    switches = _switches_file(tmp_path, avatar=False)
    session = _FakeSession([_report()])
    loop = _make_loop(
        session,
        lambda: ([[0.1] * 4000], None, ""),
        ["Wren, turn on the avatar"], switches_path=switches,
        voice_doors_fn=None)
    loop.run(max_turns=1)
    data = json.loads(Path(switches).read_text(encoding="utf-8"))
    assert data.get("avatar") is True
