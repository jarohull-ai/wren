"""Tests for the voice letters offer + walkthrough.

Bunny (Nov 13 ~04:53): when Wren has waiting letters on the
"Wren's Open Questions" page and she is using Wren by voice,
Wren speaks up once and offers to talk through them now or
leave them on the tab — and if she says talk about them now,
reads the waiting letters to her one by one out loud and takes
her spoken answers as replies.

What these tests prove, mocked only (fake letters, fake
switches, fake speaker — no display, no microphone, no speech
engine): the offer fires once per batch and a new letter
re-arms it; "later" silences the batch; the walkthrough files
replies through the same submit_owner_reply path as the typed
box (provenance "owner"); a question asked mid-walkthrough
is answered, never filed — it falls through to the brain, the
walkthrough stays on the same letter, and one short reminder
follows the answer; master off / voice
off block the offer (no quiet hours any more — Bunny,
Nov 13 ~23:11); the answer classifiers
(including the "yes"-inside-"yesterday" and "now"-inside-
"know" traps); the letter body reads aloud without its
markdown. The GUI methods are driven on a stub app (the real
WrenGui methods, unbound, with a recording _speak and
_append_chat) — the one wiring these tests do NOT prove is a
live spoken turn on her T430: the _speak after-chain, the
hands-free phrase path, and the real TTS engine. That needs
her, and has not happened.

Every example is invented — never real personal data.
Genderless language throughout.
"""

import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import switches_info  # noqa: E402
from gui.app import WrenGui  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import letters as let  # noqa: E402
from tools import letters_voice as lv  # noqa: E402

D = "2026-11-13"
YESTERDAY = "2026-11-12"

LETTER_BODY = """# Letter from Wren — {day}

To: the person I'm talking with. From: Wren. Written: {day}.
This letter was written because: something real I am carrying.

## What I couldn't work out
- I couldn't work this out: the blue one.

## What I'm still carrying
- One open question, still unanswered.

## What I guessed
No labelled guesses this time.

## What I got wrong / was corrected on
Nothing I got wrong or was corrected on.

## What I want to ask you
1. Which one is the good one?
"""


def _tree(tmp_path, name="tree"):
    """A scratch Wren tree with switches on + an empty store."""
    root = tmp_path / name
    (root / "self").mkdir(parents=True)
    (root / "self" / "switches.json").write_text(
        json.dumps({"master": True}),
        encoding="utf-8")
    store = fm.empty_store()
    fm.save_memories(store, root / "self" / "memories.json")
    book = fm.empty_people()
    fm.save_people(book, root / "self" / "people.json")
    return root


def _letter(root, day, n):
    """One waiting outbox letter, written the way the writer
    writes it (same shape, same folder). Returns its name."""
    outbox = let._outbox(root)
    outbox.mkdir(parents=True, exist_ok=True)
    name = "%s-%02d.md" % (day, n)
    (outbox / name).write_text(
        LETTER_BODY.format(day=day), encoding="utf-8")
    return name


def _voice_on():
    return {"master": True, "voice": True}


class TestOfferAllowed:
    def test_voice_on_daytime_allowed(self):
        ok, reason = lv.offer_allowed(_voice_on(), hour=14)
        assert ok, reason

    def test_blocked_by_master_off(self):
        sw = _voice_on()
        sw["master"] = False
        ok, reason = lv.offer_allowed(sw, hour=14)
        assert not ok
        assert "Master" in reason

    def test_blocked_when_voice_off(self):
        sw = {"master": True,
              "voice": False}
        ok, reason = lv.offer_allowed(sw, hour=14)
        assert not ok
        assert "Voice" in reason

    def test_eyes_free_counts_as_voice(self):
        sw = {"master": True,
              "voice": False, "eyes_free": True}
        ok, reason = lv.offer_allowed(sw, hour=14)
        assert ok, reason

    def test_no_quiet_hours_offer_allowed_at_night(self):
        # No quiet hours (Bunny, Nov 13 ~23:11): the offer is
        # allowed at 23:00 and 03:00 as well as 10:00, in or
        # out of a session.
        for hour in (23, 3, 10):
            ok, reason = lv.offer_allowed(
                _voice_on(), hour=hour, in_active_session=False)
            assert ok, (hour, reason)
            ok, reason = lv.offer_allowed(
                _voice_on(), hour=hour, in_active_session=True)
            assert ok, (hour, reason)


class TestOncePerBatch:
    def test_waiting_oldest_first(self, tmp_path):
        root = _tree(tmp_path)
        _letter(root, D, 1)
        _letter(root, YESTERDAY, 1)
        waiting = lv.waiting_letters(base=root)
        assert [w["date"] for w in waiting] == [YESTERDAY, D]
        assert [w["name"] for w in waiting] == [
            "%s-01.md" % YESTERDAY, "%s-01.md" % D]

    def test_offer_once_per_batch_new_letter_rearms(
            self, tmp_path):
        root = _tree(tmp_path)
        first = _letter(root, YESTERDAY, 1)
        second = _letter(root, D, 1)
        assert [w["name"] for w in lv.unoffered_waiting(
            base=root)] == [first, second]
        # The offer goes out: the whole batch is marked.
        lv.mark_offered(base=root, names=[first, second])
        assert lv.unoffered_waiting(base=root) == []
        # The same batch is never offered twice.
        assert lv.unoffered_waiting(base=root) == []
        # A new letter arriving re-arms it — only the new one.
        third = _letter(root, D, 2)
        assert [w["name"] for w in lv.unoffered_waiting(
            base=root)] == [third]
        lv.mark_offered(base=root, names=[third])
        assert lv.unoffered_waiting(base=root) == []

    def test_later_silences_the_batch(self, tmp_path):
        # "Later" does not need a second mechanism: the batch
        # was marked offered when the offer went out, so the
        # same waiting letters never bring it back.
        root = _tree(tmp_path)
        name = _letter(root, D, 1)
        assert lv.unoffered_waiting(base=root) != []
        lv.mark_offered(base=root, names=[name])
        assert lv.unoffered_waiting(base=root) == []
        assert lv.offered_names(base=root) == [name]


class TestClassifyOfferAnswer:
    @pytest.mark.parametrize("text", [
        "talk about them now",
        "talk about it now",
        "let's talk about them",
        "yes",
        "yeah, let's do it",
        "okay, read them to me",
        "go through them",
        "tell me",
    ])
    def test_talk(self, text):
        assert lv.classify_offer_answer(text) == "talk"

    @pytest.mark.parametrize("text", [
        "I'll check the tab",
        "check it later",
        "later",
        "not now",
        "leave it for now",
        "no, not yet",
        "another time",
    ])
    def test_later(self, text):
        assert lv.classify_offer_answer(text) == "later"

    def test_unclear_is_neither(self):
        # Anything else is "unclear" — the caller treats it as
        # "later" (the offer is gone, never a nag, never a
        # loop) but lets the turn itself run normally.
        for text in ("what's the weather", "hmm", "maybe",
                     "what did you say"):
            assert lv.classify_offer_answer(text) == "unclear"

    def test_mixed_answer_is_later(self):
        # "Talk about it later" holds both — the later marker
        # wins, and unclear is later.
        assert lv.classify_offer_answer(
            "talk about it later") == "later"

    def test_word_traps(self):
        # "yes" must not fire inside "yesterday"; "now" must
        # not fire inside "know"; "ok" must not fire inside
        # "smoke". All three are unclear, not talk.
        assert lv.classify_offer_answer(
            "yesterday I saw a bird") == "unclear"
        assert lv.classify_offer_answer(
            "I don't know") == "unclear"
        assert lv.classify_offer_answer(
            "there was smoke everywhere") == "unclear"


class TestClassifyWalkthroughTurn:
    @pytest.mark.parametrize("text", ["skip", "skip this one",
                                      "next", "move on"])
    def test_skip(self, text):
        assert lv.classify_walkthrough_turn(text) == "skip"

    @pytest.mark.parametrize("text", ["stop", "that's enough",
                                      "leave the rest",
                                      "no more"])
    def test_stop(self, text):
        assert lv.classify_walkthrough_turn(text) == "stop"

    @pytest.mark.parametrize("text", [
        "wait, what does that mean?",
        "What?",
        "?",
        "what does the blue one mean?",
        "should I skip this?",
        "skip?",
        "stop?",
    ])
    def test_question(self, text):
        # The rule is the "?" at the end: "What?" counts, and
        # an uncertain command ("should I skip this?", a bare
        # "skip?") is a question, not an order — it gets
        # answered, never obeyed blindly.
        assert lv.classify_walkthrough_turn(text) == "question"

    def test_question_traps_stay_replies(self):
        # No "?" means a reply, even when the words carry
        # "what": "I don't know what to say" is an answer,
        # not a question; "What a day" is a remark.
        for text in ("I don't know what to say",
                     "What a day",
                     "yesterday I saw a bird",
                     "I don't know"):
            assert lv.classify_walkthrough_turn(text) == "reply"

    def test_anything_else_is_a_reply(self):
        assert lv.classify_walkthrough_turn(
            "the blue one is the good one") == "reply"
        assert lv.classify_walkthrough_turn(
            "I think the blue one") == "reply"


class TestSpeakableLetter:
    def test_markdown_stripped_words_kept(self):
        spoken = lv.speakable_letter_text(
            LETTER_BODY.format(day=D))
        assert "# Letter" not in spoken
        assert "To: the person I'm talking with" not in spoken
        assert "##" not in spoken
        assert "- " not in spoken
        assert "I couldn't work this out: the blue one." in spoken
        assert "What I couldn't work out:" in spoken
        assert "What I want to ask you:" in spoken
        assert "Which one is the good one?" in spoken

    def test_walkthrough_lead(self):
        assert lv.walkthrough_lead(0, 3) == "Here's the first one."
        assert lv.walkthrough_lead(1, 3) == "Next one — 2 of 3."
        assert lv.walkthrough_lead(2, 3) == "Next one — 3 of 3."


class TestWalkthroughFilesReplies:
    def test_reply_filed_with_owner_provenance(
            self, tmp_path):
        # The exact path the walkthrough uses: the same
        # submit_owner_reply as the typed box on the page.
        root = _tree(tmp_path)
        _letter(root, D, 1)
        res = let.submit_owner_reply(
            "The blue one is the good one.", reply_to=D,
            base=root)
        assert res.get("ok"), res
        assert res.get("sender") == "bunny", res
        inbox = sorted(let._inbox(root).glob("*.md"))
        assert len(inbox) == 1
        assert "owner-reply" in inbox[0].name
        messages = let.conversation(base=root)
        # submit_owner_reply reads the reply at once (the same
        # as the typed box), so the letter is answered, not
        # merely carried — the reply was read the moment she
        # sent it.
        letter = [m for m in messages
                  if m.get("from") == "Wren"][0]
        assert letter["state"] == "answered"
        reply = [m for m in messages
                 if m.get("from") == "Bunny"][0]
        assert reply["state"] == "answered"
        assert "The blue one is the good one." in reply["text"]


# -- The GUI methods, on a stub app (no display) -----------------

class _StubApp(SimpleNamespace):
    """The few things the letters-voice GUI methods touch:
    a recording _speak and _append_chat, and the two pieces
    of session state. The real WrenGui methods run unbound
    on it."""

    def __init__(self):
        super().__init__(
            _letters_offer_pending=False,
            _letters_walkthrough=None)
        self.chat = []
        self.spoken = []
        self.refreshed = 0
        # The walkthrough methods call each other on self, so
        # the stub needs them bound too — the real WrenGui
        # methods, unbound, running on this stub.
        self._letters_walkthrough_start = types.MethodType(
            WrenGui._letters_walkthrough_start, self)
        self._letters_walkthrough_read_current = types.MethodType(
            WrenGui._letters_walkthrough_read_current, self)
        # The reminder chains the offer check as its after, so
        # the stub needs that method bound too (the stub
        # _speak never runs the after, so it is never called).
        self._maybe_offer_letters_voice = types.MethodType(
            WrenGui._maybe_offer_letters_voice, self)

    def _append_chat(self, who, text):
        self.chat.append((who, text))

    def _speak(self, text, after=None):
        self.spoken.append(text)

    def _refresh_letters(self):
        self.refreshed += 1


@pytest.fixture
def voiced_tree(tmp_path, monkeypatch):
    """A scratch tree as the letters tree, with Voice on."""
    root = _tree(tmp_path)
    monkeypatch.setattr(let, "BASE", root)
    monkeypatch.setattr(lv, "BASE", root)
    monkeypatch.setattr(switches_info, "read_switches",
                        lambda: _voice_on())
    return root


class TestGuiOffer:
    def test_offer_speaks_once(self, voiced_tree):
        _letter(voiced_tree, D, 1)
        stub = _StubApp()
        WrenGui._maybe_offer_letters_voice(stub)
        assert stub._letters_offer_pending is True
        assert stub.spoken == [lv.OFFER_TEXT]
        assert stub.chat == [("Wren", lv.OFFER_TEXT)]
        # The batch is marked: a second check offers nothing.
        WrenGui._maybe_offer_letters_voice(stub)
        assert stub.spoken == [lv.OFFER_TEXT]

    def test_offer_fires(
            self, voiced_tree, monkeypatch):
        _letter(voiced_tree, D, 1)
        monkeypatch.setattr(
            switches_info, "read_switches",
            lambda: {"master": True, "voice": True})
        stub = _StubApp()
        WrenGui._maybe_offer_letters_voice(stub)
        assert stub.spoken == [lv.OFFER_TEXT]
        assert stub._letters_offer_pending is True

    def test_no_offer_when_nothing_waiting(self, voiced_tree):
        stub = _StubApp()
        WrenGui._maybe_offer_letters_voice(stub)
        assert stub.spoken == []
        assert stub._letters_offer_pending is False

    def test_offer_answer_talk_starts_walkthrough(
            self, voiced_tree):
        _letter(voiced_tree, YESTERDAY, 1)
        _letter(voiced_tree, D, 1)
        stub = _StubApp()
        stub._letters_offer_pending = True
        consumed = WrenGui._handle_letters_voice_turn(
            stub, "talk about them now")
        assert consumed is True
        assert stub._letters_offer_pending is False
        assert stub._letters_walkthrough is not None
        assert len(stub._letters_walkthrough["letters"]) == 2
        assert stub._letters_walkthrough["index"] == 0
        # The first letter — the oldest — is read aloud.
        assert any("the blue one" in s.lower()
                   for s in stub.spoken)
        assert any("Here's the first one" in s
                   for s in stub.spoken)

    def test_offer_answer_later_closes_quietly(
            self, voiced_tree):
        _letter(voiced_tree, D, 1)
        stub = _StubApp()
        stub._letters_offer_pending = True
        consumed = WrenGui._handle_letters_voice_turn(
            stub, "I'll check the tab")
        assert consumed is True
        assert stub._letters_offer_pending is False
        assert stub._letters_walkthrough is None
        assert stub.spoken == [lv.LATER_TEXT]

    def test_offer_unclear_answer_falls_through(
            self, voiced_tree):
        _letter(voiced_tree, D, 1)
        stub = _StubApp()
        stub._letters_offer_pending = True
        consumed = WrenGui._handle_letters_voice_turn(
            stub, "what's the weather")
        # Not consumed: the turn runs normally, and the offer
        # is gone either way — never a nag, never a loop.
        assert consumed is False
        assert stub._letters_offer_pending is False
        assert stub.spoken == []


class TestGuiWalkthrough:
    def _start(self, voiced_tree):
        first = _letter(voiced_tree, YESTERDAY, 1)
        second = _letter(voiced_tree, D, 1)
        # The offer went out first in the real flow, so the
        # batch is already marked offered when the walkthrough
        # starts.
        lv.mark_offered(base=voiced_tree, names=[first, second])
        stub = _StubApp()
        WrenGui._letters_walkthrough_start(stub)
        assert stub._letters_walkthrough is not None
        return stub

    def test_reply_filed_and_advances(self, voiced_tree):
        stub = self._start(voiced_tree)
        consumed = WrenGui._handle_letters_voice_turn(
            stub, "The blue one is the good one.")
        assert consumed is True
        # Filed through the same path as the typed box.
        inbox = sorted(let._inbox(voiced_tree).glob("*.md"))
        assert len(inbox) == 1
        assert "owner-reply" in inbox[0].name
        # The letters page was refreshed, and the walkthrough
        # moved on to the second letter.
        assert stub.refreshed == 1
        assert stub._letters_walkthrough["index"] == 1
        assert any("Next one" in s for s in stub.spoken)

    def test_walkthrough_ends_when_the_list_runs_out(
            self, voiced_tree):
        _letter(voiced_tree, D, 1)
        stub = _StubApp()
        WrenGui._letters_walkthrough_start(stub)
        WrenGui._handle_letters_voice_turn(
            stub, "The blue one is the good one.")
        assert stub._letters_walkthrough is None
        assert stub.spoken[-1] == lv.WALKTHROUGH_DONE
        assert lv.unoffered_waiting(base=voiced_tree) == []

    def test_skip_moves_on_stop_leaves_the_rest(
            self, voiced_tree):
        stub = self._start(voiced_tree)
        assert WrenGui._handle_letters_voice_turn(
            stub, "skip") is True
        assert stub._letters_walkthrough["index"] == 1
        assert WrenGui._handle_letters_voice_turn(
            stub, "stop") is True
        assert stub._letters_walkthrough is None
        assert stub.spoken[-1] == lv.WALKTHROUGH_STOPPED
        # The skipped and the stopped letters still wait —
        # they were already offered, so no new offer comes.
        waiting = lv.waiting_letters(base=voiced_tree)
        assert len(waiting) == 2
        assert lv.unoffered_waiting(base=voiced_tree) == []
        # Nothing was filed: no reply file exists at all.
        assert list(let._inbox(voiced_tree).glob("*.md")) == []


class TestGuiWalkthroughQuestion:
    def test_question_falls_through_unfiled(
            self, voiced_tree):
        stub = TestGuiWalkthrough()._start(voiced_tree)
        consumed = WrenGui._handle_letters_voice_turn(
            stub, "wait, what does that mean?")
        # Not consumed: the turn goes to the brain, and the
        # reminder is armed for after the answer.
        assert consumed is False
        assert getattr(stub, "_letters_question_pending",
                       False) is True
        # Nothing was filed, and the walkthrough is still on
        # the first letter.
        assert list(let._inbox(voiced_tree).glob("*.md")) == []
        assert stub._letters_walkthrough is not None
        assert stub._letters_walkthrough["index"] == 0
        # The Owner row is NOT written here — the normal chat
        # path writes it once, so it is never doubled.
        assert ("Owner", "wait, what does that mean?") \
            not in stub.chat
        # The walkthrough still works afterwards: a plain
        # reply files for the same first letter.
        assert WrenGui._handle_letters_voice_turn(
            stub, "The blue one is the good one.") is True
        assert len(list(
            let._inbox(voiced_tree).glob("*.md"))) == 1
        assert stub._letters_walkthrough["index"] == 1

    def test_question_reminder_speaks_once_no_reread(
            self, voiced_tree):
        stub = TestGuiWalkthrough()._start(voiced_tree)
        before = len(stub.spoken)
        WrenGui._letters_question_reminder(stub)
        # Exactly one new spoken line — the reminder — and
        # the letter is NOT re-read after it.
        assert len(stub.spoken) == before + 1
        assert stub.spoken[-1] == lv.WALKTHROUGH_STILL_HERE
        assert ("Wren", lv.WALKTHROUGH_STILL_HERE) in stub.chat

    def test_reminder_silent_when_walkthrough_gone(
            self, voiced_tree):
        # A stale reminder never speaks: no walkthrough, no
        # line at all.
        stub = _StubApp()
        WrenGui._letters_question_reminder(stub)
        assert stub.chat == []
        assert stub.spoken == []
