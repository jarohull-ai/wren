"""Tests for the model-hash manifest (Stage 4 Step 0).

Everything here uses tmp dirs with small fake model files —
no test hashes the real 22 GB models/ folder.
"""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import model_manifest as mm


def _fake_models(tmp):
    root = Path(tmp) / "models"
    root.mkdir()
    (root / "brain-a.gguf").write_bytes(b"fake model a" * 100)
    (root / "brain-b.gguf").write_bytes(b"fake model b" * 200)
    (root / "notes.txt").write_bytes(b"not a model, still listed")
    return root


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.models = _fake_models(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_writes_manifest_with_hashes(self):
        out = mm.build_manifest(self.models)
        self.assertTrue(out["ok"])
        path = self.models / "MANIFEST.json"
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text())
        names = [m["name"] for m in data["models"]]
        self.assertEqual(names, ["brain-a.gguf", "brain-b.gguf",
                                 "notes.txt"])
        a = [m for m in data["models"] if m["name"] == "brain-a.gguf"][0]
        self.assertEqual(a["md5"], hashlib.md5(
            b"fake model a" * 100).hexdigest())
        self.assertEqual(a["bytes"], len(b"fake model a" * 100))
        self.assertTrue(data["generated"])

    def test_check_passes_when_nothing_changed(self):
        mm.build_manifest(self.models)
        result = mm.check_manifest(self.models)
        self.assertTrue(result["ok"])
        self.assertEqual(result["checked"], 3)
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["changed"], [])
        self.assertEqual(result["extra"], [])

    def test_check_catches_a_changed_file(self):
        mm.build_manifest(self.models)
        (self.models / "brain-b.gguf").write_bytes(b"tampered")
        result = mm.check_manifest(self.models)
        self.assertFalse(result["ok"])
        self.assertEqual(result["changed"], ["brain-b.gguf"])
        self.assertIn("changed: brain-b.gguf", result["detail"])

    def test_check_catches_missing_and_extra(self):
        mm.build_manifest(self.models)
        (self.models / "brain-a.gguf").unlink()
        (self.models / "brain-c.gguf").write_bytes(b"new file")
        result = mm.check_manifest(self.models)
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing"], ["brain-a.gguf"])
        self.assertEqual(result["extra"], ["brain-c.gguf"])

    def test_check_without_a_manifest_says_so_plainly(self):
        result = mm.check_manifest(self.models)
        self.assertFalse(result["ok"])
        self.assertIn("no model manifest yet", result["detail"])

    def test_build_refuses_a_missing_folder(self):
        out = mm.build_manifest(Path(self.tmp.name) / "no-such-dir")
        self.assertFalse(out["ok"])
        self.assertIn("no models folder", out["error"])

    def test_verify_models_is_one_plain_sentence(self):
        mm.build_manifest(self.models)
        self.assertIn("all 3 model files match",
                      mm.verify_models(self.models))

    def test_hash_file_returns_none_for_unreadable(self):
        self.assertIsNone(mm.hash_file(self.models / "no-such.gguf"))


if __name__ == "__main__":
    unittest.main()
