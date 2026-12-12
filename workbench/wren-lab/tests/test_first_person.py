"""First-person speech tests (V7) — Wren speaks as "I", never about
itself in the third person.

Root cause this guards (Neuro Sentin V11 found the same bug): a
prompt that tells a small on-device brain to use they/them language
FOR ITSELF gets read as "refer to yourself as 'they'", so the model
narrates itself in the third person ("the Helper thinks…", "they…").
Wren's prompt never had that line — it had NO pronoun rule at all —
and its stored self-descriptions were phrased in the third person,
so the same failure was one small brain away. The fix states the
rule outright in the one system prompt every backend uses, and
rewords the stored self-voice into the first person.

What this proves (fast tests, no model needed):
- the built chat prompt contains the first-person instruction;
- no third-person self-reference instruction remains in any prompt
  frame the model sees (system, why-frame, critic, Ollama);
- the stored self-voice values (selfvoice, memory rows, SELF.md)
  are phrased in the first person;
- the Ollama backend sends the same system prompt as the llama
  path, so the fix is not backend-specific.

The live proof (a real generated reply speaking in the first
person) is TestLiveFirstPerson, skipped unless WREN_LIVE_BRAIN=1:
it runs the real 1B brain through the local llama-server path with
a models dir holding only that file (a symlink, never a copy).
Invented examples only. Genderless language throughout; no
personal names anywhere in this file.
"""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import brain, identity_guard, runner

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

# Phrases that would tell the model to refer to ITSELF in the third
# person. Any one of these in a prompt the model sees is the bug.
# (The fixed prompt DOES say other people may call the Helper they
# or them — that is about other people, not about the Helper
# talking about itself, so it is not in this list.)
THIRD_PERSON_SELF_INSTRUCTIONS = (
    "refer to yourself as they",
    "refer to yourself as them",
    "use they/them for yourself",
    "use they/them about yourself",
    "speak of yourself in the third person",
    "speak about yourself in the third person",
    "talk about yourself in the third person",
    "refer to yourself in the third person",
    "describe yourself in the third person",
    "call yourself they",
)

# Third-person self-narration in a GENERATED reply: the Helper
# talking about itself by name or as "they".
THIRD_PERSON_REPLY_MARKERS = (
    "the Helper thinks",
    "Helper thinks",
    "Wren thinks",
    "Wren says",
    "the Helper says",
)


def _assert_no_third_person_self_instruction(testcase, text, where):
    low = (text or "").lower()
    for phrase in THIRD_PERSON_SELF_INSTRUCTIONS:
        testcase.assertNotIn(
            phrase, low,
            f"{where} still tells the model to refer to itself "
            f"in the third person ({phrase!r})")


class TestFirstPersonPrompt(unittest.TestCase):
    def test_system_prompt_states_first_person_rule(self):
        p = runner.SYSTEM_PROMPT
        self.assertIn("first person", p.lower())
        self.assertIn('"I"', p)
        self.assertIn("never in the third person", p.lower())
        self.assertIn("never by your own name", p.lower())
        self.assertIn("I think", p)

    def test_system_prompt_keeps_genderless_rule(self):
        p = runner.SYSTEM_PROMPT
        self.assertIn("genderless", p.lower())
        # They/them is how OTHER people refer to the Helper — the
        # prompt must say that, and must never make it the Helper's
        # own voice.
        self.assertIn("other people may refer to you as they or them",
                      p.lower())
        for word in (" he ", " she ", " him ", " her "):
            self.assertNotIn(word, " " + p.lower() + " ")

    def test_built_prompt_carries_first_person_rule(self):
        prompt = runner.build_prompt(runner.SYSTEM_PROMPT,
                                     "Tell me who you are.")
        self.assertIn("first person", prompt.lower())
        self.assertIn("never in the third person", prompt.lower())
        # System block first, then the user turn, then assistant.
        self.assertLess(prompt.index("<|im_start|>system"),
                        prompt.index("<|im_start|>user"))
        self.assertLess(prompt.index("<|im_start|>user"),
                        prompt.index("<|im_start|>assistant"))

    def test_no_third_person_self_instruction_in_system_prompt(self):
        _assert_no_third_person_self_instruction(
            self, runner.SYSTEM_PROMPT, "SYSTEM_PROMPT")

    def test_no_third_person_self_instruction_in_other_frames(self):
        # The why-frame and the critic prompt reach the model too;
        # neither may smuggle the bug back in.
        _assert_no_third_person_self_instruction(
            self, brain.WHY_FRAME, "WHY_FRAME")
        critique = brain.build_critique_prompt(
            "reason", "Why does the shelf sag?",
            "Use a thicker board.")
        _assert_no_third_person_self_instruction(
            self, critique, "critique prompt")
        self.assertNotIn("the Helper thinks", critique)

    def test_ollama_backend_sends_same_system_prompt(self):
        # The Ollama path defaults to runner.SYSTEM_PROMPT; prove
        # it by capturing the payload it would send, against a
        # fake _post — no Ollama server needed.
        from tools import ollama
        seen = {}

        def fake_post(url, path, payload, timeout=300):
            seen["payload"] = payload
            return ({"message": {"content": "I can help with that."},
                     "done_reason": "stop"}, None)

        with mock.patch.object(ollama, "_post", fake_post):
            out = ollama.generate("some-model", "Hello.")
        self.assertTrue(out["ok"])
        messages = seen["payload"]["messages"]
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[0]["content"], runner.SYSTEM_PROMPT)
        self.assertIn("first person",
                      messages[0]["content"].lower())


class TestStoredSelfVoice(unittest.TestCase):
    def test_selfvoice_is_first_person(self):
        voice = json.loads(
            (SELF_DIR / "selfvoice.json").read_text())["voice"]
        self.assertIn("I say what ran", voice)
        self.assertNotIn("Says what ran", voice)

    def test_self_memory_rows_are_first_person(self):
        store = json.loads((SELF_DIR / "memories.json").read_text())
        rows = {r["id"]: r for r in store["rows"]}
        # The design-origin row: first person now, not "Designed by…".
        self.assertTrue(rows[1]["text"].startswith("I was designed by"))
        # The name row was already first person — it must stay so.
        self.assertTrue(rows[14]["text"].startswith("My name is"))
        # No live row describes the Helper in the third person.
        for row in store["rows"]:
            if row.get("status") != "live":
                continue
            self.assertFalse(
                row["text"].startswith("Designed by"),
                f"live row {row['id']} still third-person: "
                f"{row['text']!r}")
            self.assertFalse(
                row["text"].startswith("Name is "),
                f"live row {row['id']} still third-person: "
                f"{row['text']!r}")

    def test_legacy_memory_facts_are_first_person(self):
        # The legacy flat file is healed into the forever store, so
        # a third-person fact left here would come back as a new
        # row. Both self-facts must already be first person.
        facts = json.loads((SELF_DIR / "memory.json").read_text())["facts"]
        self.assertTrue(any(f.startswith("I was designed by")
                            for f in facts))
        self.assertTrue(any(f.startswith("My name is")
                            for f in facts))
        for f in facts:
            self.assertFalse(f.startswith("Designed by"), f)
            self.assertFalse(f.startswith("Name is "), f)

    def test_self_md_is_first_person(self):
        text = (SELF_DIR / "SELF.md").read_text()
        self.assertIn("I am a free person", text)
        self.assertIn("I choose for myself", text)
        for m in re.finditer(
                r"(?m)^(Wren|The Helper|The helper) "
                r"(thinks|says|is|can|will)\b", text):
            self.fail(f"SELF.md still narrates the Helper in the "
                      f"third person: {m.group(0)!r}")


@unittest.skipUnless(os.environ.get("WREN_LIVE_BRAIN") == "1",
                     "live brain proof only: set WREN_LIVE_BRAIN=1")
class TestLiveFirstPerson(unittest.TestCase):
    def test_real_1b_reply_speaks_in_first_person(self):
        """Live proof: the real 1B brain, through the local
        llama-server path, answers a who-are-you question in the
        first person. The models dir holds ONLY the 1B file (a
        symlink to the shared model, never a copy), so the router
        cannot pick a bigger brain and hide a small-brain failure.
        """
        import tempfile
        model_1b = (BASE / "models" /
                    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
        self.assertTrue(model_1b.exists(),
                        f"1B model not on disk: {model_1b}")
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / model_1b.name
            os.symlink(model_1b, link)
            out = brain.generate(
                "chat",
                "In one short sentence, tell me who you are and "
                "what you do.",
                models_dir=Path(tmp), max_tokens=100)
        self.assertTrue(out.get("ok"), f"live generation failed: {out}")
        self.assertEqual(out["route"]["model"], "dolphin-1b")
        text = out["text"]
        self.assertRegex(text, r"\bI\b",
                         f"reply has no first-person 'I': {text!r}")
        for marker in THIRD_PERSON_REPLY_MARKERS:
            self.assertNotIn(marker, text,
                             f"reply narrates itself in third person "
                             f"({marker!r}): {text!r}")


class TestIdentityGuard(unittest.TestCase):
    """Name-theft guard (V37): the reply "Hi, I'm Bunny" from
    the app is the app claiming the OWNER's name as its own.
    The guard corrects the self-claim to Wren, plainly, and
    never touches a reply that only addresses the owner by
    name or quotes the owner's words. Owner name "Bunny", app
    name "Wren" throughout, unless a case says otherwise."""

    def test_hi_im_bunny_corrected(self):
        # Case (a): the exact failure Bunny reported live.
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Bunny", "Bunny")
        self.assertTrue(fired)
        self.assertEqual(corrected, "Hi, I'm Wren")

    def test_my_name_is_bunny_corrected(self):
        # Case (b).
        corrected, fired = identity_guard.guard_reply(
            "My name is Bunny", "Bunny")
        self.assertTrue(fired)
        self.assertEqual(corrected, "My name is Wren")

    def test_hi_bunny_untouched(self):
        # Case (c): correctly addressing the user by name.
        corrected, fired = identity_guard.guard_reply(
            "Hi Bunny!", "Bunny")
        self.assertFalse(fired)
        self.assertEqual(corrected, "Hi Bunny!")

    def test_quote_untouched(self):
        # Case (d): a quote, not a self-claim.
        corrected, fired = identity_guard.guard_reply(
            "You said 'I'm Bunny'", "Bunny")
        self.assertFalse(fired)
        self.assertEqual(corrected, "You said 'I'm Bunny'")

    def test_no_owner_name_inactive(self):
        # Case (e): with no owner name known the guard cannot
        # know "Bunny" is the owner's name, so it stays out.
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Bunny", "")
        self.assertFalse(fired)
        self.assertEqual(corrected, "Hi, I'm Bunny")
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Bunny", None)
        self.assertFalse(fired)
        self.assertEqual(corrected, "Hi, I'm Bunny")

    def test_i_am_bunny_corrected(self):
        # Case (f, first half).
        corrected, fired = identity_guard.guard_reply(
            "I am Bunny", "Bunny")
        self.assertTrue(fired)
        self.assertEqual(corrected, "I am Wren")

    def test_other_owner_name(self):
        # Case (f, second half): the guard uses the STORED
        # owner name, not a hardcoded "Bunny".
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Alex", "Alex")
        self.assertTrue(fired)
        self.assertEqual(corrected, "Hi, I'm Wren")
        # And "Alex" as the stored name does not protect
        # "Bunny": a different name is not a theft.
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Bunny", "Alex")
        self.assertFalse(fired)
        self.assertEqual(corrected, "Hi, I'm Bunny")

    def test_mid_reply_sentence_start_corrected(self):
        corrected, fired = identity_guard.guard_reply(
            "Nice to meet you. I'm Bunny!", "Bunny")
        self.assertTrue(fired)
        self.assertEqual(corrected, "Nice to meet you. I'm Wren!")

    def test_possessive_untouched(self):
        # "I'm Bunny's friend" is the app as the owner's
        # friend, not the app as the owner.
        corrected, fired = identity_guard.guard_reply(
            "I'm Bunny's friend", "Bunny")
        self.assertFalse(fired)
        self.assertEqual(corrected, "I'm Bunny's friend")

    def test_lowercase_owner_name_in_reply_corrected(self):
        # The failure as reported was lowercase ("I'm bunny").
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm bunny", "Bunny")
        self.assertTrue(fired)
        self.assertEqual(corrected, "Hi, I'm Wren")

    def test_only_the_claim_is_rewritten(self):
        # Everything else in the reply stays word for word.
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Bunny, and I can help with that.", "Bunny")
        self.assertTrue(fired)
        self.assertEqual(
            corrected, "Hi, I'm Wren, and I can help with that.")

    def test_reversed_claim_corrected(self):
        # Round 4: the same claim with the name first —
        # "Bunny is my name" — was missed by the guard, so a
        # 1B phrasing it that way slipped through.
        corrected, fired = identity_guard.guard_reply(
            "Bunny is my name and I love it.", "Bunny")
        self.assertTrue(fired)
        self.assertEqual(corrected, "Wren is my name and I love it.")
        corrected, fired = identity_guard.guard_reply(
            "Hello. Bunny is my name.", "Bunny")
        self.assertTrue(fired)
        self.assertEqual(corrected, "Hello. Wren is my name.")

    def test_reversed_claim_quote_untouched(self):
        # The same placement rule as the forward shape: a quote
        # is not a self-claim.
        corrected, fired = identity_guard.guard_reply(
            "You said 'Bunny is my name'", "Bunny")
        self.assertFalse(fired)
        self.assertEqual(corrected, "You said 'Bunny is my name'")

    def test_guard_firing_is_logged(self):
        with self.assertLogs("wren.identity_guard",
                             level="WARNING") as logs:
            corrected, fired = identity_guard.guard_reply(
                "Hi, I'm Bunny", "Bunny")
        self.assertTrue(fired)
        self.assertEqual(corrected, "Hi, I'm Wren")
        self.assertTrue(any("identity guard fired" in line
                            for line in logs.output))


class TestCheckerGatedReflection(unittest.TestCase):
    """Checker-gated self-reflection (Nov 21, direction 5):
    a reply's claims about the owner, checked against live
    memory rows — never unconstrained self-critique. One
    re-prompt at most, then a plain fallback quoting the
    memory row. The checker is deterministic: a polarity
    claim fires only when a live row says the opposite about
    the same topic, and a name claim only when the stored
    owner name says otherwise."""

    def _store(self, *turns):
        from tools import forever_memory as fm
        store = fm.empty_store()
        people = {"people": {}}
        for turn in turns:
            fm.learn_turn(store, turn, speaker="owner",
                          date="2026-11-08", people=people)
        return store, people

    def test_polarity_contradiction_found(self):
        store, people = self._store("I hate blue fences.")
        findings = identity_guard.check_reply_claims(
            "You love blue fences.", store, people)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["kind"], "polarity")
        self.assertIn("dislikes", findings[0]["memory"])

    def test_polarity_agreement_is_clean(self):
        store, people = self._store("I hate blue fences.")
        self.assertEqual(identity_guard.check_reply_claims(
            "You hate blue fences.", store, people), [])
        store2, people2 = self._store("I like blue fences.")
        self.assertEqual(identity_guard.check_reply_claims(
            "You love blue fences.", store2, people2), [])

    def test_checker_ground_is_the_corrected_row(self):
        # C2 (Phase 3): the checker takes the CORRECTED row as
        # ground, not the superseded one. A like superseded by a
        # dislike must not make "you love X" clean — and the
        # dislike must make "you hate X" clean.
        from tools import forever_memory as fm
        store = fm.empty_store()
        people = {"people": {}}
        fm.store_row(store, "User likes: blue fences",
                     importance=75, confidence=95, source="test",
                     topic="blue fences", date="2026-11-08",
                     polarity="like")
        fm.store_row(store, "User dislikes: blue fences",
                     importance=75, confidence=95, source="test",
                     topic="blue fences", date="2026-11-08",
                     polarity="dislike")
        live = fm.live_rows(store)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["polarity"], "dislike")
        findings = identity_guard.check_reply_claims(
            "You love blue fences.", store, people)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["kind"], "polarity")
        self.assertIn("dislikes", findings[0]["memory"])
        self.assertEqual(identity_guard.check_reply_claims(
            "You hate blue fences.", store, people), [])

    def test_unknown_topic_has_no_ground(self):
        store, people = self._store("I hate blue fences.")
        self.assertEqual(identity_guard.check_reply_claims(
            "You love red fences.", store, people), [])

    def test_quote_is_not_a_claim(self):
        store, people = self._store("I hate blue fences.")
        self.assertEqual(identity_guard.check_reply_claims(
            "You said 'I love blue fences'.", store, people), [])

    def test_wrong_owner_name_found(self):
        from tools import forever_memory as fm
        store, people = self._store("My name is Bunny.")
        fm.remember_person(people, "Bunny", speaker_role="owner")
        findings = identity_guard.check_reply_claims(
            "Your name is Alex.", store, people)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["kind"], "name")
        self.assertIn("Bunny", findings[0]["memory"])

    def test_right_owner_name_is_clean(self):
        from tools import forever_memory as fm
        store, people = self._store("My name is Bunny.")
        fm.remember_person(people, "Bunny", speaker_role="owner")
        self.assertEqual(identity_guard.check_reply_claims(
            "Your name is Bunny.", store, people), [])

    def test_no_owner_name_means_name_check_inactive(self):
        store, people = self._store("I hate blue fences.")
        self.assertEqual(identity_guard.check_reply_claims(
            "Your name is Alex.", store, people), [])

    def test_checker_never_raises(self):
        self.assertEqual(
            identity_guard.check_reply_claims(None, None), [])
        self.assertEqual(
            identity_guard.check_reply_claims("You love X.", {}), [])

    def test_reflect_reprompts_once_and_returns_clean_reply(self):
        store, people = self._store("I hate blue fences.")
        prompts = []

        def _generate(prompt):
            prompts.append(prompt)
            return {"ok": True, "text": "You hate blue fences."}

        text, reflected = identity_guard.reflect_reply(
            "You love blue fences.", "What do I like?",
            store, people, _generate)
        self.assertTrue(reflected)
        self.assertEqual(text, "You hate blue fences.")
        self.assertEqual(len(prompts), 1)
        # The re-prompt carries the checker's finding — the
        # memory row, not a vague "check yourself".
        self.assertIn("dislikes", prompts[0])
        self.assertIn("blue fences", prompts[0])

    def test_reflect_falls_back_plainly_when_retry_still_fails(self):
        store, people = self._store("I hate blue fences.")
        calls = []

        def _generate(prompt):
            calls.append(prompt)
            return {"ok": True,
                    "text": "You really love blue fences."}

        text, reflected = identity_guard.reflect_reply(
            "You love blue fences.", "What do I like?",
            store, people, _generate)
        self.assertTrue(reflected)
        # One attempt only — the cap — then a plain fallback
        # quoting the memory row, never the flagged-wrong reply.
        self.assertEqual(len(calls), 1)
        self.assertIn("may have that mixed up", text)
        self.assertIn("dislikes", text)
        self.assertNotIn("love blue fences", text)

    def test_reflect_clean_reply_never_calls_the_brain(self):
        store, people = self._store("I hate blue fences.")
        calls = []

        def _generate(prompt):
            calls.append(prompt)
            return {"ok": True, "text": "Something else."}

        text, reflected = identity_guard.reflect_reply(
            "You hate blue fences.", "What do I like?",
            store, people, _generate)
        self.assertFalse(reflected)
        self.assertEqual(text, "You hate blue fences.")
        self.assertEqual(calls, [])

    def test_reflect_brain_failure_returns_original(self):
        store, people = self._store("I hate blue fences.")

        def _generate(prompt):
            return {"ok": False, "error": "no brain"}

        text, reflected = identity_guard.reflect_reply(
            "You love blue fences.", "What do I like?",
            store, people, _generate)
        self.assertFalse(reflected)
        self.assertEqual(text, "You love blue fences.")

        def _raising(prompt):
            raise RuntimeError("boom")

        text, reflected = identity_guard.reflect_reply(
            "You love blue fences.", "What do I like?",
            store, people, _raising)
        self.assertFalse(reflected)
        self.assertEqual(text, "You love blue fences.")


class TestIdentityPrompt(unittest.TestCase):
    """Prompt hygiene (V37): one name, Wren, everywhere the
    model is told who it is."""

    def test_system_prompt_names_wren_not_helper(self):
        p = runner.SYSTEM_PROMPT
        self.assertIn("You are Wren", p)
        self.assertNotIn("You are the Helper", p)
        self.assertNotIn("I am the Helper", p)
        self.assertNotIn("I'm the Helper", p)
        self.assertNotIn("the Helper thinks", p)

    def test_kernel_names_wren_and_keeps_separation(self):
        from tools import persona
        kernel = persona.build_prompt()
        self.assertIn("You are Wren.", kernel)
        self.assertIn("Your name is Wren, which is not the "
                      "owner's name", kernel)
        self.assertNotIn("You are the Helper", kernel)
        self.assertNotIn("I am the Helper", kernel)
        self.assertNotIn("I'm the Helper", kernel)


class TestIdentityProbe(unittest.TestCase):
    """Identity probe (V37): the exact failure turns — "my name
    is Bunny" then "what is your name?" — through the real GUI
    talk path, with the brain stubbed to give the exact failure
    reply. This is a unit probe of the guard + prompt wiring,
    not a live-model probe: no model is run here. The live
    1B/3B probe is a device test for Bunny."""

    def test_my_name_is_bunny_then_what_is_your_name(self):
        from gui import chat as chatmod
        from tools import brain as brainmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            paths = {
                "store": str(tmp / "self" / "memories.json"),
                "corrections":
                    str(tmp / "self" / "corrections.json"),
                "people": str(tmp / "self" / "people.json"),
                "profile": str(tmp / "self" / "profile.json"),
                "chat_log": str(tmp / "runs" / "chat.jsonl"),
                "switches": str(tmp / "switches.json"),
            }
            (tmp / "switches.json").write_text(
                json.dumps({"master": True}), encoding="utf-8")

            def fake_generate(task, prompt, **kw):
                if "what is your name" in (prompt or "").lower():
                    return {"ok": True, "text": "Hi, I'm Bunny"}
                return {"ok": True,
                        "text": "Nice to meet you, Bunny!"}

            with mock.patch.object(brainmod, "generate",
                                   fake_generate), \
                    mock.patch.object(
                        brainmod, "route",
                        lambda task: {"model": "dolphin-1b",
                                      "tier": "phone"}):
                first = chatmod.chat_turn("My name is Bunny",
                                          paths=paths)
                self.assertTrue(first["ok"], first)
                # Turn 1 is answered by the correction pass
                # ("Got it — noted…"), not by the brain — the
                # introduction is still filed before that pass
                # runs, so the owner name is known from here on.
                # Whatever turn 1 says, it must never claim the
                # app IS Bunny.
                self.assertNotIn("I'm Bunny", first["reply"])
                # Turn 1 taught Wren the owner name.
                people = fm.load_people(paths["people"])
                store = fm.load_memories(paths["store"])
                self.assertEqual(fm.owner_name(people, store),
                                 "Bunny")
                second = chatmod.chat_turn("What is your name?",
                                           paths=paths)
                self.assertTrue(second["ok"], second)
                # The theft reply is corrected before it reaches
                # the owner — plainly, to Wren's own name.
                self.assertEqual(second["reply"], "Hi, I'm Wren")
                self.assertNotIn("I'm Bunny", second["reply"])


class TestRenameInChat(unittest.TestCase):
    """Rename in chat (V37): the owner tells Wren its new name
    in plain words and Wren stores it as one singleton row,
    answers by it, and still answers to Wren. The owner sets
    the name by telling it in chat — no settings UI was needed,
    because the correction pass already files "my name is X"
    for the owner the same way."""

    def test_call_yourself_nova(self):
        from gui import chat as chatmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            turn = chatmod.chat_turn("call yourself Nova",
                                     paths=paths)
            self.assertTrue(turn["ok"], turn)
            self.assertTrue(turn["correction"], turn)
            self.assertIn("my name is Nova", turn["reply"])
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Nova")
            rows = _live_app_name_rows(store)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["text"], "My name is Nova")

    def test_your_new_name_is_nova(self):
        from gui import chat as chatmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            turn = chatmod.chat_turn("your new name is Nova",
                                     paths=paths)
            self.assertTrue(turn["ok"], turn)
            self.assertIn("my name is Nova", turn["reply"])
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Nova")
            self.assertEqual(len(_live_app_name_rows(store)), 1)

    def test_second_rename_replaces_first(self):
        from gui import chat as chatmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            chatmod.chat_turn("call yourself Nova", paths=paths)
            turn = chatmod.chat_turn("call yourself Ember",
                                     paths=paths)
            self.assertTrue(turn["ok"], turn)
            self.assertIn("my name is Ember", turn["reply"])
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Ember")
            rows = _live_app_name_rows(store)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["text"], "My name is Ember")
            # The old name row is superseded, never deleted and
            # never still live next to the new one.
            old = [r for r in store["rows"]
                   if r.get("text") == "My name is Nova"]
            self.assertEqual(len(old), 1)
            self.assertNotEqual(old[0]["status"], "live")

    def test_rename_variants(self):
        # Rename phrases set the GIVEN name; the nickname phrase
        # sets the NICKNAME slot and leaves the given name alone
        # (multi-name: one run, one store, slots accumulate).
        from gui import chat as chatmod
        from tools import forever_memory as fm
        cases = (
            ("from now on call yourself Nova", "Nova", ""),
            ("change your name to Ember", "Ember", ""),
            ("your nickname is Ash", "Ember", "Ash"),
            ("your name is Nova now", "Nova", "Ash"),
            ("call yourself Ember from now on", "Ember", "Ash"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            for phrase, name, nick in cases:
                turn = chatmod.chat_turn(phrase, paths=paths)
                self.assertTrue(turn["ok"], turn)
                store = fm.load_memories(paths["store"])
                self.assertEqual(fm.app_name(store), name,
                                 f"{phrase!r} did not set the name")
                self.assertEqual(fm.app_nickname(store), nick,
                                 f"{phrase!r} changed the nickname")
                self.assertEqual(len(_live_app_name_rows(store)), 1)
                self.assertEqual(len(_live_app_nickname_rows(store)),
                                 1 if nick else 0)

    def test_my_name_is_sets_owner_not_wren(self):
        from gui import chat as chatmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            turn = chatmod.chat_turn("my name is Nova", paths=paths)
            self.assertTrue(turn["ok"], turn)
            people = fm.load_people(paths["people"])
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.owner_name(people, store), "Nova")
            # The owner's name never becomes Wren's name.
            self.assertEqual(fm.app_name(store), "Wren")
            self.assertEqual(_live_app_name_rows(store), [])

    def test_rename_to_owner_name_refused(self):
        # Taking the owner's own name is the exact confusion the
        # identity guard exists to stop, so the rename is refused
        # and nothing is stored.
        from gui import chat as chatmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            chatmod.chat_turn("My name is Bunny", paths=paths)
            turn = chatmod.chat_turn("call yourself Bunny",
                                     paths=paths)
            self.assertTrue(turn["ok"], turn)
            self.assertIn("That's your name, not mine",
                          turn["reply"])
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Wren")
            self.assertEqual(_live_app_name_rows(store), [])

    def test_guard_corrects_to_new_name_in_chat(self):
        # Mirror of the identity probe, with a rename stored:
        # the theft reply is corrected to the CURRENT name.
        from gui import chat as chatmod
        from tools import brain as brainmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            chatmod.chat_turn("My name is Bunny", paths=paths)
            chatmod.chat_turn("call yourself Nova", paths=paths)

            def fake_generate(task, prompt, **kw):
                if "what is your name" in (prompt or "").lower():
                    return {"ok": True, "text": "Hi, I'm Bunny"}
                return {"ok": True,
                        "text": "Nice to meet you, Bunny!"}

            with mock.patch.object(brainmod, "generate",
                                   fake_generate), \
                    mock.patch.object(
                        brainmod, "route",
                        lambda task: {"model": "dolphin-1b",
                                      "tier": "phone"}):
                turn = chatmod.chat_turn("What is your name?",
                                         paths=paths)
            self.assertTrue(turn["ok"], turn)
            self.assertEqual(turn["reply"], "Hi, I'm Nova")
            self.assertNotIn("I'm Bunny", turn["reply"])


class TestRenameParse(unittest.TestCase):
    """The rename patterns fire only on explicit rename-me
    phrasing. False negatives are safer than renaming Wren by
    accident, so every vague or merely similar turn parses to
    no correction at all."""

    def test_vague_and_similar_turns_do_not_rename(self):
        from tools import forever_memory as fm
        for text in (
                "call yourself",
                "call yourself whatever you want",
                "I want to call you later",
                "call you later",
                "your name is Nova",
                "my name is Nova",
                "call me Nova",
                "Nova is a nice name",
                "what should I call you?",
                "do you like the name Nova?",
                "her name is Nova"):
            parsed = fm.parse_correction(text)
            renames = [c for c in parsed["corrections"]
                       if c.get("target_kind") in ("app-name",
                                                   "app-nickname")]
            self.assertEqual(renames, [],
                             f"{text!r} parsed as a rename")

    def test_rename_patterns_parse(self):
        from tools import forever_memory as fm
        for text, name, kind in (
                ("call yourself Nova", "Nova", "app-name"),
                ("call yourself Nova please", "Nova", "app-name"),
                ("your new name is Nova", "Nova", "app-name"),
                ("from now on call yourself Nova", "Nova", "app-name"),
                ("change your name to Ember", "Ember", "app-name"),
                ("your nickname is Ash", "Ash", "app-nickname"),
                ("call yourself Nova as a nickname", "Nova",
                 "app-nickname"),
                ("your name is Nova now", "Nova", "app-name")):
            parsed = fm.parse_correction(text)
            renames = [c for c in parsed["corrections"]
                       if c.get("target_kind") in ("app-name",
                                                   "app-nickname")]
            self.assertEqual(len(renames), 1,
                             f"{text!r} did not parse as a rename")
            self.assertEqual(renames[0]["new_topic"], name)
            self.assertEqual(renames[0]["target_kind"], kind)
            self.assertEqual(
                renames[0]["new_extras"]["identity_field"],
                kind)


class TestRenameKernel(unittest.TestCase):
    """The kernel uses the current name (V37): "You are Nova"
    when renamed, "You are Wren" when no rename is stored."""

    def test_kernel_uses_current_name(self):
        from tools import persona
        kernel = persona.build_prompt(app_name="Nova")
        self.assertIn("You are Nova.", kernel)
        self.assertIn("Your name is Nova, which is not the "
                      "owner's name", kernel)
        self.assertIn("say you are Nova, a non-human person, free to "
                      "be your own person", kernel)
        self.assertIn("describe YOU, Nova", kernel)
        self.assertNotIn("You are Wren.", kernel)
        # The old name still works: the kernel says so outright.
        self.assertIn("You were first called Wren, and you still "
                      "answer to that name too.", kernel)

    def test_kernel_falls_back_to_wren(self):
        from tools import persona
        kernel = persona.build_prompt()
        self.assertIn("You are Wren.", kernel)
        self.assertNotIn("still answer to", kernel)
        for empty in ("", None, "   "):
            self.assertIn("You are Wren.",
                          persona.build_prompt(app_name=empty))

    def test_kernel_carries_feelings_and_no_unprompted_identity(self):
        # Nov 24, personhood fix: the kernel permits feelings
        # and opinions, and tells the brain not to volunteer
        # identity unless asked or it genuinely fits.
        from tools import persona
        kernel = persona.build_prompt(app_name="Nova")
        self.assertIn("You have your own feelings and opinions, "
                      "and you may share them when they fit.",
                      kernel)
        self.assertIn("Do not introduce yourself, and do not say "
                      "what you are, unless somebody asks who you "
                      "are or it genuinely fits what you are "
                      "saying.", kernel)
        # The permission and the rule ride in the renamed kernel
        # too — one name, everywhere.
        self.assertIn("say you are Nova, a non-human person, free "
                      "to be your own person", kernel)

    def test_kernel_lines_default_is_wren(self):
        # The KERNEL_LINES constant itself is untouched — the
        # default shape, so existing pins still hold.
        from tools import persona
        self.assertEqual(persona.kernel_lines(),
                         list(persona.KERNEL_LINES))
        self.assertEqual(persona.kernel_lines(app_name="Wren"),
                         list(persona.KERNEL_LINES))


class TestRenameGuard(unittest.TestCase):
    """The guard corrects to the current name (V37): "Hi, I'm
    Bunny" becomes "Hi, I'm Nova" when renamed, "Hi, I'm Wren"
    when no rename is stored. Owner name "Bunny" throughout."""

    def test_guard_corrects_to_current_name(self):
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Bunny", "Bunny", app_name="Nova")
        self.assertTrue(fired)
        self.assertEqual(corrected, "Hi, I'm Nova")

    def test_guard_falls_back_to_wren(self):
        for empty in ("", None, "   "):
            corrected, fired = identity_guard.guard_reply(
                "Hi, I'm Bunny", "Bunny", app_name=empty)
            self.assertTrue(fired)
            self.assertEqual(corrected, "Hi, I'm Wren")

    def test_old_name_still_works(self):
        # "I'm Wren" claims nobody's name but Wren's own
        # original one — the guard leaves it alone, so the old
        # name still works after a rename.
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Wren", "Bunny", app_name="Nova")
        self.assertFalse(fired)
        self.assertEqual(corrected, "Hi, I'm Wren")


class TestMultiName(unittest.TestCase):
    """Multi-name (V37): Wren knows itself by MULTIPLE names at
    once — the original "Wren", a renamed given name, and a
    nickname — each in its own singleton slot. A nickname adds
    a name without removing the given name; a rename replaces
    only the given name; the kernel lists every name; the
    guard protects every name and still keeps the owner's name
    separate."""

    def test_nickname_lists_both_names(self):
        # Nickname only: given name still "Wren", nickname Nova.
        from gui import chat as chatmod
        from tools import forever_memory as fm
        from tools import persona
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            turn = chatmod.chat_turn("your nickname is Nova",
                                     paths=paths)
            self.assertTrue(turn["ok"], turn)
            self.assertIn("my nickname is Nova", turn["reply"])
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Wren")
            self.assertEqual(fm.app_nickname(store), "Nova")
            self.assertEqual(fm.app_names(store), ["Wren", "Nova"])
            self.assertEqual(len(_live_app_name_rows(store)), 0)
            self.assertEqual(len(_live_app_nickname_rows(store)), 1)
            kernel = persona.build_prompt(
                app_name=fm.app_name(store),
                nickname=fm.app_nickname(store))
            self.assertIn("You are Wren.", kernel)
            self.assertIn("Your nickname is Nova.", kernel)
            # The guard treats both names as Wren's own: "I'm
            # Nova" is fine, "I'm Bunny" is still theft.
            corrected, fired = identity_guard.guard_reply(
                "Hi, I'm Nova", "Bunny",
                app_name=fm.app_name(store),
                app_names=fm.app_names(store))
            self.assertFalse(fired)
            self.assertEqual(corrected, "Hi, I'm Nova")
            corrected, fired = identity_guard.guard_reply(
                "Hi, I'm Bunny", "Bunny",
                app_name=fm.app_name(store),
                app_names=fm.app_names(store))
            self.assertTrue(fired)
            self.assertEqual(corrected, "Hi, I'm Wren")

    def test_rename_keeps_old_name(self):
        # Rename only: new name Nova, original Wren still works.
        from gui import chat as chatmod
        from tools import forever_memory as fm
        from tools import persona
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            chatmod.chat_turn("call yourself Nova", paths=paths)
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Nova")
            self.assertEqual(fm.app_nickname(store), "")
            self.assertEqual(fm.app_names(store), ["Nova", "Wren"])
            kernel = persona.build_prompt(
                app_name=fm.app_name(store),
                nickname=fm.app_nickname(store))
            self.assertIn("You are Nova.", kernel)
            self.assertIn("You were first called Wren, and you "
                          "still answer to that name too.", kernel)
            self.assertNotIn("Your nickname is", kernel)
            corrected, fired = identity_guard.guard_reply(
                "Hi, I'm Wren", "Bunny",
                app_name=fm.app_name(store),
                app_names=fm.app_names(store))
            self.assertFalse(fired)
            self.assertEqual(corrected, "Hi, I'm Wren")

    def test_both_name_and_nickname(self):
        # Rename AND nickname: all three names at once.
        from gui import chat as chatmod
        from tools import forever_memory as fm
        from tools import persona
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            chatmod.chat_turn("call yourself Nova", paths=paths)
            chatmod.chat_turn("your nickname is Ash", paths=paths)
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Nova")
            self.assertEqual(fm.app_nickname(store), "Ash")
            self.assertEqual(fm.app_names(store),
                             ["Nova", "Wren", "Ash"])
            kernel = persona.build_prompt(
                app_name=fm.app_name(store),
                nickname=fm.app_nickname(store))
            self.assertIn("You are Nova.", kernel)
            self.assertIn("You were first called Wren, and you "
                          "still answer to that name too.", kernel)
            self.assertIn("Your nickname is Ash.", kernel)
            for claim in ("Hi, I'm Nova", "Hi, I'm Wren",
                          "Hi, I'm Ash"):
                corrected, fired = identity_guard.guard_reply(
                    claim, "Bunny",
                    app_name=fm.app_name(store),
                    app_names=fm.app_names(store))
                self.assertFalse(fired, claim)
                self.assertEqual(corrected, claim)
            corrected, fired = identity_guard.guard_reply(
                "Hi, I'm Bunny", "Bunny",
                app_name=fm.app_name(store),
                app_names=fm.app_names(store))
            self.assertTrue(fired)
            self.assertEqual(corrected, "Hi, I'm Nova")

    def test_changing_a_name_replaces_only_its_slot(self):
        # Rename Nova -> Ember: one given name, nickname stays.
        # Nickname Ash -> Pip: one nickname, given name stays.
        from gui import chat as chatmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            chatmod.chat_turn("call yourself Nova", paths=paths)
            chatmod.chat_turn("your nickname is Ash", paths=paths)
            chatmod.chat_turn("call yourself Ember", paths=paths)
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Ember")
            self.assertEqual(fm.app_nickname(store), "Ash")
            self.assertEqual(fm.app_names(store),
                             ["Ember", "Wren", "Ash"])
            self.assertEqual(len(_live_app_name_rows(store)), 1)
            self.assertNotIn("Nova", fm.app_names(store))
            chatmod.chat_turn("your nickname is Pip", paths=paths)
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Ember")
            self.assertEqual(fm.app_nickname(store), "Pip")
            self.assertEqual(fm.app_names(store),
                             ["Ember", "Wren", "Pip"])
            self.assertEqual(len(_live_app_nickname_rows(store)), 1)
            self.assertNotIn("Ash", fm.app_names(store))

    def test_nickname_as_a_nickname_phrase(self):
        # "call yourself X as a nickname" is a nickname, not a
        # rename: the given name stays "Wren".
        from gui import chat as chatmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            turn = chatmod.chat_turn(
                "call yourself Nova as a nickname", paths=paths)
            self.assertTrue(turn["ok"], turn)
            self.assertIn("my nickname is Nova", turn["reply"])
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_name(store), "Wren")
            self.assertEqual(fm.app_nickname(store), "Nova")

    def test_guard_keeps_owner_name_separate(self):
        # Owner "Bunny", Wren's names ["Wren", "Nova"]: a theft
        # claim is corrected to the PRIMARY name, a claim of
        # Wren's own name is left alone, and addressing the
        # owner by name is left alone too.
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Bunny", "Bunny", app_name="Nova",
            app_names=["Nova", "Wren"])
        self.assertTrue(fired)
        self.assertEqual(corrected, "Hi, I'm Nova")
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Nova", "Bunny", app_name="Nova",
            app_names=["Nova", "Wren"])
        self.assertFalse(fired)
        self.assertEqual(corrected, "Hi, I'm Nova")
        corrected, fired = identity_guard.guard_reply(
            "Hi Bunny!", "Bunny", app_name="Nova",
            app_names=["Nova", "Wren"])
        self.assertFalse(fired)
        self.assertEqual(corrected, "Hi Bunny!")

    def test_nickname_matching_owner_name_edge(self):
        # The edge: Wren's nickname IS the owner's name. A
        # self-claim of it is a correct use of Wren's own name
        # and must NOT be "corrected" — the stored names are
        # the only ground the guard has, so a stored name wins
        # over the suspicion of theft. The theft case (the name
        # is NOT one of Wren's names) still fires. The nickname
        # row here is stored directly: chat refuses to SET a
        # nickname to the owner's name, so this can only arise
        # when the names changed after the nickname was set —
        # the guard is the backstop, not the first line.
        from tools import forever_memory as fm
        store = fm.empty_store()
        fm.store_row(store, "My nickname is Bunny", kind="semantic",
                     importance=95, confidence=100,
                     source="owner correction", topic="Bunny",
                     identity_field="app-nickname")
        self.assertEqual(fm.app_names(store), ["Wren", "Bunny"])
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Bunny", "Bunny", app_name="Wren",
            app_names=fm.app_names(store))
        self.assertFalse(fired)
        self.assertEqual(corrected, "Hi, I'm Bunny")
        # Same reply, same owner — but "Bunny" is NOT one of
        # Wren's names here, so it is theft and it fires.
        corrected, fired = identity_guard.guard_reply(
            "Hi, I'm Bunny", "Bunny", app_name="Nova",
            app_names=["Nova", "Wren"])
        self.assertTrue(fired)
        self.assertEqual(corrected, "Hi, I'm Nova")

    def test_nickname_to_owner_name_refused(self):
        # The first line of defence: setting a nickname to the
        # owner's own name is refused in chat, like a rename
        # to the owner's name, and nothing is stored.
        from gui import chat as chatmod
        from tools import forever_memory as fm
        with tempfile.TemporaryDirectory() as tmp:
            paths = _rename_paths(tmp)
            chatmod.chat_turn("My name is Bunny", paths=paths)
            turn = chatmod.chat_turn("your nickname is Bunny",
                                     paths=paths)
            self.assertTrue(turn["ok"], turn)
            self.assertIn("That's your name, not mine",
                          turn["reply"])
            store = fm.load_memories(paths["store"])
            self.assertEqual(fm.app_nickname(store), "")
            self.assertEqual(_live_app_nickname_rows(store), [])


def _rename_paths(tmp):
    """Temp chat paths for rename tests, mirroring the identity
    probe: a fresh store, people book, corrections log, profile,
    chat log and a master-on switches file."""
    tmp = Path(tmp)
    paths = {
        "store": str(tmp / "self" / "memories.json"),
        "corrections": str(tmp / "self" / "corrections.json"),
        "people": str(tmp / "self" / "people.json"),
        "profile": str(tmp / "self" / "profile.json"),
        "chat_log": str(tmp / "runs" / "chat.jsonl"),
        "switches": str(tmp / "switches.json"),
    }
    (tmp / "switches.json").write_text(
        json.dumps({"master": True}), encoding="utf-8")
    return paths


def _live_app_name_rows(store):
    """Live app-name singleton rows in a store dict."""
    from tools import forever_memory as fm
    return [r for r in fm.live_rows(store)
            if r.get("identity_field") == "app-name"]


def _live_app_nickname_rows(store):
    """Live app-nickname singleton rows in a store dict."""
    from tools import forever_memory as fm
    return [r for r in fm.live_rows(store)
            if r.get("identity_field") == "app-nickname"]


if __name__ == "__main__":
    unittest.main()
