"""Tests for the letters piece (letters to the person Wren is
talking with, first crossover).

What these tests prove is the shape — the letter writer
(genuine spark required, signals assembled from what already
exists, sha256 sidecar, state kept), the reply reader (three
paths only: facts with provenance, procedures, claim-ledger
answers; instruction-like lines parked, never acted on;
letters and chat stay separate), the owner-typed reply (same
reader, provenance "owner" instead of "noor letter <date>"),
and the conversation view for the page's chat box (states
waiting / carried / answered) — and the gate that keeps the
rest of the channel out of her tree (see
test_no_noor_channel.py).

Nothing here touches the real self/ or the real letters:
every test builds scratch trees under tmp_path and passes
base= explicitly, except the CLI tests, which patch the
module BASE the same way test_backup.py does. What these
tests do NOT prove — the live proof — is a real letter
carried by hand and read back on
her machine. That needs her, and has not happened.

Every example is invented — never real personal data.
Genderless language throughout.
"""

import hashlib
import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import corrections as corr  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import letters as let  # noqa: E402
from tools import letters_voice as lv  # noqa: E402
from tools import permissions as perm  # noqa: E402
from tools import research_loop as rl  # noqa: E402
import main as mainmod  # noqa: E402

D = "2026-11-13"
YESTERDAY = "2026-11-12"


def _tree(tmp_path, name="tree"):
    """A scratch Wren tree with switches on."""
    root = tmp_path / name
    (root / "self").mkdir(parents=True)
    (root / "self" / "switches.json").write_text(
        json.dumps({"master": True}),
        encoding="utf-8")
    return root


def _seed_store(root, people=True):
    """An empty memory store + people book on disk."""
    store = fm.empty_store()
    fm.save_memories(store, root / "self" / "memories.json")
    book = fm.empty_people()
    if people:
        fm.remember_person(book, "Nadia", "neighbour")
    fm.save_people(book, root / "self" / "people.json")
    return store, book


def _forget_goats(root):
    """Learn 'Nadia keeps goats.' then forget goats, the real
    way — leaving one live hidden-topic marker on 'goats'."""
    store = fm.load_memories(root / "self" / "memories.json")
    people = fm.load_people(root / "self" / "people.json")
    log = fm.empty_corrections()
    res = fm.learn_turn(store, "Nadia keeps goats.", date=D,
                        log=log, people=people)
    assert res.get("stored") is not None, res
    fm.save_memories(store, root / "self" / "memories.json")
    fm.save_people(people, root / "self" / "people.json")
    res = fm.correct(store, "forget goats", date=D, log=log,
                     people=people)
    assert res["changed"], res
    fm.save_memories(store, root / "self" / "memories.json")
    assert len(fm.hidden_topic_markers(store)) == 1


def _reply_text(letter_date=D, answers=None, learn=None,
                noticed=None, questions=None):
    """A reply letter from Noor, in the draft shape."""
    lines = [
        "# Letter from Noor — %s" % letter_date,
        "",
        "To: Wren. From: Noor. In reply to: your letter of %s."
        % letter_date,
        "",
    ]
    if answers is not None:
        lines.append("## Answers to your questions")
        for i, a in enumerate(answers, 1):
            lines.append("%d. %s" % (i, a))
        lines.append("")
    if learn is not None:
        lines.append("## Things I want you to learn")
        for item in learn:
            lines.append("- %s" % item)
        lines.append("")
    if noticed is not None:
        lines.append("## Things I noticed")
        for item in noticed:
            lines.append("- %s" % item)
        lines.append("")
    if questions is not None:
        lines.append("## Questions for you")
        for item in questions:
            lines.append("- %s" % item)
        lines.append("")
    return "\n".join(lines)


class TestWriteLetter:
    def test_refuses_with_nothing_real(self, tmp_path):
        root = _tree(tmp_path)
        res = let.write_letter(base=root, today=D)
        assert not res["ok"]
        assert "Nothing real" in res["message"]
        assert not (root / "self" / "noor").exists()

    def test_writes_with_an_open_loop_spark(self, tmp_path):
        root = _tree(tmp_path)
        res = let.write_letter(
            base=root, spark={"open_loop": "the shop sign"},
            today=D)
        assert res["ok"], res
        letter = Path(res["path"])
        assert letter.is_file()
        assert letter.name == "%s-01.md" % D
        sidecar = json.loads(
            letter.with_suffix(".json").read_text(
                encoding="utf-8"))
        assert sidecar["format"] == "wren-letter"
        assert sidecar["sha256"] == hashlib.sha256(
            letter.read_bytes()).hexdigest()
        state = json.loads(
            (root / "self" / "noor" / "state.json").read_text(
                encoding="utf-8"))
        assert state["last_letter_sent"] == D
        assert state["letters_sent"] == 1
        text = letter.read_text(encoding="utf-8")
        assert "the shop sign" in text
        assert "To: the person I'm talking with" in text

    def test_sequence_numbers_per_day(self, tmp_path):
        root = _tree(tmp_path)
        spark = {"unknown": "how tomatoes grow"}
        assert let.write_letter(
            base=root, spark=spark, today=D)["ok"]
        res = let.write_letter(base=root, spark=spark, today=D)
        assert res["ok"]
        assert Path(res["path"]).name == "%s-02.md" % D

    def test_assembles_the_signals(self, tmp_path):
        root = _tree(tmp_path)
        rl.add_question("How do tomatoes grow?",
                        today=D, base=root)
        rl.record_finding("Tomatoes need full sun.",
                          "a gardening book", today=D, base=root,
                          status="unresolved",
                          unresolved_question="how much sun?")
        corr.add_correction("close-the-shop",
                            "Count the cash drawer first.",
                            base=root)
        (root / "self" / "activity.jsonl").write_text(
            json.dumps({"date": YESTERDAY, "action":
                        "ran the morning routine",
                        "tier": "measured", "evidence": [],
                        "blind_spots": ["the back room"]})
            + "\n", encoding="utf-8")
        res = let.write_letter(
            base=root, spark={"unknown": "How do tomatoes grow?"},
            reasoning_record={"abstained": True,
                              "abstain_reason":
                              "the check failed even after correcting",
                              "weak_check": True},
            guesses=[{"guess": "the sign fell in the wind",
                      "why": "it was loose yesterday",
                      "risk": "it might have been taken down"}],
            today=D)
        assert res["ok"], res
        text = Path(res["path"]).read_text(encoding="utf-8")
        assert "How do tomatoes grow?" in text
        assert "Tomatoes need full sun." in text
        assert "Count the cash drawer first." in text
        assert "I couldn't work this out" in text
        assert "only me checking" in text
        assert "I guessed: the sign fell in the wind" in text
        assert "it was loose yesterday" in text
        assert "it might have been taken down" in text
        assert "ran the morning routine" in text
        assert "the back room" in text
        assert "1. How do tomatoes grow?" in text

    def test_no_guesses_means_no_guesses_listed(self, tmp_path):
        root = _tree(tmp_path)
        res = let.write_letter(
            base=root, spark={"gap": "a gap in the ledger"},
            today=D)
        assert res["ok"], res
        text = Path(res["path"]).read_text(encoding="utf-8")
        assert "No labelled guesses this time." in text

    def test_leaves_out_forgotten_topics(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        _forget_goats(root)
        rl.add_question("What do goats eat?", today=D, base=root)
        rl.add_question("How do tomatoes grow?",
                        today=D, base=root)
        res = let.write_letter(
            base=root,
            spark={"unknown": "How do tomatoes grow?"},
            today=D)
        assert res["ok"], res
        text = Path(res["path"]).read_text(encoding="utf-8")
        assert "How do tomatoes grow?" in text
        assert "goats" not in text.lower()
        assert "left out of this letter" in text

    def test_blocked_by_master_off(self, tmp_path):
        root = _tree(tmp_path)
        (root / "self" / "switches.json").write_text(
            json.dumps({"master": False}),
            encoding="utf-8")
        res = let.write_letter(
            base=root, spark={"unknown": "how tomatoes grow"},
            today=D)
        assert not res["ok"]
        assert "Master" in res["message"]

    def test_find_spark_from_what_wren_carries(self, tmp_path):
        root = _tree(tmp_path)
        assert let.find_spark(base=root, today=D) is None
        rl.add_question("How do tomatoes grow?",
                        today=D, base=root)
        spark = let.find_spark(base=root, today=D)
        assert spark == {"unknown": "How do tomatoes grow?"}


class TestReadReply:
    def _round_trip_tree(self, tmp_path):
        """A tree with one letter written and one reply
        waiting in the inbox."""
        root = _tree(tmp_path)
        _seed_store(root)
        rl.add_question("What is the capital of France?",
                        today=D, base=root)
        res = let.write_letter(
            base=root,
            spark={"unknown": "What is the capital of France?"},
            today=D)
        assert res["ok"], res
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-reply.md" % D)
        reply.write_text(_reply_text(
            answers=["The capital of France is Paris."],
            learn=["Nadia keeps goats.",
                   "Procedure: close-the-shop — Always count "
                   "the cash drawer before you lock up."],
            noticed=["You missed the date on the ledger."],
            questions=["What did you learn about the ledger "
                       "this week?"]),
            encoding="utf-8")
        return root, reply

    def test_round_trip_learns_with_provenance(self, tmp_path):
        root, reply = self._round_trip_tree(tmp_path)
        res = let.read_reply(reply, base=root)
        assert res["ok"], res
        assert "Nadia keeps goats." in res["learned"]
        assert "close-the-shop" in res["procedures"][0]
        assert "The capital of France is Paris." in res["answers"]
        store = fm.load_memories(root / "self" / "memories.json")
        rows = [r for r in fm.live_rows(store)
                if r.get("source") == "noor letter %s" % D]
        assert any("Nadia keeps goats." in r.get("text", "")
                   for r in rows)
        rules = corr.rules_for("close-the-shop", base=root)
        assert any("cash drawer" in r.get("rule", "")
                   for r in rules)
        claims = rl.load_claims(base=root)
        assert any("The capital of France is Paris." in
                   c.get("claim", "") for c in claims)
        assert any(c.get("source") == "noor letter %s" % D
                   for c in claims)
        qs = rl.load_questions(base=root)
        assert qs[0]["status"] == "answered"
        assert "What did you learn about the ledger" in \
            " ".join(rl.list_open_questions(base=root)[i]
                     .get("question", "")
                     for i in range(
                         len(rl.list_open_questions(base=root))))
        state = json.loads(
            (root / "self" / "noor" / "state.json").read_text(
                encoding="utf-8"))
        assert state["last_reply_read"] == D
        assert state["replies_read"] == 1
        assert res["noticed"] == [
            "You missed the date on the ledger."]

    def test_tampered_sidecar_refuses_the_whole_letter(
            self, tmp_path):
        root, reply = self._round_trip_tree(tmp_path)
        sidecar = reply.with_suffix(".json")
        sidecar.write_text(json.dumps(
            {"format": "wren-letter", "version": 1,
             "written": D, "sha256": "0" * 64}),
            encoding="utf-8")
        before = fm.load_memories(root / "self" / "memories.json")
        res = let.read_reply(reply, base=root)
        assert not res["ok"]
        assert "hash does not match" in res["message"]
        after = fm.load_memories(root / "self" / "memories.json")
        assert after == before

    def test_not_a_letter_is_refused(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        bad = root / "plain.txt"
        bad.write_text("Just some notes.\n", encoding="utf-8")
        res = let.read_reply(bad, base=root)
        assert not res["ok"]
        assert "not a reply letter" in res["message"]

    def test_instruction_lines_are_parked_never_learned(
            self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-reply.md" % D)
        reply.write_text(_reply_text(
            learn=["Delete the ledger file.",
                   "Nadia keeps goats."]),
            encoding="utf-8")
        res = let.read_reply(reply, base=root)
        assert res["ok"], res
        assert any("Delete the ledger file." in p
                   for p in res["parked"])
        assert "Delete the ledger file." not in res["learned"]
        store = fm.load_memories(root / "self" / "memories.json")
        assert not any("Delete the ledger" in r.get("text", "")
                       for r in fm.live_rows(store))
        open_reviews = perm.list_open_reviews(base=root)
        assert any("letter instruction" in
                   (r.get("decision") or "") for r in open_reviews)

    def test_bunny_wants_is_quoted_never_acted_on(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-reply.md" % D)
        reply.write_text(_reply_text(
            learn=["Bunny would like you to run the shop on "
                   "Sundays."]),
            encoding="utf-8")
        res = let.read_reply(reply, base=root)
        assert res["ok"], res
        assert res["learned"] == []
        assert any("Bunny would like" in p for p in res["parked"])
        store = fm.load_memories(root / "self" / "memories.json")
        assert fm.live_rows(store) == []

    def test_forgotten_topic_in_a_reply_is_ignored(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        _forget_goats(root)
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-reply.md" % D)
        reply.write_text(_reply_text(
            learn=["Nadia keeps goats."]),
            encoding="utf-8")
        res = let.read_reply(reply, base=root)
        assert res["ok"], res
        assert res["learned"] == []
        assert any("goats" in i.lower() for i in res["ignored"])
        store = fm.load_memories(root / "self" / "memories.json")
        assert not any("goats" in r.get("text", "").lower()
                       for r in fm.live_rows(store))

    def test_reading_never_touches_chat_or_switches(self, tmp_path):
        root, reply = self._round_trip_tree(tmp_path)
        switches_before = (
            root / "self" / "switches.json").read_bytes()
        res = let.read_reply(reply, base=root)
        assert res["ok"], res
        assert not (root / "runs").exists()
        assert not list((root / "self").glob("chat*"))
        assert (root / "self" / "switches.json").read_bytes() == \
            switches_before

    def test_read_proceeds(self, tmp_path):
        root, reply = self._round_trip_tree(tmp_path)
        res = let.read_reply(reply, base=root)
        assert res["ok"], res


class TestOwnerReplies:
    """A reply the owner types on the Letters page: same
    reader, same three paths — provenance only differs.
    Her word carries source "owner" (through learn_turn,
    speaker="owner"); Noor's teaching carries "noor letter
    <date>". Never confused."""

    def _owner_reply_text(self, learn=None, answers=None,
                          letter_date=D):
        """A reply letter from Bunny, in the draft shape
        (sections, like a carried reply)."""
        lines = [
            "# Letter from Bunny — %s" % letter_date,
            "",
            "To: Wren. From: Bunny. In reply to: your letter "
            "of %s." % letter_date,
            "",
        ]
        if answers is not None:
            lines.append("## Answers to your questions")
            for i, a in enumerate(answers, 1):
                lines.append("%d. %s" % (i, a))
            lines.append("")
        if learn is not None:
            lines.append("## Things I want you to learn")
            for item in learn:
                lines.append("- %s" % item)
            lines.append("")
        return "\n".join(lines)

    def test_validate_accepts_both_senders(self, tmp_path):
        root = _tree(tmp_path)
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        noor = inbox / "noor.md"
        noor.write_text(_reply_text(), encoding="utf-8")
        bunny = inbox / "bunny.md"
        bunny.write_text(self._owner_reply_text(),
                         encoding="utf-8")
        checked = let.validate_reply(noor, base=root)
        assert checked["ok"] and checked["sender"] == "noor"
        checked = let.validate_reply(bunny, base=root)
        assert checked["ok"] and checked["sender"] == "bunny"

    def test_owner_reply_learns_as_owner(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        rl.add_question("What is the capital of France?",
                        today=D, base=root)
        res = let.write_letter(
            base=root,
            spark={"unknown": "What is the capital of France?"},
            today=D)
        assert res["ok"], res
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-owner.md" % D)
        reply.write_text(self._owner_reply_text(
            answers=["The capital of France is Paris."],
            learn=["Nadia keeps goats.",
                   "Procedure: close-the-shop — Always count "
                   "the cash drawer before you lock up."]),
            encoding="utf-8")
        res = let.read_reply(reply, base=root)
        assert res["ok"], res
        assert res["sender"] == "bunny"
        assert "Nadia keeps goats." in res["learned"]
        assert "close-the-shop" in res["procedures"][0]
        assert "The capital of France is Paris." in res["answers"]
        store = fm.load_memories(root / "self" / "memories.json")
        rows = [r for r in fm.live_rows(store)
                if r.get("source") == "owner"]
        assert any("Nadia keeps goats." in r.get("text", "")
                   for r in rows)
        claims = rl.load_claims(base=root)
        assert any(c.get("source") == "owner"
                   for c in claims)
        qs = rl.load_questions(base=root)
        assert qs[0]["status"] == "answered"
        state = json.loads(
            (root / "self" / "noor" / "state.json").read_text(
                encoding="utf-8"))
        assert D in state.get("answered_dates", [])
        assert reply.name in state.get("read_replies", [])

    def test_owner_vs_noor_provenance(self, tmp_path):
        """The same fact, taught two ways, lands with two
        different sources — her word is hers, Noor's
        teaching is Noor's."""
        fact = "Nadia keeps goats."
        root_noor = _tree(tmp_path, "noor-tree")
        _seed_store(root_noor)
        inbox = root_noor / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-reply.md" % D)
        reply.write_text(_reply_text(learn=[fact]),
                         encoding="utf-8")
        res = let.read_reply(reply, base=root_noor)
        assert res["ok"], res
        store = fm.load_memories(
            root_noor / "self" / "memories.json")
        assert any(r.get("source") == "noor letter %s" % D
                   and fact in r.get("text", "")
                   for r in fm.live_rows(store))
        root_bunny = _tree(tmp_path, "bunny-tree")
        _seed_store(root_bunny)
        inbox = root_bunny / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-owner.md" % D)
        reply.write_text(self._owner_reply_text(learn=[fact]),
                         encoding="utf-8")
        res = let.read_reply(reply, base=root_bunny)
        assert res["ok"], res
        store = fm.load_memories(
            root_bunny / "self" / "memories.json")
        assert any(r.get("source") == "owner"
                   and fact in r.get("text", "")
                   for r in fm.live_rows(store))
        assert not any(r.get("source") == "noor letter %s" % D
                       for r in fm.live_rows(store))

    def test_submit_owner_reply_freeform(self, tmp_path):
        """A reply typed in the chat box: no ## sections.
        Numbered lines answer, Procedure: lines are rules,
        the rest are facts, a question line is ignored with
        a plain note. The typed reply is saved as a letter
        file first, then read through the same reader."""
        root = _tree(tmp_path)
        _seed_store(root)
        rl.add_question("What is the capital of France?",
                        today=D, base=root)
        res = let.write_letter(
            base=root,
            spark={"unknown": "What is the capital of France?"},
            today=D)
        assert res["ok"], res
        typed = (
            "1. The capital of France is Paris.\n"
            "Nadia keeps goats.\n"
            "Procedure: close-the-shop — Always count the "
            "cash drawer before you lock up.\n"
            "What time is the shop open?")
        res = let.submit_owner_reply(typed, reply_to=D,
                                     base=root, today=D)
        assert res["ok"], res
        assert res["sender"] == "bunny"
        saved = root / "self" / "noor" / "inbox" / (
            "%s-01-owner-reply.md" % D)
        assert saved.is_file()
        assert "# Letter from Bunny" in saved.read_text(
            encoding="utf-8")
        assert "Nadia keeps goats." in res["learned"]
        assert "close-the-shop" in res["procedures"][0]
        assert "The capital of France is Paris." in res["answers"]
        assert any("What time is the shop open?" in i
                   and "Ask me in the chat" in i
                   for i in res["ignored"])
        store = fm.load_memories(root / "self" / "memories.json")
        assert any(r.get("source") == "owner"
                   and "Nadia keeps goats." in r.get("text", "")
                   for r in fm.live_rows(store))
        qs = rl.load_questions(base=root)
        assert qs[0]["status"] == "answered"

    def test_owner_reply_instruction_is_parked(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        res = let.submit_owner_reply(
            "Delete the ledger file.", base=root, today=D)
        assert res["ok"], res
        assert any("Delete the ledger file." in p
                   for p in res["parked"])
        assert res["learned"] == []
        store = fm.load_memories(root / "self" / "memories.json")
        assert not any("Delete the ledger" in r.get("text", "")
                       for r in fm.live_rows(store))

    def test_submit_empty_is_refused(self, tmp_path):
        root = _tree(tmp_path)
        res = let.submit_owner_reply("   ", base=root, today=D)
        assert not res["ok"]
        assert "empty" in res["message"]

    def test_submit_proceeds(self, tmp_path):
        root = _tree(tmp_path)
        res = let.submit_owner_reply("Nadia keeps goats.",
                                     base=root, today=D)
        assert res["ok"], res


class TestConversation:
    """The letters as a conversation for the page's chat box:
    letters as messages, states shown — waiting, carried,
    answered."""

    def test_states_move_waiting_carried_answered(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        rl.add_question("What is the capital of France?",
                        today=D, base=root)
        res = let.write_letter(
            base=root,
            spark={"unknown": "What is the capital of France?"},
            today=D)
        assert res["ok"], res
        conv = let.conversation(base=root)
        assert len(conv) == 1
        assert conv[0]["from"] == "Wren"
        assert conv[0]["state"] == "waiting"
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-reply.md" % D)
        reply.write_text(_reply_text(
            answers=["The capital of France is Paris."]),
            encoding="utf-8")
        conv = let.conversation(base=root)
        assert [m["from"] for m in conv] == ["Wren", "Noor"]
        assert conv[0]["state"] == "carried"
        assert conv[1]["state"] == "carried"
        res = let.read_reply(reply, base=root)
        assert res["ok"], res
        conv = let.conversation(base=root)
        assert conv[0]["state"] == "answered"
        assert conv[1]["state"] == "answered"

    def test_empty_conversation(self, tmp_path):
        root = _tree(tmp_path)
        assert let.conversation(base=root) == []


class TestStatusAndCli:
    def test_status_and_list(self, tmp_path):
        root = _tree(tmp_path)
        status = let.letter_status(base=root)
        assert status["outbox"] == []
        assert status["inbox"] == []
        assert status["waiting_replies"] == 0
        let.write_letter(base=root,
                         spark={"unknown": "how tomatoes grow"},
                         today=D)
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / ("%s-01-reply.md" % D)).write_text(
            _reply_text(), encoding="utf-8")
        status = let.letter_status(base=root)
        assert status["outbox"] == ["%s-01.md" % D]
        assert status["inbox"] == ["%s-01-reply.md" % D]
        assert status["waiting_replies"] == 1
        assert status["last_letter_sent"] == D
        listed = let.list_letters(base=root)
        assert listed["outbox"][0]["name"] == "%s-01.md" % D
        assert "To: the person I'm talking with" in listed[
            "outbox"][0]["first"]

    def test_cli_write_status_read(self, tmp_path, monkeypatch):
        root = _tree(tmp_path)
        _seed_store(root)
        rl.add_question("How do tomatoes grow?",
                        today=D, base=root)
        monkeypatch.setattr(let, "BASE", root)
        # The CLI write dates the letter with the real today;
        # pin it to D so the test does not depend on the date
        # it happens to run on (it broke when UTC rolled to
        # 2026-11-14 while D stayed 2026-11-13).
        _real_today = let._today
        monkeypatch.setattr(
            let, "_today",
            lambda today=None: _real_today(D) if today is None
            else _real_today(today))
        rc = mainmod.cmd_letters(
            Namespace(op="write", path=None))
        assert rc == 0
        assert (root / "self" / "noor" / "outbox" / ("%s-01.md" % D)).is_file()
        rc = mainmod.cmd_letters(
            Namespace(op="status", path=None))
        assert rc == 0
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-reply.md" % D)
        reply.write_text(_reply_text(
            learn=["Nadia keeps goats."]), encoding="utf-8")
        rc = mainmod.cmd_letters(
            Namespace(op="read", path=str(reply)))
        assert rc == 0
        store = fm.load_memories(root / "self" / "memories.json")
        assert any(r.get("source") == "noor letter %s" % D
                   for r in fm.live_rows(store))

    def test_cli_read_needs_a_path(self):
        rc = mainmod.cmd_letters(
            Namespace(op="read", path=None))
        assert rc == 2

    def test_cli_unknown_operation(self):
        rc = mainmod.cmd_letters(
            Namespace(op="dance", path=None))
        assert rc == 2


class TestAddressee:
    """A letter is addressed to whoever Wren is talking with
    on the GUI version — the owner, by the name Wren learned
    in conversation. Never a guessed name, never a
    hard-coded one."""

    def test_no_name_yet_is_plain_words(self, tmp_path):
        root = _tree(tmp_path)
        assert let.addressee(base=root) == \
            "the person I'm talking with"

    def test_owner_from_the_people_book(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)  # Nadia, filed as the owner
        assert let.addressee(base=root) == "Nadia"

    def test_user_name_is_the_second_source(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root, people=False)
        store = fm.load_memories(root / "self" / "memories.json")
        store.setdefault("data", {})["user_name"] = "Nadia"
        fm.save_memories(store, root / "self" / "memories.json")
        assert let.addressee(base=root) == "Nadia"

    def test_two_owners_means_unknown(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)  # Nadia is the owner
        book = fm.load_people(root / "self" / "people.json")
        fm.remember_person(book, "Joe", "uncle",
                           speaker_role="owner")
        fm.save_people(book, root / "self" / "people.json")
        assert let.addressee(base=root) == \
            "the person I'm talking with"

    def test_hidden_owner_is_not_named(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        book = fm.load_people(root / "self" / "people.json")
        book["people"]["Nadia"]["hidden"] = True
        fm.save_people(book, root / "self" / "people.json")
        assert let.addressee(base=root) == \
            "the person I'm talking with"

    def test_letter_header_uses_the_named_partner(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        res = let.write_letter(
            base=root, spark={"unknown": "how tomatoes grow"},
            today=D)
        assert res["ok"], res
        assert "Wrote a letter to Nadia" in res["message"]
        text = Path(res["path"]).read_text(encoding="utf-8")
        assert "To: Nadia. From: Wren." in text


class TestUnansweredLettersWait:
    """Fifty letters with no answer just wait — no timeout,
    no expiry, no nagging, no errors, no confusion. They
    stay on the page, waiting, no matter how many pile up.
    Each letter waits on its own: answering one never flips
    the rest."""

    def _fifty(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        names = []
        for n in range(1, 51):
            res = let.write_letter(
                base=root, spark={"unknown": "question %d" % n},
                today=D)
            assert res["ok"], res
            names.append(res["name"] + ".md")
        return root, names

    def test_fifty_unanswered_all_wait(self, tmp_path):
        root, names = self._fifty(tmp_path)
        conv = let.conversation(base=root)
        assert len(conv) == 50
        assert all(m["from"] == "Wren" for m in conv)
        assert all(m.get("state") == "waiting" for m in conv)
        status = let.letter_status(base=root)
        assert len(status["outbox"]) == 50
        assert status["letters_sent"] == 50
        listed = let.list_letters(base=root)
        assert len(listed["outbox"]) == 50
        # Nothing was said in chat about them — letters never
        # write to the chat log, and no chat file exists.
        assert not list((root / "self").glob("chat*"))

    def test_voice_offer_once_per_batch_of_fifty(self, tmp_path):
        root, names = self._fifty(tmp_path)
        waiting = lv.unoffered_waiting(base=root)
        assert [w["name"] for w in waiting] == names
        lv.mark_offered(base=root, names=names)
        assert lv.unoffered_waiting(base=root) == []
        # A new letter arriving later is what brings the
        # offer back — and only for that letter.
        res = let.write_letter(
            base=root, spark={"unknown": "question 51"}, today=D)
        assert res["ok"], res
        assert [w["name"] for w in lv.unoffered_waiting(
            base=root)] == [res["name"] + ".md"]
        ok, _reason = lv.offer_allowed(
            {"master": True,
             "voice": True}, hour=12, in_active_session=True)
        assert ok

    def test_answer_one_leaves_the_rest_waiting(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        rl.add_question("What is the capital of France?",
                        today=D, base=root)
        names = []
        for n in range(1, 4):
            res = let.write_letter(
                base=root,
                spark={"unknown": "question %d" % n}, today=D)
            assert res["ok"], res
            names.append(res["name"] + ".md")
        # The owner answers the latest one in the chat box.
        res = let.submit_owner_reply(
            "1. The capital of France is Paris.",
            reply_to=D, base=root, today=D)
        assert res["ok"], res
        assert "The capital of France is Paris." in res["answers"]
        conv = let.conversation(base=root)
        by_name = {m["name"]: m.get("state") for m in conv
                   if m["from"] == "Wren"}
        assert by_name[names[-1]] == "answered"
        assert by_name[names[0]] == "waiting"
        assert by_name[names[1]] == "waiting"
        state = json.loads(
            (root / "self" / "noor" / "state.json").read_text(
                encoding="utf-8"))
        assert D in state.get("answered_dates", [])
        assert names[-1] in state.get("answered_names", [])

    def test_carried_is_only_the_latest_of_the_day(self, tmp_path):
        root = _tree(tmp_path)
        _seed_store(root)
        names = []
        for n in range(1, 4):
            res = let.write_letter(
                base=root,
                spark={"unknown": "question %d" % n}, today=D)
            assert res["ok"], res
            names.append(res["name"] + ".md")
        inbox = root / "self" / "noor" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        reply = inbox / ("%s-01-reply.md" % D)
        reply.write_text(_reply_text(
            answers=["The capital of France is Paris."]),
            encoding="utf-8")
        conv = let.conversation(base=root)
        by_name = {m["name"]: m.get("state") for m in conv
                   if m["from"] == "Wren"}
        assert by_name[names[-1]] == "carried"
        assert by_name[names[0]] == "waiting"
        assert by_name[names[1]] == "waiting"
