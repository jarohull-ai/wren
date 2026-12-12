"""Tests for hash-verified downloads (tools/slot_download.py).

Audit D6: the download streams to a temp file (never held whole
in RAM), the hash is checked inside the never-raises contract,
and a mismatched file is renamed to *.bad — never left at the
good name. All network use is faked; nothing here touches the
real internet. All file use is in temp dirs.
"""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import slot_download as dl  # noqa: E402


class _FakeResp:
    """A urlopen response serving fixed bytes in chunks."""

    def __init__(self, data, length=True, fail_after=None):
        self._data = data
        self._pos = 0
        self._fail_after = fail_after
        self.headers = ({"Content-Length": str(len(data))}
                        if length else {})

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        if (self._fail_after is not None
                and self._pos >= self._fail_after):
            raise ConnectionError("the connection dropped")
        if self._pos >= len(self._data):
            return b""
        end = len(self._data) if n is None or n < 0 else min(
            len(self._data), self._pos + n)
        chunk = self._data[self._pos:end]
        self._pos = end
        return chunk


def _fake_opener(data, **kw):
    def opener(url, timeout=None):
        return _FakeResp(data, **kw)

    return opener


class DownloadTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_download_streams_in_chunks_and_verifies(self):
        data = bytes(range(256)) * 10240  # 2.5 MB: several 1 MB reads
        digest = hashlib.sha256(data).hexdigest()
        result = dl.download("http://example.invalid/big.bin",
                             dest_dir=self.dir,
                             expected_sha256=digest,
                             urlopen=_fake_opener(data))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["bytes"], len(data))
        self.assertEqual(result["sha256"], digest)
        dest = self.dir / "big.bin"
        self.assertEqual(dest.read_bytes(), data)
        self.assertFalse((self.dir / "big.bin.part").exists())
        sidecar = json.loads(
            (self.dir / "big.bin.sha256.json").read_text())
        self.assertEqual(sidecar["sha256"], digest)
        self.assertEqual(sidecar["bytes"], len(data))

    def test_mismatch_is_renamed_to_bad_not_left_at_the_good_name(self):
        data = b"some bytes that are not the model"
        result = dl.download("http://example.invalid/model.bin",
                             dest_dir=self.dir,
                             expected_sha256="0" * 64,
                             urlopen=_fake_opener(data))
        self.assertFalse(result["ok"], result)
        self.assertFalse((self.dir / "model.bin").exists())
        bad = self.dir / "model.bin.bad"
        self.assertTrue(bad.exists())
        self.assertEqual(bad.read_bytes(), data)
        self.assertEqual(result["path"], str(bad))
        self.assertFalse((self.dir / "model.bin.part").exists())

    def test_read_failure_is_a_plain_error_and_leaves_nothing(self):
        data = b"x" * 100
        result = dl.download("http://example.invalid/drop.bin",
                             dest_dir=self.dir,
                             urlopen=_fake_opener(data, fail_after=10))
        self.assertFalse(result["ok"], result)
        self.assertIn("download failed", result["error"])
        self.assertFalse((self.dir / "drop.bin").exists())
        self.assertFalse((self.dir / "drop.bin.part").exists())

    def test_unknown_length_still_downloads(self):
        data = b"no length header here"
        result = dl.download("http://example.invalid/nolen.bin",
                             dest_dir=self.dir,
                             urlopen=_fake_opener(data, length=False))
        self.assertTrue(result["ok"], result)
        self.assertEqual((self.dir / "nolen.bin").read_bytes(), data)

    def test_disk_space_refusal_before_downloading(self):
        data = b"x" * 1024

        class _Disk:
            free = 1024  # 1 KB free: far less than the 1 MB download

        import shutil

        real = shutil.disk_usage
        shutil.disk_usage = lambda path: _Disk()
        try:
            result = dl.download("http://example.invalid/huge.bin",
                                 dest_dir=self.dir,
                                 urlopen=_fake_opener(data))
        finally:
            shutil.disk_usage = real
        self.assertFalse(result["ok"], result)
        self.assertIn("not that much free space", result["error"])
        self.assertFalse((self.dir / "huge.bin").exists())


if __name__ == "__main__":
    unittest.main()
