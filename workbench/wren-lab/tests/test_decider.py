"""Tests for the decider — board + scorer + decider tick (Stage 2, S3).

The scorer is a pure function: every score here is checked
with no model at all. The scripted-room test is the design's
proof — the decider answers the right person, stays silent
for side conversation, never answers the same person twice
while others wait. The scripted-sights test is the narration
filter's proof — it speaks about interesting sights and stays
silent about boring ones, and silence is scored, not assumed.

Everything here uses tmp dirs for board/weights/permission
files: no test writes into the tree's real self/ — every
board function takes a base dir.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import board as dec
from tools import live_room as live
from tools import permissions as perm

ON = {"master": True, "automation": True,
      "browser_control": True}
NOW = 1_700_000_000


def _tmpdir():
    return tempfile.TemporaryDirectory()


def _msg(text, author="owner", role="owner", received_at=NOW):
    return dec.room_candidate(
        {"id": 1, "author": author, "role": role, "text": text,
         "received_at": received_at})


def _board(tmp):
    return dec.Board({}, base=tmp)


# --- Weights -----------------------------------------------------------

class TestWeights(unittest.TestCase):
    def test_defaults_are_the_design_numbers(self):
        w = dec.default_weights()
        self.assertEqual(w["direct_address"], 50)
        self.assertEqual(w["owner_speaking"], 30)
        self.assertEqual(w["question"], 20)
        self.assertEqual(w["current_thread"], 10)
        self.assertEqual(w["same_author_just_answered"], -25)
        self.assertEqual(w["same_topic_just_covered"], -15)
        self.assertEqual(w["threshold"], 40)

    def test_missing_file_reads_as_defaults(self):
        with _tmpdir() as tmp:
            self.assertEqual(dec.load_weights(tmp),
                             dec.default_weights())

    def test_broken_file_reads_as_defaults(self):
        with _tmpdir() as tmp:
            p = Path(tmp) / "self"
            p.mkdir()
            (p / "scorer_weights.json").write_text("{not json")
            self.assertEqual(dec.load_weights(tmp),
                             dec.default_weights())

    def test_file_overrides_one_weight_and_ignores_unknown_keys(self):
        with _tmpdir() as tmp:
            self.assertTrue(dec.save_weights(
                {"threshold": 55, "not_a_weight": 9}, base=tmp))
            w = dec.load_weights(tmp)
            self.assertEqual(w["threshold"], 55)
            self.assertEqual(w["direct_address"], 50)
            self.assertNotIn("not_a_weight", w)


# --- Scorer (pure function) --------------------------------------------

class TestScorer(unittest.TestCase):
    def test_direct_owner_question_clears_threshold(self):
        score = dec.score_candidate(
            _msg("Wren, what time is the meeting?"), now=NOW + 5)
        self.assertGreaterEqual(score, 40)

    def test_side_conversation_stays_below_threshold(self):
        score = dec.score_candidate(
            _msg("lol nice", author="sam", role="general"),
            now=NOW + 5)
        self.assertLess(score, 40)

    def test_direct_question_always_breaks_silence(self):
        # Direct address alone (+50) already clears the
        # threshold, before any other point is added.
        score = dec.score_candidate(
            _msg("Wren, look at this", author="sam", role="general"),
            now=NOW + 5)
        self.assertGreaterEqual(score, 50)

    def test_same_author_penalty(self):
        board = dec.Board(
            {"last_answered": {"author": "sam", "topic": "other"}},
            base=None)
        fresh = dec.score_candidate(
            _msg("Wren, help", author="sam", role="general"),
            now=NOW + 5)
        penalised = dec.score_candidate(
            _msg("Wren, help", author="sam", role="general"),
            board_state=board, now=NOW + 5)
        self.assertEqual(penalised, fresh - 25)

    def test_same_topic_penalty(self):
        # A different author, so only the topic penalty applies.
        # The topic carries the comma ("wren, what time is").
        board = dec.Board(
            {"last_answered": {"author": "someone-else",
                               "topic": "wren, what time is"}},
            base=None)
        cand = _msg("Wren, what time is lunch?", author="violet",
                    role="trusted")
        fresh = dec.score_candidate(cand, now=NOW + 5)
        penalised = dec.score_candidate(cand, board_state=board,
                                        now=NOW + 5)
        self.assertEqual(penalised, fresh - 15)

    def test_recency_decays_to_nothing(self):
        fresh = dec.score_candidate(
            _msg("Wren, help", author="sam", role="general"),
            now=NOW + 5)
        old = dec.score_candidate(
            _msg("Wren, help", author="sam", role="general"),
            now=NOW + 2000)
        self.assertGreater(fresh, old)
        self.assertEqual(old, fresh - 10)

    def test_empty_and_garbage_candidates_score_zero(self):
        self.assertEqual(dec.score_candidate(None), 0)
        self.assertEqual(dec.score_candidate({}), 0)
        self.assertEqual(dec.score_candidate({"text": "   "}), 0)
        # A raw dict carries no direct/question flags — those
        # are computed by the candidate constructors — so a
        # junk received_at only ever costs the recency points.
        self.assertEqual(
            dec.score_candidate({"text": "Wren?", "direct": True,
                                 "is_question": True,
                                 "received_at": "junk"}),
            70)


# --- Scripted room ------------------------------------------------------

class TestScriptedRoom(unittest.TestCase):
    def test_answers_the_right_person_first(self):
        board = _board(None)
        cands = [
            _msg("lol nice", author="sam", role="general"),
            _msg("Wren, what time is the meeting?",
                 author="owner", role="owner"),
            _msg("the coop needs paint", author="violet",
                 role="trusted"),
        ]
        decision = dec.decide(board, cands, switches=dict(ON),
                              now=NOW + 5)
        self.assertEqual(decision["action"], "answer")
        self.assertEqual(decision["candidate"]["author"], "owner")

    def test_stays_silent_for_side_conversation(self):
        board = _board(None)
        cands = [
            _msg("lol nice", author="sam", role="general"),
            _msg("the coop needs paint", author="violet",
                 role="trusted"),
        ]
        decision = dec.decide(board, cands, switches=dict(ON),
                              now=NOW + 5)
        self.assertEqual(decision["action"], "silent")
        self.assertIn("Side conversation", decision["reason"])

    def test_never_answers_the_same_person_twice_while_others_wait(self):
        board = _board(None)
        first = [_msg("Wren, what time is the meeting?",
                      author="owner", role="owner")]
        d1 = dec.decide(board, first, switches=dict(ON), now=NOW + 5)
        self.assertEqual(d1["candidate"]["author"], "owner")
        # The owner speaks again while a trusted message waits:
        # the penalty drops the owner below the trusted message.
        second = [
            _msg("Wren, and what about lunch?",
                 author="owner", role="owner"),
            _msg("Wren, the gate is open", author="violet",
                 role="trusted"),
        ]
        d2 = dec.decide(board, second, switches=dict(ON), now=NOW + 10)
        self.assertEqual(d2["action"], "answer")
        self.assertEqual(d2["candidate"]["author"], "violet")

    def test_sequential_one_pick_per_tick(self):
        board = _board(None)
        cands = [
            _msg("Wren, one?", author="owner", role="owner"),
            _msg("Wren, two?", author="violet", role="trusted"),
            _msg("Wren, three?", author="sam", role="general"),
        ]
        decision = dec.decide(board, cands, switches=dict(ON),
                              now=NOW + 5)
        self.assertEqual(decision["action"], "answer")
        # One pick only: the other two are still waiting, not
        # answered, not dropped.
        self.assertEqual(len(cands), 3)

    def test_direct_question_breaks_silence_over_a_thought(self):
        board = _board(None)
        thought = dec.thought_candidate(
            {"text": "I wonder if the shed roof held in the rain?",
             "topic": "shed roof rain", "is_question": True,
             "source": "curiosity"})
        cands = [thought,
                 _msg("Wren, is the gate open?", author="sam",
                      role="general")]
        decision = dec.decide(board, cands, switches=dict(ON),
                              now=NOW + 5)
        self.assertEqual(decision["action"], "answer")
        self.assertEqual(decision["candidate"]["author"], "sam")

    def test_thought_speaks_only_when_nothing_else_is_waiting(self):
        board = _board(None)
        thought = dec.thought_candidate(
            {"text": "I wonder if the shed roof held in the rain?",
             "topic": "shed roof rain", "is_question": True,
             "source": "curiosity"})
        waiting = dec.decide(board, [thought,
                                     _msg("lol nice", author="sam",
                                          role="general")],
                             switches=dict(ON), now=NOW + 5)
        self.assertEqual(waiting["action"], "silent")
        alone = dec.decide(board, [thought], switches=dict(ON),
                           now=NOW + 10, snoozed=False)
        self.assertEqual(alone["action"], "speak_thought")

    def test_busy_waits_and_drops_nothing(self):
        board = _board(None)
        cands = [_msg("Wren, what time is the meeting?")]
        waiting = dec.decide(board, cands, switches=dict(ON),
                             busy=True, now=NOW + 5)
        self.assertEqual(waiting["action"], "wait")
        later = dec.decide(board, cands, switches=dict(ON),
                           busy=False, now=NOW + 10)
        self.assertEqual(later["action"], "answer")
        self.assertEqual(later["candidate"]["author"], "owner")

    def test_master_off_stays_silent(self):
        board = _board(None)
        cands = [_msg("Wren, what time is the meeting?")]
        off = dict(ON)
        off["master"] = False
        self.assertEqual(
            dec.decide(board, cands, switches=off,
                       now=NOW + 5)["action"], "silent")

    def test_empty_room_stays_silent(self):
        board = _board(None)
        decision = dec.decide(board, [], switches=dict(ON), now=NOW)
        self.assertEqual(decision["action"], "silent")

    def test_decide_never_raises_on_garbage(self):
        board = _board(None)
        decision = dec.decide(board, [None, {}, {"kind": "weird"}],
                              switches=dict(ON), now=NOW)
        self.assertEqual(decision["action"], "silent")
        self.assertTrue(decision["reason"])


# --- Permission gate -----------------------------------------------------

class TestGate(unittest.TestCase):
    def test_allowed_browser_job_proceeds(self):
        with _tmpdir() as tmp:
            board = _board(tmp)
            cand = dec.browser_job_candidate(
                {"id": "job-1"},
                {"tool": "open", "text": "open the projects page"})
            decision = dec.decide(board, [cand], switches=dict(ON),
                                  now=NOW, base=tmp)
            self.assertEqual(decision["action"], "answer")
            self.assertEqual(decision["candidate"]["kind"],
                             "browser_job")

    def test_upload_browser_job_asks_and_parks_on_review_list(self):
        # Was test_denied_browser_job_is_dropped_and_recorded:
        # the deny-always wall it asserted was removed Nov 24
        # by owner order (Wren must not refuse), so an upload
        # no longer denies and no refusal is recorded. What
        # the open-pages scope must NOT do is silently allow
        # it either — an upload is not opening a page, so the
        # scope does not cover it and the job asks, parking on
        # the review list (bug-hunt 2, Dec 5, 2026: the scope
        # had no exclude_words, so "upload my files to drive"
        # was allowed outright and the decider answered).
        with _tmpdir() as tmp:
            board = _board(tmp)
            cand = dec.browser_job_candidate(
                {"id": "job-1"},
                {"tool": "browser",
                 "text": "upload my files to drive"})
            decision = dec.decide(board, [cand], switches=dict(ON),
                                  now=NOW, base=tmp)
            self.assertEqual(decision["action"], "silent")
            self.assertIn("permission gate", decision["reason"])
            open_reviews = perm.list_open_reviews(base=tmp)
            self.assertEqual(len(open_reviews), 1)
            self.assertIn("upload my files to drive",
                          open_reviews[0]["decision"])
            self.assertFalse(perm.list_refusals(base=tmp))

    def test_ask_browser_job_parks_on_the_review_list(self):
        with _tmpdir() as tmp:
            board = _board(tmp)
            cand = dec.browser_job_candidate(
                {"id": "job-1"},
                {"tool": "browser",
                 "text": "fill in a form on the bank site"})
            decision = dec.decide(board, [cand], switches=dict(ON),
                                  now=NOW, base=tmp)
            self.assertEqual(decision["action"], "silent")
            open_reviews = perm.list_open_reviews(base=tmp)
            self.assertEqual(len(open_reviews), 1)
            self.assertIn("fill in a form",
                          open_reviews[0]["decision"])

    def test_gate_holds_when_automation_is_off(self):
        with _tmpdir() as tmp:
            board = _board(tmp)
            cand = dec.browser_job_candidate(
                {"id": "job-1"},
                {"tool": "open", "text": "open the projects page"})
            off = dict(ON)
            off["automation"] = False
            decision = dec.decide(board, [cand], switches=off,
                                  now=NOW, base=tmp)
            self.assertEqual(decision["action"], "silent")


# --- Narration filter (scripted sights) ----------------------------------

class TestNarrationFilter(unittest.TestCase):
    def _sight(self, text, **extra):
        sight = {"text": text, "topic": " ".join(text.lower().split()[:4]),
                 "changed": True}
        sight.update(extra)
        return sight

    def test_fresh_interesting_sight_becomes_a_thought(self):
        speak, _why = dec.narration_filter(
            self._sight("A cat walked across the desk."),
            board_state={}, switches=dict(ON), now=NOW, hour=12)
        self.assertTrue(speak)

    def test_unchanged_screen_stays_silent(self):
        speak, why = dec.narration_filter(
            self._sight("The screen changed.", changed=False),
            board_state={}, switches=dict(ON), now=NOW, hour=12)
        self.assertFalse(speak)
        self.assertIn("nothing changed", why)

    def test_boring_sight_stays_silent(self):
        for text in ("", "nothing", "I could not see anything",
                     "No camera was found"):
            speak, _why = dec.narration_filter(
                self._sight(text), board_state={}, switches=dict(ON),
                now=NOW, hour=12)
            self.assertFalse(speak, text)

    def test_same_sight_twice_stays_silent_by_content(self):
        # Repetition is prevented by content, not the clock:
        # the same scene already spoken stays silent, even
        # though no day has passed.
        sight = self._sight("A cat walked across the desk.")
        board = dec.Board(
            {"last_spoken_sight_text": "A cat walked across the desk."},
            base=None)
        speak, why = dec.narration_filter(
            sight, board_state=board, switches=dict(ON),
            now=NOW, hour=12)
        self.assertFalse(speak)
        self.assertIn("same scene", why)

    def test_same_topic_new_words_become_a_thought(self):
        # No 24-hour cooldown: the same topic with genuinely
        # new words speaks.
        sight = self._sight("A cat leapt onto the bookshelf.")
        board = dec.Board(
            {"last_spoken_sight_text": "A cat walked across the desk."},
            base=None)
        speak, _why = dec.narration_filter(
            sight, board_state=board, switches=dict(ON),
            now=NOW, hour=12)
        self.assertTrue(speak)

    def test_brushed_off_topic_never_comes_back(self):
        speak, why = dec.narration_filter(
            self._sight("A cat walked across the desk.",
                        brushed_off=True),
            board_state={}, switches=dict(ON), now=NOW, hour=12)
        self.assertFalse(speak)
        self.assertIn("brushed off", why)

    def test_no_quiet_hours_snooze_busy_stay_silent(self):
        sight = self._sight("A cat walked across the desk.")
        # No quiet hours: 23:00 becomes a thought.
        speak, _ = dec.narration_filter(
            sight, board_state={}, switches=dict(ON), now=NOW, hour=23)
        self.assertTrue(speak)
        # A snooze does silence it.
        speak, why = dec.narration_filter(
            sight, board_state={}, switches=dict(ON), now=NOW, hour=12,
            snoozed=True)
        self.assertFalse(speak)
        self.assertIn("quiet for a while", why)
        speak, _ = dec.narration_filter(
            sight, board_state={}, switches=dict(ON), busy=True,
            now=NOW, hour=12)
        self.assertFalse(speak)

    def test_sight_becomes_a_thought_when_only_a_side_conversation_waits(self):
        # Bug V1 (vision cycle, Dec 5): a below-threshold side
        # message is not "something waiting" in a way that
        # should kill a fresh sight — Wren is not going to
        # answer it, so a sight that passes the filter
        # becomes a thought for the brain (V40.7: change ->
        # think -> maybe speak) instead of being drained and
        # dropped unjudged with a reason claiming nothing was
        # dropped.
        board = _board(None)
        sight = dec.sight_candidate(
            {"text": "A cat walked across the desk.",
             "topic": "a cat walked across", "changed": True})
        side_room = dec.decide(
            board, [sight, _msg("lol nice", author="sam",
                                role="general")],
            switches=dict(ON), now=NOW, hour=12)
        self.assertEqual(side_room["action"], "think_sight")
        # A different sight alone still becomes a thought
        # (a fresh board, so the repeat filter does not
        # silence it).
        board2 = _board(None)
        sight2 = dec.sight_candidate(
            {"text": "A red mug appeared on the desk.",
             "topic": "a red mug appeared", "changed": True})
        quiet_room = dec.decide(board2, [sight2], switches=dict(ON),
                                now=NOW + 5, hour=12, snoozed=False)
        self.assertEqual(quiet_room["action"], "think_sight")

    def test_sight_stays_silent_when_a_message_is_being_answered(self):
        # The other side: when a message DOES clear the
        # threshold and Wren answers it, the sight waits —
        # the conversation takes priority. (The sight is
        # drained with the tick; the senses stream still
        # holds it for the thinker.)
        board = _board(None)
        sight = dec.sight_candidate(
            {"text": "A cat walked across the desk.",
             "topic": "a cat walked across", "changed": True})
        question = {"kind": "room_message", "id": 2,
                    "author": "owner", "role": "owner",
                    "text": "Wren, what time is it?",
                    "topic": "wren what time is it", "thread": None,
                    "direct": True, "is_question": True,
                    "received_at": NOW}
        answering = dec.decide(
            board, [sight, question],
            switches=dict(ON), now=NOW, hour=12)
        self.assertEqual(answering["action"], "answer")


# --- Board persistence ----------------------------------------------------

class TestBoard(unittest.TestCase):
    def test_save_and_load_round_trip(self):
        with _tmpdir() as tmp:
            board = dec.Board({}, base=tmp)
            board.note_decision(
                {"action": "answer",
                 "candidate": {"kind": "room_message", "author": "owner",
                               "topic": "wren what time is"},
                 "score": 100, "reason": "test"}, now=NOW)
            self.assertTrue(board.save(base=tmp))
            loaded = dec.load_board(tmp)
            self.assertEqual(loaded.state["last_answered"]["author"],
                             "owner")
            self.assertEqual(loaded.state["decisions"]["answer"], 1)

    def test_broken_board_file_reads_as_blank(self):
        with _tmpdir() as tmp:
            p = Path(tmp) / "self"
            p.mkdir()
            (p / "board.json").write_text("{broken")
            board = dec.load_board(tmp)
            self.assertEqual(board.state["mode"], "sequential")
            self.assertEqual(board.state["activity"], [])

    def test_summary_says_sequential_always(self):
        board = dec.Board({}, base=None)
        self.assertIn("sequential", board.summary())
        self.assertIn("No switch", board.summary())

    def test_activity_log_caps_at_100(self):
        board = dec.Board({}, base=None)
        for i in range(105):
            board.note_decision({"action": "silent", "candidate": None,
                                 "score": 0, "reason": "x"}, now=NOW + i)
        self.assertEqual(len(board.state["activity"]), 100)


# --- Collection + tick -----------------------------------------------------

class TestCollectAndTick(unittest.TestCase):
    def test_collect_finds_a_live_room_message(self):
        with _tmpdir() as tmp:
            path = Path(tmp) / "self" / "live_room.json"
            live.submit("owner", "owner", "Wren, is the gate open?",
                        path=path)
            cands = dec.collect_candidates(base=tmp)
            kinds = [c.get("kind") for c in cands]
            self.assertIn("room_message", kinds)
            room = [c for c in cands if c.get("kind") == "room_message"]
            self.assertEqual(room[0]["author"], "owner")
            self.assertTrue(room[0]["direct"])

    def test_tick_never_raises_and_saves_the_board(self):
        with _tmpdir() as tmp:
            path = Path(tmp) / "self" / "live_room.json"
            live.submit("owner", "owner", "Wren, is the gate open?",
                        path=path)
            decision = dec.decider_tick(base=tmp, switches=dict(ON),
                                        now=NOW, hour=12)
            self.assertIn(decision["action"],
                          ("answer", "wait", "silent"))
            self.assertTrue((Path(tmp) / "self" / "board.json").exists())

    def test_status_summary_is_plain_words(self):
        with _tmpdir() as tmp:
            text = dec.status_summary(base=tmp)
            self.assertIn("sequential", text)


class TestCLI(unittest.TestCase):
    def test_decider_status_runs(self):
        result = subprocess.run(
            [sys.executable, "main.py", "decider", "status"],
            cwd=BASE, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr[-500:])
        self.assertIn("sequential", result.stdout.lower())


if __name__ == "__main__":
    unittest.main()
