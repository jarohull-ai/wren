"""Tests for the proactive chattiness rework (Bunny, Nov 13, 2026).

What this file proves, end to end: the plain-word commands
("talk more" / "stay quiet for a while" / "that's enough") and
their guards; the second cheer being real; the picker order
(chained curiosity, research, follow-up, memory, letters);
the real-pause rule and the talk-more roller; wonders first in
the tick; the three streams (camera, screen, audio) feeding
the thinker; and the parked thought releasing into chat at a
real pause on its own — no "Show thought" button any more.
"""

import sys
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import curiosity
from tools import forever_memory as fm
from tools import proactive_state as pstate
from tools import senses_stream as streammod
from tools import seeing_loop as seemod
from tools import think as thinkmod
from tools import thinker_notebook as nbmod
from tools import watch_play as wpmod
from gui import chat as chatmod

NOW = 1762000000.0


def _proactive_path(tmp_path):
    return tmp_path / "proactive_state.json"


def _cmd(text, tmp_path):
    return chatmod._handle_command_turn(
        text, fm.empty_store(), fm.empty_people(), "2026-11-13",
        paths={"proactive_state": _proactive_path(tmp_path)})


# --- Plain-word commands -------------------------------------------


def test_talk_more_command(tmp_path):
    reply = _cmd("talk more", tmp_path)
    assert reply is not None
    assert "talk more" in reply.lower()
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["talk_more"] is True
    assert state["quiet_until"] is None


def test_talk_more_about_something_is_ordinary_chat(tmp_path):
    # The match is strict: the text must END with the command
    # phrase, so "talk more about the fence" is chat about the
    # fence, not a mode change.
    assert _cmd("talk more about the fence", tmp_path) is None
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["talk_more"] is False


def test_negated_command_is_ordinary_chat(tmp_path):
    assert _cmd("don't talk more", tmp_path) is None
    assert _cmd("never talk more", tmp_path) is None
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["talk_more"] is False


def test_thats_enough_is_gentle_not_off(tmp_path):
    reply = _cmd("that's enough", tmp_path)
    assert reply is not None
    assert "still listening" in reply
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["talk_more"] is False
    assert state["quiet_until"] is not None
    assert state["quiet_until"] > NOW - 10
    # And the mode is NOT off: there is no mode to turn off
    # here — the snooze is the whole effect.
    assert pstate.is_quiet(now=NOW, path=_proactive_path(tmp_path))


def test_stay_quiet_asks_how_long_then_snoozes(tmp_path):
    reply = _cmd("stay quiet for a while", tmp_path)
    assert reply is not None
    assert "how long" in reply.lower()
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["pending_how_long"] is True
    # The answer names a length: the snooze takes it.
    reply = _cmd("an hour", tmp_path)
    assert reply is not None
    assert "quiet" in reply.lower()
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["pending_how_long"] is False
    assert state["quiet_until"] is not None
    # A non-duration answer clears the pending ask and falls
    # through to normal chat.
    _cmd("stay quiet for a while", tmp_path)
    assert _cmd("tell me about the cat", tmp_path) is None
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["pending_how_long"] is False


def test_quiet_for_a_named_duration_needs_no_ask(tmp_path):
    reply = _cmd("quiet for 10 minutes", tmp_path)
    assert reply is not None
    assert "how long" not in reply.lower()
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["pending_how_long"] is False
    assert state["quiet_until"] is not None


# --- Forgiving matching (Bunny, Nov 14, 2026) ----------------------
# Her way of saying it, anywhere in the turn — the phrase no
# longer has to sit at the end. The guards stay: a negation
# in the same clause refuses, and "about X" stays chat.


def test_bunny_talk_more_mid_turn(tmp_path):
    # "talk to me more don't be so quiet" — the phrase is at
    # the START, the "don't" is after it. It fires.
    reply = _cmd("talk to me more don't be so quiet", tmp_path)
    assert reply is not None
    assert "talk more" in reply.lower()
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["talk_more"] is True


def test_bunny_talk_more_after_comma(tmp_path):
    # "don't be so quiet, talk to me more" — the negation is
    # in the other clause. It fires.
    reply = _cmd("don't be so quiet, talk to me more", tmp_path)
    assert reply is not None
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["talk_more"] is True


def test_bunny_quiet_a_few_hours_sentence(tmp_path):
    # Her whole sentence: the quiet word sits mid-turn and
    # the length is "a few hours" (= 3 hours). It snoozes
    # for 3 hours and never asks "how long?".
    reply = _cmd(
        "can you just give me like a little while to quiet "
        "and not talk for a few hours", tmp_path)
    assert reply is not None
    assert "how long" not in reply.lower()
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["pending_how_long"] is False
    assert state["quiet_until"] is not None
    assert abs(state["quiet_until"] - (time.time() + 3 * 3600)) < 120


def test_stay_quiet_for_a_few_hours(tmp_path):
    reply = _cmd("stay quiet for a few hours", tmp_path)
    assert reply is not None
    assert "how long" not in reply.lower()
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["pending_how_long"] is False
    assert abs(state["quiet_until"] - (time.time() + 3 * 3600)) < 120


def test_quiet_for_a_couple_hours(tmp_path):
    reply = _cmd("quiet for a couple hours", tmp_path)
    assert reply is not None
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert abs(state["quiet_until"] - (time.time() + 2 * 3600)) < 120


def test_give_me_some_quiet_for_a_few_hours(tmp_path):
    reply = _cmd("give me some quiet for a few hours", tmp_path)
    assert reply is not None
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert abs(state["quiet_until"] - (time.time() + 3 * 3600)) < 120


def test_talk_to_me_more_plain(tmp_path):
    reply = _cmd("talk to me more", tmp_path)
    assert reply is not None
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["talk_more"] is True


def test_dont_be_quiet_does_not_snooze(tmp_path):
    # "don't be quiet" is the opposite of a snooze — it never
    # quiets Wren. The paraphrase layer (Stage 2) reads it as
    # talk-more ("don't be so quiet" is the authored example
    # for that intent), so it talks more instead of falling
    # through to ordinary chat.
    reply = _cmd("don't be quiet", tmp_path)
    assert reply is not None and "talk more" in reply.lower()
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state["quiet_until"] is None
    assert state["talk_more"] is True


def test_parse_duration_few_and_couple():
    now = time.time()
    assert abs(pstate.parse_duration("a few hours", now=now)
               - (now + 3 * 3600)) < 1
    assert abs(pstate.parse_duration("a couple hours", now=now)
               - (now + 2 * 3600)) < 1
    assert abs(pstate.parse_duration("a few minutes", now=now)
               - (now + 3 * 60)) < 1
    assert abs(pstate.parse_duration("a couple of minutes", now=now)
               - (now + 2 * 60)) < 1
    assert abs(pstate.parse_duration("a little while", now=now)
               - (now + pstate.DEFAULT_SNOOZE_SECONDS)) < 1
    # "a few hours" is not a guess — an unreadable length is None.
    assert pstate.parse_duration("a while", now=now) is not None
    assert pstate.parse_duration("some time", now=now) is None


def test_parse_duration_date_words():
    # Time words (Nov 14): "tonight", "tomorrow", "tomorrow
    # morning" are dates Wren can count. "later" is vague and
    # returns None — the caller asks "how long?" instead.
    from datetime import datetime, timedelta
    now = datetime(2026, 11, 14, 10, 0, 0).timestamp()
    assert datetime.fromtimestamp(
        pstate.parse_duration("stay quiet until tomorrow",
                              now=now)) == datetime(2026, 11, 15, 0, 0)
    assert datetime.fromtimestamp(
        pstate.parse_duration("stay quiet until tomorrow morning",
                              now=now)) == datetime(2026, 11, 15, 9, 0)
    assert datetime.fromtimestamp(
        pstate.parse_duration("stay quiet until tonight",
                              now=now)) == datetime(2026, 11, 14, 18, 0)
    # Tonight already past: the quiet runs to midnight.
    late = datetime(2026, 11, 14, 20, 0, 0).timestamp()
    assert datetime.fromtimestamp(
        pstate.parse_duration("stay quiet until tonight",
                              now=late)) == datetime(2026, 11, 15, 0, 0)
    assert pstate.parse_duration("stay quiet until later",
                                 now=now) is None
    assert pstate._has_named_duration("quiet until tomorrow")
    assert pstate._has_named_duration("quiet until tonight")
    assert not pstate._has_named_duration("quiet until later")


def test_stay_quiet_until_tomorrow_needs_no_ask(tmp_path):
    handled, reply = pstate.handle_proactive_command(
        "stay quiet until tomorrow", path=_proactive_path(tmp_path))
    assert handled
    assert "how long" not in reply.lower()
    state = pstate.load_state(path=_proactive_path(tmp_path))
    assert state.get("quiet_until") is not None


def test_quiet_until_tomorrow_loose_branch(tmp_path):
    # No stay-quiet phrase, just "quiet" + a date word.
    handled, reply = pstate.handle_proactive_command(
        "can you give me quiet until tomorrow",
        path=_proactive_path(tmp_path))
    assert handled
    assert "how long" not in reply.lower()


def test_stay_quiet_until_later_asks_how_long(tmp_path):
    handled, reply = pstate.handle_proactive_command(
        "stay quiet until later", path=_proactive_path(tmp_path))
    assert handled
    assert "how long" in reply.lower()


# --- The second cheer is real --------------------------------------


def test_second_cheer_on_a_new_win_word():
    texts = iter(["LEVEL COMPLETE", "LEVEL COMPLETE",
                  "VICTORY"])
    watcher = wpmod.GameWatcher(
        game="Rainbow Rescue",
        capture_fn=lambda: next(texts),
        on_cheer=lambda t: None)
    watcher.start()
    assert watcher.check() is not None  # first cheer
    assert watcher.check() is None  # same win word: quiet
    assert watcher.check() is not None  # a NEW win word: cheer again


def test_second_cheer_on_a_score_jump_since_the_last_cheer():
    texts = iter(["Score: 100", "Score: 140", "Score: 180",
                  "Score: 210"])
    watcher = wpmod.GameWatcher(
        game="Rainbow Rescue",
        capture_fn=lambda: next(texts),
        on_cheer=lambda t: None)
    watcher.start()
    assert watcher.check() is not None  # first score >= 100
    assert watcher.check() is None  # +40: not a jump
    assert watcher.check() is None  # +80 since the cheer: not yet
    assert watcher.check() is not None  # +110 since the cheer


def test_small_score_rises_never_cheer():
    texts = iter(["Score: 100", "Score: 120", "Score: 130"])
    watcher = wpmod.GameWatcher(
        game="Rainbow Rescue",
        capture_fn=lambda: next(texts),
        on_cheer=lambda t: None)
    watcher.start()
    assert watcher.check() is not None
    assert watcher.check() is None
    assert watcher.check() is None


# --- Picker order ---------------------------------------------------


def test_picker_order_chained_then_research_then_followup():
    chained = {"spark": "how to tune a guitar",
               "topic": "guitar tuning", "status": "open",
               "chained_from": 1}
    plain = {"spark": "why owls hoot",
             "topic": "owls", "status": "open"}
    followup = {"question": "How did the fence quote go?",
                "topic": "the fence quote", "status": "open",
                "id": 1}
    memory = {"text": "Bunny likes blueberry bread.",
              "topic": "blueberry bread", "kind": "episodic"}
    research = {"text": "Found it: the answer is 42.",
                "topic": "the answer"}
    # Chained curiosity beats everything.
    thought = thinkmod.pick(
        curiosities=[plain, chained], followups=[followup],
        memory_rows=[memory],
        research_fn=lambda: research)
    # V40.7 Slice 2: a context note for the brain, never a
    # speakable sentence; the brain asks from topic + spark.
    assert thought["text"] == ("Curious about guitar tuning — "
                               "how to tune a guitar")
    assert thought["spark"] == "how to tune a guitar"
    assert thought["needs_brain"] is True
    # Research beats follow-ups and memories (no plain
    # curiosity waiting — a plain curiosity still beats
    # research, as step 2 of the picker order).
    thought = thinkmod.pick(
        curiosities=[], followups=[followup],
        memory_rows=[memory],
        research_fn=lambda: research)
    assert thought["source"] == "research_loop"
    # Follow-up beats memory.
    thought = thinkmod.pick(
        curiosities=[], followups=[followup], memory_rows=[memory],
        research_fn=lambda: None)
    assert thought["source"] == "follow_up"
    # Memory beats letters — but only when the memory is
    # relevant to the current context (V40.7 Slice 2: an
    # episodic row with no overlap never surfaces, so the
    # thread here is about the blueberry bread).
    thought = thinkmod.pick(
        curiosities=[], followups=[], memory_rows=[memory],
        letters_waiting=["someone"], research_fn=lambda: None,
        context={"thread": "blueberry bread"})
    assert thought["source"] == "memory"
    # Letters last.
    thought = thinkmod.pick(
        curiosities=[], followups=[], memory_rows=[],
        letters_waiting=["someone"], research_fn=lambda: None)
    assert thought["source"] == "letters"


def test_picker_forgot_to_tell_above_followup_below_research():
    # V40.10, Gate 2 — speak up: forgot-to-tell sits above
    # follow-ups (it is something Wren owes the owner) and
    # below research and curiosity (a new finding still wins).
    # One per release, oldest first: the candidates arrive
    # oldest first and the first one is picked.
    forgot = [{"text": "I forgot to tell you — Violet left a "
                       "message for you: call her back.",
               "topic": "a message I forgot to tell you about",
               "facts": ["I meant to tell you this and did not "
                         "get to it yet."],
               "entry_id": 1, "kind": "pending_for_owner"},
              {"text": "I forgot to tell you — Sam left a "
                       "message for you: the fence is fixed.",
               "topic": "a message I forgot to tell you about",
               "facts": ["I meant to tell you this and did not "
                         "get to it yet."],
               "entry_id": 2, "kind": "pending_for_owner"}]
    followup = {"question": "How did the fence quote go?",
                "topic": "the fence quote", "status": "open",
                "id": 1}
    research = {"text": "Found it: the answer is 42.",
                "topic": "the answer"}
    # Forgot-to-tell beats follow-ups.
    thought = thinkmod.pick(
        curiosities=[], followups=[followup],
        forgot_to_tell=forgot, research_fn=lambda: None)
    assert thought["source"] == "forgot_to_tell"
    assert "Violet" in thought["text"]
    assert thought["needs_brain"] is True
    # Research still beats it.
    thought = thinkmod.pick(
        curiosities=[], followups=[followup],
        forgot_to_tell=forgot,
        research_fn=lambda: research)
    assert thought["source"] == "research_loop"
    # A repeat (already spoken) is skipped, never repeated.
    thought = thinkmod.pick(
        curiosities=[], followups=[followup],
        forgot_to_tell=forgot, research_fn=lambda: None,
        spoken_texts=["I forgot to tell you — Violet left a "
                      "message for you: call her back."])
    assert "Sam" in thought["text"]


def test_curiosity_chaining_from_an_owner_answer(tmp_path):
    cpath = tmp_path / "curiosities.json"
    row = curiosity.add_curiosity(
        "guitar tuning", "How do you tune a guitar?",
        "turn", today="2026-11-13", path=cpath)
    answered, _memory = curiosity.answer_curiosity(
        row["id"], "I don't know how to tune it properly",
        source="owner", today="2026-11-13", path=cpath,
        memories_path=tmp_path / "memories.json")
    assert answered["status"] == "answered"
    chained = [r for r in curiosity.load_curiosities(cpath)
               if r.get("chained_from") == row["id"]]
    assert len(chained) == 1
    assert "tune" in chained[0]["spark"].lower()
    assert "you told me" in chained[0]["source"]
    # The chained one is picked first.
    thought = thinkmod.pick(
        curiosities=curiosity.load_curiosities(cpath))
    # V40.7 Slice 2: the picked thought is a context note
    # for the brain ("Curious about <topic> — <spark>"),
    # never a speakable sentence; the brain asks from
    # topic + spark.
    assert thought is not None
    assert thought["text"].startswith("Curious about ")
    assert "tune" in thought["spark"]
    assert thought["needs_brain"] is True


# --- Real pause, talk-more roller -----------------------------------


def test_is_real_pause():
    ok, _ = thinkmod.is_real_pause(None, busy=False, now=NOW)
    assert ok
    ok, _ = thinkmod.is_real_pause(NOW - 20 * 60, busy=False, now=NOW)
    assert ok
    ok, reason = thinkmod.is_real_pause(NOW - 60, busy=False, now=NOW)
    assert not ok
    assert "10 minutes" in reason
    ok, _ = thinkmod.is_real_pause(NOW - 20 * 60, busy=True, now=NOW)
    assert not ok


def test_talk_more_delay_is_shorter():
    for _ in range(20):
        d = thinkmod.next_talk_more_delay()
        assert 60 <= d <= 300
    for _ in range(20):
        d = thinkmod.next_foreground_delay()
        assert 180 <= d <= 900


def test_arm_shortens_when_talk_more_or_lively():
    thinker = thinkmod.Thinker({})
    thinker.arm(now=NOW, talk_more=True)
    assert NOW + 60 <= thinker.next_at <= NOW + 300
    thinker.arm(now=NOW, density="lively")
    assert NOW + 180 <= thinker.next_at <= NOW + 300
    thinker.arm(now=NOW, density="quiet")
    assert thinker.next_at >= NOW + 12 * 60


# --- Wonders first, and the three streams ---------------------------


def test_tick_picks_a_due_wonder_before_a_curiosity(tmp_path):
    nb_path = tmp_path / "thinker_notes.json"
    nbmod.add_wonder("Is that cat yours?", "camera",
                     return_condition={"kind": "topic",
                                       "value": "cat"},
                     path=nb_path)
    thinker = thinkmod.Thinker({"next_at": 0})
    thought = thinker.tick(
        curiosities=[{"question": "Why do owls hoot?",
                      "topic": "owls", "status": "open"}],
        thread="the cat is on the desk", now=NOW,
        proactive={}, notebook_path=nb_path,
        proactive_path=tmp_path / "proactive_state.json")
    assert thought is not None
    assert thought["source"] == "notebook"
    assert "Is that cat yours?" in thought["text"]
    assert thought["wonder_id"] is not None
    # The wonder is still parked until the caller marks it
    # spoken (at park time) — the tick does not mark it.
    assert len(nbmod.open_wonders(nb_path)) == 1


def test_three_streams_feed_the_thinker(tmp_path):
    # The stream window is 2 hours from the wall clock, so
    # the line times are real times.
    now = time.time()
    # Camera: the seeing loop feeds it (and the stream).
    loop = seemod.SeeingLoop(base=tmp_path, switches={})
    loop.feed_observation("look", "Violet just came into the room.",
                          at=now)
    stream_path = tmp_path / "self" / "senses_stream.json"
    # Screen: a screen change.
    streammod.record("screen", "The game level changed to a new map.",
                     at=now + 5, path=stream_path)
    # Audio: a heard turn.
    streammod.record("audio", "Someone said the guitar is out of tune.",
                     at=now + 10, path=stream_path)
    lines = streammod.lines(path=stream_path)
    assert [l["source"] for l in lines] == ["camera", "screen",
                                            "audio"]
    thinker = thinkmod.Thinker({"next_at": 0})
    thought = thinker.tick(
        stream_lines=lines,
        people_names=["Violet"], now=now + 20, proactive={},
        notebook_path=tmp_path / "thinker_notes.json",
        proactive_path=tmp_path / "proactive_state.json")
    assert thought is not None
    assert thought["source"] == "senses:camera"
    assert "Violet" in thought["text"]
    # The stream cursor moved past the lines read.
    assert thinker.last_stream_at == now + 10


def test_tick_stays_quiet_when_snoozed(tmp_path):
    pstate.set_quiet(NOW + 3600, path=_proactive_path(tmp_path),
                     now=NOW)
    thinker = thinkmod.Thinker({"next_at": 0})
    thought = thinker.tick(
        curiosities=[{"question": "Why do owls hoot?",
                      "topic": "owls", "status": "open"}],
        now=NOW, proactive=pstate.load_state(
            path=_proactive_path(tmp_path)),
        notebook_path=tmp_path / "thinker_notes.json",
        proactive_path=_proactive_path(tmp_path))
    assert thought is None


# --- Auto-release into chat (GUI) ------------------------------------


def _gui_app(tmp_path, monkeypatch):
    import tkinter as tk
    from gui import app as appmod
    from gui import switches_info
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI test (%s)" % e)
    root.withdraw()
    switches_path = tmp_path / "switches.json"
    switches_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(switches_info, "SWITCHES_FILE", switches_path)
    app = appmod.WrenGui(root)
    root.update_idletasks()
    return root, app


def test_release_at_a_real_pause(tmp_path, monkeypatch):
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        from tools import thought_tray as traymod
        from gui import switches_info
        from tools import runner as runnermod
        thought = {"text": "I was thinking about the guitar.",
                   "topic": "guitar", "is_question": False,
                   "source": "curiosity"}
        held = {"thought": thought}
        monkeypatch.setattr(
            traymod, "has_thought", lambda path=None: held["thought"]
            is not None)
        monkeypatch.setattr(
            traymod, "release",
            lambda path=None: held.update(thought=None) or thought)
        monkeypatch.setattr(
            switches_info, "read_switches",
            lambda switches_path=None: {
                "master": True,
                "proactive_think_speak": True})
        monkeypatch.setattr(runnermod, "generation_busy",
                            lambda: False)
        # The owner was last active 20 minutes ago: a real pause.
        # (The release reads the wall clock, so the activity
        # time is relative to now, not to the fixed NOW above.)
        monkeypatch.setattr(
            pstate, "load_state",
            lambda path=None: {
                "last_owner_activity_at": time.time() - 1200,
                "last_unprompted_at": None,
                "last_scored_event_at": None,
                "quiet_until": None})
        monkeypatch.setattr(pstate, "is_quiet", lambda **kw: False)
        spoken = []
        monkeypatch.setattr(pstate, "note_unprompted_spoken",
                            lambda **kw: spoken.append(True))
        monkeypatch.setattr(chatmod, "log_chat_row",
                            lambda *a, **kw: None)
        said = []
        monkeypatch.setattr(app, "_append_chat",
                            lambda who, text: said.append((who, text)))
        app._release_parked_thought()
        assert said == [("Wren", "I was thinking about the guitar.")]
        assert spoken == [True]
        assert held["thought"] is None
    finally:
        root.destroy()


def test_no_release_while_the_owner_is_active(tmp_path, monkeypatch):
    root, app = _gui_app(tmp_path, monkeypatch)
    try:
        from tools import thought_tray as traymod
        from gui import switches_info
        from tools import runner as runnermod
        thought = {"text": "I was thinking about the guitar.",
                   "topic": "guitar", "is_question": False,
                   "source": "curiosity"}
        monkeypatch.setattr(traymod, "has_thought",
                            lambda path=None: True)
        released = []
        monkeypatch.setattr(
            traymod, "release",
            lambda path=None: released.append(True) or thought)
        monkeypatch.setattr(
            switches_info, "read_switches",
            lambda switches_path=None: {
                "master": True,
                "proactive_think_speak": True})
        monkeypatch.setattr(runnermod, "generation_busy",
                            lambda: False)
        # The owner was active a minute ago: not a real pause.
        monkeypatch.setattr(
            pstate, "load_state",
            lambda path=None: {
                "last_owner_activity_at": time.time() - 60,
                "last_unprompted_at": None,
                "last_scored_event_at": None,
                "quiet_until": None})
        monkeypatch.setattr(pstate, "is_quiet", lambda **kw: False)
        said = []
        monkeypatch.setattr(app, "_append_chat",
                            lambda who, text: said.append((who, text)))
        app._release_parked_thought()
        assert said == []
        assert released == []
    finally:
        root.destroy()
