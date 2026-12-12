"""Tests for the room, text half — Stage 3 S3-7.

The live tick loop, re-proved against the LOOP (not just the
decider on demand): the scripted room runs through
``run_room_loop`` / ``room_tick_once`` with a stub sleep, so
the loop proves without waiting. Scripted participants are
fictional (Alex, Jo, Sam) and clearly test data — never real
people, never in self/.

Everything here uses tmp dirs for board/weights/permission/
room files: no test writes into the tree's real self/ — every
room function takes a base dir. The one CLI test (``live
eye``) is read-only.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import board as dec
from tools import discord as dc
from tools import forever_memory as fm
from tools import live_room as live

ON = {"master": True, "automation": True,
      "browser_control": True, "discord_text": True}
NOW = 1_700_000_000


def _tmpdir():
    return tempfile.TemporaryDirectory()


def _room_path(tmp):
    return Path(tmp) / "self" / "live_room.json"


def _submit(tmp, author, role, text):
    return live.submit(author, role, text, path=_room_path(tmp))


def _pending(tmp):
    return live.pending(path=_room_path(tmp))


def _store_with_rows(specs, tmp):
    """A store file in the tmp base: specs is a list of
    (text, topic, kind). Rows are live, ids in order."""
    store = fm.empty_store()
    for text, topic, kind in specs:
        fm._new_row(store, kind=kind, text=text, importance=80,
                    confidence=90, source="test", topic=topic,
                    date="2026-11-12")
    path = Path(tmp) / "self"
    path.mkdir(parents=True, exist_ok=True)
    fm.save_memories(store, path / "memories.json")
    fm.save_people(fm.empty_people(), path / "people.json")
    return store


class TestLiveTickLoop(unittest.TestCase):
    def test_owner_question_answered_first_by_the_loop(self):
        with _tmpdir() as tmp:
            _submit(tmp, "Sam", "general", "lol nice")
            _submit(tmp, "Alex", "owner",
                    "Wren, what time is the meeting?")
            _submit(tmp, "Jo", "trusted", "the coop needs paint")
            seen = []
            decisions = dec.run_room_loop(
                base=tmp, switches=dict(ON), max_ticks=1,
                sleep_fn=lambda s: None,
                handler=lambda d: "noted reply",
                on_tick=lambda n, d: seen.append(d), hour=12)
            self.assertEqual(len(decisions), 1)
            self.assertEqual(decisions[0]["action"], "answer")
            self.assertEqual(decisions[0]["candidate"]["author"],
                             "Alex")
            # One pick per tick: exactly one message handled,
            # the other two still waiting, none dropped.
            self.assertEqual(len(_pending(tmp)), 2)
            self.assertEqual(seen[0]["action"], "answer")

    def test_side_conversation_silent_with_its_reason(self):
        with _tmpdir() as tmp:
            _submit(tmp, "Sam", "general", "lol nice")
            _submit(tmp, "Jo", "trusted", "the coop needs paint")
            decisions = dec.run_room_loop(
                base=tmp, switches=dict(ON), max_ticks=2,
                sleep_fn=lambda s: None,
                handler=lambda d: "noted reply", hour=12)
            for decision in decisions:
                self.assertEqual(decision["action"], "silent")
                self.assertIn("Side conversation",
                              decision["reason"])
            # Silent is not dropped: both messages still wait.
            self.assertEqual(len(_pending(tmp)), 2)

    def test_rotation_to_the_waiting_person_while_others_wait(self):
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "owner",
                    "Wren, what time is the meeting?")
            _submit(tmp, "Jo", "trusted", "Wren, is the gate open?")
            _submit(tmp, "Sam", "general",
                    "Wren, help with the shed?")
            picks = []
            dec.run_room_loop(
                base=tmp, switches=dict(ON), max_ticks=3,
                sleep_fn=lambda s: None,
                handler=lambda d: "noted reply",
                on_tick=lambda n, d: picks.append(
                    (d.get("candidate") or {}).get("author")),
                hour=12)
            self.assertEqual(picks, ["Alex", "Jo", "Sam"])
            self.assertEqual(_pending(tmp), [])

    def test_one_pick_per_tick_and_sleep_cadence(self):
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "owner", "Wren, one?")
            _submit(tmp, "Jo", "trusted", "Wren, two?")
            sleeps = []
            counts = []
            dec.run_room_loop(
                base=tmp, switches=dict(ON), max_ticks=2,
                sleep_fn=lambda s: sleeps.append(s),
                handler=lambda d: "noted reply",
                on_tick=lambda n, d: counts.append(len(_pending(tmp))),
                hour=12)
            # Exactly one message handled per tick, and the
            # loop sleeps the 5-second cadence between ticks
            # (not after the last one).
            self.assertEqual(counts, [1, 0])
            self.assertEqual(sleeps, [dec.DECIDER_TICK_SECONDS])
            self.assertEqual(dec.DECIDER_TICK_SECONDS, 5)

    def test_busy_waits_and_drops_nothing(self):
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "owner",
                    "Wren, what time is the meeting?")
            busy = iter([True, False])
            counts = []
            decisions = dec.run_room_loop(
                base=tmp, switches=dict(ON), max_ticks=2,
                sleep_fn=lambda s: None,
                busy_fn=lambda: next(busy),
                handler=lambda d: "noted reply",
                on_tick=lambda n, d: counts.append(len(_pending(tmp))),
                hour=12)
            self.assertEqual(decisions[0]["action"], "wait")
            # The busy tick waited and dropped nothing; the
            # next tick answered.
            self.assertEqual(counts, [1, 0])
            self.assertEqual(decisions[1]["action"], "answer")
            self.assertEqual(_pending(tmp), [])

    def test_no_handler_leaves_the_pick_waiting_for_chat(self):
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "owner",
                    "Wren, what time is the meeting?")
            decision = dec.room_tick_once(
                base=tmp, switches=dict(ON), hour=12)
            self.assertEqual(decision["action"], "answer")
            self.assertIn("waiting for the chat turn",
                          decision.get("reply_reason") or "")
            # Picked, not answered, not dropped: still waiting.
            self.assertEqual(len(_pending(tmp)), 1)

    def test_empty_room_loop_stays_silent(self):
        with _tmpdir() as tmp:
            # A truly empty room — no thought waiting either —
            # stays silent. (With a genuine thought waiting,
            # the thought speaks: that is the design, proved
            # in test_decider, not a room failure.)
            with mock.patch.object(
                    dec, "collect_candidates", return_value=[]):
                decisions = dec.run_room_loop(
                    base=tmp, switches=dict(ON), max_ticks=2,
                    sleep_fn=lambda s: None, hour=12)
            self.assertTrue(all(
                d["action"] == "silent" for d in decisions))
            self.assertIn("quiet", decisions[0]["reason"])

    def test_loop_answers(self):
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "owner",
                    "Wren, what time is the meeting?")
            decisions = dec.run_room_loop(
                base=tmp, switches=dict(ON), max_ticks=1,
                sleep_fn=lambda s: None,
                handler=lambda d: "noted reply", hour=12)
            self.assertEqual(decisions[0]["action"], "answer")
            self.assertEqual(len(_pending(tmp)), 0)

    def test_loop_never_raises_on_a_broken_handler(self):
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "owner",
                    "Wren, what time is the meeting?")

            def _boom(decision):
                raise RuntimeError("no reply words")

            decisions = dec.run_room_loop(
                base=tmp, switches=dict(ON), max_ticks=1,
                sleep_fn=lambda s: None, handler=_boom, hour=12)
            self.assertEqual(decisions[0]["action"], "answer")
            self.assertIn("could not be made",
                          decisions[0].get("reply_reason") or "")
            self.assertEqual(len(_pending(tmp)), 1)


# --- Scripted sights, through the loop -------------------------------

class TestSightsThroughLoop(unittest.TestCase):
    def _sight_tick(self, tmp, text, **extra):
        sight = dec.sight_candidate(
            {"text": text, "topic": " ".join(text.lower().split()[:4]),
             "changed": True, **extra})
        with mock.patch.object(
                dec, "collect_candidates", return_value=[]):
            return dec.room_tick_once(
                base=tmp, switches=dict(ON), hour=12,
                extra_candidates=[sight])

    def test_interesting_sight_becomes_a_thought_through_the_loop(self):
        with _tmpdir() as tmp:
            decision = self._sight_tick(
                tmp, "A cat walked across the desk.")
            self.assertEqual(decision["action"], "think_sight")
            # The sight is a thought for the brain, never
            # words to read out: the candidate carries the
            # brain-phrasing flag.
            self.assertTrue(
                (decision.get("candidate") or {}).get("needs_brain"))

    def test_boring_sight_stays_silent_and_the_silence_is_scored(self):
        with _tmpdir() as tmp:
            decision = self._sight_tick(tmp, "nothing")
            self.assertEqual(decision["action"], "silent")
            # Silence scored, not assumed: the board's
            # activity log carries the filter's own reason.
            board = dec.load_board(tmp)
            reasons = [e.get("reason") or ""
                       for e in board.state["activity"]]
            self.assertTrue(any("Sight held back" in r
                                for r in reasons),
                            reasons)


# --- "Not important now" ----------------------------------------------

class TestNotImportantNow(unittest.TestCase):
    def test_no_canned_ask_anywhere(self):
        # V40.7 Slice 2: the rotating fixed asks are gone —
        # there is no rotation, no canned line, and no helper
        # that produces one.
        self.assertFalse(hasattr(dec, "NOT_IMPORTANT_ASKS"))
        self.assertFalse(hasattr(dec, "next_not_important_ask"))

    def test_tick_carries_facts_and_a_brain_prompt_not_words(self):
        # Without a handler the tick returns the facts and a
        # brain prompt — and NO reply words at all. The message
        # stays unanswered until the brain phrases the ask.
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "general",
                    "Wren, the shed plan is not important now")
            first = dec.room_tick_once(
                base=tmp, switches=dict(ON), hour=12)
            self.assertEqual(first["action"], "ask_what_matters")
            self.assertIsNone(first.get("reply"))
            self.assertIn("shed plan", first.get("facts") or "")
            prompt = first.get("brain_prompt") or ""
            self.assertIn("important", prompt)
            self.assertEqual(len(_pending(tmp)), 1)

    def test_tick_with_a_handler_uses_the_handlers_words(self):
        # With a handler (the brain in production, a stub in
        # tests) the handler's words ARE the reply, and the
        # message is marked handled with them.
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "general",
                    "Wren, the shed plan is not important now")
            first = dec.room_tick_once(
                base=tmp, switches=dict(ON), hour=12,
                handler=lambda d: "Got it — what matters most "
                                  "right now?")
            self.assertEqual(first["action"], "ask_what_matters")
            self.assertEqual(
                first["reply"],
                "Got it — what matters most right now?")
            self.assertEqual(len(_pending(tmp)), 0)
            _submit(tmp, "Jo", "general",
                    "Wren, that paint colour is not important now")
            second = dec.room_tick_once(
                base=tmp, switches=dict(ON), hour=12,
                handler=lambda d: "Okay, let's talk about "
                                  "something else instead.")
            self.assertEqual(second["action"], "ask_what_matters")
            self.assertNotEqual(second["reply"], first["reply"])
            self.assertEqual(len(_pending(tmp)), 0)

    def test_tick_with_a_silent_handler_marks_nothing_handled(self):
        # A handler that gives back no words marks nothing
        # handled — the message waits for a real reply.
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "general",
                    "Wren, the shed plan is not important now")
            first = dec.room_tick_once(
                base=tmp, switches=dict(ON), hour=12,
                handler=lambda d: "")
            self.assertEqual(first["action"], "ask_what_matters")
            self.assertIsNone(first.get("reply"))
            self.assertEqual(len(_pending(tmp)), 1)

    def test_is_not_important_now_matches_plain_words_only(self):
        self.assertTrue(dec.is_not_important_now(
            "that is not important right now"))
        self.assertTrue(dec.is_not_important_now(
            "don't worry about that now"))
        self.assertFalse(dec.is_not_important_now(
            "this is important, tell me more"))
        self.assertFalse(dec.is_not_important_now(""))


# --- Meeting notes ------------------------------------------------------

class TestMeetingNotes(unittest.TestCase):
    def _scripted(self):
        # Scripted fictional participants, test data only.
        return [
            {"author": "Alex", "text": "We decided the shed roof "
                                       "gets fixed first."},
            {"author": "Jo", "text": "Jo will order the paint "
                                     "by Friday."},
            {"author": "Sam", "text": "What time is the meeting?"},
            {"author": "Alex", "text": "Riley will bring the "
                                       "ladder by Monday."},
            {"author": "Jo", "text": "We agreed to meet at noon."},
        ]

    def test_note_shape(self):
        note = live.build_meeting_notes(self._scripted())
        self.assertEqual(note["who_spoke"], ["Alex", "Jo", "Sam"])
        # Decisions carry the quote in the speaker's words.
        self.assertEqual(len(note["decisions"]), 2)
        self.assertEqual(note["decisions"][0]["by"], "Alex")
        self.assertIn("shed roof",
                      note["decisions"][0]["quote"])
        # Open items carry who raised them.
        self.assertEqual(len(note["open_items"]), 1)
        self.assertEqual(note["open_items"][0]["by"], "Sam")
        # Actions carry name, task, deadline.
        self.assertEqual(len(note["actions"]), 1)
        action = note["actions"][0]
        self.assertEqual(action["name"], "Jo")
        self.assertEqual(action["task"], "order the paint")
        self.assertEqual(action["deadline"], "Friday")
        # Riley never spoke in the room: never assigned.
        self.assertNotIn("Riley", [a["name"]
                                   for a in note["actions"]])

    def test_notes_from_room_round_trip(self):
        with _tmpdir() as tmp:
            for m in self._scripted():
                live.submit(m["author"], "general", m["text"],
                            path=_room_path(tmp))
            note = live.meeting_notes_from_room(
                base=tmp, title="Shed planning")
            self.assertEqual(note["title"], "Shed planning")
            self.assertEqual(len(note["decisions"]), 2)
            saved = json.loads(
                (Path(tmp) / "self" / "meeting_notes.json")
                .read_text(encoding="utf-8"))
            self.assertEqual(len(saved["notes"]), 1)
            text = live.meeting_notes_text(note)
            self.assertIn("shed roof", text)
            self.assertIn("Jo — order the paint, by Friday", text)

    def test_empty_room_note_says_so_plainly(self):
        note = live.build_meeting_notes([])
        self.assertEqual(note["who_spoke"], [])
        self.assertIn("Nothing decided",
                      live.meeting_notes_text(note))


# --- Eye indicator -------------------------------------------------------

class TestRoomEye(unittest.TestCase):
    def test_three_states(self):
        self.assertEqual(dec.room_eye_state(), "looking")
        self.assertEqual(dec.room_eye_state(listening=True),
                         "listening")
        self.assertEqual(dec.room_eye_state(thinking=True),
                         "thinking")
        self.assertEqual(dec.room_eye_state(speaking=True),
                         "thinking")
        # Listening wins over thinking.
        self.assertEqual(dec.room_eye_state(listening=True,
                                            thinking=True),
                         "listening")

    def test_tick_carries_the_eye_and_records_it_on_the_board(self):
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "owner", "Wren, one?")
            decision = dec.room_tick_once(
                base=tmp, switches=dict(ON), listening=True,
                hour=12)
            self.assertEqual(decision["eye"], "listening")
            board = dec.load_board(tmp)
            self.assertEqual(board.state["last_eye"], "listening")
            quiet = dec.room_tick_once(
                base=tmp, switches=dict(ON), hour=12)
            self.assertEqual(quiet["eye"], "looking")


# --- Tick consults memory -------------------------------------------------

class TestTickConsultsMemory(unittest.TestCase):
    def test_tick_surfaces_relevant_memory_rows(self):
        with _tmpdir() as tmp:
            _store_with_rows(
                [("Bunny likes goats very much", "goats",
                  "semantic")], tmp)
            _submit(tmp, "Alex", "owner",
                    "Wren, what do we do about the goats?")
            decision = dec.decider_tick(
                base=tmp, switches=dict(ON), hour=12)
            self.assertEqual(decision["action"], "answer")
            memories = (decision.get("memory") or {}).get(
                "memories") or []
            self.assertTrue(any("goats" in (m.get("text") or "")
                                for m in memories), memories)
            self.assertIsNone(
                (decision.get("memory") or {}).get("killed_by"))

    def test_tick_answers_and_reads(self):
        with _tmpdir() as tmp:
            _store_with_rows(
                [("Bunny likes goats very much", "goats",
                  "semantic")], tmp)
            _submit(tmp, "Alex", "owner",
                    "Wren, what do we do about the goats?")
            decision = dec.decider_tick(
                base=tmp, switches=dict(ON), hour=12)
            self.assertEqual(decision["action"], "answer")
            memory = decision.get("memory") or {}
            self.assertTrue(any("goats" in (m.get("text") or "")
                                for m in memory.get("memories") or []))
            self.assertIsNone(memory.get("killed_by"))


# --- Room bridge (PC side, fake transport only) ---------------------------

class TestRoomBridge(unittest.TestCase):
    def _named(self, tmp):
        dc.set_channel("MyServer", "general", base=tmp)
        dc.set_owner_name("Bunny", base=tmp)
        return tmp

    def _msg(self, author, text):
        return {"author": author, "text": text,
                "channel": "general", "guild": "MyServer",
                "received_at": NOW}

    def test_process_queue_failure_is_written_to_the_file(self):
        # A handler failure marks the message failed ON THE
        # RECORD: the message stays unhandled (retried next
        # pass), but the failure itself is in the file instead
        # of vanishing with the pass, and the rest wait
        # untouched.
        with _tmpdir() as tmp:
            _submit(tmp, "Alex", "owner", "hello")
            _submit(tmp, "Jo", "general", "second")

            def boom(msg):
                raise RuntimeError("kaboom")

            assert live.process_queue(boom, path=_room_path(tmp)) == []
            data = json.loads(_room_path(tmp).read_text())
            assert data["messages"][0]["reply"] == "failed: kaboom"
            assert data["messages"][0]["handled"] is False
            assert data["messages"][1]["reply"] == ""
            assert live.pending_count(path=_room_path(tmp)) == 2
            handled = live.process_queue(lambda m: "got it",
                                         path=_room_path(tmp))
            assert [m["id"] for m in handled] == [1, 2]

    def test_poll_once_queues_into_the_live_room(self):
        with _tmpdir() as tmp:
            self._named(tmp)
            transport = dc.FakeDiscordTransport([
                self._msg("Bunny",
                          "Wren, what time is the meeting?"),
                self._msg("Sam", "lol nice"),
            ])
            bridge = dc.RoomBridge(transport, base=tmp)
            self.assertEqual(
                bridge.poll_once(switches=dict(ON)), 2)
            self.assertEqual(len(live.pending(
                path=_room_path(tmp))), 2)

    def test_bridge_tick_picks_and_sends_through_the_fake(self):
        with _tmpdir() as tmp:
            self._named(tmp)
            transport = dc.FakeDiscordTransport([
                self._msg("Bunny",
                          "Wren, what time is the meeting?"),
            ])
            bridge = dc.RoomBridge(transport, base=tmp)
            decision = bridge.tick(
                switches=dict(ON), now=NOW,
                reply_fn=lambda cand, d: "It is noon.")
            self.assertEqual(decision["action"], "answer")
            self.assertTrue(decision.get("sent"))
            self.assertEqual(len(transport.sent), 1)
            self.assertEqual(transport.sent[0]["text"],
                             "It is noon.")

    def test_bridge_send_refused_with_no_channel_named(self):
        with _tmpdir() as tmp:
            bridge = dc.RoomBridge(
                dc.FakeDiscordTransport(), base=tmp)
            out = bridge.send_to_channel("hello",
                                         switches=dict(ON))
            self.assertFalse(out["sent"])
            self.assertIn("No channel named", out["reason"])

    def test_bridge_with_no_fake_never_touches_a_real_server(self):
        with _tmpdir() as tmp:
            self._named(tmp)
            bridge = dc.RoomBridge(base=tmp)
            self.assertEqual(bridge.poll_once(switches=dict(ON)), 0)
            decision = bridge.tick(switches=dict(ON), now=NOW)
            self.assertEqual(decision["action"], "silent")
            self.assertFalse(decision.get("sent"))


# --- CLI ------------------------------------------------------------------

class TestCLI(unittest.TestCase):
    def test_live_eye_runs_and_is_read_only(self):
        result = subprocess.run(
            [sys.executable, "main.py", "live", "eye"],
            cwd=BASE, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr[-500:])
        self.assertIn("Eye:", result.stdout)
        self.assertIn("looking", result.stdout.lower())


if __name__ == "__main__":
    unittest.main()
