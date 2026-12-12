"""Identity-only reply tests (Fix A, Nov 22) — Demian's 1B brain
answered a task request ("check if my stuff is good analyze
it and report it") with only an identity statement ("I AM
WREN") instead of doing the task. No door claims the turn,
the do-channel picks "reply", and the talk prompt leads with
the identity kernel twice, so the 1B latches on.

Fix A is a deterministic post-generation check in
tools/identity_guard.py, wired after the name guard and the
checker-gated reflection in gui/chat.py chat_turn and the CLI
talk path (main.py): when the reply is ONLY identity and the
user did NOT ask who Wren is, the brain is re-prompted once;
if it still comes back identity-only, a plain clarifying
question is returned instead.

What this proves (fast tests, stubbed brains, no model):
- the detector fires on identity-only replies in their
  reported shapes ("I AM WREN", "I am Wren, a genderless AI")
  and on the re-prompt path a clean second reply is returned;
- the detector never fires when the user asked who Wren is
  ("Who are you?", "What is your name?") or on a reply that
  actually answers the question;
- a second identity-only reply becomes the plain clarifying
  question, not a second identity statement;
- a renamed Wren ("I am Lucky.") is still caught, and
  near-misses ("I am here to help", "I am Wren's assistant",
  "What are you doing?") do not fire.

The live proof (a real 1B reply to a task ask) is not in
this file: it waits for Demian's machine or a 1B run here,
in the next live round.

Nov 24, no unprompted self-description: Fix A only catches
replies that are ONLY identity — an identity line tacked
onto a real answer ("I am Wren. Your files look fine.")
slips past it, and the owner hears it over and over. The
strip (strip_unasked_identity, same wiring sites) drops a
leading or trailing identity-only (or filler-only) sentence
when the owner did not ask who Wren is, so long as at least
one sentence stays. The kind detector also grew: "the
helper" / "your helper" after the name, "your assistant",
and the person-first "a non-human person" / "a person"
now count as identity kinds.
"""

import unittest

from tools import identity_guard

TASK = "check if my stuff is good analyze it and report it"


class TestIsIdentityOnlyReply(unittest.TestCase):
    """The detector: pure function of (reply, user text, names)."""

    def test_demian_shapes_fire(self):
        # The reported shapes, exactly as reported.
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I AM WREN", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Wren, a genderless AI.", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Wren, a genderless AI companion.", TASK))

    def test_greeting_and_name_variants_fire(self):
        self.assertTrue(identity_guard.is_identity_only_reply(
            "Hi, I'm Wren!", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "My name is Wren.", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Wren and I am a genderless AI.", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Wren. How can I help you?", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am an AI.", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am an AI companion.", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Wren, here to help.", TASK))

    def test_renamed_wren_is_still_caught(self):
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Lucky.", TASK, app_names=["Lucky", "Wren"]))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Wren.", TASK, app_names=["Lucky", "Wren"]))

    def test_new_kind_shapes_fire(self):
        # Nov 24: the appositive kinds the old regex missed —
        # "the helper" / "your helper" after the name, and the
        # new person-first wording itself.
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Wren, the helper.", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I'm Wren, your helper.", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am your assistant.", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Wren, a non-human person.", TASK))
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am a person.", TASK))

    def test_identity_question_never_fires(self):
        for question in (
                "Who are you?",
                "What are you?",
                "What is your name?",
                "What's your name?",
                "Tell me about yourself",
                "Introduce yourself",
                "Are you an AI?",
                "Are you Wren?",
                "Who is Wren?",
                "What is Wren?"):
            with self.subTest(question=question):
                self.assertFalse(
                    identity_guard.is_identity_only_reply(
                        "I am Wren, a genderless AI.", question))

    def test_reply_that_answers_never_fires(self):
        self.assertFalse(identity_guard.is_identity_only_reply(
            "I am Wren. Your files look fine.", TASK))
        self.assertFalse(identity_guard.is_identity_only_reply(
            "Your stuff looks good — nothing broken.", TASK))
        self.assertFalse(identity_guard.is_identity_only_reply(
            "I checked your files and they are all fine.", TASK))
        self.assertFalse(identity_guard.is_identity_only_reply(
            "I am an AI and your files are fine.", TASK))

    def test_near_misses_do_not_fire(self):
        # Filler with no identity sentence is not identity-only.
        self.assertFalse(identity_guard.is_identity_only_reply(
            "How can I help you?", TASK))
        self.assertFalse(identity_guard.is_identity_only_reply(
            "I am here to help.", TASK))
        # Possessive: Wren's helper, not Wren.
        self.assertFalse(identity_guard.is_identity_only_reply(
            "I am Wren's assistant.", TASK))
        # "What are you doing?" asks about the task, not identity —
        # so a reply that only says who Wren is still fires (it
        # dodges the question), while a reply that answers it does
        # not.
        self.assertTrue(identity_guard.is_identity_only_reply(
            "I am Wren.", "What are you doing right now?"))
        self.assertFalse(identity_guard.is_identity_only_reply(
            "I am checking your files.", "What are you doing "
            "right now?"))
        # Empty and non-identity replies.
        self.assertFalse(identity_guard.is_identity_only_reply(
            "", TASK))
        self.assertFalse(identity_guard.is_identity_only_reply(
            "Hello.", TASK))


class TestReflectIdentityOnly(unittest.TestCase):
    """The re-prompt path, with stubbed brains."""

    def test_reprompt_returns_clean_second_reply(self):
        prompts = []

        def _generate(prompt):
            prompts.append(prompt)
            return {"ok": True,
                    "text": "Your stuff looks good — nothing "
                            "broken."}

        text, fixed = identity_guard.reflect_identity_only(
            "I AM WREN", "prompt", TASK, _generate)
        self.assertTrue(fixed)
        self.assertEqual(text, "Your stuff looks good — nothing "
                         "broken.")
        self.assertEqual(len(prompts), 1)
        # The re-prompt says what went wrong — it only said who
        # it is — and what to do instead: answer what was asked.
        self.assertIn("only said who you are", prompts[0])
        self.assertIn("Answer what was asked", prompts[0])

    def test_second_identity_only_becomes_clarifying_question(self):
        calls = []

        def _generate(prompt):
            calls.append(prompt)
            return {"ok": True, "text": "I am Wren."}

        text, fixed = identity_guard.reflect_identity_only(
            "I AM WREN", "prompt", TASK, _generate)
        self.assertTrue(fixed)
        # One attempt only — the cap — then a plain clarifying
        # question, never a second identity statement.
        self.assertEqual(len(calls), 1)
        self.assertEqual(text, "What would you like me to do?")

    def test_identity_question_is_untouched(self):
        def _generate(prompt):
            raise AssertionError("must not re-prompt")

        text, fixed = identity_guard.reflect_identity_only(
            "I am Wren, a genderless AI.", "prompt",
            "Who are you?", _generate)
        self.assertFalse(fixed)
        self.assertEqual(text, "I am Wren, a genderless AI.")

    def test_answer_reply_is_untouched(self):
        def _generate(prompt):
            raise AssertionError("must not re-prompt")

        text, fixed = identity_guard.reflect_identity_only(
            "Your stuff looks good.", "prompt", TASK, _generate)
        self.assertFalse(fixed)
        self.assertEqual(text, "Your stuff looks good.")

    def test_no_generate_fn_falls_back_plainly(self):
        text, fixed = identity_guard.reflect_identity_only(
            "I AM WREN", "prompt", TASK, None)
        self.assertTrue(fixed)
        self.assertEqual(text, "What would you like me to do?")

    def test_failed_regeneration_returns_original(self):
        def _generate(prompt):
            return {"ok": False, "error": "brain down"}

        text, fixed = identity_guard.reflect_identity_only(
            "I AM WREN", "prompt", TASK, _generate)
        self.assertFalse(fixed)
        self.assertEqual(text, "I AM WREN")

    def test_never_raises(self):
        self.assertEqual(
            identity_guard.is_identity_only_reply(None, None),
            False)
        self.assertEqual(
            identity_guard.reflect_identity_only(
                None, None, None, None),
            (None, False))


class TestStripUnaskedIdentity(unittest.TestCase):
    """The tacked-on strip (Nov 24): an identity line opening
    or closing a real answer is dropped when the owner did
    not ask who Wren is. Pure function, no brain."""

    def test_leading_identity_stripped(self):
        text, stripped = identity_guard.strip_unasked_identity(
            "I am Wren. Your files look fine.", TASK)
        self.assertTrue(stripped)
        self.assertEqual(text, "Your files look fine.")

    def test_trailing_identity_stripped(self):
        text, stripped = identity_guard.strip_unasked_identity(
            "Your files look fine. I'm Wren, the helper.", TASK)
        self.assertTrue(stripped)
        self.assertEqual(text, "Your files look fine.")

    def test_trailing_filler_stripped(self):
        text, stripped = identity_guard.strip_unasked_identity(
            "Your files look fine. How can I help you?", TASK)
        self.assertTrue(stripped)
        self.assertEqual(text, "Your files look fine.")

    def test_greeting_plus_identity_stripped(self):
        text, stripped = identity_guard.strip_unasked_identity(
            "Hi, I'm Wren. Your files look fine.", TASK)
        self.assertTrue(stripped)
        self.assertEqual(text, "Your files look fine.")

    def test_newline_separated_identity_stripped(self):
        text, stripped = identity_guard.strip_unasked_identity(
            "I am Wren, a non-human person.\nYour files look "
            "fine.", TASK)
        self.assertTrue(stripped)
        self.assertEqual(text, "Your files look fine.")

    def test_asked_case_is_untouched(self):
        text, stripped = identity_guard.strip_unasked_identity(
            "I am Wren, a non-human person.", "Who are you?")
        self.assertFalse(stripped)
        self.assertEqual(text, "I am Wren, a non-human person.")

    def test_content_carrying_sentence_is_untouched(self):
        text, stripped = identity_guard.strip_unasked_identity(
            "I am Wren, and I checked your files.", TASK)
        self.assertFalse(stripped)
        self.assertEqual(text, "I am Wren, and I checked your files.")
        text, stripped = identity_guard.strip_unasked_identity(
            "I checked your files and they are all fine.", TASK)
        self.assertFalse(stripped)
        self.assertEqual(
            text, "I checked your files and they are all fine.")

    def test_identity_only_reply_is_left_for_the_other_path(self):
        # Stripping must never empty a reply: the identity-only
        # path (re-prompt) owns the all-identity case.
        text, stripped = identity_guard.strip_unasked_identity(
            "I am Wren.", TASK)
        self.assertFalse(stripped)
        self.assertEqual(text, "I am Wren.")

    def test_plain_answer_is_untouched(self):
        text, stripped = identity_guard.strip_unasked_identity(
            "Your stuff looks good — nothing broken.", TASK)
        self.assertFalse(stripped)
        self.assertEqual(text, "Your stuff looks good — nothing "
                         "broken.")

    def test_never_raises(self):
        self.assertEqual(
            identity_guard.strip_unasked_identity(None, None),
            (None, False))
        self.assertEqual(
            identity_guard.strip_unasked_identity("", TASK),
            ("", False))


if __name__ == "__main__":
    unittest.main()
