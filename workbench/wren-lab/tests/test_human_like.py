"""Human-like speech (V40.7 Slice 2): narration only on the
three triggers, no canned lines, no bracketed labels, no
model names or error codes in failure replies, room replies
address by name inside the sentence, unprompted speech gated
by the worth-saying bar and a cooldown, memory bring-up only
when relevant.

These tests pin the ORDERED behaviour, not the old machine
wording: every spoken word comes from the brain; filters,
checkers, pickers and watchers produce facts/context only.
"""

import json
import sys
from pathlib import Path
from unittest import mock

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod
from tools import board as boardmod
from tools import heartbeat as hbmod
from tools import looker as lookmod
from tools import runner as runmod
from tools import say_it as saymod
from tools import steps_engine as eng
from tools import think as thinkmod

ON = {"master": True, "automation": True,
      "browser_control": True, "discord_text": True}
NOW = 1_700_000_000


def _chat_paths(tmp_path):
    d = tmp_path / "wren"
    d.mkdir()
    return {
        "store": str(d / "memories.json"),
        "corrections": str(d / "corrections.json"),
        "people": str(d / "people.json"),
        "profile": str(d / "profile.json"),
        "switches": str(d / "switches.json"),
        "soak_state": str(d / "soak-state.json"),
        "chat_log": str(d / "chat.jsonl"),
        "last_cited": str(d / "last_cited.json"),
        "curiosities": str(d / "curiosities.json"),
        "processed": str(d / "processed.json"),
    }


# --- Narration only on the three triggers ---------------------------
# (1) Wren does not understand something, (2) Wren needs help,
# (3) Wren genuinely wants to talk about it. A change triggers
# thinking, never speaking: change -> think -> maybe speak.


class TestThreeTriggers:
    def test_a_sight_becomes_a_thought_never_speech(self):
        board = boardmod.Board({}, base=None)
        sight = boardmod.sight_candidate(
            {"text": "A cat walked across the desk.",
             "topic": "a cat walked across", "changed": True})
        decision = boardmod.decide(
            board, [sight], switches=dict(ON), now=NOW, hour=12)
        # No "narrate" action exists any more: the sight
        # becomes a thought for the brain, which decides
        # whether to speak, in its own words.
        assert decision["action"] == "think_sight"
        assert decision["action"] != "narrate"
        assert decision.get("reply") is None
        cand = decision.get("candidate") or {}
        assert cand.get("needs_brain") is True

    def test_the_brain_prompt_names_the_three_triggers(self):
        prompt = saymod.phrase_prompt(
            "sight", "A cat walked across the desk.")
        lowered = prompt.lower()
        # The brain is told when to speak — and when to stay
        # silent. The prompt must not be a sentence to read
        # out: it is an instruction to phrase, or say nothing.
        assert "own words" in lowered
        assert "nothing" in lowered or "say nothing" in lowered
        assert "A cat walked across the desk." in prompt
        assert not saymod.has_canned_markers(prompt)

    def test_every_sight_kind_has_a_brain_prompt(self):
        # The fallback kind has no facts to phrase — it is a
        # "say so, or say nothing" prompt on its own.
        for kind in ("sight", "curiosity", "heartbeat",
                     "not_important", "resume", "task_done"):
            prompt = saymod.phrase_prompt(kind, "some facts here")
            assert "own words" in prompt.lower(), kind
            assert "some facts here" in prompt, kind
        prompt = saymod.phrase_prompt("fallback", "")
        assert "own words" in prompt.lower()


class TestLookerBar:
    def test_a_person_would_remark_on_a_living_thing(self):
        assert lookmod.has_something_to_say(
            "a kitchen with a cat on the table") is True
        assert lookmod.has_something_to_say(
            "A red mug appeared on the desk.") is True
        assert lookmod.has_something_to_say(
            "Someone walked into the room.") is True

    def test_a_plain_screen_state_is_not_worth_remarking_on(self):
        assert lookmod.has_something_to_say("The screen changed.") \
            is False
        assert lookmod.has_something_to_say("nothing") is False
        assert lookmod.has_something_to_say("") is False
        assert lookmod.has_something_to_say(
            "The screen shows a web browser with several tabs open."
        ) is False
        assert lookmod.has_something_to_say(
            "The desktop background is blue.") is False


# --- Failure replies: plain human wording ---------------------------


class TestFailureReplies:
    def test_brain_failure_names_no_model_and_no_error(self, tmp_path,
                                                       monkeypatch):
        monkeypatch.setattr(chatmod.brain, "route",
                            lambda task, **kw: {
                                "model": "some-model.gguf"})
        def _boom(task, prompt, **kw):
            raise RuntimeError("CUDA error 999: boom")
        monkeypatch.setattr(chatmod.brain, "generate", _boom)
        result = chatmod.chat_turn("hello there", _chat_paths(tmp_path))
        reply = result["reply"]
        assert "some-model" not in reply
        assert "CUDA" not in reply
        assert "999" not in reply
        assert "boom" not in reply
        assert "Traceback" not in reply
        assert "[" not in reply and "]" not in reply
        assert "something went wrong on my side" in reply

    def test_no_brain_reply_is_plain_and_exact(self, tmp_path,
                                               monkeypatch):
        monkeypatch.setattr(chatmod.brain, "route",
                            lambda task, **kw: {"model": None})
        result = chatmod.chat_turn("hello there", _chat_paths(tmp_path))
        assert result["reply"] == chatmod.NO_BRAIN_MESSAGE
        assert result["reply"] == \
            "no brain is loaded, you have to load an LLM"
        assert "[" not in result["reply"]
        assert "You said:" not in result["reply"]

    def test_no_bracketed_labels_anywhere(self):
        assert "[" not in runmod.STOPPED_TEXT
        assert "[" not in runmod.RAN_OUT_NOTE
        assert "[" not in chatmod.NO_BRAIN_MESSAGE
        assert runmod.STOPPED_TEXT == "Stopped."
        assert "ran out of room" in runmod.RAN_OUT_NOTE

    def test_canned_marker_detector(self):
        assert saymod.has_canned_markers("[Stopped.]") is True
        assert saymod.has_canned_markers("To Bunny: hello") is True
        assert saymod.has_canned_markers(
            "[No brain loaded — rule reply]") is True
        assert saymod.has_canned_markers(
            "Bunny, I like that a lot.") is False
        assert saymod.has_canned_markers("") is False


# --- Room addressing: the name inside the sentence ------------------


class TestRoomAddressing:
    def test_name_goes_in_the_sentence_never_as_a_label(
            self, tmp_path, monkeypatch):
        monkeypatch.setattr(chatmod.brain, "route",
                            lambda task, **kw: {
                                "model": "some-model.gguf"})
        seen = {}
        def _gen(task, prompt, **kw):
            seen["prompt"] = prompt
            return {"ok": True,
                    "text": "Bunny, I like that a lot."}
        monkeypatch.setattr(chatmod.brain, "generate", _gen)
        result = chatmod.chat_turn(
            "hello there", _chat_paths(tmp_path),
            reply_to_name="Bunny")
        assert result["ok"] is True
        # The brain was told to address by name naturally,
        # never as a "To Bunny:" header.
        assert "Address them by name naturally" in seen["prompt"]
        assert "To Bunny:" in seen["prompt"]  # only as the ban
        assert "never as a 'To Bunny:' label" in seen["prompt"]
        # And the reply itself carries the name in the
        # sentence, not as a label.
        assert result["reply"].startswith("Bunny, ")
        assert not result["reply"].startswith("To Bunny:")
        assert not saymod.has_canned_markers(result["reply"])


# --- Unprompted speech: the worth-saying bar ------------------------


class TestWorthSayingBar:
    def test_worth_saying_false_stays_quiet(self):
        ok, reason = thinkmod.should_speak(
            now=NOW, worth_saying=False)
        assert ok is False
        assert "genuinely worth saying" in reason

    def test_cooldown_after_speaking_up(self):
        # Spoke up 100 seconds ago: the 300-second cooldown
        # holds, even for a thought worth saying.
        ok, reason = thinkmod.should_speak(
            now=NOW, last_unprompted_at=NOW - 100,
            worth_saying=True)
        assert ok is False
        assert "moment ago" in reason

    def test_cooldown_expires_and_speaks(self):
        ok, _reason = thinkmod.should_speak(
            now=NOW, last_unprompted_at=NOW - 400,
            last_scored_event_at=NOW - 10,
            worth_saying=True)
        assert ok is True

    def test_no_judgement_means_worth_saying(self):
        ok, _reason = thinkmod.should_speak(now=NOW)
        assert ok is True


# --- Memory bring-up: relevance only --------------------------------


class TestMemoryBringUp:
    def _memory(self):
        return {"text": "Bunny likes blueberry bread.",
                "topic": "blueberry bread", "kind": "episodic"}

    def test_unrelated_memory_never_surfaces(self):
        thought = thinkmod.pick(memory_rows=[self._memory()])
        assert thought is None

    def test_relevant_memory_surfaces(self):
        thought = thinkmod.pick(
            memory_rows=[self._memory()],
            context={"thread": "blueberry bread"})
        assert thought is not None
        assert "blueberry bread" in thought["text"]

    def test_an_open_question_surfaces_even_without_context(self):
        thought = thinkmod.pick(memory_rows=[{
            "text": "What did Violet say about the shed?",
            "topic": "the shed", "kind": "episodic"}])
        assert thought is not None
        assert thought["is_question"] is True


# --- Facts, never sentences, from the checkers ----------------------


class TestFactsNotSentences:
    def test_heartbeat_finding_is_facts(self):
        facts = hbmod.finding_facts({
            "line": "Still stuck on Overnight backup.",
            "fix": "Check the backup drive.",
            "subject": "Overnight backup"})
        assert "Overnight backup" in facts
        assert "Check the backup drive." in facts
        # The facts are what the brain phrases FROM — the
        # display line itself is never spoken verbatim: the
        # brain's prompt carries the instruction to phrase
        # it in its own words, or say nothing.
        prompt = saymod.phrase_prompt("heartbeat", facts)
        assert "own words" in prompt.lower()
        assert "Overnight backup" in prompt

    def test_resume_is_facts_not_a_template(self):
        facts = eng.resume_facts({
            "task_text": "type the garden paper",
            "steps": [{"status": "done"}, {"status": "pending"}]})
        assert facts["kind"] == "resume"
        assert facts["task"] == "type the garden paper"
        assert facts["done"] == 1 and facts["total"] == 2
        prompt = eng.resume_prompt({
            "task_text": "type the garden paper",
            "steps": [{"status": "done"}, {"status": "pending"}]})
        assert "?" not in prompt
        assert "Carry on?" not in prompt

    def test_status_line_is_plain_words(self):
        line = eng.status_line({
            "task_text": "build the shelf", "status": "running",
            "steps": [{"status": "done", "text": "Measure the wall"},
                      {"status": "open", "text": "Cut the wood"},
                      {"status": "pending", "text": "Sand it"}]})
        assert "step 2 of 3" in line
        assert "Cut the wood" in line
        assert "(tool:" not in line
        assert "[" not in line

    def test_curiosity_supplies_a_spark_not_a_sentence(self):
        from tools import curiosity as curmod
        cands = curmod.notice(
            {"open_loop": "Alex Rivera picks a name for the Helper"},
            today="2026-11-08")
        assert len(cands) == 1
        assert cands[0]["spark"] == \
            "Alex Rivera picks a name for the Helper"
        assert "question" not in cands[0]
        assert "?" not in cands[0]["spark"]
