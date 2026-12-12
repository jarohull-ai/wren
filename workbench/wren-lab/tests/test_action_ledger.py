"""Action ledger (V40.10, Piece 1): short-term memory of what Wren
itself did and said. One entry per action, capped at 20, so Wren can
know what it just did. This is the ledger's first use (saved pictures
records its saves and deletions here); the already-did-it door that
READS the ledger is separate V40.10 work and is NOT tested here.
"""

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import action_ledger as ledger


def _store(tmp_path):
    return tmp_path / "self" / "action_ledger.json"


def test_record_and_load(tmp_path):
    entry = ledger.record(tmp_path, action="save_picture",
                          canonical="save a picture of the screen",
                          did="Saved a picture of the recipe on the screen",
                          for_whom="owner", context="", source="asked",
                          outcome="ok")
    assert entry is not None, entry
    assert entry["id"] == 1
    assert entry["action"] == "save_picture"
    assert entry["canonical"] == "save a picture of the screen"
    assert entry["did"] == "Saved a picture of the recipe on the screen"
    assert entry["for_whom"] == "owner"
    assert entry["source"] == "asked"
    assert entry["outcome"] == "ok"
    assert entry["at"] > 0
    rows = ledger.load(tmp_path)
    assert len(rows) == 1 and rows[0]["id"] == 1


def test_record_said_and_did(tmp_path):
    entry = ledger.record(tmp_path, action="count_off",
                          canonical="say I am here (roll call)",
                          said="I'm here", for_whom="room",
                          context="room:count_off", source="asked",
                          outcome="ok")
    assert entry["said"] == "I'm here"
    assert entry["did"] is None
    assert entry["context"] == "room:count_off"


def test_record_no_action_is_nothing(tmp_path):
    assert ledger.record(tmp_path, action="") is None
    assert ledger.record(tmp_path, action="   ") is None
    assert ledger.load(tmp_path) == []


def test_text_capped_at_200_chars(tmp_path):
    entry = ledger.record(tmp_path, action="save_picture", did="x" * 500)
    assert len(entry["did"]) == 200


def test_cap_20_oldest_drops(tmp_path):
    for i in range(21):
        ledger.record(tmp_path, action="act_%d" % i, did="did %d" % i)
    rows = ledger.load(tmp_path)
    assert len(rows) == 20, len(rows)
    assert rows[0]["action"] == "act_1"  # act_0 dropped
    assert rows[-1]["action"] == "act_20"
    ids = [r["id"] for r in rows]
    assert ids == sorted(ids) and len(set(ids)) == 20


def test_recent_newest_first(tmp_path):
    for i in range(5):
        ledger.record(tmp_path, action="act_%d" % i)
    got = ledger.recent(tmp_path, n=3)
    assert [r["action"] for r in got] == ["act_4", "act_3", "act_2"]
    assert ledger.recent(tmp_path, n=0) == []
    assert len(ledger.recent(tmp_path, n=99)) == 5


def test_corrupt_store_reads_as_empty(tmp_path):
    path = _store(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    assert ledger.load(tmp_path) == []
    assert ledger.recent(tmp_path) == []
    # And recording still works over the corrupt file.
    entry = ledger.record(tmp_path, action="save_picture")
    assert entry is not None and entry["id"] == 1


def test_failed_outcome_recorded(tmp_path):
    entry = ledger.record(tmp_path, action="save_picture",
                          did="Tried to save a picture and the camera failed",
                          outcome="failed")
    assert entry["outcome"] == "failed"
    assert ledger.load(tmp_path)[0]["outcome"] == "failed"


# --- Already-did-it door helpers (V40.10) ---

def test_canonicalize_forgiving(tmp_path):
    key = ledger.canonicalize("Say I'm here", for_whom="room",
                              context="room:count_off")
    assert key == "count_off|room|room:count_off", key
    # Same action, small wording differences -> same key.
    assert ledger.canonicalize(
        "say that you're here", for_whom="Room",
        context="room:count_off") == key
    assert ledger.canonicalize("COUNT OFF!", for_whom="room",
                               context="room:count_off") == key
    # Different person / context -> different key.
    assert ledger.canonicalize(
        "Say I'm here", for_whom="Bunny",
        context="room:count_off") != key
    assert ledger.canonicalize(
        "Say I'm here", for_whom="room",
        context="room:other_roll_call") != key
    assert ledger.canonicalize("") == ""


def test_already_did_same_action_twice_matches(tmp_path):
    ledger.record(tmp_path, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  context="room:count_off", source="asked",
                  outcome="ok")
    status, entry = ledger.already_did(
        tmp_path, action="count_off",
        canonical="Say I'm here", for_whom="room",
        context="room:count_off")
    assert status == "match", status
    assert entry is not None and entry["said"] == "I'm here"


def test_already_did_different_person_no_match(tmp_path):
    ledger.record(tmp_path, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="Violet",
                  context="room:count_off", outcome="ok")
    status, entry = ledger.already_did(
        tmp_path, action="count_off",
        canonical="say I am here", for_whom="Bunny",
        context="room:count_off")
    assert status == "no-match", status
    assert entry is None


def test_already_did_different_context_is_uncertain(tmp_path):
    ledger.record(tmp_path, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  context="room:count_off", outcome="ok")
    status, entry = ledger.already_did(
        tmp_path, action="count_off",
        canonical="say I am here", for_whom="room",
        context="room:other_roll_call")
    assert status == "uncertain", status
    assert entry is not None


def test_already_did_failed_outcome_no_match(tmp_path):
    ledger.record(tmp_path, action="count_off",
                  canonical="say I am here (roll call)",
                  did="Tried to count off and the mic failed",
                  for_whom="room", context="room:count_off",
                  outcome="failed")
    status, entry = ledger.already_did(
        tmp_path, action="count_off",
        canonical="say I am here", for_whom="room",
        context="room:count_off")
    assert status == "no-match", status
    assert entry is None


def test_already_did_explicit_redo_bypasses(tmp_path):
    ledger.record(tmp_path, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  context="room:count_off", outcome="ok")
    for kw in ({"force": True}, {"redo": True}):
        status, entry = ledger.already_did(
            tmp_path, action="count_off",
            canonical="say I am here", for_whom="room",
            context="room:count_off", **kw)
        assert status == "no-match", (kw, status)
        assert entry is None


def test_stash_fact_is_short_and_factual(tmp_path):
    import time
    now = time.time()
    entry = ledger.record(tmp_path, action="count_off",
                          canonical="say I am here (roll call)",
                          said="I'm here", for_whom="room",
                          context="room:count_off",
                          source="asked", outcome="ok", at=now - 120)
    fact = ledger.stash_fact(entry, now=now)
    assert fact, fact
    assert len(fact.splitlines()) <= 3
    assert len(fact) <= 600  # ~150 tokens at chars/4
    assert "I'm here" in fact
    assert "room" in fact
    assert "2 minutes ago" in fact
    uncertain = ledger.stash_fact(entry, uncertain=True, now=now)
    assert "?" in uncertain
    assert ledger.stash_fact(None) == ""
    assert ledger.stash_fact({}) == ""


def test_promote_candidates(tmp_path):
    import time
    now = time.time()
    # Old enough, outcome ok, has a said -> promoted.
    ledger.record(tmp_path, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  context="room:count_off", outcome="ok",
                  at=now - 2000)
    # Recent and unrepeated -> not promoted (expires quietly).
    ledger.record(tmp_path, action="save_picture",
                  canonical="save a picture of the screen",
                  did="Saved a picture of the recipe",
                  outcome="ok", at=now - 60)
    # Failed -> never promoted.
    ledger.record(tmp_path, action="count_off",
                  canonical="say I am here (roll call)",
                  did="Tried and failed", outcome="failed",
                  at=now - 2000)
    rows = ledger.promote_candidates(tmp_path, now=now)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["kind"] == "episodic"
    assert row["source"] == "self-action"
    assert row["text"].startswith("I ")
    assert "I'm here" in row["text"]
    assert row["ledger_id"] == 1
    # Promotion returns rows only — it never writes the store.
    assert ledger.load(tmp_path) and len(ledger.load(tmp_path)) == 3


def test_recent_actions_for_guide(tmp_path):
    ledger.record(tmp_path, action="count_off",
                  canonical="say I am here (roll call)",
                  said="I'm here", for_whom="room",
                  context="room:count_off", outcome="ok")
    ledger.record(tmp_path, action="save_picture",
                  canonical="save a picture of the screen",
                  did="Saved a picture of the recipe",
                  for_whom="owner", outcome="failed")
    lines = ledger.recent_actions_for_guide(tmp_path, n=5)
    assert len(lines) == 2, lines
    assert lines[0].startswith("save a picture of the screen")
    assert "owner — failed" in lines[0]
    assert "room — ok" in lines[1]
    assert "I'm here" in lines[1]
    assert all(len(line) <= 200 for line in lines)
    assert ledger.recent_actions_for_guide(tmp_path, n=0) == []
