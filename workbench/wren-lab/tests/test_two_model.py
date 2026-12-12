"""Stage 3 S3-6 — two-model wiring (note #35 P0(b)).

No model is ever loaded here: the RAM gate is proved with a
faked small-RAM measurement, the think tick's routing is
proved with a faked "together" status and a fake generation
function, and the thinker memory-read path is proved against
in-memory stores. Timing numbers are never faked — the
timing tests only assert the record starts empty and that a
recorded entry is reported back exactly as recorded.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

import pytest
from unittest import mock

from fake_gguf import FAKE_SIZES, make_fake_gguf

from tools import brain, forever_memory as fm, thinker_memory as tmem
from tools import runner, two_model as twomod


@pytest.fixture(autouse=True)
def _unpin_model_hashes():
    """The two-model tests below use fake GGUFs (near-zero goal,
    Nov 21): the fakes are not the official files, so the
    fingerprint pin is off for these logic tests. The hash itself
    is covered in tests/test_v32_fixes.py with the real files."""
    with mock.patch.dict(runner.KNOWN_MODEL_SHA256, {}, clear=True):
        yield


def _fake_models_dir(root):
    """A tmp models dir with fake 1B + 3B brains, so routing and
    the thinker pick work with no real brain files on disk."""
    models = Path(root) / "models"
    models.mkdir(parents=True, exist_ok=True)
    for name in ("Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf",
                 "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf"):
        make_fake_gguf(models / name, FAKE_SIZES[name])
    return models


def _store_with_rows(specs):
    """An in-memory store: specs is a list of
    (text, topic, kind). Rows are live, ids in order."""
    store = fm.empty_store()
    for text, topic, kind in specs:
        fm._new_row(store, kind=kind, text=text, importance=80,
                    confidence=90, source="test", topic=topic,
                    date="2026-11-12")
    return store


def _hide_topic(store, topic):
    fm._add_hidden_topic_marker(store, topic, "2026-11-12", None,
                                "forget everything about %s" % topic)


def _people_book(specs):
    """specs: list of (name, [notes])."""
    book = fm.empty_people()
    for name, notes in specs:
        rec = fm.remember_person(book, name, speaker_role="owner")
        for note in notes:
            if note not in rec["notes"]:
                rec["notes"].append(note)
    return book


BASE_SWITCHES = {"master": True,
                 "two_model": True, "parallel_all": False,
                 "parallel_listen": False, "parallel_watch": False,
                 "parallel_respond": False, "parallel_act": False}


class TestParallelSwitches(unittest.TestCase):
    def test_master_all_on_enables_all_four(self):
        s = dict(BASE_SWITCHES, parallel_all=True)
        for cap in twomod.PARALLEL_CAPABILITIES:
            self.assertTrue(twomod.parallel_enabled(s, cap), cap)
        st = twomod.parallel_status(s)
        self.assertTrue(st["any_enabled"])
        self.assertTrue(st["master_all_on"])

    def test_each_capability_switch_gates_its_own(self):
        s = dict(BASE_SWITCHES, parallel_respond=True)
        self.assertTrue(twomod.parallel_enabled(s, "respond"))
        for cap in ("listen", "watch", "act"):
            self.assertFalse(twomod.parallel_enabled(s, cap), cap)

    def test_all_off_is_sequential(self):
        st = twomod.parallel_status(dict(BASE_SWITCHES))
        self.assertFalse(st["any_enabled"])
        for cap in twomod.PARALLEL_CAPABILITIES:
            self.assertFalse(st["capabilities"][cap]["enabled"], cap)
            self.assertFalse(
                twomod.parallel_enabled(dict(BASE_SWITCHES), cap), cap)
        self.assertIn("sequential", st["reason"])

    def test_two_model_off_kills_parallel(self):
        s = dict(BASE_SWITCHES, parallel_all=True, two_model=False)
        self.assertFalse(twomod.parallel_enabled(s, "respond"))
        self.assertFalse(twomod.parallel_status(s)["any_enabled"])

    def test_parallel_enabled(self):
        s = dict(BASE_SWITCHES, parallel_all=True)
        self.assertTrue(twomod.parallel_enabled(s, "respond"))
        self.assertTrue(twomod.parallel_status(s)["any_enabled"])

    def test_master_off_kills_parallel(self):
        s = dict(BASE_SWITCHES, parallel_all=True, master=False)
        self.assertFalse(twomod.parallel_enabled(s, "respond"))

    def test_unknown_capability_never_enabled(self):
        s = dict(BASE_SWITCHES, parallel_all=True)
        self.assertFalse(twomod.parallel_enabled(s, "dance"))


class TestRamGate(unittest.TestCase):
    def test_small_ram_runs_sequential_with_plain_reason(self):
        # V30: nothing refuses on RAM grounds — ask for two
        # models on a machine that cannot hold them together
        # and the pair runs sequentially, with the reason
        # naming the numbers.
        # The critic pick is pinned to the 1B: in this sandbox
        # the routing gives the 3B for chat AND for every
        # critic slot, so pick_critic finds no second model on
        # its own and the test would take the same-file branch
        # instead of the RAM gate. The gate itself
        # (decide_multimodel_mode) is what is under test here;
        # the routing is proved elsewhere.
        # Fake brains in a tmp dir (near-zero goal, Nov 21):
        # the shipped tree has no brain files on disk.
        with tempfile.TemporaryDirectory() as tmp:
            models = _fake_models_dir(tmp)
            primary = brain.route("chat", models_dir=models)
            critic = brain.route("decide", models_dir=models)
            fake_pick = {"primary": primary, "critic": critic,
                         "weak_check": False,
                         "reason": "critic is a different model"}
            with mock.patch.object(brain, "system_ram_gb",
                                   return_value=4.0), \
                    mock.patch.object(brain, "pick_critic",
                                      return_value=fake_pick):
                st = twomod.status(models_dir=models,
                                   switches={"two_model": True,
                                             "master": True})
        self.assertEqual(st["mode"], "sequential")
        self.assertIn("does not fit", st["reason"])
        self.assertTrue(st["on"])

    def test_status_carries_parallel_shape_and_cores(self):
        # Fake brains in a tmp dir (near-zero goal, Nov 21):
        # the parallel shape is only carried when a thinker
        # model is available, and the shipped tree has no
        # brain files on disk.
        with tempfile.TemporaryDirectory() as tmp:
            models = _fake_models_dir(tmp)
            st = twomod.status(models_dir=models,
                               switches={"two_model": False})
        self.assertIn("parallel", st)
        self.assertIn("capabilities", st["parallel"])
        self.assertFalse(st["parallel"]["any_enabled"])
        self.assertIsInstance(st.get("cpu_cores"), int)


class TestSampling(unittest.TestCase):
    def test_starting_cadences_are_the_notes_values(self):
        cad = twomod.SAMPLE_CADENCES_SECONDS
        self.assertEqual(cad["screen"], 2.0)
        self.assertEqual(cad["decider"], 5.0)
        low, high = twomod.SAMPLE_CADENCE_RANGES["chat_buffer"]
        self.assertEqual((low, high), (2.0, 5.0))
        self.assertTrue(low <= cad["chat_buffer"] <= high)
        self.assertEqual(twomod.SAMPLE_CADENCE_RANGES["think"],
                         (180.0, 900.0))
        self.assertEqual(twomod.SAMPLE_CADENCE_RANGES["look"],
                         (180.0, 900.0))

    def test_nothing_due_when_all_sampled_recently(self):
        now = 1000.0
        last = {p: now - 1.0 for p in twomod.SAMPLE_CADENCES_SECONDS}
        out = twomod.decide_sampling(now, last, together_ok=True)
        self.assertEqual(out["due"], [])
        self.assertFalse(out["together"])

    def test_two_due_together_when_mode_allows(self):
        now = 1000.0
        last = {"screen": now - 3.0, "decider": now - 6.0,
                "chat_buffer": now - 0.5, "think": now - 10.0,
                "look": now - 10.0}
        out = twomod.decide_sampling(now, last, together_ok=True)
        self.assertTrue(out["together"])
        self.assertIn("screen", out["due"])
        self.assertIn("decider", out["due"])
        self.assertEqual(out["separate"], [])

    def test_two_due_separate_when_mode_does_not_allow(self):
        now = 1000.0
        last = {"screen": now - 3.0, "decider": now - 6.0,
                "chat_buffer": now - 0.5, "think": now - 10.0,
                "look": now - 10.0}
        out = twomod.decide_sampling(now, last, together_ok=False)
        self.assertFalse(out["together"])
        self.assertEqual(out["separate"], out["due"])
        self.assertGreaterEqual(len(out["due"]), 2)

    def test_never_sampled_piece_is_due(self):
        out = twomod.decide_sampling(1000.0, {}, together_ok=False)
        self.assertEqual(set(out["due"]),
                         set(twomod.SAMPLE_CADENCES_SECONDS))


class TestThinkerTiming(unittest.TestCase):
    def test_empty_record_says_so_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "thinker_timing.json"
            summary = twomod.thinker_timing_summary(path=path)
            self.assertEqual(summary["measurements"], 0)
            self.assertEqual(summary["by_model"], {})
            self.assertIn("No thinker timing measured yet",
                          summary["note"])

    def test_recorded_entry_is_reported_back_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "thinker_timing.json"
            twomod.record_thinker_timing("second-model.gguf", 1.25,
                                         ok=True, path=path)
            twomod.record_thinker_timing("second-model.gguf", 2.5,
                                         ok=True, path=path)
            twomod.record_thinker_timing("main-model.gguf", 5.0,
                                         ok=True, path=path)
            summary = twomod.thinker_timing_summary(path=path)
            self.assertEqual(summary["measurements"], 3)
            self.assertEqual(
                summary["by_model"]["second-model.gguf"]["n"], 2)
            self.assertAlmostEqual(
                summary["by_model"]["second-model.gguf"]["mean_seconds"],
                1.875)
            self.assertAlmostEqual(
                summary["by_model"]["main-model.gguf"]["mean_seconds"],
                5.0)
            self.assertIn("second-model.gguf is faster",
                          summary["note"])

    def test_failed_generation_is_not_counted_as_a_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "thinker_timing.json"
            twomod.record_thinker_timing("second-model.gguf", 0.5,
                                         ok=False, path=path)
            summary = twomod.thinker_timing_summary(path=path)
            self.assertEqual(summary["measurements"], 1)
            self.assertEqual(summary["measured_ok"], 0)
            self.assertEqual(summary["by_model"], {})


class TestRouteThoughtGeneration(unittest.TestCase):
    def _together(self):
        return {"mode": "together",
                "thinker": "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"}

    def test_sequential_stays_on_main_model(self):
        routing = twomod.route_thought_generation(
            {"mode": "sequential", "thinker": "x.gguf"},
            dict(BASE_SWITCHES, parallel_respond=True))
        self.assertEqual(routing["model"], "main")

    def test_together_without_respond_switch_stays_on_main(self):
        routing = twomod.route_thought_generation(
            self._together(), dict(BASE_SWITCHES))
        self.assertEqual(routing["model"], "main")

    def test_together_with_respond_switch_uses_second_model(self):
        routing = twomod.route_thought_generation(
            self._together(),
            dict(BASE_SWITCHES, parallel_respond=True))
        self.assertEqual(routing["model"], "second")
        self.assertEqual(routing["thinker"],
                         "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")

    def test_together_with_master_all_on_uses_second_model(self):
        routing = twomod.route_thought_generation(
            self._together(), dict(BASE_SWITCHES, parallel_all=True))
        self.assertEqual(routing["model"], "second")

    def test_faked_together_routes_generation_to_second_model(self):
        # The think tick consults status() and routes thought
        # generation to the second model when "together" — the
        # fake generation function stands in for the model, so
        # no model loads. Tray delivery is unchanged: the
        # thought dict keeps its topic/source, only the text is
        # the second model's wording.
        seen = {}

        def fake_generate(route, prompt, max_tokens, temperature=0.7):
            seen["route"] = route
            seen["prompt"] = prompt
            return {"ok": True, "text": "Do you still like goats?",
                    "truncated": False}

        thought = {"text": "goats are nice", "topic": "goats",
                   "is_question": False, "source": "memory"}
        with tempfile.TemporaryDirectory() as tmp:
            timing = Path(tmp) / "thinker_timing.json"
            with mock.patch.object(
                    twomod, "thinker_model_choice",
                    return_value={"model": "second.gguf",
                                  "route": {"model": "second.gguf",
                                            "file": "second.gguf",
                                            "on_disk": {"path": "x"},
                                            "context": 4096}}):
                out, info = twomod.route_and_generate_thought(
                    thought, self._together(),
                    dict(BASE_SWITCHES, parallel_respond=True),
                    generate_fn=fake_generate, timing_path=timing)
            self.assertEqual(out["generated_on"], "second")
            self.assertEqual(out["text"], "Do you still like goats?")
            self.assertEqual(out["topic"], "goats")
            self.assertEqual(out["source"], "memory")
            self.assertTrue(info["generated"])
            self.assertEqual(seen["route"]["model"], "second.gguf")
            self.assertEqual(
                twomod.thinker_timing_summary(
                    path=timing)["measurements"], 1)

    def test_second_model_failure_keeps_picked_text(self):
        def failing(route, prompt, max_tokens, temperature=0.7):
            return {"ok": False, "error": "the server would not start"}

        thought = {"text": "goats are nice", "topic": "goats",
                   "is_question": False, "source": "memory"}
        with tempfile.TemporaryDirectory() as tmp:
            timing = Path(tmp) / "thinker_timing.json"
            with mock.patch.object(
                    twomod, "thinker_model_choice",
                    return_value={"model": "second.gguf",
                                  "route": {"model": "second.gguf",
                                            "file": "second.gguf",
                                            "on_disk": {"path": "x"},
                                            "context": 4096}}):
                out, info = twomod.route_and_generate_thought(
                    thought, self._together(),
                    dict(BASE_SWITCHES, parallel_respond=True),
                    generate_fn=failing, timing_path=timing)
        self.assertEqual(out["text"], "goats are nice")
        self.assertEqual(out["generated_on"], "main")
        self.assertFalse(info["generated"])
        self.assertIn("would not start", info["generation_error"])

    def test_reasoning_task_routes_through_reasoning_path(self):
        # Stage 4 decisions step (Bunny, Nov 12 ~05:53): when
        # the thinker decides a thought needs working through,
        # the think tick passes its decision as reasoning_task
        # and the thought goes through the genuine step-by-step
        # reasoning path instead of a single generation.
        seen = {}

        def fake_reason(task, prompt, models_dir=None,
                        generate_fn=None, thinker_route=None):
            seen["task"] = task
            seen["prompt"] = prompt
            return {"ok": True, "text": "worked through: the leg broke",
                    "steps": ["the leg broke"]}

        thought = {"text": "Why did the shelf collapse?",
                   "topic": "shelf", "is_question": True,
                   "source": "memory"}
        with tempfile.TemporaryDirectory() as tmp:
            timing = Path(tmp) / "t.json"
            with mock.patch.object(
                    twomod, "thinker_model_choice",
                    return_value={"model": "second.gguf",
                                  "route": {"model": "second.gguf",
                                            "file": "second.gguf",
                                            "on_disk": {"path": "x"},
                                            "context": 4096}}):
                with mock.patch("tools.reasoning.reason",
                                side_effect=fake_reason):
                    out, info = twomod.route_and_generate_thought(
                        thought, self._together(),
                        dict(BASE_SWITCHES, parallel_respond=True),
                        generate_fn=lambda *a, **k: {"ok": False},
                        timing_path=timing,
                        reasoning_task="reason")
        self.assertEqual(seen["task"], "reason")
        self.assertIn("shelf collapse", seen["prompt"])
        self.assertEqual(out["text"],
                         "worked through: the leg broke")
        self.assertTrue(info["generated"])
        self.assertIn("reasoning", info)

    def test_thinker_decision_reaches_the_reasoning_path(self):
        # The end of the wire: the thinker's own decision
        # (tools/think.py: decide_reasoning) is what the think
        # tick passes as reasoning_task — a why-shaped thought
        # takes the reasoning path, a plain thought does not.
        from tools import think as thinkmod

        why = thinkmod.decide_reasoning("Why did the shelf collapse?")
        self.assertEqual(why["task"], "reason")
        plain = thinkmod.decide_reasoning("Nadia keeps goats.")
        self.assertIsNone(plain["task"])

    def test_second_model_path_consults_memory_read_path(self):
        # The thinker's memory is in front of the second model
        # when it words the thought: the prompt the fake
        # generation sees carries the memory line.
        seen = {}

        def fake_generate(route, prompt, max_tokens, temperature=0.7):
            seen["prompt"] = prompt
            return {"ok": True, "text": "worded thought",
                    "truncated": False}

        store = _store_with_rows(
            [("Bunny likes goats very much", "goats", "semantic")])
        memory = tmem.read_for_thinker(
            thought="goats", switches={"master": True},
            store=store, people=fm.empty_people(),
            contacts_root=None)
        thought = {"text": "goats", "topic": "goats",
                   "is_question": False, "source": "memory"}
        with mock.patch.object(
                twomod, "thinker_model_choice",
                return_value={"model": "second.gguf",
                              "route": {"model": "second.gguf",
                                        "file": "second.gguf",
                                        "on_disk": {"path": "x"},
                                        "context": 4096}}):
            with tempfile.TemporaryDirectory() as tmp:
                twomod.route_and_generate_thought(
                    thought, self._together(),
                    dict(BASE_SWITCHES, parallel_respond=True),
                    memory=memory, generate_fn=fake_generate,
                    timing_path=Path(tmp) / "t.json")
        self.assertIn("Bunny likes goats very much",
                      seen["prompt"])


class TestGenerateThinkerThought(unittest.TestCase):
    def test_fake_generation_returns_timed_text(self):
        route = {"model": "second.gguf", "file": "second.gguf",
                 "on_disk": {"path": "x"}, "context": 4096}

        def fake(route, prompt, max_tokens, temperature=0.7):
            return {"ok": True, "text": "a worded thought",
                    "truncated": False}

        out = brain.generate_thinker_thought(
            "Say this thought.", route, generate_fn=fake)
        self.assertTrue(out["ok"])
        self.assertEqual(out["text"], "a worded thought")
        self.assertEqual(out["model"], "second.gguf")
        self.assertIsNotNone(out["elapsed_seconds"])
        self.assertGreaterEqual(out["elapsed_seconds"], 0)

    def test_failure_is_plain_not_fake(self):
        route = {"model": "second.gguf", "file": "second.gguf",
                 "on_disk": {"path": "x"}, "context": 4096}

        def fake(route, prompt, max_tokens, temperature=0.7):
            return {"ok": False, "error": "no server"}

        out = brain.generate_thinker_thought(
            "Say this thought.", route, generate_fn=fake)
        self.assertFalse(out["ok"])
        self.assertIn("no server", out["error"])

    def test_no_route_is_plain_not_fake(self):
        out = brain.generate_thinker_thought("Say this.", None)
        self.assertFalse(out["ok"])
        self.assertIn("no thinker model", out["error"])


class TestExplicitThinkerPickRoute(unittest.TestCase):
    """Bug-hunt, Nov 16: an owner-picked thinker model built a
    hand-rolled route without output_reserve, so every thinker
    generation on that pick failed at once with KeyError
    'output_reserve' and the thought fell back to the main
    model. The picked route must carry everything
    _run_single_pass reads."""

    def _models_dir_with_thinker(self):
        # The real 1B file, symlinked in under a "thinker"
        # name — the header is read in place, nothing copied.
        src = (Path(__file__).resolve().parent.parent / "models"
               / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
        if not src.exists():
            self.skipTest("1B model file not on disk here")
        tmp = tempfile.TemporaryDirectory()
        d = Path(tmp.name) / "models"
        d.mkdir()
        os.symlink(
            str(src),
            d / "Dolphin3.0-Llama3.2-1B-thinker-Q4_K_M.gguf")
        return tmp, d

    def test_picked_route_carries_the_runner_keys(self):
        tmp, d = self._models_dir_with_thinker()
        try:
            choice = twomod.thinker_model_choice(
                d, {"thinker_model": "thinker"})
            route = choice["route"]
            self.assertEqual(
                route["model"],
                "Dolphin3.0-Llama3.2-1B-thinker-Q4_K_M.gguf")
            # Everything _run_single_pass reads.
            self.assertEqual(route["tier"], "phone")
            self.assertEqual(route["context"], 1536)
            self.assertEqual(route["output_reserve"], 512)
            self.assertEqual(route["prompt_budget"], 1024)
            self.assertIn("path", route["on_disk"])
        finally:
            tmp.cleanup()

    def test_exact_name_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = _fake_models_dir(tmp)
            choice = twomod.thinker_model_choice(
                d, {"thinker_model":
                    "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf"})
            self.assertEqual(
                choice["model"], "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf")
            self.assertIn("output_reserve", choice["route"])

    def test_unique_substring_picks_the_one_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = _fake_models_dir(tmp)
            choice = twomod.thinker_model_choice(
                d, {"thinker_model": "3B"})
            self.assertEqual(
                choice["model"], "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf")

    def test_ambiguous_substring_is_refused_plainly(self):
        # "Dolphin" matches both fakes: the old code took the
        # first match in scan order and silently picked the
        # wrong model.
        with tempfile.TemporaryDirectory() as tmp:
            d = _fake_models_dir(tmp)
            choice = twomod.thinker_model_choice(
                d, {"thinker_model": "Dolphin"})
            self.assertIsNone(choice["model"])
            self.assertIn("more than one model", choice["reason"])

    def test_unknown_name_is_plainly_not_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = _fake_models_dir(tmp)
            choice = twomod.thinker_model_choice(
                d, {"thinker_model": "NoSuchModel"})
            self.assertIsNone(choice["model"])
            self.assertIn("not on disk", choice["reason"])

    def test_substring_never_picks_a_non_brain_file(self):
        # A projector on disk matches "mmproj" by substring, but
        # it is not a chat brain — the pick must refuse, not
        # hand the thinker a file that cannot talk.
        with tempfile.TemporaryDirectory() as tmp:
            d = _fake_models_dir(tmp)
            make_fake_gguf(
                d / "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf",
                1024 * 1024)
            self.assertIn(
                "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf",
                brain.scan_models(d))
            choice = twomod.thinker_model_choice(
                d, {"thinker_model": "mmproj"})
            self.assertIsNone(choice["model"])
            self.assertIn("not on disk", choice["reason"])

    def test_single_pass_runs_on_the_picked_route(self):
        # The exact regression: before the fix this raised
        # KeyError 'output_reserve' inside _run_single_pass.
        tmp, d = self._models_dir_with_thinker()
        try:
            choice = twomod.thinker_model_choice(
                d, {"thinker_model": "thinker"})
            route = choice["route"]

            def fake_runner(model_path, prompt, context, reserve,
                            temperature=0.7, **kw):
                return {"ok": True, "text": "a worded thought",
                        "truncated": False}

            with mock.patch("tools.runner.generate_with_server",
                            fake_runner):
                out = brain._run_single_pass(route, "Say this.")
            self.assertTrue(out["ok"])
            self.assertEqual(out["text"], "a worded thought")
        finally:
            tmp.cleanup()


class TestThinkerMemory(unittest.TestCase):
    def test_quiet_thinking_returns_live_rows_people_and_stance(self):
        store = _store_with_rows([
            ("Bunny likes goats very much", "goats", "semantic"),
            ("Violet makes music", "Violet", "episodic"),
        ])
        people = _people_book([("Violet Mallory", ["makes music"])])
        with tempfile.TemporaryDirectory() as tmp:
            from tools import desk as deskmod
            deskmod.add_contact("Acme Supplies", kind="supplier",
                                root=tmp)
            contact = deskmod.find_contact("Acme Supplies", root=tmp)
            deskmod.set_stance(contact["id"],
                               "reliable, pays on time", root=tmp)
            out = tmem.read_for_thinker(
                thought=None, switches={"master": True},
                store=store, people=people, contacts_root=tmp)
        self.assertIsNone(out["killed_by"])
        self.assertEqual(len(out["memories"]), 2)
        self.assertEqual(out["people"][0]["name"], "Violet Mallory")
        self.assertEqual(out["people"][0]["notes"], ["makes music"])
        self.assertEqual(len(out["relationships"]), 1)
        self.assertEqual(out["relationships"][0]["name"],
                         "Acme Supplies")
        self.assertEqual(out["relationships"][0]["stance"],
                         "reliable, pays on time")

    def test_thought_matches_relevant_rows_first(self):
        store = _store_with_rows([
            ("Bunny likes goats very much", "goats", "semantic"),
            ("Violet makes music", "Violet", "episodic"),
            ("goats eat grass in the field", "goats", "episodic"),
        ])
        out = tmem.read_for_thinker(
            thought="goats", switches={"master": True},
            store=store, people=fm.empty_people(), contacts_root=None)
        texts = [r["text"] for r in out["memories"]]
        self.assertIn("Bunny likes goats very much", texts)
        self.assertIn("goats eat grass in the field", texts)
        # The goat rows come before the unrelated Violet row.
        self.assertLess(texts.index("Bunny likes goats very much"),
                        texts.index("Violet makes music"))

    def test_thinker_reads(self):
        store = _store_with_rows(
            [("Bunny likes goats very much", "goats", "semantic")])
        out = tmem.read_for_thinker(
            thought="goats",
            switches={"master": True},
            store=store, people=fm.empty_people(), contacts_root=None)
        self.assertNotEqual(out["memories"], [])
        self.assertIsNone(out["killed_by"])

    def test_master_off_returns_nothing(self):
        store = _store_with_rows(
            [("Bunny likes goats very much", "goats", "semantic")])
        out = tmem.read_for_thinker(
            thought="goats", switches={"master": False},
            store=store, people=fm.empty_people(), contacts_root=None)
        self.assertEqual(out["memories"], [])
        self.assertEqual(out["killed_by"], "Master switch is OFF")

    def test_forgotten_topics_never_surface(self):
        store = _store_with_rows([
            ("Bunny likes goats very much", "goats", "semantic"),
            ("Violet makes music", "Violet", "episodic"),
        ])
        _hide_topic(store, "goats")
        people = _people_book([("Violet Mallory", ["makes music"]),
                               ("Goats Fan", ["loves goats"])])
        with tempfile.TemporaryDirectory() as tmp:
            from tools import desk as deskmod
            deskmod.add_contact("Acme Supplies", kind="supplier",
                                root=tmp)
            contact = deskmod.find_contact("Acme Supplies", root=tmp)
            deskmod.set_stance(contact["id"],
                               "goats are the whole business",
                               root=tmp)
            deskmod.add_contact("Beta Books", kind="customer", root=tmp)
            beta = deskmod.find_contact("Beta Books", root=tmp)
            deskmod.set_stance(beta["id"], "orders every month",
                               root=tmp)
            out = tmem.read_for_thinker(
                thought="goats", switches={"master": True},
                store=store, people=people, contacts_root=tmp)
        texts = [r["text"] for r in out["memories"]]
        self.assertNotIn("Bunny likes goats very much", texts)
        self.assertIn("Violet makes music", texts)
        names = [p["name"] for p in out["people"]]
        self.assertIn("Violet Mallory", names)
        self.assertNotIn("Goats Fan", names)
        stances = [r["name"] for r in out["relationships"]]
        self.assertNotIn("Acme Supplies", stances)
        self.assertIn("Beta Books", stances)
        # The marker itself never appears either.
        self.assertNotIn("Hidden topic",
                         " ".join(texts))

    def test_hidden_person_never_surfaces(self):
        people = _people_book([("Violet Mallory", ["makes music"])])
        fm.forget_person(people, "Violet Mallory")
        out = tmem.read_for_thinker(
            thought="Violet", switches={"master": True},
            store=fm.empty_store(), people=people,
            contacts_root=None)
        self.assertEqual(out["people"], [])

    def test_format_context_is_empty_when_nothing(self):
        self.assertEqual(tmem.format_context(
            {"memories": [], "people": [], "relationships": []}), "")
        store = _store_with_rows(
            [("Bunny likes goats very much", "goats", "semantic")])
        out = tmem.read_for_thinker(
            thought="goats", switches={"master": True},
            store=store, people=fm.empty_people(), contacts_root=None)
        ctx = tmem.format_context(out)
        self.assertIn("Bunny likes goats very much", ctx)

    def test_read_never_raises_on_bad_store(self):
        out = tmem.read_for_thinker(thought="goats",
                                    switches={"master": True},
                                    store={"rows": "not a list"},
                                    people={"people": "nope"},
                                    contacts_root=None)
        self.assertEqual(out["memories"], [])
        self.assertEqual(out["people"], [])


if __name__ == "__main__":
    unittest.main()
