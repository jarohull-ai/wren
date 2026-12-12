"""Owner recognition — the safe version (Stage 5 S7).

Wren knows it is the owner sitting down, and knows trusted
people too — without stored face or voice prints. The
coordinator ties the talker check, the voice separator's
mark_owner, and the face tracker's mark_owner together.

Stdlib unittest only. No sherpa-onnx, no mic, no camera,
no real voices or faces here: the separator is fed fake
unit-vector embeddings, the face tracker is fed fake boxes,
and the talker is a fresh TalkerTracker (or a temp
talker.json) — nothing touches the real self/ tree.
"""

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import owner_recognition as ownmod  # noqa: E402
from tools import people_session as psmod  # noqa: E402
from tools import room_vision as rvmod  # noqa: E402
from tools import speaker as speakermod  # noqa: E402
from tools.speaker import TalkerTracker  # noqa: E402
from tools.voice_embedding import EmbeddingVoiceSeparator  # noqa: E402


def _norm(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


E_A = _norm([1.0, 0.0, 0.0])
E_B = _norm([0.0, 1.0, 0.0])


def _two_voice_separator():
    """A separator with Guest Voice 1 (E_A) and Guest Voice 2
    (E_B) already labelled, session running."""
    sep = EmbeddingVoiceSeparator()
    sep.start()
    label1, _ = sep.label_embedding(E_A, 2.0)
    label2, _ = sep.label_embedding(E_B, 2.0)
    assert label1 == "Guest Voice 1"
    assert label2 == "Guest Voice 2"
    return sep


def _faces(*boxes):
    """A running face tracker with the given boxes fed."""
    tracker = psmod.SessionPeopleTracker()
    tracker.start()
    tracker.update(list(boxes))
    return tracker


class TestDeviceDefault(unittest.TestCase):
    def test_typed_counts_as_owner(self):
        rec = ownmod.OwnerRecognition(talker=TalkerTracker())
        changed, _reply, speaker = rec.typed("hello there")
        self.assertFalse(changed)
        self.assertEqual(speaker, "owner")

    def test_listen_button_counts_as_owner_without_separation(self):
        rec = ownmod.OwnerRecognition(talker=TalkerTracker())
        heard = rec.hear("hello there", label=None,
                         source="listen_button")
        self.assertEqual(heard["speaker"], "owner")
        self.assertIsNone(heard["reply"])

    def test_cli_listen_counts_as_owner_without_separation(self):
        rec = ownmod.OwnerRecognition(talker=TalkerTracker())
        heard = rec.hear("hello there", label=None,
                         source="cli_listen")
        self.assertEqual(heard["speaker"], "owner")

    def test_handsfree_without_separation_is_a_guest_turn(self):
        # The microphone is open and anyone in the room may
        # speak: with no voice label, a heard phrase is never
        # the owner's facts.
        rec = ownmod.OwnerRecognition(talker=TalkerTracker())
        heard = rec.hear("hello there", label=None,
                         source="handsfree")
        self.assertEqual(heard["speaker"], "guest")

    def test_handsfree_uncertain_is_a_guest_turn(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        heard = rec.hear("hello there", label="uncertain",
                         source="handsfree")
        self.assertEqual(heard["speaker"], "guest")


class TestItsMeVoiceBinding(unittest.TestCase):
    def test_its_me_binds_the_voice_label(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        heard = rec.hear("it's me", label="Guest Voice 1",
                         source="listen_button")
        self.assertEqual(heard["speaker"], "owner")
        self.assertEqual(heard["bound_voice"], "Guest Voice 1")
        self.assertEqual(sep.owner_label, "Guest Voice 1")
        self.assertIn("Guest Voice 1 is you for this session",
                      heard["reply"])
        self.assertEqual(heard["display"],
                         "Guest Voice 1 — Owner (this session)")

    def test_other_voice_is_a_guest_once_the_owner_is_bound(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        rec.hear("it's me", label="Guest Voice 1",
                 source="listen_button")
        heard = rec.hear("hello there", label="Guest Voice 2",
                         source="listen_button")
        self.assertEqual(heard["speaker"], "guest")
        heard = rec.hear("hello there", label="Guest Voice 2",
                         source="handsfree")
        self.assertEqual(heard["speaker"], "guest")

    def test_owner_voice_is_the_owner_in_handsfree(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        rec.hear("it's me", label="Guest Voice 1",
                 source="listen_button")
        heard = rec.hear("hello there", label="Guest Voice 1",
                         source="handsfree")
        self.assertEqual(heard["speaker"], "owner")

    def test_its_me_without_a_separator_still_counts_as_owner(self):
        rec = ownmod.OwnerRecognition(talker=TalkerTracker())
        heard = rec.hear("it's me", label=None,
                         source="listen_button")
        self.assertEqual(heard["speaker"], "owner")
        self.assertIsNone(heard["bound_voice"])
        self.assertIn("talking to you", heard["reply"])

    def test_its_me_with_an_uncertain_label_binds_no_voice(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        heard = rec.hear("it's me", label="uncertain",
                         source="listen_button")
        self.assertEqual(heard["speaker"], "owner")
        self.assertIsNone(heard["bound_voice"])
        self.assertIsNone(sep.owner_label)

    def test_end_session_forgets_the_owner_voice(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        rec.hear("it's me", label="Guest Voice 1",
                 source="listen_button")
        self.assertEqual(sep.owner_label, "Guest Voice 1")
        sep.end_session()
        self.assertIsNone(sep.owner_label)
        self.assertEqual(sep.display_label("Guest Voice 1"),
                         "Guest Voice 1")

    def test_bind_voice_directly(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        self.assertEqual(rec.bind_voice("Guest Voice 2"),
                         "Guest Voice 2")
        self.assertEqual(sep.owner_label, "Guest Voice 2")
        self.assertIsNone(rec.bind_voice("uncertain"))
        self.assertIsNone(rec.bind_voice("Guest Voice 9"))


class TestItsMeFaceBinding(unittest.TestCase):
    def test_one_face_binds_directly(self):
        tracker = _faces((100, 100, 50, 50))
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      faces=tracker)
        changed, reply, speaker = rec.typed("it's me")
        self.assertTrue(changed)
        self.assertEqual(speaker, "owner")
        self.assertEqual(tracker.owner_label, "Face 1")
        self.assertIn("Face 1 is you for this session too", reply)
        self.assertEqual(tracker.display_label("Face 1"),
                         "Face 1 — Owner (this session)")

    def test_several_faces_asks_which_one(self):
        tracker = _faces((100, 100, 50, 50), (300, 100, 50, 50))
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      faces=tracker)
        changed, reply, _speaker = rec.typed("it's me")
        self.assertTrue(changed)
        self.assertIsNone(tracker.owner_label)
        self.assertEqual(rec.pending_face_question,
                         ["Face 1", "Face 2"])
        self.assertIn("which one are you", reply)

    def test_face_answer_binds_the_named_face(self):
        tracker = _faces((100, 100, 50, 50), (300, 100, 50, 50))
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      faces=tracker)
        rec.typed("it's me")
        changed, reply, speaker = rec.typed("Face 2")
        self.assertTrue(changed)
        self.assertEqual(speaker, "owner")
        self.assertEqual(tracker.owner_label, "Face 2")
        self.assertIn("Face 2 is you for this session only", reply)
        self.assertIsNone(rec.pending_face_question)

    def test_face_answer_the_left_one(self):
        tracker = _faces((100, 100, 50, 50), (300, 100, 50, 50))
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      faces=tracker)
        rec.typed("it's me")
        _changed, _reply, _speaker = rec.typed("the left one")
        self.assertEqual(tracker.owner_label, "Face 1")

    def test_face_answer_no_drops_the_question(self):
        tracker = _faces((100, 100, 50, 50), (300, 100, 50, 50))
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      faces=tracker)
        rec.typed("it's me")
        changed, reply, _speaker = rec.typed("no")
        self.assertTrue(changed)
        self.assertIsNone(tracker.owner_label)
        self.assertIsNone(rec.pending_face_question)
        self.assertIn("no face linked", reply)

    def test_face_answer_that_is_not_an_answer_flows_on(self):
        tracker = _faces((100, 100, 50, 50), (300, 100, 50, 50))
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      faces=tracker)
        rec.typed("it's me")
        changed, _reply, _speaker = rec.typed("what time is it")
        self.assertFalse(changed)
        self.assertIsNotNone(rec.pending_face_question)

    def test_end_session_forgets_the_owner_face(self):
        tracker = _faces((100, 100, 50, 50))
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      faces=tracker)
        rec.typed("it's me")
        self.assertEqual(tracker.owner_label, "Face 1")
        tracker.end_session()
        self.assertIsNone(tracker.owner_label)
        self.assertEqual(tracker.display_label("Face 1"), "Face 1")

    def test_no_faces_in_view_binds_nothing(self):
        tracker = psmod.SessionPeopleTracker()
        tracker.start()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      faces=tracker)
        changed, _reply, _speaker = rec.typed("it's me")
        self.assertTrue(changed)
        self.assertIsNone(tracker.owner_label)


class TestFaceTrackerOwnerMark(unittest.TestCase):
    def test_mark_owner_contract(self):
        tracker = psmod.SessionPeopleTracker()
        # Inactive: nothing binds.
        self.assertFalse(tracker.mark_owner("Face 1"))
        tracker.start()
        tracker.update([(100, 100, 50, 50)])
        self.assertFalse(tracker.mark_owner("Face 9"))
        self.assertFalse(tracker.mark_owner(None))
        self.assertTrue(tracker.mark_owner("Face 1"))
        self.assertEqual(tracker.owner_label, "Face 1")
        # A new session forgets the mark.
        tracker.start()
        self.assertIsNone(tracker.owner_label)


class TestTalkerInterplay(unittest.TestCase):
    def test_named_other_wins_over_the_device_default(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        changed, reply, speaker = rec.typed("talking as Violet")
        self.assertTrue(changed)
        self.assertEqual(speaker, "guest")
        self.assertIn("Violet is talking now", reply)
        # Even the owner's voice label does not override a
        # stated talker: Violet is talking, not the owner.
        heard = rec.hear("hello there", label="Guest Voice 1",
                         source="listen_button")
        self.assertEqual(heard["speaker"], "guest")

    def test_that_is_me_again_restores_the_owner(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        rec.typed("talking as Violet")
        changed, _reply, speaker = rec.typed("that is me again")
        self.assertTrue(changed)
        self.assertEqual(speaker, "owner")
        heard = rec.hear("hello there", label="Guest Voice 1",
                         source="listen_button")
        self.assertEqual(heard["speaker"], "owner")

    def test_heard_guest_announcement_sets_the_talker(self):
        rec = ownmod.OwnerRecognition(talker=TalkerTracker())
        heard = rec.hear("this is Violet speaking", label=None,
                         source="handsfree")
        self.assertEqual(heard["speaker"], "guest")
        self.assertIn("Violet is talking now", heard["reply"])

    def test_speaker_for_learn_follows_the_last_heard_turn(self):
        sep = _two_voice_separator()
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep)
        self.assertEqual(rec.speaker_for_learn(), "owner")
        rec.hear("it's me", label="Guest Voice 1",
                 source="listen_button")
        rec.hear("hello", label="Guest Voice 2",
                 source="handsfree")
        self.assertEqual(rec.speaker_for_learn(), "guest")
        rec.hear("hello", label="Guest Voice 1",
                 source="handsfree")
        self.assertEqual(rec.speaker_for_learn(), "owner")


class TestNoPersistence(unittest.TestCase):
    def test_bindings_are_never_written_to_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            talker_path = tmp / "talker.json"
            sep = _two_voice_separator()
            tracker = _faces((100, 100, 50, 50))
            rec = ownmod.OwnerRecognition(
                talker_path=str(talker_path), separator=sep,
                faces=tracker)
            rec.hear("it's me", label="Guest Voice 1",
                     source="listen_button")
            rec.typed("it's me")
            # The only file the coordinator's talker handling
            # may write is talker.json — role + name only,
            # never a voice or face label.
            written = sorted(p.name for p in tmp.iterdir())
            self.assertEqual(written, ["talker.json"])
            data = json.loads(talker_path.read_text(
                encoding="utf-8"))
            self.assertEqual(sorted(data.keys()),
                             ["name", "role"])
            self.assertNotIn("Guest Voice", json.dumps(data))
            self.assertNotIn("Face", json.dumps(data))

    def test_end_session_drops_a_pending_face_question(self):
        tracker = _faces((100, 100, 50, 50), (300, 100, 50, 50))
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      faces=tracker)
        rec.typed("it's me")
        self.assertIsNotNone(rec.pending_face_question)
        rec.end_session()
        self.assertIsNone(rec.pending_face_question)


class TestStatusAndNoBackend(unittest.TestCase):
    def test_status_without_a_backend(self):
        rec = ownmod.OwnerRecognition(talker=TalkerTracker())
        st = rec.status()
        self.assertIn("voice separation not running", st["status"])
        self.assertIn("no faces in view", st["status"])
        self.assertFalse(st["separation_running"])
        self.assertIsNone(st["owner_voice"])
        self.assertIsNone(st["owner_face"])

    def test_status_with_bindings(self):
        sep = _two_voice_separator()
        tracker = _faces((100, 100, 50, 50))
        rec = ownmod.OwnerRecognition(talker=TalkerTracker(),
                                      separator=sep, faces=tracker)
        rec.hear("it's me", label="Guest Voice 1",
                 source="listen_button")
        rec.typed("it's me")
        st = rec.status()
        self.assertEqual(st["owner_voice"], "Guest Voice 1")
        self.assertEqual(st["owner_face"], "Face 1")
        self.assertIn("owner voice: Guest Voice 1", st["status"])
        self.assertIn("owner face: Face 1", st["status"])

    def test_hear_never_raises(self):
        rec = ownmod.OwnerRecognition(talker=TalkerTracker())
        heard = rec.hear(None, label=None, source="bogus")
        self.assertEqual(heard["speaker"], "guest")
        self.assertIsNone(heard["reply"])


class TestRoomVisionDisplay(unittest.TestCase):
    def test_display_faces_show_the_owner_face(self):
        vision = rvmod.RoomVision(
            switches={"camera": True, "people_tracker": True})
        vision.start_session()
        vision.feed_frame(
            boxes=[(100, 100, 50, 50), (300, 100, 50, 50)],
            switches={"camera": True, "people_tracker": True})
        self.assertEqual(vision.faces_now(), ["Face 1", "Face 2"])
        # Nov 28, V40.2 — the display shows Person labels for
        # unnamed faces (Q1: "Person 1 / Person 2 in-session");
        # only the raw labels stay "Face N".
        self.assertEqual(vision.display_faces_now(),
                         ["Person 1", "Person 2"])
        vision.tracker.mark_owner("Face 2")
        self.assertEqual(vision.display_faces_now(),
                         ["Person 1",
                          "Person 2 — Owner (this session)"])
        # Triggers keep the raw labels — only the display
        # changes.
        self.assertEqual(vision.faces_now(), ["Face 1", "Face 2"])
        self.assertIn("Person 2 — Owner (this session)",
                      vision.status()["faces_display"])


class TestChatTurnDelegation(unittest.TestCase):
    def test_its_me_through_chat_turn_binds_the_face(self):
        from gui import chat as chatmod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            paths = {
                "store": str(tmp / "memories.json"),
                "people": str(tmp / "people.json"),
                "profile": str(tmp / "profile.json"),
                "corrections": str(tmp / "corrections.json"),
                "chat_log": str(tmp / "chat.jsonl"),
            }
            tracker = _faces((100, 100, 50, 50))
            talker_path = tmp / "talker.json"
            rec = ownmod.OwnerRecognition(
                talker_path=str(talker_path), faces=tracker)
            result = chatmod.chat_turn("it's me", paths=paths,
                                      owner_rec=rec)
            self.assertTrue(result["ok"])
            self.assertIn("Face 1 is you for this session too",
                          result["reply"])
            self.assertEqual(tracker.owner_label, "Face 1")

    def test_chat_turn_without_owner_rec_is_unchanged(self):
        from gui import chat as chatmod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            paths = {
                "store": str(tmp / "memories.json"),
                "people": str(tmp / "people.json"),
                "profile": str(tmp / "profile.json"),
                "corrections": str(tmp / "corrections.json"),
                "chat_log": str(tmp / "chat.jsonl"),
            }
            result = chatmod.chat_turn("hello there", paths=paths)
            self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()
