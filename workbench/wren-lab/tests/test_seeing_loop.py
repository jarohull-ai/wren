"""Tests for the seeing loop (Stage 4 S4).

The scripted sights are the decider test's set, re-run
against the LOOP (not just the decider on demand): a fresh
interesting sight speaks; unchanged / boring / same-scene /
brushed-off / snoozed / busy sights stay
silent, each with its reason string. No camera, no screen,
no model — scripted text only.
"""

import sys
import threading
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import board as boardmod
from tools import seeing_loop as seemod
from tools import think as thinkmod

NOW = 1762000000.0
ON = {"master": True}


def _sight(text, **extra):
    sight = {"text": text,
             "topic": " ".join(text.lower().split()[:4]),
             "changed": True, "at": NOW}
    sight.update(extra)
    return sight


def test_fresh_interesting_sight_speaks_through_the_loop():
    loop = seemod.SeeingLoop(switches=dict(ON))
    loop.feed_observation(
        "look", "A cat walked across the desk.", at=NOW)
    speaking, silent = loop.judge(
        board_state={}, switches=dict(ON), now=NOW, hour=12)
    assert speaking is not None
    assert speaking["text"] == "A cat walked across the desk."
    assert silent == []
    assert len(loop.spoken_log) == 1


def test_each_silent_sight_carries_its_reason():
    loop = seemod.SeeingLoop(switches=dict(ON))
    board_state = {"last_spoken_sight_text":
                   "A dog slept on the rug."}
    sights = [
        _sight("The screen changed.", changed=False),
        _sight("nothing"),
        _sight("A dog slept on the rug."),
        _sight("A bird landed on the sill.", brushed_off=True),
    ]
    speaking, silent = loop.judge(
        sights, board_state=board_state, switches=dict(ON),
        now=NOW, hour=12)
    assert speaking is None
    reasons = {e["observation"]["text"]: e["reason"]
               for e in silent}
    assert "nothing changed" in reasons["The screen changed."]
    assert "nothing worth saying" in reasons["nothing"]
    assert "same scene" in reasons["A dog slept on the rug."]
    assert "brushed off" in reasons["A bird landed on the sill."]
    assert len(loop.silent_log) == 4


def test_no_quiet_hours_snooze_busy_stay_silent():
    fresh = _sight("A cat walked across the desk.")
    loop = seemod.SeeingLoop(switches=dict(ON))
    # No quiet hours: 23:00 speaks.
    speaking, silent = loop.judge(
        [dict(fresh)], board_state={}, switches=dict(ON),
        now=NOW, hour=23)
    assert speaking is not None
    assert silent == []
    speaking, silent = loop.judge(
        [dict(fresh)], board_state={}, switches=dict(ON),
        snoozed=True, now=NOW, hour=12)
    assert speaking is None
    assert "quiet for a while" in silent[0]["reason"]
    speaking, silent = loop.judge(
        [dict(fresh)], board_state={}, switches=dict(ON),
        busy=True, now=NOW, hour=12)
    assert speaking is None
    assert "busy" in silent[0]["reason"]


def test_a_sight_speaks_once_then_is_gone():
    loop = seemod.SeeingLoop(switches=dict(ON))
    loop.feed_observation(
        "look", "A cat walked across the desk.", at=NOW)
    first = loop.sight_candidates()
    assert len(first) == 1
    assert first[0]["kind"] == "sight"
    assert loop.sight_candidates() == []
    assert loop.queued() == []


def test_vision_observations_reach_the_thinker_as_text(tmp_path):
    """The feed, not the chat: the thinker's tick receives
    the observation lines and the first speaking one becomes
    the thought."""
    thinker = thinkmod.Thinker({"next_at": NOW - 1})
    loop = seemod.SeeingLoop(switches=dict(ON))
    loop.feed_observation(
        "look", "A cat walked across the desk.", at=NOW)
    lines = loop.observations_as_text()
    assert lines == ["I saw: A cat walked across the desk."]
    thought = thinker.tick(observations=loop.drain_observations(),
                           switches=dict(ON), now=NOW, proactive={},
                           notebook_path=tmp_path / "notes.json")
    assert thought is not None
    assert thought["source"] == "seeing"
    assert "cat walked across the desk" in thought["text"]
    assert thought["kind"] == "sight"


def test_silent_observations_are_recorded_on_the_thinker(tmp_path):
    thinker = thinkmod.Thinker({"next_at": NOW - 1})
    thought = thinker.tick(
        observations=[_sight("nothing")],
        switches=dict(ON), now=NOW, proactive={},
        notebook_path=tmp_path / "notes.json")
    assert thought is None
    assert len(thinker.silent_sights) == 1
    assert "nothing worth saying" in \
        thinker.silent_sights[0]["reason"]


def test_observations_outrank_curiosities_but_not_the_filter(tmp_path):
    """A live sight beats a curiosity when it speaks — and a
    boring sight does not steal the tick from one."""
    thinker = thinkmod.Thinker({"next_at": NOW - 1})
    cur = [{"question": "Why is the sky blue?",
            "topic": "sky", "status": "open"}]
    thought = thinker.tick(
        curiosities=cur,
        observations=[_sight("A cat walked across the desk.")],
        switches=dict(ON), now=NOW, proactive={},
        notebook_path=tmp_path / "notes.json")
    assert thought is not None
    assert thought["source"] == "seeing"
    thinker2 = thinkmod.Thinker({"next_at": NOW - 1})
    thought2 = thinker2.tick(
        curiosities=cur, observations=[_sight("nothing")],
        switches=dict(ON), now=NOW, proactive={},
        notebook_path=tmp_path / "notes.json")
    assert thought2 is not None
    assert thought2["source"] == "curiosity"


def test_a_describe_never_blocks_a_reply():
    """The timing proof: a slow describe runs on its own
    thread, and a reply made while it runs finishes before
    the describe does."""
    loop = seemod.SeeingLoop(switches=dict(ON))
    done = []
    started = threading.Event()

    def _slow_describe(_arg):
        started.set()
        time.sleep(1.5)
        done.append("described")
        return "A cat walked across the desk."

    t0 = time.time()
    assert loop.describe_async(_slow_describe, "frame") is True
    # The call returned at once — the describe is still
    # running, and the eye shows thinking while it works.
    assert time.time() - t0 < 0.5
    assert loop.describe_busy() is True
    assert loop.eye_state() == "thinking"
    # A reply made now finishes before the describe does.
    assert started.wait(timeout=5)
    reply_started = time.time()
    time.sleep(0.05)
    reply_finished = time.time()
    assert reply_finished < reply_started + 1.0
    assert done == [], "the reply finished after the describe"
    deadline = time.time() + 5
    while loop.describe_busy() and time.time() < deadline:
        time.sleep(0.05)
    assert done == ["described"]
    assert loop.describe_timing() is not None
    assert loop.describe_timing() >= 1.5
    assert loop.describe_busy() is False
    assert loop.eye_state() == "looking"
    assert loop.queued()[0]["text"] == \
        "A cat walked across the desk."


def test_second_describe_while_one_runs_is_refused():
    loop = seemod.SeeingLoop(switches=dict(ON))
    started = threading.Event()

    def _slow(_arg):
        started.set()
        time.sleep(0.5)
        return "x"

    assert loop.describe_async(_slow, "a") is True
    assert started.wait(timeout=5)
    assert loop.describe_async(_slow, "b") is False
    deadline = time.time() + 5
    while loop.describe_busy() and time.time() < deadline:
        time.sleep(0.05)
    assert loop.describe_async(_slow, "c") is True


def test_eye_states_are_one_indicator_three_states():
    assert boardmod.room_eye_state() == "looking"
    assert boardmod.room_eye_state(listening=True) == "listening"
    assert boardmod.room_eye_state(thinking=True) == "thinking"
    assert boardmod.room_eye_state(speaking=True) == "thinking"
    # Listening wins over thinking; thinking wins over looking.
    assert boardmod.room_eye_state(
        listening=True, thinking=True) == "listening"
    loop = seemod.SeeingLoop(switches=dict(ON))
    assert loop.eye_state() == "looking"
    assert loop.eye_state(listening=True) == "listening"


def test_sampling_is_separate_without_the_parallel_switch():
    loop = seemod.SeeingLoop(switches=dict(ON))
    result = loop.sample_due(now=NOW, switches=dict(ON))
    assert result["together"] is False
    assert result["due"], "nothing due on a fresh loop"
    assert "separately" in result["reason"]
    # With the parallel watch switch on but not enough free
    # RAM, still separate — the RAM gate, not the switch
    # alone, allows together.
    on = dict(ON)
    on["two_model"] = True
    on["parallel_watch"] = True
    result = loop.sample_due(now=NOW + 100000, switches=on)
    assert result["together"] is False
    assert result["free_ram_bytes"] >= 0
    assert result["ram_floor_bytes"] == \
        seemod.TOGETHER_FREE_RAM_FLOOR_BYTES


def test_sampling_together_when_the_mode_allows_it(monkeypatch):
    loop = seemod.SeeingLoop(switches=dict(ON))
    monkeypatch.setattr(
        seemod, "_free_ram_bytes",
        lambda: 16 * 1024 ** 3)
    on = dict(ON)
    on["two_model"] = True
    on["parallel_watch"] = True
    result = loop.sample_due(now=NOW, switches=on)
    assert result["together"] is True
    assert len(result["due"]) > 1


def test_resident_ram_measurement_never_raises():
    loop = seemod.SeeingLoop(switches=dict(ON))
    ram = loop.measure_resident_ram()
    assert ram["own_rss_bytes"] > 0
    assert isinstance(ram["llama_servers"], list)
    assert "device-gated" in ram["note"]
    status = loop.status()
    assert status["eye"] == "looking"
    assert "0 sight(s) waiting" in status["status"]


def test_attach_hooks_feed_the_loop():
    loop = seemod.SeeingLoop(switches=dict(ON))

    class _Looker:
        on_look = None

    class _Session:
        on_event = None

    looker = _Looker()
    session = _Session()
    assert loop.attach_looker(looker) is True
    assert loop.attach_screen(session) is True
    assert loop.attach_looker(None) is False
    looker.on_look("A cat walked across the desk.")
    session.on_event("The screen changed to a new window.")
    texts = [o["text"] for o in loop.queued()]
    assert "A cat walked across the desk." in texts
    assert "The screen changed to a new window." in texts
    kinds = {o["kind"] for o in loop.queued()}
    assert kinds == {"look", "screen"}


def test_decider_thinks_about_a_loop_sight_when_the_room_is_quiet():
    loop = seemod.SeeingLoop(switches=dict(ON))
    loop.feed_observation(
        "look", "A cat walked across the desk.", at=NOW)
    board = boardmod.Board({}, base=None)
    decision = boardmod.decide(
        board, loop.sight_candidates(), switches=dict(ON),
        now=NOW, hour=12, snoozed=False)
    assert decision["action"] == "think_sight"
    assert "cat" in (decision.get("candidate") or {}).get(
        "text", "")
