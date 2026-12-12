"""Tests for the always-listening voice mode (V21).

Mocked only: the sandbox has no microphones, no room, and no
array. The hearing session, the capture, the transcription,
the brain, and the speaker are all fakes; the decision engine,
the two-way memory path, and the loop's wiring are real.
"""

import json
import math
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import always_listening as almod
from tools import forever_memory as fm
from tools.owner_recognition import OwnerRecognition
from tools.speaker import TalkerTracker


# --- helpers -------------------------------------------------------

def _wait_spoken(loop):
    """The loop speaks through worker threads: wait for the
    think worker and the speak worker to finish (the reply
    lands) before asserting on it. Falls back to joining the
    speak thread for a loop without the idle wait."""
    wait = getattr(loop, "_wait_idle", None)
    if callable(wait):
        wait(timeout=5.0)
        return
    thread = getattr(loop, "_speak_thread", None)
    if thread is not None:
        thread.join(timeout=2.0)


def _switches_file(tmp_path, **overrides):
    """A switches file with voice on and nothing blocking."""
    data = {"master": True, "voice": True}
    data.update(overrides)
    path = tmp_path / "switches.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def _report(label="Guest Voice 1", is_owner=False, addressee="for Wren",
            direction="person", seconds=2.0):
    return {"label": label, "is_owner": is_owner, "addressee": addressee,
            "direction": direction, "mode": "cancelled",
            "per_mic": [{"mic_index": 0, "speech_seconds": seconds}],
            "status_line": "%s. Meant for Wren: %s."
                           % (label, addressee.lower()),
            "reason": ""}


class _FakeSession:
    """A hearing session that returns canned reports."""

    def __init__(self, reports):
        self.reports = list(reports)
        self.marked_owner = []
        self.refs_seen = []
        self.ended = 0

    def hear_turn(self, streams, ref_stream, clues):
        self.refs_seen.append(ref_stream is not None)
        if self.reports:
            return self.reports.pop(0)
        return _report(label="uncertain", is_owner=False,
                       addressee="uncertain", direction="unknown",
                       seconds=0.0)

    def mark_owner(self, label):
        self.marked_owner.append(label)

    def end_session(self):
        self.ended += 1
        return 0


def _streams(n=1, length=4000, value=0.1):
    return [[value] * length for _ in range(n)]


def _make_loop(session, hear_fn, texts, replies=None, spoken=None,
               prompts=None, remember_fn=None, history=None,
               learn_person_fn=None, owner_rec=None, owner_names=(),
               open_loops_fn=None, headphones=None, switches_path=None,
               stop_calls=None, marks=None, mark_processed_fn=None,
               trust_base=None, name_flow=None, mouth_fn=None):
    """A loop with fakes. ``texts`` is the transcription queue;
    ``replies`` the brain replies; ``spoken`` records spoken
    text; ``prompts`` records brain prompts; ``history`` records
    (speaker, text) rows; ``marks`` records (speaker, text)
    pairs the loop marked handled for the review. The mark
    function is a recording fake by default — the production
    default writes the real processed-turns file, and a test
    must never touch it. The same goes for the trust hook: a
    talker change proposes the new person, and without a tmp
    trust_base that proposal lands in the live trusted list —
    so the base defaults to the tmp dir holding the switches
    file, and a test must never touch the live list."""
    replies = list(replies) if replies is not None else []
    spoken = spoken if spoken is not None else []
    prompts = prompts if prompts is not None else []
    history = history if history is not None else []
    stop_calls = stop_calls if stop_calls is not None else []
    marks = marks if marks is not None else []
    if trust_base is None and switches_path:
        trust_base = Path(switches_path).parent

    def _reply(prompt):
        prompts.append(prompt)
        return replies.pop(0) if replies else "Heard you."

    loop = almod.AlwaysListeningLoop(
        session, hear_fn,
        transcribe_fn=lambda samples: (texts.pop(0), "")
        if texts else ("", ""),
        reply_fn=_reply,
        speak_fn=lambda text: spoken.append(text),
        stop_speak_fn=lambda: stop_calls.append("stop"),
        remember_fn=remember_fn,
        history_fn=lambda speaker, text: history.append((speaker, text)),
        mark_processed_fn=mark_processed_fn or
        (lambda speaker, text: marks.append((speaker, text))),
        learn_person_fn=learn_person_fn,
        owner_rec=owner_rec, owner_names=owner_names,
        open_loops_fn=open_loops_fn or (lambda: []),
        headphones=headphones, switches_path=switches_path,
        trust_base=trust_base, name_flow=name_flow,
        mouth_fn=mouth_fn)
    return loop


# --- the decision engine: silent vs non-silent, graded interruption

def test_decide_never_speaks_when_not_for_wren():
    for context in ({"speaking": False, "silent": True,
                     "importance": "high", "is_owner": True,
                     "addressee": "not for Wren"},
                    {"speaking": True, "silent": False,
                     "importance": "critical", "is_owner": True,
                     "addressee": "not for Wren"}):
        decision = almod.decide({}, "hello", context)
        assert decision["speak"] is False, context


def test_decide_silent_room_only_answers_what_is_meant_for_wren():
    report = _report(addressee="for Wren")
    decision = almod.decide(report, "Wren, what time is it?",
                            {"speaking": False, "silent": True,
                             "importance": "high", "is_owner": True,
                             "addressee": "for Wren"})
    assert decision["speak"] is True
    uncertain = almod.decide(
        _report(addressee="uncertain"), "I wonder what time it is",
        {"speaking": False, "silent": True, "importance": "medium",
         "is_owner": True, "addressee": "uncertain"})
    assert uncertain["speak"] is False
    assert "quiet" in uncertain["reason"]


def test_decide_live_conversation_keeps_uncertain_owner_turns_going():
    decision = almod.decide(
        _report(addressee="uncertain"), "I wonder what time it is",
        {"speaking": False, "silent": False, "importance": "medium",
         "is_owner": True, "addressee": "uncertain"})
    assert decision["speak"] is True


def test_decide_urgent_turn_speaks_even_when_unclear_in_a_quiet_room():
    decision = almod.decide(
        _report(addressee="uncertain"), "Wren, help, the oven is on fire",
        {"speaking": False, "silent": True, "importance": "high",
         "is_owner": True, "addressee": "uncertain"})
    assert decision["speak"] is True


def test_decide_graded_interruption_while_speaking():
    report = _report(addressee="for Wren")
    low = almod.decide(report, "nice weather", {
        "speaking": True, "silent": False, "importance": "low",
        "is_owner": False, "addressee": "for Wren"})
    assert low["speak"] is False
    assert low["interrupt"] == "wait"
    medium = almod.decide(report, "Wren, what time is it?", {
        "speaking": True, "silent": False, "importance": "medium",
        "is_owner": True, "addressee": "for Wren"})
    assert medium["speak"] is True
    assert medium["interrupt"] == "after_sentence"
    assert medium["reply_style"] == "normal"
    high = almod.decide(report, "Wren, what time is it?", {
        "speaking": True, "silent": False, "importance": "high",
        "is_owner": True, "addressee": "for Wren"})
    assert high["speak"] is True
    assert high["interrupt"] == "now"
    critical = almod.decide(report, "No, wait, stop", {
        "speaking": True, "silent": False, "importance": "critical",
        "is_owner": True, "addressee": "for Wren"})
    assert critical["speak"] is True
    assert critical["interrupt"] == "now"
    assert critical["reply_style"] == "short"


def test_decide_stream_field_when_to_stream():
    # V40.10: decide() gains "stream". "on" always streams,
    # "off" never does, "auto" (the default) streams a short
    # turn and full-thinks a long one. A turn that is not
    # answered never streams.
    report = _report(addressee="for Wren")
    short_ctx = {"speaking": False, "silent": False,
                 "importance": "high", "is_owner": True,
                 "addressee": "for Wren"}
    assert almod.decide(report, "Wren, what time is it?",
                        dict(short_ctx, stream_mode="auto"))["stream"] is True
    assert almod.decide(report, "Wren, what time is it?",
                        dict(short_ctx, stream_mode="on"))["stream"] is True
    assert almod.decide(report, "Wren, what time is it?",
                        dict(short_ctx, stream_mode="off"))["stream"] is False
    long_text = "Wren, " + "tell me about the history of the Roman Empire in great detail " * 6
    assert almod.decide(report, long_text,
                        dict(short_ctx, stream_mode="auto"))["stream"] is False
    assert almod.decide(report, long_text,
                        dict(short_ctx, stream_mode="on"))["stream"] is True
    not_for_wren = almod.decide(_report(addressee="not for Wren"),
                                "Wren, what time is it?",
                                {"speaking": False, "silent": False,
                                 "importance": "high", "is_owner": True,
                                 "addressee": "not for Wren",
                                 "stream_mode": "on"})
    assert not_for_wren["speak"] is False
    assert not_for_wren["stream"] is False


def test_classify_turn_importance_grades():
    assert almod.classify_turn_importance(
        "hello", "not for Wren")[0] == "low"
    assert almod.classify_turn_importance(
        "Wren, what time is it?", "for Wren")[0] == "high"
    assert almod.classify_turn_importance(
        "Wren, the sky is blue.", "for Wren")[0] == "medium"
    assert almod.classify_turn_importance(
        "I wonder what time it is", "uncertain",
        is_owner=True)[0] == "medium"
    assert almod.classify_turn_importance(
        "I wonder what time it is", "uncertain")[0] == "low"
    assert almod.classify_turn_importance(
        "No, wait, that is wrong", "for Wren", is_owner=True,
        speaking=True)[0] == "critical"
    # The same correction when Wren is not speaking is an
    # ordinary turn, not a critical interruption.
    assert almod.classify_turn_importance(
        "No, wait, that is wrong", "for Wren", is_owner=True,
        speaking=False)[0] == "medium"


def test_is_stop_command_only_matches_a_stop_phrase():
    for phrase in ("stop listening", "stop talking", "be quiet",
                   "quiet", "stop", "Stop listening."):
        assert almod.is_stop_command(phrase), phrase
    for phrase in ("stop the music", "stop the movie",
                   "please stop listening to me",
                   "I told them to stop"):
        assert not almod.is_stop_command(phrase), phrase


def test_thats_enough_is_gentle_not_a_stop():
    # "That's enough" is gentle (Bunny, Nov 13 ~23:11): it
    # quiets for a while, it does NOT turn the mode off.
    for phrase in ("that's enough", "that is enough", "enough"):
        assert not almod.is_stop_command(phrase), phrase
        assert almod.is_gentle_command(phrase), phrase
    assert not almod.is_gentle_command("stop listening")


def test_stop_command_forgiving_phrasing():
    # Forgiving (Nov 14): politeness around the phrase lands.
    for phrase in ("please stop listening", "stop listening please",
                   "can you stop talking", "be quiet please",
                   "please be quiet"):
        assert almod.is_stop_command(phrase), phrase
    # A length after "be quiet" is a snooze, not a stop.
    assert not almod.is_stop_command("be quiet for a while")
    assert not almod.is_stop_command("be quiet for 10 minutes")
    # "I've had enough" is gentle, not a stop; "we have
    # enough food" is neither.
    assert not almod.is_stop_command("I've had enough")
    assert almod.is_gentle_command("I've had enough")
    assert not almod.is_gentle_command("we have enough food")


# --- names: self-introduction, and the first-person rewrite -------

def test_detect_self_introduction():
    assert almod.detect_self_introduction("i'm violet") == "Violet"
    assert almod.detect_self_introduction("I am Violet") == "Violet"
    assert almod.detect_self_introduction(
        "my name is violet mallory") == "Violet Mallory"
    assert almod.detect_self_introduction("call me violet") == "Violet"
    assert almod.detect_self_introduction("i'm going to the shop") is None
    assert almod.detect_self_introduction("i'm not sure") is None
    assert almod.detect_self_introduction("i'm violet and joe") is None
    assert almod.detect_self_introduction(
        "hello, how are you?") is None


def test_first_person_to_name_rewrites_the_speaker():
    assert fm.first_person_to_name(
        "I start my new job on Monday", "Violet") == \
        "Violet starts Violet's new job on Monday"
    assert fm.first_person_to_name(
        "i love my new guitar and i play it every day", "Violet") == \
        "Violet loves Violet's new guitar and Violet plays it every day"
    assert fm.first_person_to_name("I am happy", "Violet") == \
        "Violet is happy"
    assert fm.first_person_to_name("I've got a dog", "Violet") == \
        "Violet has got a dog"
    assert fm.first_person_to_name("tell me about it", "Violet") == \
        "tell Violet about it"
    # "We" is never rewritten — it could include the owner or
    # other people, and that is never guessed.
    assert fm.first_person_to_name(
        "We are going out tonight", "Violet") == \
        "We are going out tonight"


# --- the memory pipeline, by name -----------------------------------

def test_learn_room_turn_stores_under_the_speakers_name():
    book = fm.empty_people()
    fm.remember_person(book, "Violet", speaker_role="named other")
    store = fm.empty_store()
    result = fm.learn_room_turn(
        store, "I start my new job on Monday", person="Violet",
        people=book)
    assert result["stored"] is not None
    row = result["stored"]
    assert row["person"] == "Violet"
    assert row["source"] == "room turn"
    assert row["text"].startswith("Violet starts")
    assert "I " not in row["text"]


def test_learn_room_turn_stores_unnamed_as_a_guest():
    # No known name: the turn is still remembered, as a guest
    # turn — the speaker is "a guest", and the row carries the
    # day and the time they said it (Bunny, Nov 13 ~14:36).
    store = fm.empty_store()
    result = fm.learn_room_turn(
        store, "I start my new job on Monday", person="",
        date="2026-11-13", heard_at="2026-11-13 14:36",
        people=fm.empty_people())
    assert result["stored"] is not None
    row = result["stored"]
    assert row["person"] == "a guest"
    assert row["source"] == "room turn"
    assert row["text"].startswith("a guest starts")
    assert row["heard_at"] == "2026-11-13 14:36"
    assert row["valid_from"] == "2026-11-13"
    assert "Guest Voice" not in row["text"]


def test_learn_room_turn_guest_unimportant_not_stored():
    # The importance pipeline still applies to guest turns: a
    # question or a vague-only turn is held back, same as for a
    # named speaker — only important guest turns are stored.
    store = fm.empty_store()
    book = fm.empty_people()
    assert fm.learn_room_turn(
        store, "What time is it?", person="a guest",
        date="2026-11-13", heard_at="2026-11-13 14:36",
        people=book)["stored"] is None
    assert fm.learn_room_turn(
        store, "um", person="a guest",
        date="2026-11-13", heard_at="2026-11-13 14:36",
        people=book)["stored"] is None
    assert fm.live_rows(store) == []


def test_learn_room_turn_refuses_questions_and_self_introductions():
    book = fm.empty_people()
    fm.remember_person(book, "Violet", speaker_role="named other")
    store = fm.empty_store()
    assert fm.learn_room_turn(
        store, "What time is it?", person="Violet",
        people=book)["stored"] is None
    assert fm.learn_room_turn(
        store, "I'm Violet", person="Violet",
        people=book)["reason"].startswith("self-introduction")
    assert fm.live_rows(store) == []


def test_learn_room_turn_stores_session_labels_as_a_guest():
    # A session label is not a name — but the turn is still
    # remembered, as a guest turn: never under the label, never
    # with a guessed name, never a people-book entry. The row
    # carries the day and the time, like any guest turn. A real
    # told name still files under the name, with no heard_at.
    store = fm.empty_store()
    book = fm.empty_people()
    for label in ("Guest Voice 1", "Guest Voice 2", "Guest Voice 3",
                  "Voice A", "Voice B", "Face 1", "Face 2",
                  "guest", "unknown", "guest voice 1", "VOICE A"):
        result = fm.learn_room_turn(
            store, "I like growing tomatoes in my test garden",
            person=label, date="2026-11-13",
            heard_at="2026-11-13 14:36", people=book)
        assert result["stored"] is not None, label
        row = result["stored"]
        assert row.get("person") == "a guest", label
        assert row.get("heard_at") == "2026-11-13 14:36", label
        # The label itself must never leak into the stored fact
        # as a name. The bare label "guest" is exempt from the
        # substring check: the stored text legitimately says
        # "a guest", which contains "guest" — that IS the
        # correct attribution, not the label leaking.
        if label.lower() != "guest":
            assert label not in row["text"], label
        assert "Guest Voice" not in row["text"], label
    assert book.get("people", {}) == {}
    assert fm.is_session_label("Violet") is False
    assert fm.is_session_label("Violet Mallory") is False
    assert fm.is_session_label("Voice") is False
    assert fm.is_session_label("Face") is False
    result = fm.learn_room_turn(
        store, "I like growing tomatoes in my test garden",
        person="Violet", people=book)
    assert result["stored"] is not None
    assert result["stored"].get("person") == "Violet"
    assert "heard_at" not in result["stored"]


def test_learn_room_turn_guest_self_introduction_files_the_name():
    # An unnamed speaker saying "I'm Violet" is a
    # self-introduction, not a fact about a guest: the name is
    # filed in the people book and nothing is stored — never
    # "a guest is Violet" as a live row. Same for a named guest
    # giving a different name. A sentence that only looks like
    # an introduction ("I'm going to the shop") is not one.
    store = fm.empty_store()
    book = fm.empty_people()
    for person in ("a guest", "", "Guest Voice 1"):
        result = fm.learn_room_turn(
            store, "I'm Violet", person=person,
            date="2026-11-13", heard_at="2026-11-13 14:36",
            people=book)
        assert result["stored"] is None, person
        assert result["reason"].startswith("self-introduction"), person
    assert fm.lookup_person(book, "Violet") is not None
    assert fm.live_rows(store) == []
    result = fm.learn_room_turn(
        store, "My name is Violet", person="a guest",
        date="2026-11-13", heard_at="2026-11-13 14:36", people=book)
    assert result["stored"] is None
    assert fm.lookup_person(book, "Violet") is not None
    # A named guest giving a different name: the told name is
    # filed, no "Mara is Violet" row.
    result = fm.learn_room_turn(
        store, "I'm Violet", person="Mara", people=book)
    assert result["stored"] is None
    assert result["reason"].startswith("self-introduction")
    assert fm.lookup_person(book, "Violet") is not None
    assert all("is Violet" not in r["text"]
               for r in fm.live_rows(store))
    # Not an introduction: judged on its own merits, never
    # refused as one.
    result = fm.learn_room_turn(
        store, "I'm going to the shop", person="a guest",
        date="2026-11-13", heard_at="2026-11-13 14:36", people=book)
    assert not result["reason"].startswith("self-introduction")
    assert fm.lookup_person(book, "going") is None


def test_learn_room_turn_does_not_bump_the_owners_profile():
    # A named guest's turn is judged with no profile at all
    # (learn_room_turn takes no profile argument), so the
    # owner's learned-words profile can never move on a guest's
    # words — even through the hook, which does hold a profile
    # for the owner's own turns.
    book = fm.empty_people()
    fm.remember_person(book, "Violet", speaker_role="named other")
    store = fm.empty_store()
    profile = {"words": {"guitar": 2}}
    remember, _learn = almod.room_memory_hook(
        store, book, profile=profile, save_fn=lambda: None)
    result = remember("I love my new guitar", "Violet", False)
    assert result["stored"] is not None
    assert profile["words"] == {"guitar": 2}


def test_room_memory_hook_owner_named_and_unnamed(tmp_path):
    store = fm.empty_store()
    people = fm.empty_people()
    # save_fn is a no-op here on purpose: the hook's default
    # save writes the real self/ files, and a test must never
    # touch them.
    remember, learn_person = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    # The owner, through learn_turn, source "room turn".
    result = remember("I start my new job on Monday", None, True)
    assert result["stored"] is not None
    assert result["stored"]["source"] == "room turn"
    # A named guest, filed under their name.
    learn_person("Violet", "named other")
    result = remember("I start my new job on Monday", "Violet", False)
    assert result["stored"] is not None
    assert result["stored"].get("person") == "Violet"
    # A guest with no known name: still remembered, as a guest
    # turn — "a guest" with the day and the time they said it,
    # never a guessed name, never a people-book entry.
    before = len(fm.live_rows(store))
    result = remember("I start my new job on Monday", None, False)
    assert result["stored"] is not None
    row = result["stored"]
    assert row.get("person") == "a guest"
    assert row.get("source") == "room turn"
    assert row.get("heard_at", "").startswith(fm.today() + " ")
    assert len(row["heard_at"]) == len("2026-11-13 14:36")
    assert len(fm.live_rows(store)) == before + 1
    assert fm.lookup_person(people, "a guest") is None
    # An owner introduction files the person, like chat.
    remember("This is Violet, my girlfriend", None, True)
    assert fm.lookup_person(people, "Violet") is not None


def test_room_memory_hook_stores_session_labels_as_a_guest(tmp_path):
    # The hook treats a session label as no name at all: the turn
    # is stored as a guest turn, never under the label, never in
    # the people book. learn_person still refuses labels outright.
    # A real told name still files through both.
    store = fm.empty_store()
    people = fm.empty_people()
    remember, learn_person = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    for label in ("Guest Voice 1", "Voice A", "Face 2"):
        result = remember(
            "I like growing tomatoes in my test garden", label, False)
        assert result["stored"] is not None, label
        row = result["stored"]
        assert row.get("person") == "a guest", label
        assert row.get("heard_at"), label
        assert label not in row["text"], label
        assert learn_person(label, "named other") is None, label
    assert all(r.get("person") == "a guest"
               for r in fm.live_rows(store))
    assert people.get("people", {}) == {}
    result = remember(
        "I like growing tomatoes in my test garden", "Violet", False)
    assert result["stored"] is not None
    assert result["stored"].get("person") == "Violet"
    assert fm.lookup_person(people, "Violet") is not None


def test_room_memory_hook_guest_self_introduction_files_the_name(tmp_path):
    # Through the hook, an unnamed speaker saying "I'm Violet"
    # files the name and stores nothing — never "a guest is
    # Violet" as a row.
    store = fm.empty_store()
    people = fm.empty_people()
    remember, _learn = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    result = remember("I'm Violet", None, False)
    assert result["stored"] is None
    assert result["reason"].startswith("self-introduction")
    assert fm.lookup_person(people, "Violet") is not None
    assert fm.live_rows(store) == []


def test_room_memory_hook_guest_heard_at_defaults_to_now(tmp_path):
    # No heard_at passed: the hook stamps the moment the turn
    # was heard — today, HH:MM.
    store = fm.empty_store()
    people = fm.empty_people()
    remember, _learn = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    result = remember("I start my new job on Monday", None, False)
    assert result["stored"] is not None
    heard_at = result["stored"].get("heard_at", "")
    assert heard_at.startswith(fm.today() + " ")
    assert len(heard_at) == len("2026-11-13 14:36")
    assert heard_at[13] == ":"


def test_room_history_row_keeps_the_whole_room_history(tmp_path):
    path = tmp_path / "chat.jsonl"
    assert almod.room_history_row("Violet", "I start on Monday", str(path))
    assert almod.room_history_row("guest", "pass the salt", str(path))
    rows = [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines()]
    assert [r["speaker"] for r in rows] == ["Violet", "guest"]
    assert rows[0]["text"] == "I start on Monday"
    assert all(r["date"] for r in rows)


# --- the loop, end to end with fakes -------------------------------
# NOTE (V37, Nov 20): these loop tests ask for a joke, not the
# time. The calendar time door answers "what time is it?" with the
# real clock, and the voice doors run the same door chain typed
# chat calls — so a stubbed brain reply is only reached on a
# question no door claims. Before the _base fix the chain never
# ran at all (every turn raised UnboundLocalError), which is why
# the time question used to reach the stub.

def test_loop_answers_a_turn_meant_for_wren(tmp_path):
    session = _FakeSession([_report(addressee="for Wren")])
    history = []
    spoken = []
    prompts = []
    loop = _make_loop(
        session, lambda: (_streams(), [0.05] * 4000, ""),
        ["Wren, tell me a joke"],
        replies=["Why did the chicken cross the road?"],
        spoken=spoken, prompts=prompts, history=history,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=1)
    _wait_spoken(loop)
    assert summary["turns_answered"] == 1
    assert summary["turns_logged"] == 1
    assert spoken == ["Why did the chicken cross the road?"]
    assert history[0][0] == "guest"  # no name known yet
    assert history[1] == ("helper",
                          "Why did the chicken cross the road?")
    assert "Guest Voice" not in prompts[0]
    assert "someone in the room whose name isn't known yet" in prompts[0]


def test_loop_marks_every_handled_turn_for_the_review(tmp_path):
    # Every turn the loop handles is marked handled at the same
    # time it is kept as history — the person turn and Wren's
    # own reply alike — so the end-of-day review never re-reads
    # them. The mark carries the same date/speaker/text the
    # review hashes, so a mark made from them lands in the
    # review's processed set.
    from tools import dayreview
    session = _FakeSession([_report(addressee="for Wren")])
    history = []
    marks = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["Wren, tell me a joke"],
        replies=["Why did the chicken cross the road?"],
        history=history, marks=marks,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=1)
    _wait_spoken(loop)
    assert summary["turns_logged"] == 1
    assert marks == [("guest", "Wren, tell me a joke"),
                     ("helper", "Why did the chicken cross the road?")]
    processed_path = tmp_path / "processed-turns.json"
    for speaker, text in marks:
        dayreview.mark_processed(
            {"date": dayreview.today(), "speaker": speaker,
             "text": text}, path=processed_path)
    assert dayreview.turn_hash(
        {"date": dayreview.today(), "speaker": "guest",
         "text": "Wren, tell me a joke"}) in \
        dayreview.load_processed(path=processed_path)


def test_default_mark_processed_marks_the_turn(monkeypatch):
    # The production default mark: the same date/speaker/text
    # the review hashes, into the review's processed set.
    # monkeypatched so the test never touches the real file.
    from tools import dayreview
    seen = []
    monkeypatch.setattr(
        dayreview, "mark_processed",
        lambda turn, path=None: seen.append((turn, path)))
    almod._default_mark_processed("owner", "Hello.")
    assert seen == [({"date": dayreview.today(), "speaker": "owner",
                      "text": "Hello."}, None)]


def _review_inputs(tmp_path, store, people, log, history, marks):
    """Write the loop's history + marks out in the chat log's
    shape, and the stores to temp paths, for a review_day run.
    Returns the kwargs for review_day (plus the store path)."""
    from tools import dayreview
    root = tmp_path
    chat_path = root / "chat.jsonl"
    chat_path.write_text("".join(
        json.dumps({"date": dayreview.today(), "speaker": s,
                    "text": t}) + "\n" for s, t in history),
        encoding="utf-8")
    processed_path = root / "processed-turns.json"
    for speaker, text in marks:
        dayreview.mark_processed(
            {"date": dayreview.today(), "speaker": speaker,
             "text": text}, path=processed_path)
    store_path = root / "memories.json"
    fm.save_memories(store, store_path)
    corr_path = root / "corrections.json"
    fm.save_corrections(log, corr_path)
    people_path = root / "people.json"
    fm.save_people(people, people_path)
    mem_path = root / "memory.json"
    mem_path.write_text(json.dumps({"open_loops": []}), encoding="utf-8")
    cur_path = root / "curiosities.json"
    cur_path.write_text(json.dumps({"curiosities": []}), encoding="utf-8")
    return {
        "day": dayreview.today(), "chat_path": chat_path,
        "reviews_dir": root, "processed_path": processed_path,
        "store_path": store_path, "corrections_path": corr_path,
        "people_path": people_path, "curiosities_path": cur_path,
        "memory_path": mem_path,
        "interests_path": root / "interests.json",
        "activity_path": root / "activity.json",
    }, store_path


def _patch_profile_to_tmp(monkeypatch, tmp_path):
    """Keep the review off the real profile file: the review
    loads and saves the learned-importance profile with no path,
    so point both at a temp file for the test. Calls with an
    explicit path still go to the real functions."""
    prof_path = tmp_path / "profile.json"
    orig_load = fm.load_profile
    orig_save = fm.save_profile

    def _load(path=None):
        if path is not None:
            return orig_load(path)
        if prof_path.exists():
            return json.loads(prof_path.read_text(encoding="utf-8"))
        return fm.empty_profile()

    def _save(profile, path=None):
        if path is not None:
            return orig_save(profile, path)
        prof_path.write_text(json.dumps(profile), encoding="utf-8")

    monkeypatch.setattr(fm, "load_profile", _load)
    monkeypatch.setattr(fm, "save_profile", _save)


def test_loop_handled_turn_is_skipped_by_the_review(
        tmp_path, monkeypatch):
    # The whole chain: the loop handles an owner room turn
    # (files it through the room hook), the review re-reads the
    # day's chat log — and the turn is skipped, never learned
    # twice. Temp stores only; the real self/ is never touched.
    from tools import dayreview
    _patch_profile_to_tmp(monkeypatch, tmp_path)
    store = fm.empty_store()
    people = fm.empty_people()
    log = fm.empty_corrections()
    remember, _learn = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    history = []
    marks = []
    session = _FakeSession([_report(is_owner=True, addressee="for Wren")])
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["My bicycle has a red frame and a wicker basket."],
        replies=["Nice bike."], remember_fn=remember,
        history=history, marks=marks,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=1)
    _wait_spoken(loop)
    assert summary["facts_stored"] == 1
    kwargs, store_path = _review_inputs(
        tmp_path, store, people, log, history, marks)
    rep = dayreview.review_day(**kwargs)
    assert rep["turns_seen"] == 2
    assert rep["owner_turns_seen"] == 1
    assert rep["turns_skipped_already_processed"] == 1
    assert rep["turns_processed"] == 0
    assert rep["stored"] == 0
    store2 = fm.load_memories(store_path)
    assert len([r for r in store2["rows"]
                if r["status"] == "live"
                and "bicycle" in r["text"]]) == 1


def test_loop_handled_restatement_does_not_reopen_a_forgotten_topic(
        tmp_path, monkeypatch):
    # A forgotten topic, asked back about today, restated by the
    # owner in the room: the loop marks the turn, so the review
    # never re-answers the ask-back from it — the topic stays
    # forgotten. Temp stores only.
    from tools import dayreview
    _patch_profile_to_tmp(monkeypatch, tmp_path)
    today = dayreview.today()
    store = fm.empty_store()
    people = fm.empty_people()
    log = fm.empty_corrections()
    fact = "My vintage radios live in the shed behind the house."
    assert fm.learn_turn(store, fact, speaker="owner",
                         date=today).get("stored") is not None
    fm.correct(store, "forget vintage radios", speaker="owner",
               date=today)
    relearned = fm.learn_turn(store, fact, speaker="owner", date=today)
    assert relearned.get("stored") is None and relearned.get("ask_back")
    pending = fm._pending_forget_ask(store)
    assert pending is not None and pending[0].get("asked_back_at") == today
    remember, _learn = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    history = []
    marks = []
    session = _FakeSession([_report(is_owner=True, addressee="for Wren")])
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["I fixed my vintage radios again today"],
        replies=["Heard you."], remember_fn=remember,
        history=history, marks=marks,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=1)
    _wait_spoken(loop)
    assert summary["facts_stored"] == 0  # hidden topic: held back
    kwargs, store_path = _review_inputs(
        tmp_path, store, people, log, history, marks)
    rep = dayreview.review_day(**kwargs)
    assert rep["corrections_applied"] == 0
    assert rep["correction_replies"] == []
    store2 = fm.load_memories(store_path)
    pending = fm._pending_forget_ask(store2)
    assert pending is not None
    assert pending[0].get("asked_back_at") == today


def test_loop_stays_silent_on_an_uncertain_turn_in_a_quiet_room(tmp_path):
    session = _FakeSession([_report(addressee="uncertain")])
    history = []
    spoken = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["I wonder what to make for dinner"], spoken=spoken,
        history=history,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=1)
    assert summary["turns_answered"] == 0
    assert spoken == []
    # Still kept as history — the whole room history is kept,
    # even when Wren stays silent.
    assert summary["turns_logged"] == 1
    assert history == [("guest", "I wonder what to make for dinner")]


def test_loop_keeps_a_live_conversation_going(tmp_path):
    session = _FakeSession([
        _report(addressee="for Wren"),
        _report(addressee="uncertain", is_owner=True)])
    history = []
    spoken = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["Wren, tell me a joke", "Wren, tell me another joke"],
        replies=["Why did the chicken cross the road?",
                 "To get to the other side."],
        spoken=spoken, history=history,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=2)
    _wait_spoken(loop)
    assert summary["turns_answered"] == 2
    assert spoken == ["Why did the chicken cross the road?",
                      "To get to the other side."]


def test_loop_never_answers_or_logs_tv_sound(tmp_path):
    session = _FakeSession([
        _report(addressee="not for Wren", direction="tv")])
    history = []
    spoken = []
    loop = _make_loop(
        session, lambda: (_streams(), [0.05] * 4000, ""),
        ["and now the news"], spoken=spoken, history=history,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=1)
    assert summary["tv_skipped"] == 1
    assert summary["turns_answered"] == 0
    assert history == []
    assert spoken == []


def test_loop_skips_its_own_echo(tmp_path):
    session = _FakeSession([
        _report(addressee="for Wren"),
        _report(addressee="for Wren")])
    history = []
    spoken = []
    calls = {"n": 0}

    def _hear():
        # Production timing: the echo arrives after Wren spoke
        # (the mic hears Wren's voice while Wren is speaking),
        # so the second turn is only heard once the first
        # reply has landed — otherwise the test races the
        # think worker and the echo has nothing to match yet.
        calls["n"] += 1
        if calls["n"] == 2:
            import time
            deadline = time.time() + 5
            while not spoken and time.time() < deadline:
                time.sleep(0.05)
        return (_streams(), None, "")

    loop = _make_loop(
        session, _hear,
        ["What do you think of blueberry bread?",
         "I love blueberry bread"],
        replies=["I love blueberry bread."],
        spoken=spoken, history=history,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=2)
    _wait_spoken(loop)
    assert summary["turns_answered"] == 1
    assert summary["echoes_skipped"] == 1
    assert all(text != "I love blueberry bread"
               for _speaker, text in history)


def test_loop_binds_the_owner_by_name_and_files_their_turn(tmp_path):
    store = fm.empty_store()
    people = fm.empty_people()
    # save_fn is a no-op here on purpose: the hook's default
    # save writes the real self/ files, and a test must never
    # touch them.
    remember, learn_person = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    session = _FakeSession([
        _report(is_owner=False),
        _report(is_owner=True, addressee="for Wren")])
    history = []
    spoken = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["it's me", "I start my new job on Monday"],
        replies=["Heard you."],
        spoken=spoken, history=history, remember_fn=remember,
        learn_person_fn=learn_person,
        owner_rec=OwnerRecognition(talker=TalkerTracker()),
        owner_names=["Bunny"],
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=2)
    _wait_spoken(loop)
    # The voice is marked as the owner's for the session.
    assert "Guest Voice 1" in session.marked_owner
    # The binding turn itself is history, not a filed fact.
    assert history[0] == ("owner", "it's me")
    assert history[1][0] == "helper"  # the confirmation
    assert summary["facts_stored"] == 1
    rows = fm.live_rows(store)
    assert len(rows) == 1
    assert rows[0]["text"] == "I start my new job on Monday"
    assert rows[0]["source"] == "room turn"
    assert spoken[-1] == "Heard you."


def test_loop_learns_a_guest_by_name_and_files_under_it(tmp_path):
    store = fm.empty_store()
    people = fm.empty_people()
    # save_fn is a no-op here on purpose: the hook's default
    # save writes the real self/ files, and a test must never
    # touch them.
    remember, learn_person = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    session = _FakeSession([
        _report(label="Guest Voice 2", addressee="uncertain"),
        _report(label="Guest Voice 2", addressee="for Wren")])
    history = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["i'm violet", "I start my new job on Monday"],
        replies=["Heard you."],
        history=history, remember_fn=remember,
        learn_person_fn=learn_person,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=2)
    # The self-introduction filed the person and bound the voice.
    assert fm.lookup_person(people, "Violet") is not None
    assert loop.name_for_label("Guest Voice 2") == "Violet"
    # The second turn is filed under her name, and the history
    # names her too — never a session label.
    rows = fm.live_rows(store)
    assert len(rows) == 1
    assert rows[0].get("person") == "Violet"
    assert history[0] == ("Violet", "i'm violet")
    assert history[1] == ("Violet", "I start my new job on Monday")
    assert "Guest Voice" not in repr(history)


def test_loop_talking_as_names_the_talker_for_later_turns(tmp_path):
    store = fm.empty_store()
    people = fm.empty_people()
    # save_fn is a no-op here on purpose: the hook's default
    # save writes the real self/ files, and a test must never
    # touch them.
    remember, learn_person = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    session = _FakeSession([
        _report(label="Guest Voice 2", addressee="uncertain"),
        _report(label="Guest Voice 2", addressee="for Wren")])
    history = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["talking as Violet", "I start my new job on Monday"],
        replies=["Heard you."],
        history=history, remember_fn=remember,
        learn_person_fn=learn_person,
        owner_rec=OwnerRecognition(talker=TalkerTracker()),
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=2)
    assert loop.name_for_label("Guest Voice 2") == "Violet"
    assert fm.lookup_person(people, "Violet") is not None
    # Trust (Nov 15): the talker change proposed Violet — and
    # the proposal went to the tmp tree, never the live list.
    from tools import trust as trustmod
    assert trustmod.pending_proposals(tmp_path) == ["Violet"]
    assert trustmod.list_trusted(tmp_path) == []
    rows = fm.live_rows(store)
    assert len(rows) == 1
    assert rows[0].get("person") == "Violet"
    assert history[-2][0] == "Violet"


def test_loop_stops_by_voice_when_the_owner_says_so(tmp_path):
    session = _FakeSession([
        _report(is_owner=True, addressee="for Wren")])
    history = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["stop listening"], history=history,
        owner_rec=OwnerRecognition(talker=TalkerTracker()),
        owner_names=["Bunny"],
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=5)
    assert summary["stopped_reason"] == "stopped by voice"
    assert summary["turns_heard"] == 1


def test_loop_stops_when_master_turns_off(tmp_path):
    path = _switches_file(tmp_path)
    calls = {"n": 0}

    def hear_fn():
        calls["n"] += 1
        if calls["n"] == 1:
            # Flipped during the first turn, so the gate check at
            # the top of the second turn sees it and stops.
            Path(path).write_text(json.dumps(
                {"master": False, "voice": True}),
                encoding="utf-8")
        return _streams(), None, ""

    session = _FakeSession([
        _report(addressee="for Wren"),
        _report(addressee="for Wren")])
    loop = _make_loop(
        session, hear_fn, ["Wren, hello", "Wren, hello again"],
        replies=["Hello."], switches_path=path)
    summary = loop.run(max_turns=5)
    assert "Master" in summary["stopped_reason"]
    assert summary["turns_heard"] == 1


def test_loop_speaks_on_its_own_from_a_due_open_loop(tmp_path):
    looped = [{"question": "How did the fence quote go?", "id": 7}]
    session = _FakeSession([])
    spoken = []
    history = []
    loop = _make_loop(
        session, lambda: ([], None, ""),
        [], spoken=spoken, history=history,
        open_loops_fn=lambda: looped,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=7)
    _wait_spoken(loop)
    assert summary["natters"] == 1
    assert spoken == ["How did the fence quote go?"]
    assert history == [("helper", "How did the fence quote go?")]


def test_loop_does_not_natter_without_a_due_open_loop(tmp_path):
    session = _FakeSession([])
    spoken = []
    loop = _make_loop(
        session, lambda: ([], None, ""),
        [], spoken=spoken,
        open_loops_fn=lambda: [],
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=5)
    assert summary["natters"] == 0
    assert spoken == []


def test_loop_grades_interruption_while_speaking(tmp_path):
    session = _FakeSession([])
    summary = {"stopped_reason": "", "turns_heard": 0, "turns_logged": 0,
               "turns_answered": 0, "facts_stored": 0,
               "echoes_skipped": 0, "tv_skipped": 0, "natters": 0}
    stop_calls = []
    spoken = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        [], spoken=spoken, stop_calls=stop_calls,
        switches_path=_switches_file(tmp_path))
    # Wren is mid-sentence: a low turn waits, a high turn stops.
    loop._speaking = True
    loop._handle_turn(
        _report(addressee="for Wren"), _streams(), None, summary)
    assert stop_calls == []
    assert spoken == []
    loop._speaking = True
    loop._transcribe_fn = lambda samples: (
        "Wren, tell me a joke", "")
    loop._handle_turn(
        _report(addressee="for Wren"), _streams(), None, summary)
    _wait_spoken(loop)
    assert stop_calls == ["stop"]
    assert len(spoken) == 1


def test_loop_hears_while_brain_thinks(tmp_path):
    # V40.10 (the deaf-while-thinking fix): the hear thread
    # keeps hearing while the brain thinks. The brain takes 2
    # seconds on the first turn; the second turn is heard
    # during those 2 seconds, not after.
    import threading
    import time
    session = _FakeSession([
        _report(addressee="for Wren", is_owner=True),
        _report(addressee="for Wren", is_owner=True)])
    heard_at = []
    reply_started = []
    reply_finished = []

    def _hear():
        heard_at.append(time.monotonic())
        return (_streams(), None, "")

    def _reply(prompt):
        reply_started.append(time.monotonic())
        time.sleep(2.0)
        reply_finished.append(time.monotonic())
        return "Heard you."

    spoken = []
    loop = almod.AlwaysListeningLoop(
        session, _hear,
        transcribe_fn=lambda samples: (
            "Wren, tell me a joke", ""),
        reply_fn=_reply,
        speak_fn=lambda text: spoken.append(text),
        stop_speak_fn=lambda: None,
        history_fn=lambda speaker, text: None,
        mark_processed_fn=lambda speaker, text: None,
        open_loops_fn=lambda: [],
        switches_path=_switches_file(tmp_path),
        trust_base=tmp_path)
    summary = loop.run(max_turns=2)
    _wait_spoken(loop)
    assert summary["turns_heard"] == 2
    assert summary["turns_answered"] == 2
    assert len(spoken) == 2
    # The second turn was heard before the first reply
    # finished: the loop did not go deaf while thinking.
    assert len(heard_at) == 2
    assert heard_at[1] < reply_finished[0]


def test_loop_streams_reply_via_reply_stream_fn(tmp_path):
    # V40.10: with a reply_stream_fn and a stream decision, the
    # sentences reach the speaker as they arrive, in order,
    # and the merged text is the logged reply.
    session = _FakeSession([_report(addressee="for Wren",
                                    is_owner=True)])
    spoken = []
    history = []

    def _stream(prompt, on_sentence, job_id):
        on_sentence("Hello world.", job_id)
        on_sentence("How are you today?", job_id)
        return {"ok": True,
                "text": "Hello world. How are you today?",
                "streamed": True}

    loop = almod.AlwaysListeningLoop(
        session, lambda: (_streams(), None, ""),
        transcribe_fn=lambda samples: ("Wren, say hello.", ""),
        reply_fn=lambda prompt: "unused",
        reply_stream_fn=_stream,
        speak_fn=lambda text: spoken.append(text),
        stop_speak_fn=lambda: None,
        history_fn=lambda speaker, text: history.append(
            (speaker, text)),
        mark_processed_fn=lambda speaker, text: None,
        open_loops_fn=lambda: [],
        switches_path=_switches_file(tmp_path),
        trust_base=tmp_path)
    summary = loop.run(max_turns=1)
    _wait_spoken(loop)
    assert summary["turns_answered"] == 1
    assert spoken == ["Hello world.", "How are you today?"]
    assert ("helper", "Hello world. How are you today?") in history


def test_loop_reply_complete_hook_fires_once_per_reply(tmp_path):
    # V40.10: on_reply_complete fires exactly once per reply —
    # streamed or whole — with the merged text, the stream flag,
    # and the interruption flag. The action ledger is wired to
    # this hook (one record per reply), so a double fire would
    # double-record.
    session = _FakeSession([_report(addressee="for Wren",
                                    is_owner=True),
                            _report(addressee="for Wren",
                                    is_owner=True)])
    spoken = []
    records = []

    def _stream(prompt, on_sentence, job_id):
        on_sentence("Hello world.", job_id)
        on_sentence("How are you today?", job_id)
        return {"ok": True,
                "text": "Hello world. How are you today?",
                "streamed": True}

    loop = almod.AlwaysListeningLoop(
        session, lambda: (_streams(), None, ""),
        transcribe_fn=lambda samples: ("Wren, say hello.", ""),
        reply_fn=lambda prompt: "The whole reply.",
        reply_stream_fn=_stream,
        on_reply_complete=lambda info: records.append(info),
        speak_fn=lambda text: spoken.append(text),
        stop_speak_fn=lambda: None,
        history_fn=lambda speaker, text: None,
        mark_processed_fn=lambda speaker, text: None,
        open_loops_fn=lambda: [],
        switches_path=_switches_file(tmp_path, stream_replies="on"),
        trust_base=tmp_path)
    summary = loop.run(max_turns=2)
    _wait_spoken(loop)
    assert summary["turns_answered"] == 2
    # One record per reply, no more: the first turn streamed,
    # the second turn (the same short text, heard again) also
    # streamed — both recorded once each.
    assert len(records) == 2
    assert records[0]["text"] == "Hello world. How are you today?"
    assert records[0]["streamed"] is True
    assert records[0]["interrupted"] is False
    assert records[1]["streamed"] is True


def test_loop_slow_brain_says_give_me_a_sec_once(tmp_path, monkeypatch):
    # V40.10, human-like idea 7: when the brain is slow and
    # no sentence has arrived, Wren says "give me a sec, I'm
    # thinking" ONCE, in plain words — a person says "hold
    # on, let me think" instead of going silent. The
    # acknowledgment is a system line, not a brain reply: it
    # never enters the reply text or the record. A fast brain
    # says nothing extra.
    import time
    monkeypatch.setattr(almod, "ACK_SECONDS", 0.2)
    session = _FakeSession([_report(addressee="for Wren",
                                    is_owner=True)])
    spoken = []
    history = []

    def _slow_stream(prompt, on_sentence, job_id):
        time.sleep(0.6)
        on_sentence("Hello world.", job_id)
        return {"ok": True, "text": "Hello world.",
                "streamed": True}

    loop = almod.AlwaysListeningLoop(
        session, lambda: (_streams(), None, ""),
        transcribe_fn=lambda samples: ("Wren, say hello.", ""),
        reply_fn=lambda prompt: "unused",
        reply_stream_fn=_slow_stream,
        speak_fn=lambda text: spoken.append(text),
        stop_speak_fn=lambda: None,
        history_fn=lambda speaker, text: history.append(
            (speaker, text)),
        mark_processed_fn=lambda speaker, text: None,
        open_loops_fn=lambda: [],
        switches_path=_switches_file(tmp_path, stream_replies="on"),
        trust_base=tmp_path)
    summary = loop.run(max_turns=1)
    _wait_spoken(loop)
    assert summary["turns_answered"] == 1
    # The acknowledgment comes first, once, then the real
    # sentence — and the record holds only the real reply.
    assert spoken[0] == almod.ACK_LINE
    assert spoken[1] == "Hello world."
    assert spoken.count(almod.ACK_LINE) == 1
    assert ("helper", "Hello world.") in history


def test_loop_fast_brain_never_says_give_me_a_sec(tmp_path, monkeypatch):
    monkeypatch.setattr(almod, "ACK_SECONDS", 0.2)
    session = _FakeSession([_report(addressee="for Wren",
                                    is_owner=True)])
    spoken = []

    def _fast_stream(prompt, on_sentence, job_id):
        on_sentence("Hello world.", job_id)
        return {"ok": True, "text": "Hello world.",
                "streamed": True}

    loop = almod.AlwaysListeningLoop(
        session, lambda: (_streams(), None, ""),
        transcribe_fn=lambda samples: ("Wren, say hello.", ""),
        reply_fn=lambda prompt: "unused",
        reply_stream_fn=_fast_stream,
        speak_fn=lambda text: spoken.append(text),
        stop_speak_fn=lambda: None,
        history_fn=lambda speaker, text: None,
        mark_processed_fn=lambda speaker, text: None,
        open_loops_fn=lambda: [],
        switches_path=_switches_file(tmp_path, stream_replies="on"),
        trust_base=tmp_path)
    loop.run(max_turns=1)
    _wait_spoken(loop)
    assert spoken == ["Hello world."]
    assert almod.ACK_LINE not in spoken


def test_loop_now_interruption_cancels_think_job(tmp_path):
    # V40.10: a "now" interruption cancels the reply in
    # progress — a slow brain's answer, when it finally lands,
    # is never spoken. The interrupting reply is spoken instead.
    import threading
    import time
    session = _FakeSession([
        _report(addressee="for Wren", is_owner=True),
        _report(addressee="for Wren", is_owner=True)])
    release = threading.Event()
    spoken = []

    def _reply(prompt):
        if "first" in prompt:
            release.wait(timeout=10)
            return "The first slow answer."
        return "The interrupting answer."

    loop = almod.AlwaysListeningLoop(
        session, lambda: (_streams(), None, ""),
        transcribe_fn=lambda samples: (
            "Wren, first question?", ""),
        reply_fn=_reply,
        speak_fn=lambda text: spoken.append(text),
        stop_speak_fn=lambda: None,
        history_fn=lambda speaker, text: None,
        mark_processed_fn=lambda speaker, text: None,
        open_loops_fn=lambda: [],
        switches_path=_switches_file(tmp_path),
        trust_base=tmp_path)
    # The first turn's brain call blocks; the loop is thinking.
    # Drive the first turn through _handle_turn directly, then
    # interrupt it with a "now" turn while it is still thinking.
    summary = {"stopped_reason": "", "turns_heard": 0,
               "turns_logged": 0, "turns_answered": 0,
               "facts_stored": 0, "echoes_skipped": 0,
               "tv_skipped": 0, "natters": 0}
    loop._handle_turn(_report(addressee="for Wren", is_owner=True),
                      _streams(), None, summary)
    deadline = time.time() + 5
    while not loop._think_busy and time.time() < deadline:
        time.sleep(0.05)
    assert loop._think_busy
    # Wren is speaking (the grade needs it): a critical turn.
    # "No, wait, that is wrong" is a correction while speaking
    # (critical) and trips no voice door — "stop that" would
    # have been answered by the stop door instead.
    loop._speaking = True
    loop._transcribe_fn = lambda samples: (
        "No, wait, that is wrong", "")
    loop._handle_turn(_report(addressee="for Wren", is_owner=True),
                      _streams(), None, summary)
    release.set()
    loop._wait_idle(timeout=10)
    assert "The first slow answer." not in spoken
    assert "The interrupting answer." in spoken


def test_echo_window_is_per_sentence(tmp_path):
    # V40.10: the echo check is per sentence against the echo
    # window, not the whole reply. A turn quoting an EARLY
    # sentence of a long reply, after the window moved on, is
    # answered — it is the owner quoting Wren back, not echo.
    # A turn matching the sentence just spoken IS skipped.
    session = _FakeSession([])
    spoken = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        [], spoken=spoken,
        switches_path=_switches_file(tmp_path))
    # Wren spoke a long reply, sentence by sentence; the window
    # now holds only the recent sentences.
    for sentence in ("The sky is blue today.",
                     "The meeting is at three o'clock.",
                     "The roof is metal and the walls are wood.",
                     "The garden grows tomatoes in summer.",
                     "The river runs past the old mill.",
                     "The train leaves at half past six.",
                     "The book on the shelf is about sailing.",
                     "The cat sleeps on the warm windowsill.",
                     "The rain stopped just after midnight."):
        loop._note_spoken(sentence)
    summary = {"stopped_reason": "", "turns_heard": 0,
               "turns_logged": 0, "turns_answered": 0,
               "facts_stored": 0, "echoes_skipped": 0,
               "tv_skipped": 0, "natters": 0}
    # Quoting the FIRST sentence (long out of the window) is a
    # turn to answer, not echo.
    loop._transcribe_fn = lambda samples: (
        "The sky is blue today.", "")
    loop._handle_turn(_report(addressee="for Wren", is_owner=True),
                      _streams(), None, summary)
    assert summary["echoes_skipped"] == 0
    # Quoting the sentence just spoken IS echo.
    loop._transcribe_fn = lambda samples: (
        "The rain stopped just after midnight.", "")
    loop._handle_turn(_report(addressee="for Wren", is_owner=True),
                      _streams(), None, summary)
    assert summary["echoes_skipped"] == 1


def test_loop_both_at_once_mic_and_loopback(tmp_path):
    session = _FakeSession([_report(addressee="for Wren")])
    spoken = []
    prompts = []
    loop = _make_loop(
        session, lambda: (_streams(), [0.05] * 4000, ""),
        ["Wren, tell me a joke"],
        replies=["Why did the chicken cross the road?"],
        spoken=spoken, prompts=prompts,
        switches_path=_switches_file(tmp_path))
    summary = loop.run(max_turns=1)
    _wait_spoken(loop)
    assert summary["turns_answered"] == 1
    # The loopback reference reached the hearing session.
    assert session.refs_seen == [True]


def test_loop_headphones_case_notes_it_in_the_prompt(tmp_path):
    session = _FakeSession([_report(addressee="for Wren")])
    prompts = []
    loop = _make_loop(
        session, lambda: (_streams(), [0.05] * 4000, ""),
        ["Wren, tell me a joke"],
        replies=["Why did the chicken cross the road?"],
        prompts=prompts, headphones=True,
        switches_path=_switches_file(tmp_path))
    loop.run(max_turns=1)
    assert "Headphones are on" in prompts[0]
    assert "The PC is playing sound as well" in prompts[0]


def test_cleaned_cancels_the_pc_sound_out_of_the_mic():
    ref = [0.3 * math.sin(2 * math.pi * 440 * i / 16000)
           for i in range(4000)]
    mic = [0.2 * math.sin(2 * math.pi * 300 * i / 16000)
           + 0.3 * ref[i] for i in range(4000)]
    loop = almod.AlwaysListeningLoop(
        _FakeSession([]), lambda: ([], None, ""))
    cleaned = loop._cleaned(mic, ref)
    assert cleaned, "the canceller gated everything away"
    rms = lambda xs: math.sqrt(sum(x * x for x in xs) / len(xs))
    assert rms(cleaned) < rms(mic)


def test_detect_headphones_reads_the_output_device_name():
    class _FakeSD:
        def __init__(self, name):
            self._name = name
            self.default = type("D", (), {"device": (0, 1)})()

        def query_devices(self):
            return [{"name": "Mic"}, {"name": self._name}]

    assert almod.detect_headphones(_FakeSD("Headphones (USB)")) is True
    assert almod.detect_headphones(_FakeSD("Headset")) is True
    assert almod.detect_headphones(_FakeSD("Speakers (Realtek)")) is False
    assert almod.detect_headphones(_FakeSD("Default Output")) is None
    assert almod.detect_headphones(object()) is None


def test_floats_to_pcm16_clamps_and_roundtrips():
    pcm = almod.floats_to_pcm16([0.0, 0.5, -0.5, 2.0, -2.0])
    values = struct.unpack("<%dh" % (len(pcm) // 2), pcm)
    assert values[0] == 0
    assert values[1] == 16383
    assert values[2] == -16383
    assert values[3] == 32767
    assert values[4] == -32767


def test_build_reply_prompt_never_names_a_session_label():
    prompt = almod.build_reply_prompt(
        "someone in the room whose name isn't known yet",
        "hello", "uncertain")
    assert "Guest Voice" not in prompt
    assert "never guess one" in prompt
    short = almod.build_reply_prompt(
        "the owner", "no, wait", "for Wren",
        {"reply_style": "short"})
    assert "one short sentence" in short


# --- the live capture, with fakes -----------------------------------

class _FakeMicStream:
    def __init__(self, **kwargs):
        self.device = kwargs.get("device")

    def start(self):
        pass

    def read(self, nframes):
        return [1000] * nframes, False

    def stop(self):
        pass

    def close(self):
        pass


class _FakeSDModule:
    def __init__(self, devices):
        self._devices = devices
        self.default = type("D", (), {"device": (0, 1)})()

    def query_devices(self):
        return self._devices

    def InputStream(self, **kwargs):
        return _FakeMicStream(**kwargs)


class _FakeLoopback:
    rate = 48000
    channels = 2

    def read_block(self):
        return struct.pack("<%df" % 4000, *([0.0] * 4000))

    def close(self):
        pass


def test_live_capture_opens_mics_and_loopback_together(tmp_path):
    devices = [{"index": 0, "name": "Fake Mic",
                "max_input_channels": 1,
                "default_samplerate": 16000}]
    capture = almod.LiveCapture(
        sd_module=_FakeSDModule(devices),
        ref_check=lambda: (True, "Fake Speakers"),
        turn_seconds=0.25, _loopback_cls=_FakeLoopback)
    ok, reason = capture.open()
    assert ok, reason
    assert len(capture.microphones) == 1
    streams, ref, reason = capture.read_turn()
    assert reason == ""
    assert len(streams) == 1
    assert len(streams[0]) == 4000
    assert ref is not None and len(ref) == 4000
    capture.close()


def test_live_capture_without_a_loopback_still_hears_the_mic(tmp_path):
    devices = [{"index": 0, "name": "Fake Mic",
                "max_input_channels": 1,
                "default_samplerate": 16000}]
    capture = almod.LiveCapture(
        sd_module=_FakeSDModule(devices),
        ref_check=lambda: (False, "no reference"),
        turn_seconds=0.25)
    ok, reason = capture.open()
    assert ok, reason
    streams, ref, reason = capture.read_turn()
    assert reason == ""
    assert len(streams) == 1 and ref is None
    capture.close()


def test_live_capture_with_no_microphones_refuses_plainly():
    capture = almod.LiveCapture(sd_module=_FakeSDModule([]))
    ok, reason = capture.open()
    assert not ok
    assert reason


# --- voice name binding (Nov 28, V40.2 — §11) -----------------------
# The owner answering the room's "Who is that?" out loud:
# the loop runs the turn through the same BindingChatFlow as
# typed chat, speaks the question and the confirmation, and
# files the name. Mouth motion attributes a turn to the face
# whose mouth is moving — exactly one moving mouth, never a
# guess. Scripted only: the tracker, the mouth, and the
# memory hook are fakes; no camera, no microphones.


def _binding_loop_setup(tmp_path, texts, reports=None, mouth_fn=None):
    """A loop whose room just asked about Face 2, with the
    memory hook recording into a fresh store. Returns
    (loop, tracker, flow, store, people, spoken, history)."""
    from tools import people_session as psmod
    store = fm.empty_store()
    people = fm.empty_people()
    remember, learn_person = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50), (200, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    flow.note_asked("Face 2")
    session = _FakeSession(
        list(reports) if reports is not None
        else [_report(addressee="for Wren") for _ in texts])
    spoken = []
    history = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        list(texts), spoken=spoken, history=history,
        remember_fn=remember, learn_person_fn=learn_person,
        name_flow=flow, mouth_fn=mouth_fn,
        switches_path=_switches_file(tmp_path))
    return loop, tracker, flow, store, people, spoken, history


def test_loop_voice_binding_asks_then_confirms(tmp_path):
    loop, _tracker, flow, store, people, spoken, _history = \
        _binding_loop_setup(tmp_path, ["That's Violet", "yes"])
    loop.run(max_turns=2)
    _wait_spoken(loop)
    assert "Is Person 2 Violet" in " ".join(spoken)
    assert "Got it" in " ".join(spoken)
    assert flow.name_for("Face 2") == "Violet"
    assert fm.lookup_person(people, "Violet") is not None
    # A binding turn is never filed as a fact.
    assert fm.live_rows(store) == []


def test_loop_voice_binding_no_means_no(tmp_path):
    loop, _tracker, flow, store, people, spoken, _history = \
        _binding_loop_setup(tmp_path, ["That's Violet", "no"])
    loop.run(max_turns=2)
    _wait_spoken(loop)
    assert "no name linked" in " ".join(spoken)
    assert flow.name_for("Face 2") is None
    assert fm.lookup_person(people, "Violet") is None
    assert fm.live_rows(store) == []


def test_loop_voice_binding_unclear_answer_binds_nothing(tmp_path):
    loop, _tracker, flow, _store, people, spoken, _history = \
        _binding_loop_setup(tmp_path, ["That's Violet", "hmm", "yes"])
    loop.run(max_turns=3)
    _wait_spoken(loop)
    assert flow.name_for("Face 2") is None
    assert fm.lookup_person(people, "Violet") is None
    # The late "yes" was ordinary chat, not a confirmation.
    assert "Got it" not in " ".join(spoken)


def test_loop_voice_binding_refuses_when_face_left(tmp_path):
    loop, tracker, flow, _store, people, spoken, _history = \
        _binding_loop_setup(tmp_path, ["That's Violet", "yes"])
    summary = {"stopped_reason": "", "turns_heard": 0,
               "turns_logged": 0, "turns_answered": 0,
               "facts_stored": 0, "echoes_skipped": 0,
               "tv_skipped": 0, "natters": 0}
    loop._handle_turn(
        _report(addressee="for Wren"), _streams(), None, summary)
    _wait_spoken(loop)
    assert "Is Person 2 Violet" in " ".join(spoken)
    # Face 2 leaves between the question and the answer.
    tracker.update([(50, 10, 50, 50)])
    loop._transcribe_fn = lambda samples: ("yes", "")
    loop._handle_turn(
        _report(addressee="for Wren"), _streams(), None, summary)
    _wait_spoken(loop)
    assert "left the room" in " ".join(spoken)
    assert flow.name_for("Face 2") is None
    assert fm.lookup_person(people, "Violet") is None


def test_loop_voice_binding_pronoun_relation_files_the_note(tmp_path):
    loop, _tracker, flow, _store, people, spoken, _history = \
        _binding_loop_setup(
            tmp_path, ["That's Violet, she's my girlfriend", "yes"])
    loop.run(max_turns=2)
    _wait_spoken(loop)
    assert "Got it" in " ".join(spoken)
    assert flow.name_for("Face 2") == "Violet"
    record = fm.lookup_person(people, "Violet")
    assert record is not None
    assert "met in the room" in record.get("notes", [])
    assert "my girlfriend" in record.get("notes", [])


def test_loop_mouth_moving_attributes_a_bound_face(tmp_path):
    # Face 2 is already bound to Violet; her mouth moves
    # while she speaks, so the turn is filed under her name
    # with no "I'm Violet" needed.
    from tools import people_session as psmod
    store = fm.empty_store()
    people = fm.empty_people()
    remember, learn_person = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50), (200, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    flow.handle("That is Person 2, Violet")
    flow.handle("yes")
    assert flow.name_for("Face 2") == "Violet"
    session = _FakeSession([_report(addressee="for Wren")])
    history = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["I start my new job on Monday"], history=history,
        remember_fn=remember, learn_person_fn=learn_person,
        name_flow=flow, mouth_fn=lambda: ["Face 2"],
        switches_path=_switches_file(tmp_path))
    loop.run(max_turns=1)
    rows = fm.live_rows(store)
    assert len(rows) == 1
    assert rows[0].get("person") == "Violet"
    assert history[0] == ("Violet", "I start my new job on Monday")


def test_loop_mouth_moving_falls_back_when_no_mouth_moves(tmp_path):
    from tools import people_session as psmod
    store = fm.empty_store()
    people = fm.empty_people()
    remember, learn_person = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50), (200, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    flow.handle("That is Person 2, Violet")
    flow.handle("yes")
    session = _FakeSession([_report(addressee="for Wren")])
    history = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["I start my new job on Monday"], history=history,
        remember_fn=remember, learn_person_fn=learn_person,
        name_flow=flow, mouth_fn=lambda: [],
        switches_path=_switches_file(tmp_path))
    loop.run(max_turns=1)
    rows = fm.live_rows(store)
    assert len(rows) == 1
    assert rows[0].get("person") == "a guest"
    assert history[0][0] == "guest"


def test_loop_mouth_moving_never_guesses_when_two_move(tmp_path):
    from tools import people_session as psmod
    store = fm.empty_store()
    people = fm.empty_people()
    remember, learn_person = almod.room_memory_hook(
        store, people, save_fn=lambda: None)
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update([(50, 10, 50, 50), (200, 10, 50, 50)])
    flow = psmod.BindingChatFlow(tracker)
    flow.handle("That is Person 2, Violet")
    flow.handle("yes")
    session = _FakeSession([_report(addressee="for Wren")])
    history = []
    loop = _make_loop(
        session, lambda: (_streams(), None, ""),
        ["I start my new job on Monday"], history=history,
        remember_fn=remember, learn_person_fn=learn_person,
        name_flow=flow, mouth_fn=lambda: ["Face 1", "Face 2"],
        switches_path=_switches_file(tmp_path))
    loop.run(max_turns=1)
    rows = fm.live_rows(store)
    assert len(rows) == 1
    assert rows[0].get("person") == "a guest"
    assert history[0][0] == "guest"
