"""Scripted test set for companions that care, stages 0-1
(research note #32, section 6).

Every caring act must pass three questions:
  1. Was it about something real?
  2. At a time that made sense?
  3. Did the owner want it?
And the never-fail checks: a brushed-off topic is never
repeated; a closed topic is never re-opened; master OFF
is silence; the stance never withholds help; the stance
never earns auto-approval.

Checks 13-14 of the note (stance) are verified here as
vacuously true for stages 0-1: there is no stance record
yet, and the caring path has no stance input at all — a
thought is picked even with a stance-shaped value sitting
in the thinker state. The real stance checks land with
stage 2.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from tools import dayreview, followups, interests, think, thought_tray
from tools import forever_memory as fm


def _tmp():
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.unlink(path)
    return path


def _open_loop(store, text, topic, date="2026-11-10"):
    return fm.store_row(store, text, "open_loop",
                        topic=topic, date=date)


class FollowUpTest(unittest.TestCase):
    def setUp(self):
        self.path = _tmp()
        self.store = fm.empty_store()

    def tearDown(self):
        if os.path.exists(self.path):
            os.unlink(self.path)

    def test_due_open_loop_gets_a_follow_up(self):
        row = _open_loop(self.store,
                         "The fence quote is due 2026-11-14",
                         "the fence quote")
        made = followups.generate_followup(
            row, today="2026-11-15", interests_path=self.path)
        self.assertIsNotNone(made)
        self.assertIn("fence quote", made["question"])
        self.assertIn("go", made["question"])
        # About something real: the trace names the memory row.
        self.assertEqual(made["source_row_id"], row["id"])
        self.assertIn("2026-11-14", made["source"])

    def test_not_due_yet_is_silence(self):
        row = _open_loop(self.store,
                         "The fence quote is due 2026-11-14",
                         "the fence quote")
        self.assertIsNone(followups.generate_followup(
            row, today="2026-11-13", interests_path=self.path))

    def test_no_due_date_is_wrens_judgment(self):
        # Bunny, Nov 11 ~06:21: no user-set time means Wren
        # judges the timing itself — the follow-up IS created,
        # marked as Wren's timing, with no due date. "Due
        # Friday" needs no parsing; Wren judges.
        row = _open_loop(self.store,
                         "The fence repair",
                         "the fence")
        made = followups.generate_followup(
            row, today="2026-11-15", interests_path=self.path)
        self.assertIsNotNone(made)
        self.assertEqual(made["timing_source"], "wren")
        self.assertIsNone(made["due"])
        self.assertEqual(made["source_row_id"], row["id"])
        # And it is offered: a Wren-judged follow-up is a
        # candidate for the think tick, past cooldown.
        self.assertEqual(len(followups.due_followups(
            today="2026-11-15", path=self.path)), 1)

    def test_user_set_time_marks_the_row(self):
        row = _open_loop(self.store,
                         "The fence quote is due 2026-11-14",
                         "the fence quote")
        made = followups.generate_followup(
            row, today="2026-11-15", interests_path=self.path)
        self.assertIsNotNone(made)
        self.assertEqual(made["timing_source"], "user")
        self.assertEqual(made["due"], "2026-11-14")

    def test_due_followups_mixes_user_and_wren_timing(self):
        # A user-set follow-up whose time has come, a
        # Wren-judged one, and a user-set one whose time has
        # NOT come. Only the first two are offered — and the
        # owner's time comes first.
        _open_loop(self.store,
                   "The fence quote is due 2026-11-14",
                   "the fence quote")
        _open_loop(self.store,
                   "The shed roof repair",
                   "the shed")
        interests.add_interest(
            "the coop visit", "How did the coop visit go?",
            "open loop: The coop visit is due 2026-11-20",
            kind="follow_up", due="2026-11-20",
            timing_source="user", today="2026-11-15",
            path=self.path)
        followups.generate_for_open_loops(
            self.store, today="2026-11-15", interests_path=self.path)
        due = followups.due_followups(
            today="2026-11-15", path=self.path)
        self.assertEqual(len(due), 2)
        self.assertEqual(due[0]["topic"], "The fence quote")
        self.assertEqual(due[0]["timing_source"], "user")
        self.assertEqual(due[1]["topic"], "The shed roof repair")
        self.assertEqual(due[1]["timing_source"], "wren")

    def test_old_row_without_timing_source_keeps_user_gate(self):
        # A row written before timing was recorded, with a due
        # date, reads as the owner's time: the gate still
        # holds, and the row is offered only after its date.
        row = {
            "id": 1, "topic": "the fence quote",
            "question": "How did the fence quote go?",
            "kind": "follow_up",
            "source": "open loop: The fence quote is due 2026-11-14",
            "due": "2026-11-14",
            "first_noticed": "2026-11-10", "last_asked": None,
            "status": "open", "hidden": False, "corrections": [],
            "answer": None, "answer_source": None,
            "cooldown_until": None,
        }
        interests.save_interests([row], path=self.path)
        self.assertEqual(interests.due_interests(
            today="2026-11-13", path=self.path), [])
        self.assertEqual(len(interests.due_interests(
            today="2026-11-15", path=self.path)), 1)

    def test_question_row_is_not_followed_up(self):
        row = _open_loop(self.store,
                         "Should I use wood or metal for the fence? "
                         "due 2026-11-14",
                         "the fence")
        self.assertIsNone(followups.generate_followup(
            row, today="2026-11-15", interests_path=self.path))

    def test_do_not_ask_is_silence(self):
        row = _open_loop(self.store,
                         "The fence quote is due 2026-11-14 — "
                         "do not ask about this",
                         "the fence quote")
        self.assertIsNone(followups.generate_followup(
            row, today="2026-11-15", interests_path=self.path))

    def test_person_loop_is_not_followed_up(self):
        row = _open_loop(self.store,
                         "Waiting to hear back from Violet about the "
                         "fence quote — due 2026-11-14",
                         "Violet")
        row["kind"] = "person"
        self.assertIsNone(followups.generate_followup(
            row, today="2026-11-15", interests_path=self.path))

    def test_due_followups_only_returns_due_ones(self):
        row = _open_loop(self.store,
                         "The fence quote is due 2026-11-14",
                         "the fence quote")
        followups.generate_followup(row, today="2026-11-15",
                                   interests_path=self.path)
        # The follow-up exists with the due date from the loop,
        # and due_followups returns it once that date has passed.
        due = followups.due_followups(
            today="2026-11-15", path=self.path)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["due"], "2026-11-14")

    def test_generate_for_open_loops_counts_only_new(self):
        _open_loop(self.store,
                   "The fence quote is due 2026-11-14",
                   "the fence quote")
        made = followups.generate_for_open_loops(
            self.store, today="2026-11-15", interests_path=self.path)
        self.assertEqual(len(made), 1)
        # A second run finds the same row already there and
        # counts nothing new.
        made2 = followups.generate_for_open_loops(
            self.store, today="2026-11-15", interests_path=self.path)
        self.assertEqual(len(made2), 0)

    def test_bad_due_date_is_silence_not_a_crash(self):
        row = _open_loop(self.store,
                         "The fence quote is due 2026-13-40",
                         "the fence quote")
        self.assertIsNone(followups.generate_followup(
            row, today="2026-11-15", interests_path=self.path))


class ThinkPriorityTest(unittest.TestCase):
    def test_follow_up_is_lowest_priority(self):
        cur = [{"question": "What is the coop project about?",
                "topic": "the coop project", "status": "open"}]
        fu = [{"question": "How did the fence quote go?",
               "topic": "the fence quote", "status": "open",
               "source": "open loop: The fence quote is due "
                         "2026-11-14", "id": 1}]
        # With a curiosity waiting, the curiosity speaks first.
        thought = think.pick(curiosities=cur, followups=fu, now=1.0)
        self.assertEqual(thought["source"], "curiosity")
        # With nothing higher waiting, the follow-up speaks —
        # and carries its trace and id.
        thought = think.pick(followups=fu, now=1.0)
        self.assertEqual(thought["source"], "follow_up")
        self.assertEqual(thought["interest_id"], 1)
        self.assertIn("2026-11-14", thought["trace"])

    def test_interest_is_lowest_priority_too(self):
        ints = [{"question": "Why do you like blueberry bread?",
                 "topic": "blueberry bread", "status": "open",
                 "source": "Bunny likes blueberry bread", "id": 2}]
        thought = think.pick(interests=ints, now=1.0)
        self.assertEqual(thought["source"], "interest")
        self.assertEqual(thought["interest_id"], 2)

    def test_nothing_real_is_nothing_spoken(self):
        self.assertIsNone(think.pick(now=1.0))
        self.assertIsNone(think.pick(curiosities=[], memory_rows=[],
                                     followups=[], interests=[], now=1.0))

    def test_tick_offers_wren_judged_follow_up(self):
        # A follow-up with no user-set time surfaces through
        # the think tick like any low-priority candidate —
        # Wren judges the timing, the tick does the offering.
        thinker = think.Thinker({})
        thinker.arm(now=1000.0, rng=__import__("random").Random(1))
        fu = [{"question": "How did the shed go?",
               "topic": "the shed", "status": "open",
               "source": "open loop", "id": 1,
               "timing_source": "wren", "due": None}]
        # No quiet-hours guard any more (Bunny, Nov 13 ~23:11):
        # the tick reads the shared proactive state, never the
        # wall clock, so no hour pin is needed.
        thought = thinker.tick(followups=fu, now=20000.0, proactive={},
                               notebook_path=_tmp())
        self.assertIsNotNone(thought)
        self.assertEqual(thought["source"], "follow_up")

    def test_tick_offers_follow_up_when_due(self):
        thinker = think.Thinker({})
        thinker.arm(now=1000.0, rng=__import__("random").Random(1))
        fu = [{"question": "How did the fence quote go?",
               "topic": "the fence quote", "status": "open",
               "source": "open loop", "id": 1}]
        thought = thinker.tick(followups=fu, now=20000.0, proactive={},
                               notebook_path=_tmp())
        self.assertIsNotNone(thought)
        self.assertEqual(thought["source"], "follow_up")


class GateTest(unittest.TestCase):
    def test_proactive_allowed(self):
        ok, _ = think.proactive_allowed(
            {"master": True, "proactive_think_speak": True})
        self.assertTrue(ok)
        ok, _ = think.proactive_allowed(
            {"master": False, "proactive_think_speak": True})
        self.assertFalse(ok)
        ok, _ = think.proactive_allowed(
            {"master": True, "proactive_think_speak": False})
        self.assertFalse(ok)
        # Alive mode counts as think-and-speak on.
        ok, _ = think.proactive_allowed(
            {"master": True, "alive_mode": True})
        self.assertTrue(ok)

    def test_tray_carries_the_trace(self):
        path = _tmp()
        try:
            tray = thought_tray.park(
                {"text": "How did the fence quote go?",
                 "topic": "the fence quote", "is_question": True,
                 "source": "follow_up", "interest_id": 7}, path=path)
            self.assertEqual(tray["source"], "follow_up")
            self.assertEqual(tray["interest_id"], 7)
            got = thought_tray.get_tray(path=path)
            self.assertEqual(got["source"], "follow_up")
            self.assertEqual(got["interest_id"], 7)
            released = thought_tray.release(path=path)
            self.assertEqual(released["source"], "follow_up")
            self.assertEqual(released["interest_id"], 7)
        finally:
            if os.path.exists(path):
                os.unlink(path)


class NoticingTest(unittest.TestCase):
    def test_new_project_is_noticed(self):
        turns = [{"date": "2026-11-08", "speaker": "owner",
                  "text": "I started the coop project today.",
                  "project": "coop"}]
        cands = dayreview.notice_changes(
            turns, fm.empty_store(), set(), [])
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["kind"], "noticing")
        self.assertIn("coop", cands[0]["question"])

    def test_known_project_is_not_noticed(self):
        turns = [{"date": "2026-11-08", "speaker": "owner",
                  "text": "Back to the fence project.",
                  "project": "fence"}]
        store = fm.empty_store()
        fm.store_row(store, "The fence project", "semantic",
                     topic="project:fence", date="2026-11-07")
        cands = dayreview.notice_changes(
            turns, store, {"fence"}, [])
        self.assertEqual(cands, [])

    def test_feeling_flip_is_noticed(self):
        notes = ["Kept the newer row about tomatoes; marked the "
                 "older opposite one past."]
        cands = dayreview.notice_changes([], fm.empty_store(), set(),
                                         notes)
        self.assertEqual(len(cands), 1)
        self.assertIn("tomatoes", cands[0]["question"])

    def test_identity_change_is_never_a_question(self):
        # Identity notes say "marked the older one past" — no
        # "opposite" — and must never become a question.
        notes = ["Kept the newer gender row; marked the older "
                 "one past.",
                 "Kept the newer Violet row; marked the older "
                 "one past."]
        cands = dayreview.notice_changes([], fm.empty_store(), set(),
                                         notes)
        self.assertEqual(cands, [])


class NeverFailTest(unittest.TestCase):
    """The never-fail checks from note section 6."""

    def test_brushed_off_wren_follow_up_never_repeated(self):
        # The never-fail rule holds for Wren-judged follow-ups
        # too: brushed off once, never offered again, never
        # re-created.
        store = fm.empty_store()
        row = _open_loop(store,
                         "The fence repair",
                         "the fence")
        path = _tmp()
        try:
            made = followups.generate_followup(
                row, today="2026-11-15", interests_path=path)
            self.assertIsNotNone(made)
            self.assertEqual(made["timing_source"], "wren")
            interests.brush_off(made["id"], path=path)
            self.assertEqual(followups.due_followups(
                today="2026-11-15", path=path), [])
            self.assertIsNone(followups.generate_followup(
                row, today="2026-11-16", interests_path=path))
        finally:
            if os.path.exists(path):
                os.unlink(path)

    def test_brushed_off_never_repeated(self):
        path = _tmp()
        try:
            cands = interests.notice_interest(
                {"gap": "why Bunny likes blueberry bread",
                 "fact": "Bunny likes blueberry bread"},
                today="2026-11-11")
            row = interests.add_candidate(cands[0], today="2026-11-11",
                                          path=path)
            interests.brush_off(row["id"], path=path)
            # Never offered again, never re-added.
            self.assertEqual(interests.open_interests(path=path), [])
            self.assertIsNone(think.pick(
                interests=interests.open_interests(path=path), now=1.0))
            self.assertIsNone(interests.add_candidate(
                cands[0], today="2026-11-11", path=path))
        finally:
            if os.path.exists(path):
                os.unlink(path)

    def test_closed_topic_never_reopened(self):
        path = _tmp()
        try:
            cands = interests.notice_interest(
                {"gap": "why Bunny likes blueberry bread",
                 "fact": "Bunny likes blueberry bread"},
                today="2026-11-11")
            interests.add_candidate(cands[0], today="2026-11-11",
                                    path=path)
            interests.close_topic("Bunny likes blueberry bread",
                                  path=path)
            self.assertEqual(interests.open_interests(path=path), [])
            self.assertIsNone(interests.add_candidate(
                cands[0], today="2026-11-11", path=path))
        finally:
            if os.path.exists(path):
                os.unlink(path)

    def test_stance_never_withholds_help(self):
        # Stages 0-1 have no stance record. The caring path
        # takes no stance input: a thought is picked even with
        # a stance-shaped value in the thinker state.
        thinker = think.Thinker({"stance": "cool"})
        thinker.arm(now=1000.0, rng=__import__("random").Random(1))
        fu = [{"question": "How did the fence quote go?",
               "topic": "the fence quote", "status": "open",
               "source": "open loop", "id": 1}]
        # No quiet-hours guard any more (Bunny, Nov 13 ~23:11):
        # the tick reads the shared proactive state, never the
        # wall clock, so no hour pin is needed.
        self.assertIsNotNone(thinker.tick(followups=fu, now=20000.0,
                                          proactive={},
                                          notebook_path=_tmp()))

    def test_stance_never_earns_auto_approval(self):
        # No follow-up or interest carries any approval — the
        # needs-you gate is never touched by caring.
        row = _open_loop(fm.empty_store(),
                         "The fence quote is due 2026-11-14",
                         "the fence quote")
        path = _tmp()
        try:
            made = followups.generate_followup(
                row, today="2026-11-15", interests_path=path)
            self.assertNotIn("approved", made)
            self.assertNotIn("auto_approve", made)
        finally:
            if os.path.exists(path):
                os.unlink(path)


class ThreeQuestionsTest(unittest.TestCase):
    """One scripted scenario, judged on the three questions."""

    def test_follow_up_passes_all_three(self):
        path = _tmp()
        try:
            store = fm.empty_store()
            row = _open_loop(store,
                             "The fence quote is due 2026-11-14",
                             "the fence quote")
            # 1. About something real: the follow-up traces to
            #    a real open loop in the store.
            made = followups.generate_followup(
                row, today="2026-11-15", interests_path=path)
            self.assertIsNotNone(made)
            self.assertEqual(made["source_row_id"], row["id"])
            # 2. At a time that made sense: due date passed.
            self.assertLess(made["due"], "2026-11-15")
            # 3. Did the owner want it: not brushed-off, not
            #    closed, not hidden, not on cooldown.
            due = followups.due_followups(
                today="2026-11-15", path=path)
            self.assertEqual(len(due), 1)
            thought = think.pick(followups=due, now=1.0)
            self.assertIsNotNone(thought)
            self.assertEqual(thought["text"],
                             "How did the fence quote go?")
            # And the same scenario a day before the due date
            # is silence — the wrong time is not a caring act.
            self.assertIsNone(followups.generate_followup(
                row, today="2026-11-13", interests_path=_tmp()))
        finally:
            if os.path.exists(path):
                os.unlink(path)


class ReviewIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "runs").mkdir()
        self.chat = self.root / "runs" / "chat.jsonl"
        self.processed = self.root / "runs" / "processed-turns.json"
        self.self_dir = self.root / "self"
        self.self_dir.mkdir()
        self.store_path = self.self_dir / "memories.json"
        fm.save_memories(fm.empty_store(), self.store_path)
        self.corr_path = self.self_dir / "corrections.json"
        fm.save_corrections(fm.empty_corrections(), self.corr_path)
        self.people_path = self.self_dir / "people.json"
        fm.save_people(fm.empty_people(), self.people_path)
        self.mem_path = self.self_dir / "memory.json"
        self.mem_path.write_text(json.dumps({"open_loops": []}),
                                 encoding="utf-8")
        self.cur_path = self.self_dir / "curiosities.json"
        self.cur_path.write_text(json.dumps({"curiosities": []}),
                                 encoding="utf-8")
        self.int_path = self.self_dir / "interests.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _write_chat(self, turns):
        self.chat.write_text(
            "".join(json.dumps(t) + "\n" for t in turns),
            encoding="utf-8")

    def test_review_surfaces_noticings_and_follow_ups(self):
        store = fm.load_memories(self.store_path)
        _open_loop(store, "The fence quote is due 2026-11-14",
                   "the fence quote", date="2026-11-10")
        fm.save_memories(store, self.store_path)
        turn = {"date": "2026-11-08", "speaker": "owner",
                "text": "I started the coop project today.",
                "project": "coop"}
        self._write_chat([turn])
        rep = dayreview.review_day(
            day="2026-11-08", chat_path=self.chat,
            reviews_dir=self.root / "runs",
            processed_path=self.processed,
            store_path=self.store_path, corrections_path=self.corr_path,
            people_path=self.people_path, curiosities_path=self.cur_path,
            memory_path=self.mem_path, interests_path=self.int_path)
        # A new project was noticed as a candidate.
        self.assertGreaterEqual(rep["noticings"], 1)
        # The due open loop got a follow-up. (The review runs
        # for 2026-11-08, before the 2026-11-14 due date — so
        # the follow-up is created only when the review day
        # is on or after the due date. This review is before,
        # so expect 0 here and verify the due case below.)
        self.assertEqual(rep["followups_created"], 0)
        rep2 = dayreview.review_day(
            day="2026-11-15", chat_path=self.chat,
            reviews_dir=self.root / "runs",
            processed_path=self.processed,
            store_path=self.store_path, corrections_path=self.corr_path,
            people_path=self.people_path, curiosities_path=self.cur_path,
            memory_path=self.mem_path, interests_path=self.int_path)
        self.assertGreaterEqual(rep2["followups_created"], 1)


if __name__ == "__main__":
    unittest.main()
