"""Tests for the starter-model downloader (tools/fetch_model.py).

Audit D5: a re-download over an invalid final file must land
(os.replace, not rename — a rename raises on Windows when the
destination exists). Audit D15: the status file is written
atomically, so a crash mid-write cannot corrupt it into reading
as "never started". All network use is faked; all file use is
in temp dirs.
"""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import fetch_model as fm  # noqa: E402


class _FakeResp:
    """A urlopen response serving fixed bytes."""

    status = 200

    def __init__(self, data):
        self._data = data
        self._pos = 0

    def read(self, n=-1):
        if self._pos >= len(self._data):
            return b""
        end = len(self._data) if n is None or n < 0 else min(
            len(self._data), self._pos + n)
        chunk = self._data[self._pos:end]
        self._pos = end
        return chunk


class DownloadModelTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_redownload_over_invalid_final_lands(self):
        good = b"a good model file, verified" * 100
        digest = hashlib.sha256(good).hexdigest()
        models = self.base / "models"
        models.mkdir(parents=True)
        (models / "model.gguf").write_bytes(b"corrupt old file")

        def opener(req, timeout=None):
            return _FakeResp(good)

        ok, message = fm.download_model(
            self.base, opener=opener, expected_bytes=len(good),
            expected_sha256=digest, url="http://example.invalid/m.gguf",
            name="model.gguf", label="Test model", background=False)
        self.assertTrue(ok, message)
        self.assertEqual((models / "model.gguf").read_bytes(), good)
        self.assertFalse((models / "model.gguf.part").exists())

    def test_status_round_trips_and_stays_valid_json(self):
        fm.write_status(self.base, "downloading", 10, 100,
                        "Downloading the test model.", file_name="m.gguf")
        st = fm.read_status(self.base)
        self.assertEqual(st["state"], "downloading")
        self.assertEqual(st["bytes"], 10)
        self.assertEqual(st["file"], "m.gguf")
        raw = (self.base / "models"
               / ".download-status.json").read_text(encoding="utf-8")
        self.assertEqual(json.loads(raw)["state"], "downloading")
        self.assertEqual(
            fm.status_words(self.base),
            "The starter model is still downloading in the "
            "background: 0 MB of 0 MB so far. Wren works now "
            "— it just cannot think out loud yet.")

    def test_corrupt_status_reads_as_never_started(self):
        models = self.base / "models"
        models.mkdir(parents=True)
        (models / ".download-status.json").write_text(
            "{half-written", encoding="utf-8")
        self.assertEqual(fm.read_status(self.base), {})
        self.assertEqual(fm.status_words(self.base),
                         "No starter-model download has run yet.")


if __name__ == "__main__":
    unittest.main()
