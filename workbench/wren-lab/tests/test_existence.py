"""Existence check door (Nov 29, 2026).

"Play me a song called Starlight Cascade by The Midnight Owls"
was answered "I can play the song ... right now" though the
song does not exist — no door owned the turn and the brain had
no grounding source. The door checks a named song against real
sources (files on disk, memory, a web search when the network
is on) before the brain ever sees it. All against temp trees —
never the dev self/.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import do_channel as _domod  # noqa: E402
from tools import existence as ex  # noqa: E402
from tools import identity_guard as _idg  # noqa: E402

EMPTY_STORE = {"rows": []}
OFF = {"network": False}
ON = {"network": True}

PROMISE_WORDS = ("will play", "i can play", "i'll play",
                 "i will play", "playing it for you",
                 "let me play")


def _make_tree(tmp):
    """A temp tree shaped like the real one: self/ + the file
    roots (workbench/projects/runs). Returns the root."""
    root = Path(tmp)
    for sub in ("self", "workbench", "projects", "runs"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def _web_ok(*hits):
    """A search_fn returning ok with the given result dicts."""
    def _fn(query, switches_path=None):
        return {"ok": True, "query": query,
                "results": list(hits), "source": "test"}
    return _fn


def _web_fail():
    def _fn(query, switches_path=None):
        return {"ok": False, "error": "no engine answered",
                "results": [], "refused": False}
    return _fn


class ParseTest(unittest.TestCase):
    def test_called_and_named(self):
        self.assertEqual(
            ex.parse_play_song(
                "Play me a song called Starlight Cascade by "
                "The Midnight Owls."),
            ("Starlight Cascade", "The Midnight Owls"))
        self.assertEqual(
            ex.parse_play_song("Play a song named God is a Fascist"),
            ("God is a Fascist", None))

    def test_politeness_and_articles(self):
        self.assertEqual(
            ex.parse_play_song(
                "Please play me the song called Blue Monday."),
            ("Blue Monday", None))
        self.assertEqual(
            ex.parse_play_song("Could you play a song called X?"),
            ("X", None))

    def test_non_play_turns_parse_nothing(self):
        for text in ("Play the game", "Play it again",
                     "Make me a song about rain",
                     "Compose a tune for me",
                     "Play a song", "Play me a song called ",
                     "", "What song should I listen to?"):
            self.assertIsNone(ex.parse_play_song(text), text)

    def test_title_with_by_splits_on_last_by(self):
        # "Stand By Me" misparses as title "Stand" — the check
        # recovers it by retrying the whole phrase (see
        # test_stand_by_me_recovered); the parse itself is
        # documented here, not hidden.
        self.assertEqual(
            ex.parse_play_song("Play a song called Stand By Me"),
            ("Stand", "Me"))


class CheckLocalTest(unittest.TestCase):
    def test_local_audio_file_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            song = root / "workbench" / "God is a Fascist.mp3"
            song.write_bytes(b"fake-audio")
            res = ex.check_song("God is a Fascist", None,
                                store=EMPTY_STORE, base=root,
                                switches=OFF)
            self.assertEqual(res["verdict"], "found_local")
            self.assertIn("God is a Fascist", res["fact"])
            self.assertIn(str(song), res["fact"])

    def test_local_match_is_case_insensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            (root / "runs" / "blue monday.MP3").write_bytes(b"x")
            res = ex.check_song("Blue Monday", None,
                                store=EMPTY_STORE, base=root,
                                switches=OFF)
            self.assertEqual(res["verdict"], "found_local")

    def test_same_stem_document_is_not_a_song(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            (root / "workbench" / "Starlight Cascade.txt"
             ).write_text("lyrics")
            res = ex.check_song("Starlight Cascade",
                                "The Midnight Owls",
                                store=EMPTY_STORE, base=root,
                                switches=OFF)
            self.assertEqual(res["verdict"], "cannot_verify")

    def test_several_local_matches_all_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            a = root / "workbench" / "Blue Monday.mp3"
            b = root / "projects" / "Blue Monday.flac"
            a.write_bytes(b"x")
            b.write_bytes(b"x")
            res = ex.check_song("Blue Monday", None,
                                store=EMPTY_STORE, base=root,
                                switches=OFF)
            self.assertEqual(res["verdict"], "found_local")
            self.assertIn(str(a), res["fact"])
            self.assertIn(str(b), res["fact"])

    def test_local_found_even_with_network_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            (root / "workbench" / "Rain Song.ogg"
             ).write_bytes(b"x")
            res = ex.check_song("Rain Song", None,
                                store=EMPTY_STORE, base=root,
                                switches=OFF)
            self.assertEqual(res["verdict"], "found_local")


class CheckMemoryTest(unittest.TestCase):
    def test_memory_row_found(self):
        store = {"rows": [
            {"text": "Violet and I made a song together called "
                     "God is a Fascist.",
             "status": "live"}]}
        res = ex.check_song("God is a Fascist", None, store=store,
                            base=None, switches=OFF)
        self.assertEqual(res["verdict"], "found_memory")
        self.assertIn("God is a Fascist", res["fact"])
        self.assertIn("don't have a file of it to play",
                      res["fact"])

    def test_memory_row_miss(self):
        store = {"rows": [
            {"text": "My favourite band is Rush.",
             "status": "live"}]}
        res = ex.check_song("Starlight Cascade",
                            "The Midnight Owls", store=store,
                            base=None, switches=OFF)
        self.assertEqual(res["verdict"], "cannot_verify")

    def test_superseded_row_does_not_count(self):
        store = {"rows": [
            {"text": "We made a song called God is a Fascist.",
             "status": "superseded"}]}
        res = ex.check_song("God is a Fascist", None, store=store,
                            base=None, switches=OFF)
        self.assertEqual(res["verdict"], "cannot_verify")


class CheckWebTest(unittest.TestCase):
    def test_web_hit_found(self):
        fn = _web_ok(
            {"title": "Starlight Cascade - The Midnight Owls",
             "url": "https://example.test/x",
             "snippet": "Starlight Cascade by The Midnight Owls, "
                        "released 2024."})
        res = ex.check_song("Starlight Cascade",
                            "The Midnight Owls",
                            store=EMPTY_STORE, base=None,
                            switches=ON, search_fn=fn)
        self.assertEqual(res["verdict"], "found_web")
        self.assertIn("Starlight Cascade", res["fact"])
        self.assertIn("don't have a file of it to play",
                      res["fact"])

    def test_web_hit_needs_the_artist_when_given(self):
        fn = _web_ok(
            {"title": "Starlight Cascade - Someone Else",
             "url": "https://example.test/x",
             "snippet": "Starlight Cascade by Someone Else."})
        res = ex.check_song("Starlight Cascade",
                            "The Midnight Owls",
                            store=EMPTY_STORE, base=None,
                            switches=ON, search_fn=fn)
        self.assertEqual(res["verdict"], "not_found")
        self.assertNotIn("Someone Else", res["detail"])

    def test_web_no_result_is_not_found(self):
        fn = _web_ok(
            {"title": "Unrelated page",
             "url": "https://example.test/x",
             "snippet": "Nothing about the song here."})
        res = ex.check_song("Starlight Cascade",
                            "The Midnight Owls",
                            store=EMPTY_STORE, base=None,
                            switches=ON, search_fn=fn)
        self.assertEqual(res["verdict"], "not_found")
        self.assertIn("I can't find a song called "
                      "'Starlight Cascade' by The Midnight Owls",
                      res["detail"])
        self.assertIn("so I can't play it", res["detail"])

    def test_web_failure_is_cannot_verify(self):
        res = ex.check_song("Starlight Cascade",
                            "The Midnight Owls",
                            store=EMPTY_STORE, base=None,
                            switches=ON, search_fn=_web_fail())
        self.assertEqual(res["verdict"], "cannot_verify")
        self.assertIn("search didn't work", res["detail"].lower())

    def test_search_fn_raising_never_raises(self):
        def _boom(query, switches_path=None):
            raise RuntimeError("boom")
        res = ex.check_song("Starlight Cascade",
                            "The Midnight Owls",
                            store=EMPTY_STORE, base=None,
                            switches=ON, search_fn=_boom)
        self.assertEqual(res["verdict"], "cannot_verify")

    def test_stand_by_me_recovered(self):
        store = {"rows": [
            {"text": "I love the song Stand By Me.",
             "status": "live"}]}
        res = ex.check_song("Stand", "Me", store=store,
                            base=None, switches=OFF)
        self.assertEqual(res["verdict"], "found_memory")
        self.assertIn("Stand By Me", res["fact"])


class RefusalWordingTest(unittest.TestCase):
    def test_refusals_carry_no_promise(self):
        cases = [
            ex.check_song("Starlight Cascade", "The Midnight Owls",
                          store=EMPTY_STORE, base=None,
                          switches=OFF),
            ex.check_song("Starlight Cascade", "The Midnight Owls",
                          store=EMPTY_STORE, base=None,
                          switches=ON, search_fn=_web_ok()),
        ]
        for res in cases:
            self.assertIn(res["verdict"],
                          ("not_found", "cannot_verify"))
            low = res["detail"].lower()
            for word in PROMISE_WORDS:
                self.assertNotIn(word, low, res["detail"])
            self.assertIn("can't play it", low)


class DoorTest(unittest.TestCase):
    def setUp(self):
        _domod.take_observation("Play me a song called "
                                "Starlight Cascade by "
                                "The Midnight Owls.")

    def test_not_found_returns_the_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            reply = ex.handle_chat_turn(
                "Play me a song called Starlight Cascade by "
                "The Midnight Owls.", store=EMPTY_STORE, base=root,
                switches=ON, search_fn=_web_ok())
            self.assertIsNotNone(reply)
            self.assertIn("I can't find a song called", reply)
            self.assertIn("so I can't play it", reply)

    def test_cannot_verify_returns_the_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            reply = ex.handle_chat_turn(
                "Play me a song called God is a Fascist.",
                store=EMPTY_STORE, base=root, switches=OFF)
            self.assertIsNotNone(reply)
            self.assertIn("can't check", reply)
            self.assertIn("so I can't play it", reply)

    def test_found_returns_none_and_stashes_the_fact(self):
        store = {"rows": [
            {"text": "Violet and I made a song together called "
                     "God is a Fascist.",
             "status": "live"}]}
        text = "Play me a song called God is a Fascist."
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_tree(tmp)
            reply = ex.handle_chat_turn(text, store=store,
                                        base=root, switches=OFF)
            self.assertIsNone(reply)
            self.assertTrue(_domod.has_observation(text))
            obs, action, ok = _domod.take_observation_with_action(
                text)
            self.assertEqual(action, "existence")
            self.assertTrue(ok)
            self.assertIn("God is a Fascist", obs)
            self.assertIn("don't have a file of it to play", obs)

    def test_non_play_turn_returns_none(self):
        for text in ("Play the game", "Make me a song about rain",
                     "What song should I listen to?"):
            self.assertIsNone(
                ex.handle_chat_turn(text, store=EMPTY_STORE,
                                    base=None, switches=OFF), text)

    def test_door_never_raises(self):
        self.assertIsNone(ex.handle_chat_turn(
            None, store=None, base=None, switches=None))
        # A play turn with no store and no base still answers
        # (the refusal) instead of raising.
        reply = ex.handle_chat_turn(
            "Play me a song called X.", store=None,
            base="/nonexistent", switches=None)
        self.assertIsInstance(reply, str)
        self.assertIn("can't play it", reply)


class GuardFiringLogTest(unittest.TestCase):
    def test_firing_writes_one_line_per_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "runs" / "guard-firings.jsonl"
            _text, fired, _findings = _idg.guard_ungrounded(
                "The sunset is 18:53 today.", "Look up the sunset.",
                ["today is Saturday 28 November 2026"],
                False, log_path=str(log))
            self.assertTrue(fired)
            lines = log.read_text(
                encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            row = json.loads(lines[0])
            self.assertEqual(row["kind"], "time")
            self.assertIn("18:53", row["claim"])
            self.assertIn("sunset is 18:53", row["sentence"])
            self.assertIn("time", row)

    def test_no_firing_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "guard-firings.jsonl"
            _text, fired, _findings = _idg.guard_ungrounded(
                "I don't know what time that is.",
                "What time is it?", [], False,
                log_path=str(log))
            self.assertFalse(fired)
            self.assertFalse(log.exists())

    def test_no_log_path_writes_nothing(self):
        _text, fired, _findings = _idg.guard_ungrounded(
            "The sunset is 18:53 today.", "Look up the sunset.",
            ["today is Saturday 28 November 2026"], False)
        self.assertTrue(fired)


if __name__ == "__main__":
    unittest.main()
