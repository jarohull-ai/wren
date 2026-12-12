"""Switch bundling — the flip path (V28). These tests flip
switches for real through gui/switches_info.set_switch into a
temporary switches file, and through the chat flip door, and
check the file afterwards: the flipped switch AND its cascades
land in one write, the announcement names what came on/off and
why, and the two never-cascade rules hold (Master never
cascaded on or off, Unattended never cascaded on or off).

The GUI _flip's status line and the CLI two-model command use
the same set_switch return, so they are covered by the same
announcement assertions here; the GUI widget itself is covered
by tests/test_always_listening_gui.py's switch tests.
"""

import json

from gui import switches_info
from tools import switch_flip as flipmod


def _seed(tmp_path, **states):
    path = tmp_path / "switches.json"
    path.write_text(json.dumps(states), encoding="utf-8")
    return str(path)


def _read(path):
    return json.loads(open(path, encoding="utf-8").read())


def test_flip_app_control_on_brings_automation_on(tmp_path):
    path = _seed(tmp_path)
    ok, msg = switches_info.set_switch("app_control", True,
                                       switches_path=path)
    assert ok
    data = _read(path)
    assert data["app_control"] is True
    assert data["automation"] is True
    assert "Automation (steps engine) came on with it" in msg
    assert "steps engine" in msg


def test_flip_automation_off_turns_off_app_browser_remote(tmp_path):
    path = _seed(tmp_path, automation=True, app_control=True,
                 browser_control=True, remote_access=True)
    ok, msg = switches_info.set_switch("automation", False,
                                       switches_path=path)
    assert ok
    data = _read(path)
    assert data["automation"] is False
    assert data["app_control"] is False
    assert data["browser_control"] is False
    assert data["remote_access"] is False
    assert "App control went off with it" in msg
    assert "Browser control went off with it" in msg
    assert "Remote access went off with it" in msg


def test_flip_voice_off_turns_off_voice_dependents(tmp_path):
    path = _seed(tmp_path, voice=True, voice_session=True,
                 duplex_listening=True, handsfree=True)
    ok, msg = switches_info.set_switch("voice", False,
                                       switches_path=path)
    assert ok
    data = _read(path)
    assert data["voice_session"] is False
    assert data["duplex_listening"] is False
    assert data["handsfree"] is False
    assert "Voice separation went off with it" in msg


def test_remote_access_on_never_turns_master_on(tmp_path):
    path = _seed(tmp_path, master=False)
    ok, msg = switches_info.set_switch("remote_access", True,
                                       switches_path=path)
    assert ok
    data = _read(path)
    assert data["remote_access"] is True
    assert data["automation"] is True
    assert data.get("master") is not True
    assert "Master switch on" in msg


def test_unattended_never_cascaded_either_way(tmp_path):
    path = _seed(tmp_path, automation=True, app_control=True,
                 unattended=True)
    ok, _msg = switches_info.set_switch("automation", False,
                                        switches_path=path)
    assert ok
    data = _read(path)
    assert data["unattended"] is True
    path = _seed(tmp_path)
    ok, msg = switches_info.set_switch("unattended", True,
                                       switches_path=path)
    assert ok
    assert msg == ""
    assert _read(path)["unattended"] is True


def test_no_change_flip_cascades_nothing(tmp_path):
    # Automation is already off and App control is on (an
    # inconsistent state): flipping automation "off" again must
    # not switch App control off with it — the flip flipped
    # nothing.
    path = _seed(tmp_path, automation=False, app_control=True)
    ok, msg = switches_info.set_switch("automation", False,
                                       switches_path=path)
    assert ok
    assert msg == ""
    assert _read(path)["app_control"] is True


def test_session_write_with_bundle_false_cascades_nothing(tmp_path):
    # Hands-free start/stop writes the switch as a side effect
    # of the session, not as the owner's tap: stopping it must
    # never turn Alive mode off with it.
    path = _seed(tmp_path, handsfree=True, alive_mode=True)
    ok, msg = switches_info.set_switch("handsfree", False,
                                       switches_path=path,
                                       bundle=False)
    assert ok
    assert msg == ""
    data = _read(path)
    assert data["handsfree"] is False
    assert data["alive_mode"] is True


def test_unknown_switch_refused_plainly(tmp_path):
    path = _seed(tmp_path)
    ok, msg = switches_info.set_switch("not_a_switch", True,
                                       switches_path=path)
    assert not ok
    assert "no switch called" in msg


def test_handsfree_mode_is_not_a_switch(tmp_path):
    path = _seed(tmp_path)
    ok, msg = switches_info.set_switch("handsfree_mode", True,
                                       switches_path=path)
    assert not ok
    assert "not a switch" in msg


def test_alive_flip_bundles_and_announces(tmp_path):
    path = _seed(tmp_path)
    ok, msg = switches_info.set_switch("alive_mode", True,
                                       switches_path=path)
    assert ok
    data = _read(path)
    assert data["alive_mode"] is True
    assert data["voice"] is True
    assert data["handsfree"] is True
    assert data["proactive_think_speak"] is True
    assert data["soak_digest"] is True
    assert "Alive mode is on." in msg
    ok, msg = switches_info.set_switch("alive_mode", False,
                                       switches_path=path)
    assert ok
    data = _read(path)
    assert data["voice"] is False
    assert data["handsfree"] is False
    assert "Alive mode is off." in msg


def test_chat_flip_announces_the_cascade(tmp_path):
    path = _seed(tmp_path)
    reply = flipmod.handle_chat_turn("turn on app control",
                                     switches_path=path)
    assert reply is not None
    assert "App control is on." in reply
    assert "Automation (steps engine) came on with it" in reply
    assert _read(path)["automation"] is True


def test_chat_flip_off_announces_the_cascade(tmp_path):
    path = _seed(tmp_path, automation=True, app_control=True)
    reply = flipmod.handle_chat_turn("turn off automation",
                                     switches_path=path)
    assert reply is not None
    assert "Automation (steps engine) is off." in reply
    assert "App control went off with it" in reply
    assert _read(path)["app_control"] is False


def test_chat_flip_with_no_cascade_keeps_plain_reply(tmp_path):
    path = _seed(tmp_path)
    reply = flipmod.handle_chat_turn("turn on voice",
                                     switches_path=path)
    assert reply == "Voice is now on."


def test_watch_and_listen_flip_bundles_voice_session(tmp_path):
    path = _seed(tmp_path)
    ok, msg = switches_info.set_switch("watch_and_listen", True,
                                       switches_path=path)
    assert ok
    data = _read(path)
    assert data["watch_and_listen"] is True
    assert data["voice_session"] is True
    assert data["voice"] is True
    assert "Voice separation came on with it" in msg
    ok, msg = switches_info.set_switch("voice_session", False,
                                       switches_path=path)
    assert ok
    assert _read(path)["watch_and_listen"] is False
    assert "Watch and listen to the screen with me went off" in msg
