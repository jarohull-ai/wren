"""Tests for skill learning records (tools/skill_learning.py).

Audit D20: a corrupt or wrong-shape requests file is quarantined
(never wiped by the next save), and a save that cannot land —
disk full, unwritable — is said plainly instead of confirmed.
The install itself is faked; nothing here installs anything.
All file use is in temp dirs.
"""

import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import skill_learning as skillmod  # noqa: E402


class SkillRequestsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "skill_requests.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self, confirmed=False):
        req, err = skillmod.request_skill(
            "convert pdf to text", "pdftotext", "apt", "free",
            path=self.path)
        self.assertEqual(err, "", err)
        if confirmed:
            req, err = skillmod.confirm_skill(
                req["id"], True, path=self.path)
            self.assertEqual(err, "", err)
        return req

    def test_corrupt_file_is_quarantined_not_wiped(self):
        self._seed()
        self.path.write_text("{not json", encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            reqs = skillmod.list_skill_requests(path=self.path)
        self.assertEqual(reqs, [])
        # The unreadable file was kept aside, not deleted: the
        # corrupt bytes are preserved as-is for inspection, and
        # the requests path itself is clear.
        kept = list(Path(self.tmp.name).glob(
            "skill_requests.json.corrupt-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), "{not json")
        self.assertFalse(self.path.exists())
        self.assertIn("could not read", out.getvalue())
        # And a later save starts fresh without touching the kept copy.
        req, err = skillmod.request_skill(
            "convert pdf to text", "pdftotext", "apt", "free",
            path=self.path)
        self.assertEqual(err, "", err)
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), "{not json")

    def test_wrong_shape_file_is_quarantined(self):
        self.path.write_text('["not", "a", "dict"]', encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            reqs = skillmod.list_skill_requests(path=self.path)
        self.assertEqual(reqs, [])
        kept = list(Path(self.tmp.name).glob(
            "skill_requests.json.corrupt-*"))
        self.assertEqual(len(kept), 1)
        self.assertIn("could not read", out.getvalue())

    def test_request_save_failure_is_plain(self):
        # The parent is a plain file, so the save cannot land.
        blocker = Path(self.tmp.name) / "blocker"
        blocker.write_text("x", encoding="utf-8")
        bad = blocker / "skill_requests.json"
        req, err = skillmod.request_skill(
            "convert pdf to text", "pdftotext", "apt", "free",
            path=bad)
        self.assertIsNone(req)
        self.assertIn("could not record", err)
        self.assertFalse(bad.exists())

    def test_confirm_save_failure_is_plain(self):
        req = self._seed()
        with mock.patch.object(skillmod, "_save", return_value=False):
            _req, err = skillmod.confirm_skill(
                req["id"], True, path=self.path)
        self.assertIn("could not save your yes", err)
        # The yes did not land: the stored request is still unconfirmed.
        stored = skillmod.skill_request_by_id(req["id"], path=self.path)
        self.assertFalse(stored["confirmed"])

    def test_install_success_save_failure_still_says_installed(self):
        # The install DID happen; only the record failed. The
        # owner must hear both halves, not a bare success.
        req = self._seed(confirmed=True)
        run = lambda cmd: types.SimpleNamespace(returncode=0, stderr="")
        with mock.patch.object(skillmod, "_save", return_value=False):
            ok, msg = skillmod.learn_skill(
                req["id"], path=self.path, run_fn=run)
        self.assertTrue(ok)
        self.assertIn("is installed now", msg)
        self.assertIn("could not record", msg)

    def test_install_success_round_trip(self):
        req = self._seed(confirmed=True)
        run = lambda cmd: types.SimpleNamespace(returncode=0, stderr="")
        ok, msg = skillmod.learn_skill(
            req["id"], path=self.path, run_fn=run)
        self.assertTrue(ok)
        self.assertEqual(msg, "pdftotext is installed now.")
        stored = skillmod.skill_request_by_id(req["id"], path=self.path)
        self.assertTrue(stored["installed"])
