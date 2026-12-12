"""Tests for tools/gpt4all_backend.py reuse (V19).

No real GPT4All model is loaded: a pre-loaded handle is a fake
record in _ACTIVE_HANDLES, and generate_on_handle is faked.
These tests prove generate() does NOT release a model that was
already loaded (startup load) — the first generation after a
restart must not unload the brain it just loaded. A live
GPT4All load on her T430 is device-gated.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import gpt4all_backend  # noqa: E402


class Gpt4AllReuseTestCase(unittest.TestCase):
    def setUp(self):
        self._saved = dict(gpt4all_backend._ACTIVE_HANDLES)
        gpt4all_backend._ACTIVE_HANDLES.clear()

    def tearDown(self):
        gpt4all_backend._ACTIVE_HANDLES.clear()
        gpt4all_backend._ACTIVE_HANDLES.update(self._saved)

    def test_generate_keeps_a_pre_loaded_model(self):
        handle = {"model": object(), "path": "/tmp/x.gguf",
                  "strategy": None}
        gpt4all_backend._ACTIVE_HANDLES["/tmp/x.gguf"] = handle
        canned = {"ok": True, "text": "hello", "truncated": False}
        with mock.patch.object(gpt4all_backend, "generate_on_handle",
                               return_value=canned) as gen:
            result = gpt4all_backend.generate(
                "/tmp/x.gguf", "hi", 4096, 256)
        self.assertTrue(result["ok"])
        gen.assert_called_once()
        self.assertIn("/tmp/x.gguf", gpt4all_backend._ACTIVE_HANDLES)
        self.assertIs(gpt4all_backend._ACTIVE_HANDLES["/tmp/x.gguf"],
                      handle)

    def test_generate_without_a_pre_loaded_model_fails_plainly(self):
        # No GPT4All model is loaded and /tmp/x.gguf is not a
        # model: load() refuses plainly, and nothing is left held.
        result = gpt4all_backend.generate(
            "/tmp/x.gguf", "hi", 4096, 256)
        self.assertFalse(result["ok"])
        self.assertIn("GPT4All", result["error"])
        self.assertEqual(gpt4all_backend._ACTIVE_HANDLES, {})

    def test_load_returns_an_already_loaded_model_as_is(self):
        handle = {"model": object(), "path": "/tmp/x.gguf",
                  "strategy": None}
        gpt4all_backend._ACTIVE_HANDLES["/tmp/x.gguf"] = handle
        loaded = gpt4all_backend.load("/tmp/x.gguf")
        self.assertTrue(loaded["ok"])
        self.assertIs(loaded["handle"], handle)

    def test_active_models_lists_held_models(self):
        gpt4all_backend._ACTIVE_HANDLES["/tmp/x.gguf"] = {
            "model": object(), "path": "/tmp/x.gguf"}
        self.assertEqual(gpt4all_backend.active_models(),
                         [{"model": "/tmp/x.gguf",
                           "backend": "gpt4all"}])


if __name__ == "__main__":
    unittest.main()
