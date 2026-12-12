"""Tests for tools/learn.py (Phase 8).

Stdlib unittest only. Invented examples only (Alex Rivera, Jordan
Lee, Sam Okafor) — never real personal data. Genderless language
throughout.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import learn  # noqa: E402

DAY1 = "2026-11-07"

SAY_SO_PHYSICS = {"by": "owner", "date": DAY1, "tool": "starter-physics"}


class LearnTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.spath = Path(self.tmp.name) / "skills.json"
        self.mpath = Path(self.tmp.name) / "memories.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _load(self):
        return json.loads(self.spath.read_text())["skills"]

    def _load_memories(self):
        return json.loads(self.mpath.read_text())["rows"]

    def _learn(self, topic, say_so=None):
        return learn.learn(topic, say_so=say_so, today=DAY1,
                           skills_path=self.spath, memories_path=self.mpath)

    # find_tool: free catalog only ------------------------------------

    def test_find_tool_matches_topic_keywords(self):
        self.assertEqual(learn.find_tool("quantum chemistry")["tool"], "PySCF")
        self.assertEqual(learn.find_tool("parametric cad design")["tool"], "FreeCAD")
        self.assertEqual(learn.find_tool("pcb schematic layout")["tool"], "KiCad")
        self.assertEqual(learn.find_tool("port scan lab")["tool"], "nmap")
        self.assertEqual(learn.find_tool("molar mass")["tool"], "starter-chemistry")
        self.assertEqual(learn.find_tool("projectile motion")["tool"], "starter-physics")

    def test_find_tool_unknown_topic_returns_none(self):
        self.assertIsNone(learn.find_tool("underwater basket weaving"))
        self.assertIsNone(learn.find_tool(""))

    def test_find_tool_matches_words_not_substrings(self):
        # 2026-11-08: "eda" hiding inside "predators" proposed
        # KiCad for chicken wire. A keyword only matches as its
        # own word (or phrase) now.
        self.assertIsNone(learn.find_tool(
            "hardware cloth versus chicken wire for keeping out "
            "predators"))
        # Standalone "eda" still matches, and multi-word
        # keywords still match as phrases.
        self.assertEqual(learn.find_tool("eda tools for pcb layout")["tool"],
                         "KiCad")
        self.assertEqual(learn.find_tool("quantum chemistry")["tool"],
                         "PySCF")

    def test_catalog_has_no_paid_or_cloud_tool(self):
        paid_words = ("vasp", "gaussian", "fusion 360", "solidworks",
                      "autocad", "professional", "nessus", "openeye",
                      "subscription")
        for entry in learn.CATALOG:
            blob = json.dumps(entry).lower()
            for word in paid_words:
                self.assertNotIn(word, blob,
                                 "%s mentions %r" % (entry["tool"], word))
            # No cloud service that takes private data: no entry may
            # describe a cloud service (a "no cloud" note is fine).
            self.assertNotIn("cloud service", blob)
            self.assertNotIn("cloud upload", blob)
            self.assertIn("license", entry)
            self.assertTrue(entry["license"])

    def test_excluded_tools_are_refused_plainly(self):
        for topic, tool in [("use VASP for this", "VASP"),
                            ("Fusion 360 model", "Fusion 360"),
                            ("Gaussian calculation", "Gaussian"),
                            ("SolidWorks part", "SolidWorks")]:
            reason = learn.refusal_reason(topic)
            self.assertIsNotNone(reason, topic)
            self.assertIn("not", reason.lower())
        self.assertIsNone(learn.refusal_reason("quantum chemistry"))

    # propose(): proposes, never installs or learns -------------------

    def test_propose_records_proposed_not_learned(self):
        out = learn.propose("quantum chemistry", today=DAY1,
                            skills_path=self.spath)
        self.assertTrue(out["ok"])
        self.assertEqual(out["tool"], "PySCF")
        self.assertIn("what", out)
        self.assertIn("why", out)
        self.assertIn("license", out)
        self.assertIn("install_needs", out)
        rows = self._load()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "proposed")
        self.assertIsNone(rows[0]["say_so"])
        self.assertEqual(rows[0]["steps"], [])
        self.assertEqual(rows[0]["tool"], "PySCF")

    def test_propose_twice_same_topic_keeps_one_row(self):
        learn.propose("quantum chemistry", today=DAY1, skills_path=self.spath)
        learn.propose("quantum chemistry", today=DAY1, skills_path=self.spath)
        self.assertEqual(len(self._load()), 1)

    def test_propose_unknown_topic_says_so_plainly(self):
        out = learn.propose("underwater basket weaving", today=DAY1,
                            skills_path=self.spath)
        self.assertFalse(out["ok"])
        self.assertIsNone(out["tool"])
        self.assertIn("do not know", out["message"])
        self.assertFalse(self.spath.exists())

    def test_propose_paid_tool_refuses(self):
        out = learn.propose("VASP calculation", today=DAY1,
                            skills_path=self.spath)
        self.assertFalse(out["ok"])
        self.assertIn("licensed", out["message"])
        self.assertFalse(self.spath.exists())

    # learn() without say-so: proposes only ---------------------------

    def test_learn_without_say_so_proposes_but_does_not_learn(self):
        out = self._learn("quantum chemistry")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "proposed")
        self.assertEqual(out["tool"], "PySCF")
        self.assertIn("need your say-so", out["message"])
        rows = self._load()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "proposed")
        self.assertIsNone(rows[0]["say_so"])
        # Nothing was installed, nothing recorded as learned, no memory.
        self.assertFalse(self.mpath.exists())

    def test_learn_without_say_so_unknown_topic(self):
        out = self._learn("underwater basket weaving")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "failed")
        self.assertIsNone(out["tool"])
        self.assertFalse(self.spath.exists())

    # learn() with say-so: success path -------------------------------

    def test_learn_with_say_so_records_skill_and_procedural_row(self):
        out = self._learn("projectile motion", say_so=SAY_SO_PHYSICS)
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"], "learned")
        self.assertEqual(out["tool"], "starter-physics")
        self.assertTrue(out["steps"])
        rows = self._load()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["status"], "learned")
        self.assertEqual(row["confidence"], 70)
        self.assertEqual(row["say_so"],
                         {"by": "owner", "date": DAY1, "tool": "starter-physics"})
        self.assertTrue(row["steps"])
        self.assertEqual(row["tool"], "starter-physics")
        self.assertIn("TOOLS.md", row["provenance"])
        # Procedural memory row, confidence 70, source learn:<topic>.
        memories = self._load_memories()
        self.assertEqual(len(memories), 1)
        mrow = memories[0]
        self.assertEqual(mrow["kind"], "procedural")
        self.assertEqual(mrow["confidence"], 70)
        self.assertEqual(mrow["source"], "learn:projectile motion")
        self.assertEqual(mrow["topic"], "projectile motion")
        self.assertEqual(mrow["status"], "live")
        self.assertEqual(mrow["tier"], "warm")
        self.assertEqual(mrow["id"], out["memory_row_id"])
        self.assertIn("starter-physics", mrow["text"])

    def test_learn_with_say_so_wrong_tool_does_not_learn(self):
        out = self._learn("projectile motion",
                          say_so={"by": "owner", "date": DAY1, "tool": "RDKit"})
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "proposed")
        self.assertIn("exact tool", out["message"])
        self.assertFalse(self.mpath.exists())
        rows = self._load() if self.spath.exists() else []
        self.assertTrue(all(r["status"] != "learned" for r in rows))

    def test_learn_say_so_must_come_from_owner(self):
        out = self._learn(
            "projectile motion",
            say_so={"by": "someone else", "date": DAY1,
                    "tool": "starter-physics"})
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "proposed")
        self.assertFalse(self.spath.exists() and
                         any(r["status"] == "learned" for r in self._load()))

    # learn() failure: honest, records reason -------------------------

    def test_failed_learn_records_reason_plainly(self):
        # RDKit is not installed here — the honest failure path.
        out = self._learn("cheminformatics",
                          say_so={"by": "owner", "date": DAY1, "tool": "RDKit"})
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["tool"], "RDKit")
        self.assertIn("not installed", out["message"])
        rows = self._load()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "failed")
        self.assertEqual(rows[0]["tool"], "RDKit")
        # A failed learn is never claimed as learned, and no memory row.
        self.assertFalse(self.mpath.exists())

    def test_failed_learn_never_claims_knowledge(self):
        out = self._learn("cheminformatics",
                          say_so={"by": "owner", "date": DAY1, "tool": "RDKit"})
        blob = json.dumps(out).lower() + json.dumps(self._load()).lower()
        self.assertNotIn('"learned"', blob)

    def test_learn_unknown_tool_with_say_so_fails_plainly(self):
        out = self._learn("underwater basket weaving",
                          say_so={"by": "owner", "date": DAY1,
                                  "tool": "BasketWeaver"})
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "failed")
        self.assertIn("do not know", out["message"])

    # Say-so record shape ----------------------------------------------

    def test_say_so_record_shape(self):
        self._learn("projectile motion", say_so=SAY_SO_PHYSICS)
        say_so = self._load()[0]["say_so"]
        self.assertEqual(set(say_so.keys()), {"by", "date", "tool"})
        self.assertEqual(say_so["by"], "owner")
        self.assertEqual(say_so["date"], DAY1)
        self.assertEqual(say_so["tool"], "starter-physics")

    def test_skill_row_shape(self):
        self._learn("projectile motion", say_so=SAY_SO_PHYSICS)
        row = self._load()[0]
        self.assertEqual(set(row.keys()),
                         {"id", "topic", "tool", "steps", "confidence",
                          "provenance", "say_so", "status", "created"})
        self.assertEqual(row["id"], 1)
        self.assertEqual(row["created"], DAY1)


if __name__ == "__main__":
    unittest.main()
