"""Runner choice + either-runner wiring tests.

The installer asks GPT4All or llama (plain words, CPU-check
recommendation as the default), writes the pick to
self/runner.json, and every brain path routes through the
recorded runner. The real GPT4All package is never imported
here — a fake module stands in for it, so these tests run in
seconds with no downloads and no model files beyond sparse
fake GGUFs. Live proof against real runners on a real Windows
machine is device-gated (her T430, both runners).
"""

import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
from fake_gguf import FAKE_SIZES, make_fake_gguf

from tools import brain, gpt4all_backend, runner, runner_choice, slots
from tools.runner import SYSTEM_PROMPT
import install as installmod


# ----------------------------------------------------------------
# Fake GGUFs (valid files, see tests/fake_gguf.py)
# ----------------------------------------------------------------

FAKE_MODELS = FAKE_SIZES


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


def write_runner(base, runner, how="test"):
    ok, err = runner_choice.write_record(base, runner, how=how)
    assert ok, err


# ----------------------------------------------------------------
# Fake gpt4all package (stands in for the real 2.8.2 API the
# backend uses: GPT4All(path), generate(text, max_tokens=...),
# chat_session(system_prompt=...) as a context manager).
# ----------------------------------------------------------------

class FakeSession:
    """Fake chat_session context manager. The real backend
    calls gpt.generate() inside the block (not session
    .generate), so this only has to exist as a context."""

    def __init__(self, parent):
        self.parent = parent

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeGPT4All:
    """Fake GPT4All class. Class attributes steer behaviour
    per test; instances record every call with the prompt
    shape the backend used (chat_session = raw text, simple
    = system prompt + text, chatml = <|im_start|> markers).
    text_for() answers the reasoning path's prompts the way
    a cooperating model would, so the reasoning test can run
    end to end through the fake."""

    # What each strategy returns. "" means "no text" (failure).
    session_text = "session answer"
    plain_text = "plain answer"
    template_text = "template answer"
    raise_on_init = None  # exception instance to raise, or None
    instances = []

    @staticmethod
    def shape(prompt):
        if "<|im_start|>" in prompt:
            return "chatml"
        if prompt.startswith(SYSTEM_PROMPT):
            return "simple"
        return "chat_session"

    def __init__(self, model_path):
        if type(self).raise_on_init is not None:
            raise type(self).raise_on_init
        if not Path(model_path).is_file():
            raise FileNotFoundError(
                "no such model file: %s" % model_path)
        self.model_path = model_path
        self.generate_calls = []
        type(self).instances.append(self)

    def chat_session(self, system_prompt=None):
        return FakeSession(self)

    def generate(self, prompt, max_tokens=512):
        strat = type(self).shape(prompt)
        self.generate_calls.append(
            {"prompt": prompt, "strategy": strat,
             "max_tokens": max_tokens})
        if "VERDICT: PASS" in prompt:
            # A critic-check prompt: pass the steps.
            return "Step 1: OK\nVERDICT: PASS"
        if "Break this task into numbered steps" in prompt:
            return ("1. Look at the bolt.\n"
                    "2. Work out why it shears.")
        if strat == "chatml":
            return type(self).template_text
        if strat == "simple":
            return type(self).plain_text
        return type(self).session_text


def install_fake_gpt4all(testcase):
    """Put the fake gpt4all module in sys.modules and reset
    the backend's caches so each test starts clean. Restores
    everything on the test's cleanup."""
    mod = types.ModuleType("gpt4all")
    mod.GPT4All = FakeGPT4All
    had = "gpt4all" in sys.modules
    old_mod = sys.modules.get("gpt4all")
    old_strategy = dict(gpt4all_backend._STRATEGY_BY_MODEL)
    old_active = dict(gpt4all_backend._ACTIVE_HANDLES)
    sys.modules["gpt4all"] = mod
    gpt4all_backend._STRATEGY_BY_MODEL = {}
    gpt4all_backend._ACTIVE_HANDLES = {}
    FakeGPT4All.instances = []
    FakeGPT4All.session_text = "session answer"
    FakeGPT4All.plain_text = "plain answer"
    FakeGPT4All.template_text = "template answer"
    FakeGPT4All.raise_on_init = None

    def cleanup():
        if had:
            sys.modules["gpt4all"] = old_mod
        else:
            sys.modules.pop("gpt4all", None)
        gpt4all_backend._STRATEGY_BY_MODEL = old_strategy
        gpt4all_backend._ACTIVE_HANDLES = old_active

    testcase.addCleanup(cleanup)
    return mod


def remove_gpt4all(testcase):
    """Make sure no gpt4all module is importable (the package
    is not installed). Restores the previous state after."""
    had = "gpt4all" in sys.modules
    old_mod = sys.modules.get("gpt4all")
    sys.modules.pop("gpt4all", None)

    def cleanup():
        if had:
            sys.modules["gpt4all"] = old_mod

    testcase.addCleanup(cleanup)


def no_legacy_runner(testcase):
    """Hide the real tree's llama-server binary and the
    GPT4All package from the legacy fallback, so a test can
    prove the true no-runner state. Restores after."""
    p1 = mock.patch("tools.runner.find_server", return_value=None)
    p2 = mock.patch.object(gpt4all_backend, "is_available",
                           return_value=False)
    p1.start()
    p2.start()
    testcase.addCleanup(p1.stop)
    testcase.addCleanup(p2.stop)


# ----------------------------------------------------------------
# 1. The recommendation (tools/runner_choice.py)
# ----------------------------------------------------------------

class RecommendTestCase(unittest.TestCase):
    def test_no_avx2_recommends_gpt4all(self):
        runner, why = runner_choice.recommend_runner(
            probe={"has_avx2": False})
        assert runner == "gpt4all"
        assert "T430" in why
        assert "AVX2" in why

    def test_avx2_recommends_llama(self):
        runner, why = runner_choice.recommend_runner(
            probe={"has_avx2": True})
        assert runner == "llama"
        assert "AVX2" in why

    def test_unknown_cpu_has_no_recommendation(self):
        runner, why = runner_choice.recommend_runner(
            probe={"has_avx2": None})
        assert runner is None
        assert "no recommendation" in why

    def test_empty_probe_has_no_recommendation(self):
        runner, _why = runner_choice.recommend_runner(probe={})
        assert runner is None


# ----------------------------------------------------------------
# 2. The runner record (tools/runner_choice.py)
# ----------------------------------------------------------------

class RunnerRecordTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_round_trip_llama(self):
        ok, err = runner_choice.write_record(
            self.base, "llama", how="installed by the installer")
        assert ok, err
        rec = runner_choice.read_record(self.base)
        assert rec["runner"] == "llama"
        assert runner_choice.chosen_runner(self.base) == "llama"
        st = runner_choice.runner_status(self.base)
        assert st["runner"] == "llama"
        assert st["source"] == "record"

    def test_round_trip_gpt4all(self):
        write_runner(self.base, "gpt4all")
        assert runner_choice.chosen_runner(self.base) == "gpt4all"
        st = runner_choice.runner_status(self.base)
        assert st["source"] == "record"
        assert "GPT4All" in st["detail"]

    def test_no_record_and_nothing_installed_is_none(self):
        no_legacy_runner(self)
        assert runner_choice.read_record(self.base) is None
        assert runner_choice.chosen_runner(self.base) is None
        st = runner_choice.runner_status(self.base)
        assert st["runner"] is None
        assert st["source"] == "none"
        assert "No brain runner" in st["detail"]

    def test_bad_value_is_refused(self):
        ok, err = runner_choice.write_record(self.base, "ollama")
        assert ok is False
        assert "Not a runner" in err
        assert runner_choice.read_record(self.base) is None

    def test_corrupt_record_reads_as_none(self):
        (self.base / "self").mkdir()
        (self.base / "self" / "runner.json").write_text("{not json")
        assert runner_choice.read_record(self.base) is None
        no_legacy_runner(self)
        assert runner_choice.chosen_runner(self.base) is None

    def test_unknown_runner_value_in_record_reads_as_none(self):
        (self.base / "self").mkdir()
        (self.base / "self" / "runner.json").write_text(
            '{"runner": "mystery", "installed": "", "date": "2026-11-13"}')
        assert runner_choice.read_record(self.base) is None

    def test_legacy_llama_binary_decides_without_a_record(self):
        # The real tree has bin/llama-server, so with no record
        # the fallback names llama — installs from before the
        # record existed keep working.
        assert runner_choice.chosen_runner(self.base) == "llama"
        st = runner_choice.runner_status(self.base)
        assert st["source"] == "legacy-llama"

    def test_record_wins_over_what_is_installed(self):
        # A gpt4all record wins even though the real tree has
        # a llama-server binary.
        write_runner(self.base, "gpt4all")
        assert runner_choice.chosen_runner(self.base) == "gpt4all"

    def test_declined_record_is_none(self):
        ok, _err = runner_choice.write_record(
            self.base, None, how="declined")
        assert ok is True
        rec = runner_choice.read_record(self.base)
        assert rec is not None and rec["runner"] is None
        no_legacy_runner(self)
        assert runner_choice.chosen_runner(self.base) is None


# ----------------------------------------------------------------
# 3. The choice step (install.py)
# ----------------------------------------------------------------

class ChoiceStepTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _no_runners(self):
        """Nothing installed: find_runner finds nothing, the
        GPT4All package is absent."""
        p1 = mock.patch.object(
            installmod.automod, "find_runner", return_value=None)
        p2 = mock.patch.object(
            installmod.automod, "find_gpt4all", return_value=False)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def test_pick_gpt4all_installs_and_records_it(self):
        self._no_runners()
        seen = {}
        with mock.patch.object(
                installmod.automod, "install_gpt4all",
                return_value=(True, "GPT4All installed.")) as inst:
            state = installmod._install_runner(
                self.base, py=sys.executable,
                choose_fn=lambda rec: seen.setdefault("rec", rec)
                or "gpt4all",
                probe={"has_avx2": False})
        assert state is True
        assert seen["rec"] == "gpt4all"
        assert inst.call_count == 1
        assert runner_choice.chosen_runner(self.base) == "gpt4all"

    def test_pick_llama_installs_and_records_it(self):
        self._no_runners()
        seen = {}
        with mock.patch.object(
                installmod.automod, "install_runner",
                return_value=(True, "llama-server installed.")) as inst:
            state = installmod._install_runner(
                self.base, py=sys.executable,
                choose_fn=lambda rec: seen.setdefault("rec", rec)
                or "llama",
                probe={"has_avx2": True})
        assert state is True
        assert seen["rec"] == "llama"
        assert inst.call_count == 1
        assert runner_choice.chosen_runner(self.base) == "llama"

    def test_no_avx2_recommends_gpt4all_as_default(self):
        self._no_runners()
        seen = {}
        with mock.patch.object(
                installmod.automod, "install_gpt4all",
                return_value=(True, "ok")):
            state = installmod._install_runner(
                self.base, py=sys.executable,
                choose_fn=lambda rec: seen.setdefault("rec", rec)
                or "gpt4all",
                probe={"has_avx2": False})
        assert state is True
        assert seen["rec"] == "gpt4all"

    def test_avx2_recommends_llama_as_default(self):
        self._no_runners()
        seen = {}
        with mock.patch.object(
                installmod.automod, "install_runner",
                return_value=(True, "ok")):
            state = installmod._install_runner(
                self.base, py=sys.executable,
                choose_fn=lambda rec: seen.setdefault("rec", rec)
                or "llama",
                probe={"has_avx2": True})
        assert state is True
        assert seen["rec"] == "llama"

    def test_unknown_cpu_offers_no_recommendation(self):
        self._no_runners()
        seen = {}
        with mock.patch.object(
                installmod.automod, "install_gpt4all",
                return_value=(True, "ok")):
            state = installmod._install_runner(
                self.base, py=sys.executable,
                choose_fn=lambda rec: seen.setdefault("rec", rec)
                or "gpt4all",
                probe={"has_avx2": None})
        assert state is True
        assert seen["rec"] is None

    def test_saying_no_installs_nothing(self):
        self._no_runners()
        with mock.patch.object(
                installmod.automod, "install_runner",
                side_effect=AssertionError("must not install")):
            with mock.patch.object(
                    installmod.automod, "install_gpt4all",
                    side_effect=AssertionError("must not install")):
                state = installmod._install_runner(
                    self.base, py=sys.executable,
                    choose_fn=lambda rec: None,
                    probe={"has_avx2": True})
        assert state is False
        rec = runner_choice.read_record(self.base)
        assert rec is not None and rec["runner"] is None
        assert rec.get("installed") == "declined"

    def test_failed_install_records_the_attempt(self):
        self._no_runners()
        with mock.patch.object(
                installmod.automod, "install_runner",
                return_value=(False, "winget failed.")):
            state = installmod._install_runner(
                self.base, py=sys.executable,
                choose_fn=lambda rec: "llama",
                probe={"has_avx2": True})
        assert state is False
        rec = runner_choice.read_record(self.base)
        assert rec["runner"] is None
        assert rec.get("attempted") == "llama"

    def test_already_installed_runner_is_kept_without_asking(self):
        # V32: "kept" means re-validated and kept — the
        # validation itself is covered in test_auto_install.py;
        # here the validation is stubbed so the test proves the
        # installer does not ask again.
        with mock.patch.object(
                installmod.automod, "find_runner",
                return_value="/fake/bin/llama-server"):
            with mock.patch.object(
                    installmod.automod, "find_gpt4all",
                    return_value=False):
                with mock.patch.object(
                        installmod.automod, "install_runner",
                        return_value=(True, "Runner already there: "
                                      "/fake/bin/llama-server.")):
                    state = installmod._install_runner(
                        self.base, py=sys.executable,
                        choose_fn=lambda rec: (_ for _ in ()).throw(
                            AssertionError("must not ask")),
                        probe={"has_avx2": True})
        assert state is True
        assert runner_choice.chosen_runner(self.base) == "llama"

    def test_recorded_runner_that_is_gone_is_offered_again(self):
        write_runner(self.base, "llama")
        self._no_runners()
        with mock.patch.object(
                installmod.automod, "install_gpt4all",
                return_value=(True, "ok")):
            state = installmod._install_runner(
                self.base, py=sys.executable,
                choose_fn=lambda rec: "gpt4all",
                probe={"has_avx2": False})
        assert state is True
        assert runner_choice.chosen_runner(self.base) == "gpt4all"

    def test_read_runner_choice_parses_answers(self):
        import builtins
        cases = [("1", "llama"), ("llama", "llama"),
                 ("2", "gpt4all"), ("gpt4all", "gpt4all"),
                 ("gpt", "gpt4all"), ("no", None),
                 ("neither", None), ("nonsense", None)]
        for answer, want in cases:
            with mock.patch.object(builtins, "input",
                                   return_value=answer):
                assert installmod._read_runner_choice("llama") == want, \
                    answer
        with mock.patch.object(builtins, "input", return_value=""):
            assert installmod._read_runner_choice("gpt4all") == "gpt4all"
            assert installmod._read_runner_choice(None) is None


# ----------------------------------------------------------------
# 4. The GPT4All backend (tools/gpt4all_backend.py)
# ----------------------------------------------------------------

class Gpt4AllBackendTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.model = self.dir / "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"
        # A valid fake (V32): load() validates the file before
        # the native loader, so a damaged header is refused
        # before the fake GPT4All module is ever called.
        make_fake_gguf(self.model)

    def tearDown(self):
        self.tmp.cleanup()

    def test_load_and_generate_session_strategy(self):
        install_fake_gpt4all(self)
        loaded = gpt4all_backend.load(self.model)
        assert loaded["ok"] is True
        assert loaded["handle"]["path"] == str(self.model)
        out = gpt4all_backend.generate(self.model, "hello", 4096, 120)
        assert out["ok"] is True
        assert out["text"] == "session answer"
        assert out["backend"] == "gpt4all"
        assert out["strategy"] == "chat_session"
        assert out["model"] == str(self.model)

    def test_session_fails_falls_back_to_plain_prompt(self):
        install_fake_gpt4all(self)
        FakeGPT4All.session_text = ""
        out = gpt4all_backend.generate(self.model, "hello", 4096, 120)
        assert out["ok"] is True
        assert out["text"] == "plain answer"
        assert out["strategy"] == "simple"

    def test_plain_fails_falls_back_to_chatml(self):
        install_fake_gpt4all(self)
        FakeGPT4All.session_text = ""
        FakeGPT4All.plain_text = ""
        out = gpt4all_backend.generate(self.model, "hello", 4096, 120)
        assert out["ok"] is True
        assert out["text"] == "template answer"
        assert out["strategy"] == "chatml"

    def test_all_three_fail_is_an_honest_error(self):
        install_fake_gpt4all(self)
        FakeGPT4All.session_text = ""
        FakeGPT4All.plain_text = ""
        FakeGPT4All.template_text = ""
        out = gpt4all_backend.generate(self.model, "hello", 4096, 120)
        assert out["ok"] is False
        assert "GPT4All" in out["error"]
        assert "returned nothing" in out["error"]

    def test_winning_strategy_is_remembered(self):
        install_fake_gpt4all(self)
        FakeGPT4All.session_text = ""
        gpt4all_backend.generate(self.model, "first", 4096, 120)
        first_session_calls = sum(
            1 for i in FakeGPT4All.instances
            for c in i.generate_calls
            if c["strategy"] == "chat_session")
        gpt4all_backend.generate(self.model, "second", 4096, 120)
        second_session_calls = sum(
            1 for i in FakeGPT4All.instances
            for c in i.generate_calls
            if c["strategy"] == "chat_session")
        # The simple strategy won the first call, so the second
        # call must not re-probe the session strategy.
        assert second_session_calls == first_session_calls == 1

    def test_missing_model_file_is_refused(self):
        install_fake_gpt4all(self)
        out = gpt4all_backend.generate(
            self.dir / "nope.gguf", "hello", 4096, 120)
        assert out["ok"] is False
        # V32: the file is validated before the native loader,
        # so a missing file is refused as missing, plainly.
        assert "missing" in out["error"]

    def test_package_missing_is_an_honest_error(self):
        remove_gpt4all(self)
        out = gpt4all_backend.generate(self.model, "hello", 4096, 120)
        assert out["ok"] is False
        assert "GPT4All is not installed" in out["error"]
        assert "pip install" in out["error"]

    def test_grammar_is_refused_before_generating(self):
        install_fake_gpt4all(self)
        loaded = gpt4all_backend.load(self.model)
        out = gpt4all_backend.generate_on_handle(
            loaded["handle"], "hello", 4096, 120,
            grammar='root ::= "yes"')
        assert out["ok"] is False
        assert "grammar" in out["error"].lower()
        assert len(FakeGPT4All.instances[0].generate_calls) == 0

    def test_load_twice_returns_same_handle(self):
        install_fake_gpt4all(self)
        a = gpt4all_backend.load(self.model)
        b = gpt4all_backend.load(self.model)
        assert a["ok"] and b["ok"]
        assert a["handle"] is b["handle"]
        assert len(FakeGPT4All.instances) == 1

    def test_release_frees_the_handle(self):
        install_fake_gpt4all(self)
        loaded = gpt4all_backend.load(self.model)
        assert gpt4all_backend.active_models() != []
        gpt4all_backend.release(loaded["handle"])
        assert gpt4all_backend.active_models() == []

    def test_generate_on_handle_reuses_a_loaded_model(self):
        install_fake_gpt4all(self)
        loaded = gpt4all_backend.load(self.model)
        out = gpt4all_backend.generate_on_handle(
            loaded["handle"], "hello", 4096, 120)
        assert out["ok"] is True
        assert out["text"] == "session answer"
        # No second load: still one instance.
        assert len(FakeGPT4All.instances) == 1

    def test_temperature_is_accepted_and_ignored(self):
        install_fake_gpt4all(self)
        out = gpt4all_backend.generate(
            self.model, "hello", 4096, 120, temperature=0.0)
        assert out["ok"] is True
        assert out["text"] == "session answer"


# ----------------------------------------------------------------
# 5. Brain routing through either runner (tools/brain.py)
# ----------------------------------------------------------------

class BrainRoutingTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _models(self, names):
        return make_models_dir(self.root, names)

    def test_main_brain_routes_through_gpt4all(self):
        install_fake_gpt4all(self)
        models = self._models(["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        write_runner(self.root, "gpt4all")
        out = brain.generate("chat", "Say hello in one short sentence.",
                             models_dir=models)
        assert out["ok"] is True, out
        assert out["text"] == "session answer"
        assert out["backend"] == "gpt4all"

    def test_main_brain_routes_through_llama_when_recorded(self):
        models = self._models(["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        write_runner(self.root, "llama")
        with mock.patch("tools.runner.generate_with_server",
                        return_value={"ok": True, "text": "llama answer",
                                      "truncated": False}) as gen:
            out = brain.generate(
                "chat", "Say hello in one short sentence.",
                models_dir=models)
        assert out["ok"] is True, out
        assert out["text"] == "llama answer"
        assert out["backend"] == "llama"
        assert gen.call_count == 1

    def test_explicit_gpt4all_backend_without_package_errors_plainly(self):
        models = self._models(["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        write_runner(self.root, "llama")
        remove_gpt4all(self)
        out = brain.generate(
            "chat", "Say hello in one short sentence.",
            models_dir=models, backend="gpt4all")
        assert out["ok"] is False
        assert "GPT4All" in out["error"]
        assert "not installed" in out["error"]

    def test_grammar_call_on_gpt4all_is_refused_plainly(self):
        install_fake_gpt4all(self)
        models = self._models(["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        write_runner(self.root, "gpt4all")
        out = brain.generate("chat", "Say hello.", models_dir=models,
                             grammar='root ::= "yes"')
        assert out["ok"] is False
        assert "grammar" in out["error"].lower()
        assert "GPT4All" in out["error"]

    def test_multimodel_sequential_runs_through_gpt4all(self):
        install_fake_gpt4all(self)
        models = self._models([
            "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
            "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
        ])
        write_runner(self.root, "gpt4all")
        out = brain.generate_multimodel(
            "reason", "Which plate thickness holds this load?",
            models_dir=models)
        assert out["ok"] is True, out
        assert out["multimodel"]["runner"] == "gpt4all"
        # Both passes went through the fake GPT4All backend.
        assert len(FakeGPT4All.instances) >= 1
        total = sum(len(i.generate_calls)
                    for i in FakeGPT4All.instances)
        assert total >= 2, "primary and critic must both generate"

    def test_multimodel_together_runs_through_gpt4all(self):
        install_fake_gpt4all(self)
        models = self._models([
            "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
            "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
        ])
        write_runner(self.root, "gpt4all")
        out = brain.generate_multimodel(
            "reason", "Which plate thickness holds this load?",
            models_dir=models, ram_gb=64)
        assert out["ok"] is True, out
        assert out["multimodel"]["mode"] == "together"
        assert out["multimodel"]["runner"] == "gpt4all"
        # Both models were loaded at once: two instances.
        assert len(FakeGPT4All.instances) == 2

    def test_vision_refuses_plainly_on_gpt4all(self):
        models = self._models([
            "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf",
        ])
        (models / "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf"
         ).write_bytes(b"GGUF" + b"\x00" * 10)
        write_runner(self.root, "gpt4all")
        img = self.root / "photo.png"
        img.write_bytes(b"\x89PNG" + b"\x00" * 10)
        out = brain.generate_vision("describe", str(img),
                                    models_dir=models)
        assert out["ok"] is False
        assert "GPT4All" in out["error"]
        assert "llama" in out["error"].lower()

    def test_vision_uses_mmproj_from_browsed_route(self):
        # A vision model picked from anywhere: the route carries
        # the projector's full path (beside the file), and
        # generate_vision passes exactly that path to the runner
        # — never re-derived from models/.
        ext = self.root / "elsewhere"
        ext.mkdir()
        mmproj = ext / "my-vl.mmproj-f16.gguf"
        mmproj.write_bytes(b"fake projector")
        model = ext / "my-vl.gguf"
        make_fake_gguf(model, 3 * 1024 ** 3)
        route = {"model": "my-vl", "file": "my-vl.gguf",
                 "context": 4096, "output_reserve": 512,
                 "on_disk": {"path": str(model)},
                 "mmproj": str(mmproj),
                 "status": "picked my-vl (from elsewhere)"}
        models = self._models([])
        write_runner(self.root, "llama")
        img = self.root / "photo.png"
        img.write_bytes(b"\x89PNG" + b"\x00" * 10)
        seen = {}

        def fake_vision(model_path, mmproj_path, *args, **kwargs):
            seen["mmproj"] = str(mmproj_path)
            seen["model"] = str(model_path)
            return {"ok": True, "text": "a cat on a mat",
                    "truncated": False}

        with mock.patch.object(brain, "route",
                               return_value=route), \
            mock.patch("tools.runner.generate_vision",
                       side_effect=fake_vision):
            out = brain.generate_vision("describe", str(img),
                                        models_dir=models)
        assert out["ok"] is True, out
        assert out["text"] == "a cat on a mat"
        assert seen["mmproj"] == str(mmproj)
        assert seen["model"] == str(model)

    def test_reasoning_path_runs_through_gpt4all(self):
        install_fake_gpt4all(self)
        models = self._models([
            "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
            "Qwen2.5-Coder-7B-Instruct-abliterated-Q4_K_M.gguf",
        ])
        write_runner(self.root, "gpt4all")
        out = brain.generate("reason", "Why does this bolt keep "
                             "shearing under load?",
                             models_dir=models, reasoning=True)
        assert out["ok"] is True, out
        assert out.get("reasoning") is True

    def test_status_reports_the_recorded_runner(self):
        models = self._models(["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        write_runner(self.root, "gpt4all")
        st = brain.status(models_dir=models)
        assert st["runner"]["runner"] == "gpt4all"
        assert st["runner"]["source"] == "record"

    def test_no_brain_still_plain_without_a_model(self):
        # No model on disk: the honest no-brain error, unchanged
        # by the runner work.
        models = make_models_dir(self.root, [])
        out = brain.generate("chat", "Say hello.", models_dir=models)
        assert out["ok"] is False
        assert "no brain" in out["error"].lower() or \
            "no model" in out["error"].lower()


# ----------------------------------------------------------------
# 6. Slots route through either runner (tools/slots.py)
# ----------------------------------------------------------------

class SlotsRoutingTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_load_brain_slot_through_gpt4all(self):
        install_fake_gpt4all(self)
        models = make_models_dir(
            self.root, ["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        write_runner(self.root, "gpt4all")
        ok, detail = slots.load_slot("brain", models_dir=models)
        assert ok is True, detail
        assert "GPT4All" in detail
        ok2, detail2 = slots.release_slot("brain", models_dir=models)
        assert ok2 is True, detail2
        assert "GPT4All" in detail2

    def test_vision_slot_view_refuses_on_gpt4all(self):
        models = make_models_dir(
            self.root, ["Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf"])
        (models / "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf"
         ).write_bytes(b"GGUF" + b"\x00" * 10)
        write_runner(self.root, "gpt4all")
        rows = slots.list_slots(models_dir=models)
        vision = [r for r in rows if r["key"] == "vision"][0]
        assert vision["status"] == "not_available_hardware"
        assert "GPT4All" in vision["detail"]

    def test_vision_slot_load_refuses_on_gpt4all(self):
        models = make_models_dir(
            self.root, ["Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf"])
        (models / "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf"
         ).write_bytes(b"GGUF" + b"\x00" * 10)
        write_runner(self.root, "gpt4all")
        ok, detail = slots.load_slot("vision", models_dir=models)
        assert ok is False
        assert "GPT4All" in detail

    def test_slots_summary_names_the_runner(self):
        models = make_models_dir(
            self.root, ["Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf"])
        write_runner(self.root, "llama")
        summary = slots.slots_summary(models_dir=models)
        assert summary["runner"] == "llama"


if __name__ == "__main__":
    unittest.main()
