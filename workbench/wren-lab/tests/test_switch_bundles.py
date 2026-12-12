"""Switch bundling (V28, Bunny's standing rule for all our AI):
switches that depend on each other bundle together. The resolver
is pure — it takes the current states as a function, so these
tests run without a GUI, a switches file, or a machine.

Every bundle is tested in both directions, plus the two never-
cascade rules (Master never cascaded on or off, Unattended never cascaded on or
off) and the announcement wording (names what came on/off and
why). The flip-path wiring (set_switch applies the resolver,
the GUI shows the announcement, chat appends it) is tested in
tests/test_switch_bundles_flip.py.
"""

from tools import switch_bundles as bundles


def _states(**on):
    """An is_on function over a dict of on-switches."""
    def is_on(key):
        return bool(on.get(key, False))
    return is_on


def _keys(cascaded):
    return [c.key for c in cascaded]


def test_app_control_on_brings_automation():
    out = bundles.resolve_on("app_control", _states())
    assert _keys(out) == ["automation"]
    assert "steps engine" in out[0].why


def test_browser_control_on_brings_automation():
    out = bundles.resolve_on("browser_control", _states())
    assert _keys(out) == ["automation"]


def test_remote_access_on_brings_automation_not_master():
    out = bundles.resolve_on("remote_access", _states(master=False))
    assert _keys(out) == ["automation"]
    assert "master" not in _keys(out)


def test_automation_off_turns_off_app_browser_remote():
    is_on = _states(automation=True, app_control=True,
                    browser_control=True, remote_access=True)
    out = bundles.resolve_off("automation", True, is_on)
    assert _keys(out) == ["app_control", "browser_control",
                          "remote_access"]


def test_automation_off_leaves_master_unattended_alone():
    is_on = _states(automation=True, app_control=True, master=True,
                    unattended=True)
    out = bundles.resolve_off("automation", True, is_on)
    assert _keys(out) == ["app_control"]
    assert "master" not in _keys(out)
    assert "unattended" not in _keys(out)


def test_voice_session_on_brings_voice():
    out = bundles.resolve_on("voice_session", _states())
    assert _keys(out) == ["voice"]


def test_duplex_on_brings_voice():
    out = bundles.resolve_on("duplex_listening", _states())
    assert _keys(out) == ["voice"]


def test_handsfree_on_brings_voice():
    out = bundles.resolve_on("handsfree", _states())
    assert _keys(out) == ["voice"]


def test_voice_off_turns_off_voice_session_duplex_handsfree():
    is_on = _states(voice=True, voice_session=True,
                    duplex_listening=True, handsfree=True)
    out = bundles.resolve_off("voice", True, is_on)
    assert _keys(out) == ["voice_session", "duplex_listening",
                          "handsfree"]


def test_watch_and_listen_on_brings_voice_session_and_voice():
    out = bundles.resolve_on("watch_and_listen", _states())
    assert _keys(out) == ["voice_session", "voice"]


def test_voice_session_off_turns_off_watch_and_listen():
    is_on = _states(voice_session=True, watch_and_listen=True)
    out = bundles.resolve_off("voice_session", True, is_on)
    assert _keys(out) == ["watch_and_listen"]


def test_voice_off_turns_off_watch_and_listen_transitively():
    is_on = _states(voice=True, voice_session=True,
                    watch_and_listen=True)
    out = bundles.resolve_off("voice", True, is_on)
    assert _keys(out) == ["voice_session", "watch_and_listen"]


def test_look_and_talk_on_brings_camera_and_builtin_vision():
    out = bundles.resolve_on("look_and_talk", _states())
    assert _keys(out) == ["camera", "vision_builtin"]


def test_look_and_talk_on_keeps_existing_vision_engine():
    # Vision B already on: the bundle must not swap it out for
    # the built-in — only the camera comes on.
    out = bundles.resolve_on("look_and_talk",
                             _states(vision_vlm=True))
    assert _keys(out) == ["camera"]


def test_camera_off_turns_off_look_and_talk():
    is_on = _states(camera=True, look_and_talk=True)
    out = bundles.resolve_off("camera", True, is_on)
    assert _keys(out) == ["look_and_talk"]


def test_last_vision_engine_off_turns_off_look_and_talk():
    is_on = _states(vision_builtin=True, look_and_talk=True)
    out = bundles.resolve_off("vision_builtin", True, is_on)
    assert _keys(out) == ["look_and_talk"]


def test_vision_engine_off_with_other_engine_on_keeps_look():
    is_on = _states(vision_builtin=True, vision_vlm=True,
                    look_and_talk=True)
    out = bundles.resolve_off("vision_builtin", True, is_on)
    assert _keys(out) == []


def test_parallel_all_on_brings_four_and_two_model():
    out = bundles.resolve_on("parallel_all", _states())
    assert _keys(out) == ["parallel_listen", "parallel_watch",
                          "parallel_respond", "parallel_act",
                          "two_model"]


def test_two_model_off_turns_off_parallel_and_parallel_all():
    is_on = _states(two_model=True, parallel_listen=True,
                    parallel_watch=True, parallel_respond=True,
                    parallel_act=True, parallel_all=True)
    out = bundles.resolve_off("two_model", True, is_on)
    assert _keys(out) == ["parallel_listen", "parallel_watch",
                          "parallel_respond", "parallel_act",
                          "parallel_all"]


def test_one_parallel_member_off_turns_off_parallel_all():
    is_on = _states(parallel_listen=True, parallel_all=True)
    out = bundles.resolve_off("parallel_listen", True, is_on)
    assert _keys(out) == ["parallel_all"]


def test_avatar_motion_on_brings_avatar():
    out = bundles.resolve_on("avatar_motion", _states())
    assert _keys(out) == ["avatar"]


def test_avatar_off_turns_off_avatar_motion():
    is_on = _states(avatar=True, avatar_motion=True)
    out = bundles.resolve_off("avatar", True, is_on)
    assert _keys(out) == ["avatar_motion"]


def test_morning_briefing_on_brings_network():
    out = bundles.resolve_on("morning_briefing", _states())
    assert _keys(out) == ["network"]


def test_network_off_leaves_morning_briefing_alone():
    # The briefing still briefs from what it already learned
    # when the network is off — the OFF direction is NOT
    # mirrored on purpose.
    is_on = _states(network=True, morning_briefing=True)
    out = bundles.resolve_off("network", True, is_on)
    assert _keys(out) == []


def test_member_off_turns_alive_mode_off():
    is_on = _states(voice=True, alive_mode=True)
    out = bundles.resolve_off("voice", True, is_on)
    assert "alive_mode" in _keys(out)


def test_already_on_switch_is_not_listed_but_chain_runs():
    # Voice already on: flipping hands-free on lists nothing
    # new for voice, but the chain still runs through it.
    out = bundles.resolve_on("handsfree", _states(voice=True))
    assert _keys(out) == []


def test_already_off_switch_is_not_listed():
    is_on = _states(voice=True)
    out = bundles.resolve_off("voice", True, is_on)
    assert _keys(out) == []


def test_flip_of_already_off_switch_cascades_nothing():
    # The flip did not really turn anything off — a vision
    # rule must not fire either.
    is_on = _states(look_and_talk=True)
    out = bundles.resolve_off("vision_builtin", False, is_on)
    assert _keys(out) == []


def test_master_unattended_never_cascaded_on():
    assert "master" in bundles.NEVER_CASCADE_ON
    assert "unattended" in bundles.NEVER_CASCADE_ON
    # No ON entry names one of them, whatever the flip.
    for frm, to, _why in bundles._ON:
        assert to not in bundles.NEVER_CASCADE_ON


def test_master_unattended_never_cascaded_off():
    assert "master" in bundles.NEVER_CASCADE_OFF
    assert "unattended" in bundles.NEVER_CASCADE_OFF
    for frm, to, _why in bundles._OFF:
        assert to not in bundles.NEVER_CASCADE_OFF


def test_announce_on_names_what_came_on_and_why():
    cascaded = bundles.resolve_on("app_control", _states())
    text = bundles.announce_on("App control", cascaded)
    assert "App control is on." in text
    assert "Automation (steps engine) came on with it" in text
    assert "steps engine" in text


def test_announce_off_names_what_went_off_and_why():
    is_on = _states(automation=True, app_control=True)
    cascaded = bundles.resolve_off("automation", True, is_on)
    text = bundles.announce_off("Automation (steps engine)", cascaded)
    assert "Automation (steps engine) is off." in text
    assert "App control went off with it" in text


def test_announce_empty_when_nothing_cascaded():
    assert bundles.announce_on("Voice", []) == ""
    assert bundles.announce_off("Voice", []) == ""


def test_resolver_never_raises():
    def bad_is_on(_key):
        raise RuntimeError("boom")

    # A state that cannot be read fails safe to "off": an ON
    # cascade still lists the switch (the write sets it
    # explicitly), an OFF cascade lists nothing (nothing is
    # known to be on).
    assert [c.key for c in bundles.resolve_on("app_control",
                                              bad_is_on)] == ["automation"]
    assert bundles.resolve_off("automation", True, bad_is_on) == []
    assert bundles.label_for(None) is None
