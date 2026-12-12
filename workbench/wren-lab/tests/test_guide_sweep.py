"""Guide sweep tests (V28, item 9): every brain generation
goes through the guide.

(a) Source: every brain.generate / generate_multimodel /
generate_thinker_thought / generate_vision call site in the
app (tools/, gui/, main.py) resolves to tools.brain — the
module that contains the guide. Docstrings and comments do
not count: the check parses the code (ast), so a mention in
a docstring never passes or fails it.
(b) Runtime: every generate() result carries a "guide" key —
single path, multi-model, Ollama, reasoning, thinker
thought, vision, note extraction — and one parallel-brains
part carries one too. The reasoning path is entered through
generate() and through the think tick's second model
(tools/two_model.py, which passes its own thinker route and
steers first itself) — nowhere else.
(c) Source: no direct backend call (runner.generate_with_server,
generate_on_server, generate_on_handle, generate_vision)
outside tools/brain.py — except note_extract._run_extraction
and parallel_brains._run_one, which must each contain a
self_guide.steer call. The defining modules (tools/runner.py,
tools/gpt4all_backend.py) are the implementation, not call
sites, and are excluded. The two root retest scripts
(retest_extract_8b*.py) are developer harnesses, not app
paths, and are out of scope here.

The real runner is never called here: generation is faked
with hooks or patched runner calls, and fake GGUFs stand in
for models (the test_multimodel.py pattern). Invented
examples only. Genderless language throughout.
"""

import ast
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import brain
from tools import persona
from tools import runner

BASE = Path(__file__).resolve().parent.parent
APP_DIRS = [BASE / "tools", BASE / "gui"]
APP_FILES = [BASE / "main.py"]

BRAIN_METHODS = ("generate_multimodel",
                 "generate_thinker_thought", "generate_vision")
BACKEND_METHODS = ("generate_with_server", "generate_on_server",
                   "generate_on_handle", "generate_vision")

# A direct backend call is allowed only in these files, and
# only the named methods in each. brain.py holds the guide;
# note_extract and parallel_brains each steer first.
ALLOWED_BACKEND_CALLERS = {
    "tools/brain.py": set(BACKEND_METHODS),
    "tools/note_extract.py": {"generate_with_server"},
    "tools/parallel_brains.py": {"generate_on_server",
                                 "generate_on_handle"},
}

FAKE_MODELS = {
    "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf": 3 * 1024 ** 3,
    "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf": 2 * 1024 ** 3,
    "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf": 1 * 1024 ** 3,
    "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf": 3 * 1024 ** 3,
}
MMPROJ = "Qwen2.5-VL-7B-Instruct-abliterated.mmproj-f16.gguf"


def make_fake_gguf(path, size_bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"GGUF")
        f.write(struct.pack("<IQQ", 3, 1, 1))
        f.truncate(size_bytes)


def _app_py_files():
    files = list(APP_FILES)
    for d in APP_DIRS:
        files.extend(sorted(d.glob("*.py")))
    return files


def _brain_aliases(tree):
    """Names bound to tools.brain in this module, plus names
    imported straight from tools.brain (a bare generate())."""
    aliases = set()
    direct = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) \
                and node.module == "tools":
            for name in node.names:
                if name.name == "brain":
                    aliases.add(name.asname or name.name)
        elif isinstance(node, ast.ImportFrom) \
                and node.module == "tools.brain":
            for name in node.names:
                direct.add(name.asname or name.name)
        elif isinstance(node, ast.Import):
            for name in node.names:
                if name.name == "tools.brain":
                    aliases.add(name.asname or "tools.brain")
    return aliases, direct


def _local_defs(tree):
    return {node.name for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef,
                                 ast.AsyncFunctionDef))}


class SourceSweepTestCase(unittest.TestCase):
    def test_every_brain_call_resolves_to_tools_brain(self):
        bad = []
        for path in _app_py_files():
            tree = ast.parse(path.read_text(encoding="utf-8"),
                             filename=str(path))
            aliases, direct = _brain_aliases(tree)
            local = _local_defs(tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if isinstance(func, ast.Attribute) \
                        and isinstance(func.value, ast.Name):
                    # The brain-only methods exist on no other
                    # tool but the runner, which has a
                    # generate_vision of its own (the backend
                    # call — check (c)'s territory, allowed in
                    # brain.py): any other receiver calling one
                    # must be the brain. Plain .generate() is a
                    # common method name (music/image runners,
                    # HF models) — only a brain-named receiver
                    # counts as a brain call there.
                    if func.attr in ("generate_multimodel",
                                     "generate_thinker_thought",
                                     "generate_vision"):
                        if func.value.id not in aliases \
                                and func.value.id not in (
                                    "runner", "gpt4all_backend"):
                            bad.append(
                                "%s:%d: %s.%s() is not "
                                "tools.brain" % (
                                    path.relative_to(BASE),
                                    node.lineno, func.value.id,
                                    func.attr))
                    elif func.attr == "generate" \
                            and func.value.id in ("brain",
                                                  "brainmod"):
                        if func.value.id not in aliases:
                            bad.append(
                                "%s:%d: %s.generate() is not "
                                "tools.brain" % (
                                    path.relative_to(BASE),
                                    node.lineno, func.value.id))
                elif isinstance(func, ast.Name) \
                        and func.id == "generate" \
                        and "generate" not in local \
                        and "generate" not in direct:
                    bad.append("%s:%d: bare generate() is not "
                               "tools.brain" % (
                                   path.relative_to(BASE),
                                   node.lineno))
        self.assertEqual(bad, [])

    def test_reasoning_only_reached_through_brain_or_think_tick(self):
        # tools/reasoning is entered only through
        # tools/brain.py (generate()'s dispatch, where the
        # guide runs first) and tools/two_model.py (the think
        # tick's second model, which passes its own thinker
        # route — generate() does not take one — and steers
        # first itself). Anywhere else is a bypass.
        bad = []
        for path in _app_py_files():
            if path.name in ("brain.py", "two_model.py"):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"),
                             filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) \
                        and node.module == "tools":
                    for name in node.names:
                        if name.name == "reasoning":
                            bad.append(str(path.relative_to(BASE)))
                elif isinstance(node, ast.ImportFrom) \
                        and node.module == "tools.reasoning":
                    bad.append(str(path.relative_to(BASE)))
        self.assertEqual(bad, [])
        # The think tick steers before its direct reason()
        # call — the same rule as every other direct caller.
        text = (BASE / "tools" / "two_model.py").read_text(
            encoding="utf-8")
        self.assertIn("self_guide", text)
        self.assertIn(".steer(", text)

    def test_no_direct_backend_call_outside_brain(self):
        bad = []
        for path in _app_py_files():
            rel = str(path.relative_to(BASE))
            if path.name in ("runner.py", "gpt4all_backend.py"):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"),
                             filename=str(path))
            allowed = ALLOWED_BACKEND_CALLERS.get(rel, set())
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                method = None
                if isinstance(func, ast.Attribute) \
                        and func.attr in BACKEND_METHODS \
                        and isinstance(func.value, ast.Name) \
                        and func.value.id in ("runner",
                                              "gpt4all_backend"):
                    method = func.attr
                elif isinstance(func, ast.Name) \
                        and func.id in BACKEND_METHODS:
                    method = func.id
                if method is not None and method not in allowed:
                    bad.append("%s:%d: direct %s() outside "
                               "tools/brain.py" % (
                                   rel, node.lineno, method))
        self.assertEqual(bad, [])

    def test_note_extract_and_parallel_brains_steer(self):
        # Each direct caller imports the guide and calls
        # steer() — the import is aliased (_guidemod), so the
        # check looks for the import and the call, not the
        # literal "self_guide.steer".
        for rel in ("tools/note_extract.py",
                    "tools/parallel_brains.py"):
            text = (BASE / rel).read_text(encoding="utf-8")
            self.assertIn("self_guide", text, rel)
            self.assertIn(".steer(", text, rel)


def _fake_multimodel_generate(route, prompt, max_tokens=None,
                              temperature=0.7):
    if "checking another model's answer" in prompt:
        return {"ok": True,
                "text": "NO CORRECTIONS — the answer looks right.",
                "truncated": False}
    return {"ok": True,
            "text": "Use a 10 mm steel plate, bolted at the corners.",
            "truncated": False}


def _fake_reasoning_generate(route, prompt, max_tokens=None,
                             temperature=0.7):
    if "VERDICT" in prompt:
        return {"ok": True,
                "text": "Step 1: OK\nVERDICT: PASS",
                "truncated": False}
    if "numbered steps" in prompt:
        return {"ok": True,
                "text": "1. Think about why.\n2. Work out the answer.",
                "truncated": False}
    return {"ok": True,
            "text": "The sky is blue because air scatters blue "
                    "light more.",
            "truncated": False}


class GuideOnEveryResultTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.models = self.root / "models"
        self.models.mkdir()
        self.captured = []
        # V32 fingerprint pinning refuses the sparse fake brains
        # at routing time — the same stub the scheduler,
        # parallel-brains and multimodel suites use: a file on
        # disk looks whole, a missing file still goes through
        # the real check. File validation itself stays proven
        # by test_runner with real files.
        real = runner.check_model_file

        def _fake(path):
            try:
                if Path(path).is_file():
                    return None
            except Exception:
                pass
            return real(path)

        self._check_patcher = mock.patch.object(
            runner, "check_model_file", side_effect=_fake)
        self._check_patcher.start()

    def tearDown(self):
        self._check_patcher.stop()
        self.tmp.cleanup()

    def _models_with(self, *names):
        for name in names:
            make_fake_gguf(self.models / name, FAKE_MODELS[name])
        return self.models

    def _fake_runner(self, *args, **kwargs):
        prompt = args[1] if len(args) > 1 \
            else kwargs.get("prompt", "")
        self.captured.append(prompt)
        return {"ok": True, "text": "stub reply",
                "truncated": False}

    def _stub_runner(self):
        return (mock.patch("tools.runner.generate_with_server",
                           side_effect=self._fake_runner),
                mock.patch("tools.gpt4all_backend.generate",
                           side_effect=self._fake_runner))

    def test_single_path_carries_guide(self):
        self._models_with(
            "Dolphin3.0-Llama3.2-1B-Q4_K_M.gguf")
        fitted = persona.prompt_with_persona("hello there",
                                             tier="low")
        p1, p2 = self._stub_runner()
        with p1, p2:
            out = brain.generate("chat", fitted,
                                 models_dir=self.models)
        self.assertTrue(out.get("ok"), out)
        self.assertIn("guide", out)
        self.assertEqual(out["guide"]["dearest"], [])
        self.assertFalse(out["guide"]["inject"])

    def test_multimodel_carries_guide(self):
        self._models_with(
            "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
            "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf")
        out = brain.generate_multimodel(
            "design", "design a bracket", models_dir=self.models,
            generate_fn=_fake_multimodel_generate)
        self.assertTrue(out.get("ok"), out)
        self.assertIn("guide", out)
        # And through the generate() dispatch, the way callers
        # actually reach it.
        out2 = brain.generate(
            "design", "design a bracket", models_dir=self.models,
            multimodel=True, generate_fn=_fake_multimodel_generate)
        self.assertTrue(out2.get("ok"), out2)
        self.assertIn("guide", out2)

    def test_ollama_carries_guide_and_injects(self):
        seen = []
        with mock.patch("tools.ollama.pick_model",
                        return_value={"ok": True,
                                      "model": "fake-ollama"}), \
                mock.patch("tools.ollama.generate",
                           side_effect=lambda m, p, **kw: (
                               seen.append(p),
                               {"ok": True, "text": "stub"})[1]):
            out = brain.generate("chat", "who are you?",
                                 backend="ollama")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("guide", out)
        self.assertTrue(out["guide"]["inject"])
        self.assertEqual(len(seen), 1)
        self.assertIn("About myself, in my own words:", seen[0])

    def test_reasoning_carries_guide(self):
        self._models_with(
            "Dolphin3.0-Llama3.1-8B-Q4_K_M.gguf",
            "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf")
        out = brain.generate(
            "reason", "why is the sky blue?",
            models_dir=self.models, reasoning=True,
            generate_fn=_fake_reasoning_generate)
        self.assertIn("guide", out)

    def test_thinker_thought_carries_guide(self):
        route = {"model": "fake-1b", "tier": "phone"}
        out = brain.generate_thinker_thought(
            "a thought about the rain", route,
            generate_fn=_fake_multimodel_generate)
        self.assertTrue(out.get("ok"), out)
        self.assertIn("guide", out)

    def test_vision_carries_guide(self):
        self._models_with(
            "Qwen2.5-VL-7B-Instruct-abliterated.Q4_K_M.gguf")
        (self.models / MMPROJ).write_bytes(b"fake-mmproj")
        image = self.root / "pic.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n")
        with mock.patch(
                "tools.runner.generate_vision",
                return_value={"ok": True,
                              "text": "A red bicycle."}):
            out = brain.generate_vision(
                "describe this picture", str(image),
                models_dir=self.models)
        self.assertTrue(out.get("ok"), out)
        self.assertIn("guide", out)

    def test_note_extraction_carries_guide(self):
        from tools import note_extract
        self._models_with(
            "Dolphin3.0-Llama3.2-3B-Q4_K_M.gguf")
        with mock.patch("tools.runner.generate_with_server",
                        side_effect=self._fake_runner):
            out = note_extract._run_extraction(
                "owner text", "system prompt", None,
                models_dir=self.models)
        self.assertTrue(out.get("ok"), out)
        self.assertIn("guide", out)
        # No injection on a constrained call: the prompt the
        # runner saw is exactly the text given.
        self.assertEqual(self.captured, ["owner text"])

    def test_parallel_brain_part_carries_guide(self):
        from tools import parallel_brains as pbmod
        route = {"model": "fake-1b", "tier": "phone",
                 "context": 4096, "output_reserve": 512}
        part = pbmod._run_one(
            route, {"prompt": "do a thing", "slot": "brain"},
            generate_fn=_fake_multimodel_generate)
        self.assertTrue(part.get("ok"), part)
        self.assertIn("guide", part)


if __name__ == "__main__":
    unittest.main()
