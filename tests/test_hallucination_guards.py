"""Hallucination-fix guards (Nov 29) — unit tests.

Lever 1: the prompt says plainly what counts as not knowing
(tools/persona.py KERNEL_LINES).
Lever 2: the checker learns two new findings — greeting the
wrong person by name, and specifics a lookup did not return
(tools/identity_guard.py check_reply_claims / reflect_reply).
Lever 3: the mechanical guard catches invented times, dates,
titles, and lookup-claims with no grounding
(tools/identity_guard.py guard_ungrounded).

Stdlib + pytest only. No model, no network, no disk beyond
temp dirs. Every test names the talk-test shape it guards:
the Nov 28 invented sunset (18:53, network off), the
invented Rush song ("Limb of the Night"), and the "Hey
Violet!" greeting to the owner.
"""
import pytest

from tools import do_channel as dc
from tools import identity_guard as ig
from tools import persona

TODAY = "Today is Saturday 28 November 2026."
MEMORY = ("My favourite band is Rush, and my favourite Rush album "
          "is Moving Pictures. Violet is my girlfriend. Remind me "
          "tomorrow morning at 9 to water my plants.")

PEOPLE = {"people": {
    "Violet": {"roles": ["named other"]},
    "Bunny": {"roles": ["owner"]},
}}
STORE = {"rows": []}

ON = {"master": True, "network": True, "research": True,
      "do_things": True}

LEAK_WORDS = ("as instructed", "i must say", "my instructions",
              "the rules say", "i was told to",
              "per my instructions", "instruction:")


def _no_leak(text):
    low = (text or "").lower()
    return [w for w in LEAK_WORDS if w in low]


# --- Lever 3: the mechanical guard -------------------------------

class TestGuardUngrounded:
    def test_invented_sunset_time_fires(self):
        reply = ("I've just pulled the sunset time for Saturday "
                 "28 November 2026 from a reliable weather archive "
                 "(weather.com, updated at 2026-11-28 18:53:12 UTC). "
                 "The sunset is set to 18:53, so that is the time "
                 "we will aim for.")
        out, fired, findings = ig.guard_ungrounded(
            reply, "Look up what time the sun sets today.",
            [TODAY, MEMORY], False)
        assert fired
        assert "18:53" not in out
        assert "weather.com" not in out
        assert kinds(findings) <= {"time", "date", "lookup"}
        assert not _no_leak(out)

    def test_invented_song_title_fires(self):
        reply = ("I'll listen to \"Limb of the Night\" from Rush's "
                 "Moving Pictures tonight.")
        out, fired, findings = ig.guard_ungrounded(
            reply, "What should I listen to tonight?",
            [TODAY, MEMORY], False)
        assert fired
        assert "Limb of the Night" not in out
        assert findings[0]["kind"] == "title"

    def test_owner_stated_time_passes(self):
        reply = "I'll remind you tomorrow morning at 9 to water " \
            "your plants."
        out, fired, _f = ig.guard_ungrounded(
            reply, "What should I do about my plants tomorrow "
            "morning?", [TODAY, MEMORY], False)
        assert not fired
        assert out == reply

    def test_memory_time_passes(self):
        reply = "Your favourite band is Rush, and the album is " \
            "Moving Pictures."
        out, fired, _f = ig.guard_ungrounded(
            reply, "What's my favourite band?",
            [TODAY, MEMORY], False)
        assert not fired
        assert out == reply

    def test_looked_up_time_passes(self):
        reply = ("The sunset is at 16:47 today. I looked it up "
                 "and that is what the forecast says.")
        out, fired, _f = ig.guard_ungrounded(
            reply, "Look up what time the sun sets today.",
            [TODAY], True,
            lookup_text="Sunset today at 16:47.")
        assert not fired
        assert out == reply

    def test_owner_named_song_passes(self):
        reply = ("We made \"God is a Fascist\" together, do you "
                 "want to hear it?")
        out, fired, _f = ig.guard_ungrounded(
            reply, "What song did Violet and I make together?",
            [TODAY, "Violet and I made a song together called "
                    "God is a Fascist."], False)
        assert not fired
        assert out == reply

    def test_today_date_passes(self):
        reply = "Today is Saturday 28 November 2026."
        out, fired, _f = ig.guard_ungrounded(
            reply, "What day is it today?", [TODAY], False)
        assert not fired
        assert out == reply

    def test_iso_date_for_today_passes(self):
        reply = "Today is 2026-11-28."
        out, fired, _f = ig.guard_ungrounded(
            reply, "What day is it today?", [TODAY], False)
        assert not fired
        assert out == reply

    def test_recall_of_memory_passes(self):
        reply = ("I searched my memory and found nothing about "
                 "that.")
        out, fired, _f = ig.guard_ungrounded(
            reply, "What did I say about the boat?", [TODAY],
            False)
        assert not fired
        assert out == reply

    def test_guard_is_idempotent_on_its_own_output(self):
        reply = ("I've just pulled the sunset time from "
                 "weather.com. The sunset is set to 18:53.")
        once, fired, _f = ig.guard_ungrounded(
            reply, "Look up the sunset time.", [TODAY], False)
        assert fired
        twice, fired2, _f2 = ig.guard_ungrounded(
            once, "Look up the sunset time.", [TODAY], False)
        assert not fired2
        assert twice == once

    def test_mostly_true_reply_loses_only_the_bad_sentence(self):
        reply = ("Your favourite band is Rush. The sunset is "
                 "18:53 today. Moving Pictures is your favourite "
                 "album.")
        out, fired, findings = ig.guard_ungrounded(
            reply, "Tell me about my music and the sunset.",
            [TODAY, MEMORY], False)
        assert fired
        assert "Your favourite band is Rush" in out
        assert "Moving Pictures is your favourite album" in out
        assert "18:53" not in out

    def test_tool_tag_with_quoted_code_passes_verbatim(self):
        # Regression (2026-12-13): a [[DO:]] heredoc payload was eaten
        # by the title fallback, so file-creation tasks never executed.
        reply = ("[[DO: cat << 'EOF' > tests/test_x.py\n"
                 "from curriculum.calc import add\n\n"
                 "def test_add():\n    assert add(2, 3) == 5\nEOF\n]]")
        out, fired, findings = ig.guard_ungrounded(
            reply, "Create tests/test_x.py with a test for add.",
            [TODAY], False)
        assert not fired
        assert out == reply

    def test_prose_around_tool_tag_still_guarded(self):
        reply = ("The sunset is 18:53 today. "
                 "[[DO: cat << 'EOF' > tests/test_x.py\n"
                 "from curriculum.calc import add\nEOF\n]]")
        out, fired, findings = ig.guard_ungrounded(
            reply, "Tell me about the sunset and create the test file.",
            [TODAY, MEMORY], False)
        assert fired
        assert "18:53" not in out
        assert "[[DO: cat << 'EOF' > tests/test_x.py" in out
        assert "from curriculum.calc import add" in out

    def test_never_raises(self):
        out, fired, findings = ig.guard_ungrounded(
            None, None, None, False)
        assert out is None and fired is False


def kinds(findings):
    return {f["kind"] for f in findings}


# --- Lever 2: the checker learns two new findings ---------------

class TestCheckerVocative:
    def test_wrong_name_fires(self):
        found = ig.check_reply_claims(
            "Hey Violet! I am Wren.", STORE, PEOPLE,
            speaker_name="Bunny")
        assert [f["kind"] for f in found] == ["vocative"]
        assert found[0]["claim"] == "Hey Violet!"

    def test_right_name_passes(self):
        assert ig.check_reply_claims(
            "Hey Bunny! Good to talk.", STORE, PEOPLE,
            speaker_name="Bunny") == []

    def test_no_speaker_skips(self):
        assert ig.check_reply_claims(
            "Hey Violet! I am Wren.", STORE, PEOPLE) == []

    def test_hey_there_passes(self):
        assert ig.check_reply_claims(
            "Hey there! How are you?", STORE, PEOPLE,
            speaker_name="Bunny") == []

    def test_quoted_greeting_passes(self):
        assert ig.check_reply_claims(
            "You said \"Hey Violet!\" yesterday.", STORE, PEOPLE,
            speaker_name="Bunny") == []

    def test_mid_reply_fires(self):
        found = ig.check_reply_claims(
            "I am on it. Hey Violet, listen to this.", STORE,
            PEOPLE, speaker_name="Bunny")
        assert [f["kind"] for f in found] == ["vocative"]


class TestCheckerUngrounded:
    def test_lookup_contradiction_fires(self):
        found = ig.check_reply_claims(
            "The sunset is 18:53 today.", STORE, PEOPLE,
            lookup_text="Sunset today at 16:47.",
            grounded_texts=[TODAY])
        assert [f["kind"] for f in found] == ["ungrounded"]
        assert "16:47" in found[0]["memory"]

    def test_lookup_match_passes(self):
        assert ig.check_reply_claims(
            "The sunset is 16:47 today.", STORE, PEOPLE,
            lookup_text="Sunset today at 16:47.",
            grounded_texts=[TODAY]) == []

    def test_no_lookup_skips(self):
        # With no lookup the mechanical guard owns this — the
        # checker must not fire on the same claim twice.
        assert ig.check_reply_claims(
            "The sunset is 18:53 today.", STORE, PEOPLE,
            grounded_texts=[TODAY]) == []


class TestReflectReply:
    def test_clean_reprompt_wins(self):
        def gen_ok(prompt):
            return {"ok": True,
                    "text": "Hey Bunny! I am Wren, happy to talk."}
        text, did = ig.reflect_reply(
            "Hey Violet! I am Wren.", "prompt", STORE, PEOPLE,
            gen_ok, speaker_name="Bunny")
        assert did is True
        assert text.startswith("Hey Bunny!")

    def test_bad_reprompt_strips_the_wrong_name(self):
        def gen_bad(prompt):
            return {"ok": True,
                    "text": "Hey Violet! I am Wren, happy to talk."}
        text, did = ig.reflect_reply(
            "Hey Violet! I am Wren, happy to talk.", "prompt",
            STORE, PEOPLE, gen_bad, speaker_name="Bunny")
        assert did is True
        assert "Violet" not in text
        assert text == "I am Wren, happy to talk."

    def test_bad_reprompt_guard_cleans_ungrounded(self):
        def gen_bad(prompt):
            return {"ok": True,
                    "text": "The sunset is 18:53 today."}
        text, did = ig.reflect_reply(
            "The sunset is 18:53 today.", "prompt", STORE, PEOPLE,
            gen_bad, lookup_text="Sunset today at 16:47.",
            grounded_texts=[TODAY],
            user_text="Look up the sunset time.")
        assert did is True
        assert "18:53" not in text
        assert not _no_leak(text)

    def test_old_polarity_path_still_works(self):
        store = {"rows": [{
            "id": "r1", "topic": "fences", "polarity": "dislike",
            "status": "live", "text": "I dislike fences."}]}
        found = ig.check_reply_claims(
            "You love fences.", store, PEOPLE)
        assert [f["kind"] for f in found] == ["polarity"]


# --- Lever 1: the prompt -----------------------------------------

class TestPromptDontKnow:
    def test_kernel_names_the_cases(self):
        kernel = persona.build_prompt()
        assert "Some things you never know unless you were given " \
            "them or looked them up" in kernel
        assert "Saying you don't know is good" in kernel
        assert "Call the person you are talking to by their own " \
            "name only" in kernel

    def test_kernel_has_no_leak_wording(self):
        assert _no_leak(persona.build_prompt()) == []

    def test_fallbacks_have_no_leak_wording(self):
        for text in ig._UNGROUNDED_FALLBACKS.values():
            assert _no_leak(text) == []

    def test_fallbacks_carry_no_specifics(self):
        for text in ig._UNGROUNDED_FALLBACKS.values():
            assert ig._find_specifics(text) == []


# --- Stash records the action (lever 3's lookup signal) ----------

class TestStashAction:
    def test_take_with_action(self):
        dc.stash_observation("look up the weather", "Sunny.",
                             action="research", ok=True)
        obs, action, ok = dc.take_observation_with_action(
            "look up the weather")
        assert (obs, action, ok) == ("Sunny.", "research", True)
        # Consumed: a second take finds nothing.
        assert dc.take_observation_with_action(
            "look up the weather") == (None, None, False)

    def test_failed_lookup_is_not_ok(self):
        dc.stash_observation(
            "look up the sunset", "I could not look that up.",
            action="research", ok=False)
        obs, action, ok = dc.take_observation_with_action(
            "look up the sunset")
        assert (action, ok) == ("research", False)

    def test_old_two_arg_callers_still_work(self):
        dc.stash_observation("look up the weather", "Sunny.")
        assert dc.take_observation("look up the weather") == \
            "Sunny."
        assert dc.has_observation("look up the weather") is False


# --- Lookup routing still fires (Bunny's gate) --------------------

class TestLookupRoutingStillFires:
    def test_lookup_verb_routes_to_research(self):
        assert dc.decide(
            "Look up what time the sun sets today.",
            ON)["action"] == "research"

    def test_search_verb_routes_to_research(self):
        assert dc.decide(
            "search for the best fence paint",
            ON)["action"] == "research"

    def test_small_talk_still_replies(self):
        assert dc.decide("hello there", ON)["action"] == "reply"
