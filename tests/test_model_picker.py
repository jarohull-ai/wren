"""Model slot picker tests (V19) — picks, runner refusal,
three brain slots, weak-machine fallback.

The real runner is never started here: picks are stored in a
tmp tree's self/model_picks.json, the runner record is a tmp
self/runner.json, and the models are tiny fake GGUF files, so
these tests prove the PICKER LOGIC — listing, storing,
refusal paths, the three-brain RAM shape — not that a
multi-GB model loads. Live picking + loading on her T430 is
device-gated. Tests never write state into the tree's real
self/ — picks files and model dirs live in tmp dirs.
"""

import contextlib
import io
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from fake_gguf import FAKE_SIZES, make_fake_gguf

from tools import brain, model_picker, runner, runner_choice

# The fake models are the real sizes (see tests/fake_gguf.py):
# the tensor's Q4_K data must fit inside the file for V32's
# tail check to pass, and the measured tier must match the
# chain tier.
FAKE_MODELS = FAKE_SIZES
VISION_FILE = "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf"
MMPROJ_FILE = "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf"
BRAIN_8B = "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf"
BRAIN_3B = "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf"
BRAIN_1B = "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"
CODER_FILE = "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf"


@pytest.fixture(autouse=True)
def _unpin_model_hashes():
    """The fakes are not the official files: the fingerprint pin
    is off for these logic tests (the hash itself is covered in
    tests/test_v32_fixes.py with the real files)."""
    with mock.patch.dict(runner.KNOWN_MODEL_SHA256, {}, clear=True):
        yield


def make_models_dir(root, names):
    d = Path(root) / "models"
    for name in names:
        make_fake_gguf(d / name, FAKE_MODELS[name])
    return d


class PickerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.models = make_models_dir(
            self.root, [BRAIN_8B, BRAIN_3B, BRAIN_1B, CODER_FILE])

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_choices_disk_plus_auto(self):
        choices = model_picker.list_choices(self.models)
        self.assertEqual(choices[0], "auto")
        self.assertEqual(choices[1:], sorted(
            [BRAIN_8B, BRAIN_3B, BRAIN_1B, CODER_FILE]))

    def test_list_choices_missing_dir_is_auto_only(self):
        self.assertEqual(model_picker.list_choices(
            self.root / "no-such-dir"), ["auto"])

    def test_set_and_get_pick_round_trip(self):
        result = model_picker.set_pick(
            "coder", CODER_FILE, self.models)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], CODER_FILE)
        self.assertEqual(model_picker.get_pick(
            "coder", self.models), CODER_FILE)
        stored = json.loads((self.root / "self"
                             / "model_picks.json").read_text())
        self.assertEqual(stored, {"coder": CODER_FILE})

    def test_auto_clears_the_pick(self):
        model_picker.set_pick("coder", CODER_FILE, self.models)
        result = model_picker.set_pick("coder", "auto", self.models)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], "")
        self.assertEqual(model_picker.get_pick(
            "coder", self.models), "")
        result = model_picker.set_pick("coder", "", self.models)
        self.assertTrue(result["ok"], result)

    def test_set_pick_unknown_slot_refuses(self):
        result = model_picker.set_pick(
            "signal", BRAIN_1B, self.models)
        self.assertFalse(result["ok"])
        self.assertIn("no pickable slot", result["error"])
        self.assertEqual(model_picker.all_picks(self.models), {})

    def test_set_pick_missing_file_refuses_and_changes_nothing(self):
        result = model_picker.set_pick(
            "brain", "No-Such-Model.gguf", self.models)
        self.assertFalse(result["ok"])
        self.assertIn("no model file called", result["error"])
        self.assertEqual(model_picker.get_pick(
            "brain", self.models), "")

    def test_set_pick_ambiguous_substring_refuses(self):
        result = model_picker.set_pick(
            "brain", "Dolphin3.0", self.models)
        self.assertFalse(result["ok"])
        self.assertIn("more than one model", result["error"])

    def test_set_pick_unique_substring_stores_full_name(self):
        result = model_picker.set_pick(
            "brain", "Llama3.2-1B", self.models)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], BRAIN_1B)

    def test_vision_pick_on_gpt4all_refuses_plainly(self):
        ok, err = runner_choice.write_record(self.root, "gpt4all")
        self.assertTrue(ok, err)
        vision_dir = make_models_dir(
            self.root, [VISION_FILE])
        (vision_dir / MMPROJ_FILE).write_bytes(b"")
        result = model_picker.set_pick(
            "vision", VISION_FILE, vision_dir)
        self.assertFalse(result["ok"])
        self.assertIn("llama runner", result["error"])
        self.assertIn("GPT4All", result["error"])
        self.assertEqual(model_picker.get_pick(
            "vision", vision_dir), "")

    def test_vision_pick_without_mmproj_refuses(self):
        ok, err = runner_choice.write_record(self.root, "llama")
        self.assertTrue(ok, err)
        vision_dir = make_models_dir(self.root, [VISION_FILE])
        result = model_picker.set_pick(
            "vision", VISION_FILE, vision_dir)
        self.assertFalse(result["ok"])
        self.assertIn("mmproj", result["error"])
        self.assertEqual(model_picker.get_pick(
            "vision", vision_dir), "")

    def test_vision_pick_with_mmproj_on_llama_stores(self):
        ok, err = runner_choice.write_record(self.root, "llama")
        self.assertTrue(ok, err)
        vision_dir = make_models_dir(self.root, [VISION_FILE])
        (vision_dir / MMPROJ_FILE).write_bytes(b"")
        result = model_picker.set_pick(
            "vision", VISION_FILE, vision_dir)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], VISION_FILE)

    def test_vision_pick_of_a_non_vision_file_refuses(self):
        ok, err = runner_choice.write_record(self.root, "llama")
        self.assertTrue(ok, err)
        result = model_picker.set_pick(
            "vision", BRAIN_8B, self.models)
        self.assertFalse(result["ok"])
        self.assertIn("not a vision model", result["error"])

    def test_picked_route_none_on_auto(self):
        self.assertIsNone(model_picker.picked_route(
            "brain", self.models))

    def test_picked_route_for_a_pick(self):
        model_picker.set_pick("brain", BRAIN_1B, self.models)
        route = model_picker.picked_route("brain", self.models)
        self.assertIsNotNone(route)
        self.assertEqual(route["file"], BRAIN_1B)
        self.assertEqual(route["on_disk"]["path"],
                         str(self.models / BRAIN_1B))
        self.assertIsNotNone(route["context"])

    def test_route_honours_the_pick(self):
        # Auto routes to the 8B (first in the chain); the pick
        # moves it to the 1B.
        auto = brain.route("chat", self.models)
        self.assertEqual(auto["file"], BRAIN_8B)
        model_picker.set_pick("brain", BRAIN_1B, self.models)
        picked = brain.route("chat", self.models)
        self.assertEqual(picked["file"], BRAIN_1B)
        self.assertIn("picked", picked["status"])

    def test_draft_route_uses_the_picked_brain(self):
        # V36, day test Nov 18: the draft chain runs smallest-first
        # only when no brain is picked. When the owner picked a
        # brain, that brain drafts — the 1B drafted plans that
        # named nothing ("Open the garden", "Download the file
        # shopping_list.txt" with no address) and the jobs failed.
        model_picker.set_pick("brain", BRAIN_3B, self.models)
        routed = brain.route("draft", self.models)
        self.assertEqual(routed["file"], BRAIN_3B)

    def test_draft_route_falls_back_smallest_first_with_no_pick(self):
        # No brain pick stored: the draft chain runs as before —
        # smallest first, so an unpicked machine never loads the
        # big brain just to draft numbered steps.
        routed = brain.route("draft", self.models)
        self.assertEqual(routed["file"], BRAIN_1B)

    def test_status_covers_every_chain_slot(self):
        # V36 fix (Nov 18): status() crashed with KeyError
        # 'decide' — its representative-task map missed the new
        # decide/draft chains — so the Models tab tree never
        # filled ("I could not check model status"). Every chain
        # slot must appear in status(), decide/draft included.
        st = brain.status(self.models)
        self.assertIn("decide", st["slots"])
        self.assertIn("draft", st["slots"])
        self.assertEqual(st["slots"]["decide"]["file"], BRAIN_1B)
        self.assertEqual(st["slots"]["draft"]["file"], BRAIN_1B)
        self.assertEqual(set(st["slots"]), set(brain.CHAINS))

    def test_route_falls_back_on_a_stale_pick_and_says_so(self):
        model_picker.set_pick("brain", BRAIN_1B, self.models)
        (self.models / BRAIN_1B).unlink()
        routed = brain.route("chat", self.models)
        self.assertEqual(routed["file"], BRAIN_8B)
        self.assertIn(BRAIN_1B, routed["status"])
        self.assertIn("not on disk", routed["status"])

    def test_three_brain_slots_pick_independently(self):
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        self.assertEqual(model_picker.all_picks(self.models), {
            "brain": BRAIN_8B, "brain2": BRAIN_3B,
            "brain3": BRAIN_1B})

    def test_brains_status_together_on_a_strong_machine(self):
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        st = model_picker.brains_status(self.models, ram_gb=64.0)
        self.assertEqual(st["mode"], "together")
        self.assertEqual(len(st["brains"]), 3)
        self.assertIn("fits in", st["reason"])

    def test_brains_status_sequential_on_a_weak_machine(self):
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        st = model_picker.brains_status(self.models, ram_gb=3.0)
        self.assertEqual(st["mode"], "sequential")
        self.assertIn("one at a time", st["reason"])
        self.assertIn("does not fit", st["reason"])

    def test_brains_status_duplicate_file_counts_once(self):
        # All three brains on the same file: one resident model,
        # so the mode is sequential — and the total counts the
        # file once, not three times.
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_8B, self.models)
        model_picker.set_pick("brain3", BRAIN_8B, self.models)
        st = model_picker.brains_status(self.models, ram_gb=64.0)
        self.assertEqual(st["mode"], "sequential")
        self.assertIn("only one brain", st["reason"])
        # The same file picked twice plus a different third
        # brain: the total is cost(8B) + cost(3B) + headroom,
        # with the 8B counted once.
        model_picker.set_pick("brain3", BRAIN_3B, self.models)
        st = model_picker.brains_status(self.models, ram_gb=64.0)
        self.assertEqual(st["mode"], "together")
        cost_8b = brain.resident_cost_gb(
            st["brains"][0]["route"]["on_disk"]["gb"],
            st["brains"][0]["route"]["context"])
        cost_3b = brain.resident_cost_gb(
            st["brains"][2]["route"]["on_disk"]["gb"],
            st["brains"][2]["route"]["context"])
        self.assertEqual(st["total_gb"],
                         round(cost_8b + cost_3b
                               + brain.SYSTEM_HEADROOM_GB, 2))

    def test_brains_status_only_one_brain_is_sequential(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            one = make_models_dir(tmp, [BRAIN_8B])
            st = model_picker.brains_status(one, ram_gb=64.0)
            self.assertEqual(st["mode"], "sequential")
            self.assertIn("only one brain", st["reason"])

    def test_brain2_auto_is_the_critic_pick(self):
        # Auto Brain 2 is the critic pick: the first
        # different-slot model — here the coder file, since
        # the reasoner chain has nothing else on disk.
        st = model_picker.brains_status(self.models, ram_gb=64.0)
        brain2 = st["brains"][1]
        self.assertEqual(brain2["file"], CODER_FILE)
        self.assertEqual(brain2["pick"], "")

    def test_brain3_auto_is_the_next_chain_model(self):
        # Brain 1 takes the 8B, Brain 2 auto takes the coder
        # file, so Brain 3 auto is the next brain-chain model
        # not already used: the 3B.
        st = model_picker.brains_status(self.models, ram_gb=64.0)
        brain3 = st["brains"][2]
        self.assertEqual(brain3["file"], BRAIN_3B)
        self.assertEqual(brain3["pick"], "")

    def test_pick_status_plain_words(self):
        auto = model_picker.pick_status("coder", self.models)
        self.assertEqual(auto["pick"], "")
        self.assertIn("auto", auto["detail"])
        model_picker.set_pick("coder", CODER_FILE, self.models)
        picked = model_picker.pick_status("coder", self.models)
        self.assertEqual(picked["file"], CODER_FILE)
        self.assertIn("your pick", picked["detail"])
        (self.models / CODER_FILE).unlink()
        stale = model_picker.pick_status("coder", self.models)
        self.assertIn("not on disk", stale["detail"])
        self.assertIn("usual chain", stale["detail"])

    def test_picker_rows_cover_brains_and_slots(self):
        keys = [r["key"] for r in model_picker.PICKER_ROWS]
        self.assertEqual(keys, ["brain", "brain2", "brain3",
                                "coder", "security", "vision",
                                "reasoner", "music", "picture"])
        labels = [r["label"] for r in model_picker.PICKER_ROWS]
        self.assertIn("Brain 1 — main brain", labels)
        self.assertIn("Vision", labels)


class RouteForFileTest(unittest.TestCase):
    """_route_for_file: a check that cannot run is said plainly,
    a file that fails the verdict is a quiet no-pick, and a
    good file still routes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.models = make_models_dir(
            self.root, [BRAIN_8B, BRAIN_3B, BRAIN_1B, CODER_FILE])

    def tearDown(self):
        self.tmp.cleanup()

    def _route(self, check, out):
        with mock.patch.object(runner, "check_model_file",
                               side_effect=check):
            with contextlib.redirect_stdout(out):
                return model_picker._route_for_file(
                    BRAIN_3B, self.models)

    def test_check_error_is_said_plainly_and_is_no_pick(self):
        out = io.StringIO()
        route = self._route(RuntimeError("boom"), out)
        self.assertIsNone(route)
        self.assertIn("could not verify", out.getvalue())
        self.assertIn(BRAIN_3B, out.getvalue())

    def test_failed_verdict_is_a_quiet_no_pick(self):
        out = io.StringIO()
        route = self._route(
            lambda path: "that file is not a whole model", out)
        self.assertIsNone(route)
        self.assertEqual(out.getvalue(), "")

    def test_good_file_still_routes(self):
        out = io.StringIO()
        route = self._route(lambda path: None, out)
        self.assertIsNotNone(route)
        self.assertEqual(route["file"], BRAIN_3B)
        self.assertEqual(out.getvalue(), "")


class PickerGuiTest(unittest.TestCase):
    """The Models tab builds with the picker rows in it."""

    def test_models_tab_has_nine_picker_dropdowns(self):
        import tkinter as tk

        try:
            import pytest
        except Exception:
            pytest = None
        try:
            root = tk.Tk()
        except tk.TclError as e:
            if pytest is not None:
                pytest.skip("no display for the GUI smoke test (%s)"
                            % e)
            self.skipTest("no display (%s)" % e)
        try:
            root.withdraw()
            from gui.app import WrenGui, wait_for_background_threads
            app = WrenGui(root)
            root.update_idletasks()
            self.assertEqual(len(app._picker_boxes), 9)
            for key, box in app._picker_boxes.items():
                values = list(box["values"])
                self.assertIn("auto", values, key)
                self.assertEqual(app._picker_vars[key].get(), "auto")
            # Music and Picture have dropdowns too (not GGUF
            # choices — their own variants). V30: RAM never
            # filters the list, so every variant is offered
            # even on this sandbox (7.7 GiB RAM, below the
            # 8 GiB the models are built for) — and the gate
            # label carries that advice once, plainly, not as
            # a refusal.
            self.assertIn("music", app._picker_boxes)
            self.assertIn("picture", app._picker_boxes)
            self.assertIn("musicgen-large",
                          list(app._picker_boxes["music"]["values"]))
            self.assertIn("sdxl-base",
                          list(app._picker_boxes["picture"]["values"]))
            gate_text = app.media_gate_label.cget("text")
            self.assertIn("7.7 GiB", gate_text)
            self.assertIn("try it anyway", gate_text)
            self.assertEqual(gate_text.count("7.7 GiB"), 1)
            self.assertIn("Brains:", app.brains_label.cget("text"))
            self.assertGreater(
                wait_for_background_threads(timeout=15), -1)
            self.assertFalse(
                [t for t in __import__("threading").enumerate()
                 if t.name == "wren-bg" and t.is_alive()])
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass

    def _build_app(self):
        """A WrenGui on a withdrawn root, or skip when there is
        no display. Returns (root, app)."""
        import tkinter as tk

        try:
            import pytest
        except Exception:
            pytest = None
        try:
            root = tk.Tk()
        except tk.TclError as e:
            if pytest is not None:
                pytest.skip("no display for the GUI smoke test (%s)"
                            % e)
            self.skipTest("no display (%s)" % e)
        root.withdraw()
        from gui.app import WrenGui
        app = WrenGui(root)
        root.update_idletasks()
        return root, app

    def test_picker_rows_have_browse_buttons(self):
        root, app = self._build_app()
        try:
            for key, box in app._picker_boxes.items():
                browse = [w for w in box.master.winfo_children()
                          if w.winfo_class() == "TButton"
                          and w.cget("text") == "Browse…"]
                self.assertEqual(len(browse), 1, key)
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_picker_refresh_shows_browsed_pick_by_name(self):
        root, app = self._build_app()
        try:
            fake_path = "/tmp/elsewhere/my-model.gguf"

            def fake_get_pick(key, *args, **kwargs):
                return fake_path if key == "brain" else ""

            with mock.patch.object(model_picker, "get_pick",
                                   side_effect=fake_get_pick):
                app._picker_refresh()
            self.assertEqual(app._picker_vars["brain"].get(),
                             "my-model.gguf")
            self.assertIn("my-model.gguf",
                          list(app._picker_boxes["brain"]["values"]))
            # The full path is in the status line, not hidden.
            self.assertIn(fake_path,
                          app.picker_label.cget("text"))
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_picker_browse_cancel_changes_nothing(self):
        root, app = self._build_app()
        try:
            before = app._picker_vars["brain"].get()
            with mock.patch(
                    "tkinter.filedialog.askopenfilename",
                    return_value=""):
                app._picker_browse("brain")
            self.assertEqual(app._picker_vars["brain"].get(), before)
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_building_the_gui_starts_no_server(self):
        # The startup load is scheduled with after(), never run
        # at build time: a GUI built in a test — where mainloop
        # never runs — must never start a real server.
        from tools import runner
        root, app = self._build_app()
        try:
            root.update_idletasks()
            self.assertEqual(runner.active_servers(), [])
        finally:
            try:
                root.destroy()
            except Exception:
                pass


class BrowseAndStartupTest(unittest.TestCase):
    """Browse… picks + startup auto-load (V19).

    No real models, no real servers: the browsed file is a tiny
    fake GGUF outside models/, and the startup loader is a fake
    that records what it was asked to load. These tests prove
    the PICK + LOAD logic — a full path stored and shown, a
    moved file named plainly, the RAM gate deciding what loads
    at startup. A live browse + startup reload on her T430 is
    device-gated.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.models = make_models_dir(
            self.root, [BRAIN_8B, BRAIN_3B, BRAIN_1B, CODER_FILE])
        self.elsewhere = self.root / "elsewhere"
        self.ext_file = self.elsewhere / "my-model.gguf"
        make_fake_gguf(self.ext_file, 1 * 1024 ** 3)

    def tearDown(self):
        self.tmp.cleanup()

    def _recording_loader(self, fail_files=()):
        seen = []

        def load(route):
            seen.append(route.get("file"))
            if route.get("file") in fail_files:
                return {"ok": False,
                        "error": "that brain could not be loaded."}
            return {"ok": True,
                    "detail": "%s loaded." % route.get("file")}
        return load, seen

    def test_path_pick_round_trip_stores_full_path(self):
        result = model_picker.set_pick(
            "brain", str(self.ext_file), self.models)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], str(self.ext_file))
        # Re-read fresh from the file, not from any cached state.
        stored = json.loads((self.root / "self"
                             / "model_picks.json").read_text())
        self.assertEqual(stored, {"brain": str(self.ext_file)})
        self.assertEqual(model_picker.get_pick(
            "brain", self.models), str(self.ext_file))
        self.assertEqual(model_picker.display_pick(
            str(self.ext_file)), "my-model.gguf")
        status = model_picker.pick_status("brain", self.models)
        self.assertIn(str(self.ext_file), status["detail"])
        self.assertIn("from elsewhere", status["detail"])

    def test_reselecting_shown_basename_keeps_path_pick(self):
        model_picker.set_pick("brain", str(self.ext_file),
                              self.models)
        result = model_picker.set_pick("brain", "my-model.gguf",
                                       self.models)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pick"], str(self.ext_file))

    def test_moved_browsed_file_is_a_plain_refusal(self):
        model_picker.set_pick("brain", str(self.ext_file),
                              self.models)
        self.ext_file.unlink()
        self.assertIsNone(model_picker.picked_route(
            "brain", self.models))
        status = model_picker.pick_status("brain", self.models)
        self.assertIn("is not there any more", status["detail"])
        self.assertIn(str(self.ext_file), status["detail"])
        self.assertIn("usual chain", status["detail"])
        # Re-picking the gone file refuses, naming the path.
        result = model_picker.set_pick(
            "brain", str(self.ext_file), self.models)
        self.assertFalse(result["ok"])
        self.assertIn(str(self.ext_file), result["error"])

    def test_startup_load_honours_stored_picks_in_order(self):
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        load, seen = self._recording_loader()
        report = model_picker.startup_load(
            self.models, ram_gb=64.0, loader=load,
            switches={"master": True})
        self.assertEqual(report["mode"], "together")
        self.assertEqual([e["slot"] for e in report["loaded"]],
                         ["brain", "brain2", "brain3"])
        self.assertEqual(seen, [BRAIN_8B, BRAIN_3B, BRAIN_1B])
        self.assertEqual(report["waiting"], [])
        self.assertEqual(report["notes"], [])

    def test_startup_load_ram_gate_leaves_the_rest_waiting(self):
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        load, seen = self._recording_loader()
        report = model_picker.startup_load(
            self.models, ram_gb=3.0, loader=load,
            switches={"master": True})
        self.assertEqual(report["mode"], "sequential")
        self.assertEqual([e["slot"] for e in report["loaded"]],
                         ["brain"])
        self.assertEqual(seen, [BRAIN_8B])
        self.assertEqual([e["slot"] for e in report["waiting"]],
                         ["brain2", "brain3"])
        for entry in report["waiting"]:
            self.assertIn("picked but not loaded yet",
                          entry["reason"])

    def test_startup_load_missing_pick_is_a_note_not_a_crash(self):
        model_picker.set_pick("brain", str(self.ext_file),
                              self.models)
        self.ext_file.unlink()
        load, seen = self._recording_loader()
        report = model_picker.startup_load(
            self.models, ram_gb=64.0, loader=load,
            switches={"master": True})
        # The chain model still loads first — the note is the
        # honest part, and startup is never blocked. (Brains 2
        # and 3 are on auto here, so they load after it.)
        self.assertEqual(report["loaded"][0]["slot"], "brain")
        self.assertEqual(seen[0], BRAIN_8B)
        notes = " ".join(report["notes"])
        self.assertIn(str(self.ext_file), notes)
        self.assertIn("is not there any more", notes)

    def test_startup_load_master_off_loads_nothing(self):
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        load, seen = self._recording_loader()
        report = model_picker.startup_load(
            self.models, ram_gb=64.0, loader=load,
            switches={"master": False})
        self.assertEqual(report["loaded"], [])
        self.assertEqual(report["waiting"], [])
        self.assertEqual(seen, [])
        self.assertIn("Master", " ".join(report["notes"]))

    def test_startup_load_loads(self):
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        load, seen = self._recording_loader()
        report = model_picker.startup_load(
            self.models, ram_gb=64.0, loader=load,
            switches={"master": True})
        self.assertIn("brain", [e["slot"] for e in report["loaded"]])
        self.assertIn(BRAIN_8B, seen)

    def test_startup_load_failed_brain_waits_plainly(self):
        model_picker.set_pick("brain", BRAIN_8B, self.models)
        model_picker.set_pick("brain2", BRAIN_3B, self.models)
        model_picker.set_pick("brain3", BRAIN_1B, self.models)
        load, seen = self._recording_loader(fail_files={BRAIN_3B})
        report = model_picker.startup_load(
            self.models, ram_gb=64.0, loader=load,
            switches={"master": True})
        self.assertEqual([e["slot"] for e in report["loaded"]],
                         ["brain", "brain3"])
        self.assertEqual([e["slot"] for e in report["waiting"]],
                         ["brain2"])
        notes = " ".join(report["notes"])
        self.assertIn("Brain 2", notes)
        self.assertIn("still picked", notes)


# --- Models tab performance note (V40.10) -----------------------
# Bunny's order: the Models tab says plainly, at the top where
# someone picking a brain will see it, that Wren is designed to
# run in real time on a very powerful PC — basically instant on
# a super fast system, still works but takes time on a
# lower-spec PC. Same words as the GitHub README.

def test_models_tab_carries_the_performance_note():
    """The Models tab shows the performance note — the exact
    words Bunny approved — at the top, as a label, from the
    MODELS_PERFORMANCE_NOTE constant the builder renders."""
    import inspect

    from gui.app import WrenGui

    note = WrenGui.MODELS_PERFORMANCE_NOTE
    assert note == (
        "Wren is designed to run in real time on a very powerful "
        "PC — a strong CPU, plenty of RAM, and ideally a good "
        "graphics card — so it can watch the screen, think about "
        "what it sees, listen to you, and respond, all at the "
        "same time. On a super fast system that is basically "
        "instant. On a lower-spec PC it still works, it just "
        "takes time: replies come slower, and that is most "
        "noticeable with vision turned on, since watching the "
        "screen or camera adds a lot of work. If Wren feels "
        "slow, try a smaller model, or switch vision to "
        "picture-at-a-time instead of real-time.")
    assert "run in real time on a very powerful PC" in note
    assert "basically instant" in note
    assert "picture-at-a-time" in note
    build_src = inspect.getsource(WrenGui._build_models)
    assert "MODELS_PERFORMANCE_NOTE" in build_src
    # The note is a plain label at the top of the tab, before
    # the models list — not a pop-up, not a nag.
    assert "ttk.Label" in build_src


if __name__ == "__main__":
    unittest.main()
