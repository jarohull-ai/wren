"""Tests for Ask my files (tools/document_library.py) — Stage 0
(folder + watcher + index) and Stage 1 (chunking, grounded
answers, citations, abstention, disagreement, no false memory).

Stdlib unittest only. Every example is invented — never real
personal data. Genderless language throughout.

What is proven here:
  Stage 0
  * a scan indexes .txt/.md files and search returns snippet,
    path, and date for each hit;
  * system folders are refused as library folders, hidden
    files are never indexed, and an unsupported format is
    recorded as not-indexed-with-a-reason (never a silent
    miss);
  * an empty / near-empty file is not indexed as blank;
  * a changed file re-indexes with its old chunks superseded
    (kept, never answering again), a deleted file's chunks
    are superseded too, and an unchanged rescan skips the
    file;
  Stage 1
  * chunking keeps a table whole and carries file + section
    (+ page, when the converter knows it) in the prefix;
  * answers quote the files with real citations, and the
    citation check in code passes for them and fails for a
    tampered quote;
  * an unanswerable question abstains instead of quoting a
    merely on-topic sentence, and a question with no match
    at all abstains;
  * two files disagreeing about the same amount are both
    reported, never averaged and never silently picked;
  * asking the library never writes a memory row (a passage
    is evidence, a memory is a belief — the two stores are
    never mixed by this module).

All file use is in temp dirs. The real library index, the
real memory store, and the real switches file are never
touched. The embedder here is a small deterministic fake
(word-hash vectors), so the vector leg is exercised without
a model file; the real MiniLM leg is proven by the golden
set run (runs/library-golden-*.md), not by these unit tests.
"""

import hashlib
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import document_library as lib  # noqa: E402


def _fake_embedder(dim=384):
    """A deterministic word-hash embedder: the cosine between
    two texts tracks their shared words. It is a test stand-in
    for MiniLM, not a model — it proves the wiring (vectors
    stored on the row, fused ranking, the cosine floor),
    never the model's quality."""

    def _vec(text):
        vec = [0.0] * dim
        for word in lib._tokens(text or ""):
            h = int(hashlib.sha256(word.encode()).hexdigest(), 16)
            vec[h % dim] += 1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]

    class _Fake:
        def __call__(self, text):
            return _vec(text)

        def embed_many(self, texts):
            return [_vec(t) for t in texts]

    return _Fake()


def _write(folder, name, text):
    path = Path(folder) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class LibraryTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.libdir = self.root / "docs"
        self.libdir.mkdir()
        self.db = self.root / "library.db"
        self.config_path = self.root / "library.json"
        self.config = {"folders": [str(self.libdir)],
                       "max_file_bytes": lib.MAX_FILE_BYTES}

    def tearDown(self):
        self.tmp.cleanup()

    def _scan(self):
        return lib.scan_library(
            db_path=self.db, config=self.config,
            folders=[str(self.libdir)])

    # -- Stage 0: folder + watcher + index -------------------------

    def test_scan_indexes_txt_and_md_with_snippet_path_date(self):
        _write(self.libdir, "lease.md",
               "# Lease\n\nThe landlord pays for roof repairs. "
               "The tenant pays for the garden.\n")
        _write(self.libdir, "notes.txt",
               "The drill warranty lasts two years from purchase.\n")
        report = self._scan()
        self.assertEqual(report["indexed"], 2)
        self.assertEqual(report["skipped"], [])
        found = lib.search(self.db, "who pays for roof repairs")
        self.assertTrue(found["hits"])
        hit = found["hits"][0]
        self.assertIn("roof repairs", hit["text"])
        self.assertTrue(hit["path"].endswith("lease.md"))
        self.assertTrue(hit["file_name"] == "lease.md")
        self.assertRegex(hit["file_date"], r"^\d{4}-\d{2}-\d{2}$")

    def test_system_folder_refused_as_library_folder(self):
        ok, reason = lib.safe_library_folder("/etc")
        self.assertFalse(ok)
        self.assertIn("system", reason.lower())
        ok, _reason = lib.safe_library_folder(str(Path.home()))
        self.assertFalse(ok)
        ok, _reason = lib.add_folder("/etc", path=self.config_path)
        self.assertFalse(ok)

    def test_system_roots_never_lists_a_bare_drive(self):
        # V40.1 (Nov 24, 2026): listing C:\ or D:\ as a system
        # root made EVERY path on that drive a "system path"
        # (is_system_path checks whether a root is in the
        # path's parents), so the library refused every folder
        # on C: or D: — including the default ~/Documents —
        # and was dead on Windows. The roots are only the env
        # dirs now; a bare drive root is already refused by
        # the len(p.parts) <= 1 check in is_system_path.
        # (The Windows branch is reached through the
        # injectable is_windows flag, not by mocking os.name
        # — pathlib dispatches on os.name and breaks.)
        env = {"SystemRoot": r"C:\Windows",
               "ProgramFiles": r"C:\Program Files",
               "ProgramFiles(x86)": r"C:\Program Files (x86)",
               "ProgramData": r"C:\ProgramData"}
        with mock.patch.dict(os.environ, env):
            roots = lib._system_roots(is_windows=True)
        self.assertTrue(roots)
        for root in roots:
            self.assertNotIn(str(root), ("C:\\", "D:\\"))
            self.assertFalse(str(root).endswith(":\\"))

    def test_hidden_files_never_indexed(self):
        _write(self.libdir, ".secret.md",
               "# Hidden\n\nThe landlord pays for roof repairs.\n")
        _write(self.libdir, "visible.md",
               "# Lease\n\nThe landlord pays for roof repairs.\n")
        self._scan()
        found = lib.search(self.db, "roof repairs")
        paths = [h["file_name"] for h in found["hits"]]
        self.assertNotIn(".secret.md", paths)
        self.assertIn("visible.md", paths)

    def test_unsupported_format_recorded_not_silent(self):
        _write(self.libdir, "photo.xyz",
               "x" * 500)
        _write(self.libdir, "lease.md",
               "# Lease\n\nThe landlord pays for roof repairs.\n")
        report = self._scan()
        self.assertEqual(report["indexed"], 1)
        self.assertEqual(len(report["skipped"]), 1)
        self.assertIn("unsupported format",
                      report["skipped"][0]["reason"])
        status = lib.library_status(db_path=self.db,
                                    config=self.config)
        self.assertEqual(status["not_indexed"], 1)
        self.assertEqual(status["indexed"], 1)

    def test_empty_file_not_indexed_as_blank(self):
        _write(self.libdir, "blank.md", "   \n")
        _write(self.libdir, "lease.md",
               "# Lease\n\nThe landlord pays for roof repairs.\n")
        report = self._scan()
        self.assertEqual(report["indexed"], 1)
        self.assertEqual(len(report["skipped"]), 1)
        self.assertIn("no text layer",
                      report["skipped"][0]["reason"])
        found = lib.search(self.db, "blank")
        self.assertEqual(found["hits"], [])

    def test_changed_file_supersedes_old_chunks(self):
        path = _write(self.libdir, "quote.md",
                      "# Quote\n\nAcme Ltd quoted $400 for timber.\n")
        self._scan()
        first = lib.ask(self.db, "what did Acme quote for timber",
                        config=self.config)
        self.assertFalse(first["abstained"])
        self.assertIn("$400", first["answer"])
        path.write_text("# Quote\n\nAcme Ltd quoted $450 for timber.\n",
                        encoding="utf-8")
        report = self._scan()
        self.assertEqual(report["updated"], 1)
        second = lib.ask(self.db, "what did Acme quote for timber",
                         config=self.config)
        self.assertFalse(second["abstained"])
        self.assertIn("$450", second["answer"])
        self.assertNotIn("$400", second["answer"])
        # The old chunk is kept (superseded), never answering.
        conn = lib.connect(self.db)
        try:
            rows = conn.execute(
                "SELECT status, COUNT(*) FROM chunks GROUP BY status"
                ).fetchall()
        finally:
            conn.close()
        by_status = dict(rows)
        self.assertGreater(by_status.get("superseded", 0), 0)
        self.assertGreater(by_status.get("live", 0), 0)

    def test_deleted_file_stops_answering(self):
        path = _write(self.libdir, "quote.md",
                      "# Quote\n\nAcme Ltd quoted $400 for timber.\n")
        self._scan()
        self.assertFalse(lib.ask(
            self.db, "what did Acme quote for timber",
            config=self.config)["abstained"])
        path.unlink()
        self._scan()
        after = lib.ask(self.db, "what did Acme quote for timber",
                        config=self.config)
        self.assertTrue(after["abstained"])

    def test_unchanged_rescan_skips(self):
        _write(self.libdir, "lease.md",
               "# Lease\n\nThe landlord pays for roof repairs.\n")
        first = self._scan()
        self.assertEqual(first["indexed"], 1)
        second = self._scan()
        self.assertEqual(second["indexed"], 0)
        self.assertEqual(second["updated"], 0)
        self.assertEqual(second["unchanged"], 1)

    # -- Stage 1: chunking ------------------------------------------

    def test_chunking_keeps_table_whole(self):
        rows = ["| Item | Price |"] + ["| --- | --- |"] + \
            ["| Widget %d | $%d |" % (i, i) for i in range(60)]
        table = "\n".join(rows)
        text = ("# Price list\n\n" + table +
                "\n\n# Notes\n\n" + ("Filler sentence. " * 400))
        chunks = lib.chunk_markdown(text, "prices.md")
        table_chunks = [c for c in chunks if "| Widget 0 |" in c["text"]]
        self.assertEqual(len(table_chunks), 1)
        self.assertIn("| Widget 59 |", table_chunks[0]["text"])

    def test_chunk_prefix_carries_file_and_section(self):
        text = ("# Lease\n\n## Repairs\n\nThe landlord pays for "
                "roof repairs.\n")
        chunks = lib.chunk_markdown(text, "lease.md")
        self.assertTrue(chunks)
        self.assertIn("lease.md", chunks[0]["prefix"])
        self.assertIn("Repairs", chunks[0]["prefix"])
        self.assertIn("Lease", chunks[0]["section"])

    def test_chunk_sizes_and_overlap(self):
        text = "# Notes\n\n" + ("Word " * 5000)
        chunks = lib.chunk_markdown(text, "notes.md")
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            # Target 400-512 tokens (~1600-2048 chars); a final
            # short chunk is allowed, and a table chunk may run
            # over — plain text chunks must not.
            self.assertLessEqual(len(chunk["text"]),
                                 lib.CHUNK_TARGET_CHARS + 400)
        # Overlap: the second chunk starts with the tail of the
        # first.
        self.assertTrue(
            chunks[1]["text"].startswith(
                chunks[0]["text"][-lib.CHUNK_OVERLAP_CHARS:].split(
                    " ", 1)[-1][:20])
            or chunks[0]["text"][-50:] in chunks[1]["text"][:300])

    # -- Stage 1: grounded answers, citations, abstention ----------

    def _seed_library(self):
        _write(self.libdir, "lease.md",
               "# Lease\n\n## Repairs\n\nThe landlord pays for roof "
               "repairs. The tenant pays for the garden.\n")
        _write(self.libdir, "warranty.md",
               "# Warranty\n\nThe drill warranty lasts two years "
               "from purchase. Keep the receipt.\n")
        _write(self.libdir, "quote.md",
               "# Quote\n\nAcme Ltd quoted $400 for timber in "
               "March. Delivery takes two weeks.\n")
        self._scan()

    def test_answer_quotes_files_with_real_citations(self):
        self._seed_library()
        result = lib.ask(self.db, "who pays for roof repairs",
                         config=self.config)
        self.assertFalse(result["abstained"])
        self.assertIn("landlord pays for roof repairs",
                      result["answer"])
        self.assertTrue(result["citations"])
        cite = result["citations"][0]
        self.assertEqual(cite["file"], "lease.md")
        self.assertIn("Repairs", cite["section"])
        self.assertRegex(cite["date"], r"^\d{4}-\d{2}-\d{2}$")
        kept, dropped = lib.verify_citations(result, db_path=self.db)
        self.assertEqual(len(dropped), 0)
        self.assertEqual(len(kept), len(result["claims"]))

    def test_citation_check_rejects_tampered_quote(self):
        self._seed_library()
        result = lib.ask(self.db, "who pays for roof repairs",
                         config=self.config)
        self.assertTrue(result["claims"])
        tampered = {"claims": [dict(result["claims"][0],
                                   quote="the moon is made of cheese")]}
        kept, dropped = lib.verify_citations(tampered, db_path=self.db)
        self.assertEqual(kept, [])
        self.assertEqual(len(dropped), 1)
        ghost = {"claims": [dict(result["claims"][0], chunk_id=99999)]}
        kept, dropped = lib.verify_citations(ghost, db_path=self.db)
        self.assertEqual(kept, [])
        self.assertEqual(len(dropped), 1)

    def test_abstains_on_unanswerable_with_no_match(self):
        self._seed_library()
        result = lib.ask(self.db, "what is the capital of France",
                         config=self.config)
        self.assertTrue(result["abstained"])
        self.assertIn("don't have that in your documents",
                      result["answer"])

    def test_money_branch_needs_dollars_for_pays(self):
        # "who pays" must not quote a sentence about hours
        # just because it contains a digit.
        self.assertLess(
            lib._sentence_score(
                "The roof needs felt, and assembly takes 3 hours.",
                {"pay", "roof", "repair"}),
            2)
        self.assertGreaterEqual(
            lib._sentence_score(
                "The landlord pays $500 for roof repairs.",
                {"pay", "roof", "repair"}),
            3)

    def test_abstention_names_indexed_folder(self):
        _write(self.libdir, "notes.md",
               "# Notes\n\nThe sky is blue.\n")
        self._scan()
        out = lib.ask(self.db, "what is the capital of France",
                      config=self.config)
        self.assertTrue(out["abstained"])
        self.assertIn(str(self.libdir), out["answer"])

    def test_abstains_when_passages_on_topic_but_no_answer(self):
        # "Supplier's phone number" shares the word "supplier"
        # with nothing here — use the quote file: the question
        # shares "Acme" with a passage that says nothing about
        # a phone number, so quoting it would be a wrong answer.
        self._seed_library()
        result = lib.ask(self.db, "what is Acme's phone number",
                         config=self.config)
        self.assertTrue(result["abstained"])
        self.assertIn("don't have that in your documents",
                      result["answer"])

    def test_disagreement_reported_not_averaged(self):
        _write(self.libdir, "quote-march.md",
               "# Quote\n\nAcme Ltd quoted $400 for timber in March.\n")
        _write(self.libdir, "quote-april.md",
               "# Quote\n\nAcme Ltd quoted $450 for timber in April.\n")
        self._scan()
        result = lib.ask(self.db, "what did Acme quote for timber",
                         config=self.config)
        self.assertFalse(result["abstained"])
        self.assertIsNotNone(result["disagreement"])
        self.assertEqual(result["disagreement"]["kind"], "amount")
        values = {v["value"] for v in
                  result["disagreement"]["values"]}
        self.assertEqual(values, {"$400", "$450"})
        self.assertIn("$400", result["answer"])
        self.assertIn("$450", result["answer"])
        # Never an averaged figure.
        self.assertNotIn("$425", result["answer"])

    def test_vector_leg_embeds_and_stores_on_row(self):
        self._seed_library()
        embedder = _fake_embedder()
        result = lib.search(self.db, "roof repairs",
                            embedder=embedder)
        self.assertEqual(result["method"], "smart")
        self.assertTrue(result["hits"])
        self.assertGreater(result["embedded_new"], 0)
        status = lib.library_status(db_path=self.db,
                                    config=self.config)
        self.assertGreater(status["embedded_chunks"], 0)
        # A second search reuses the stored vectors.
        again = lib.search(self.db, "roof repairs",
                           embedder=embedder)
        self.assertEqual(again["embedded_new"], 0)
        self.assertTrue(again["hits"])

    def test_ask_never_writes_a_memory_row(self):
        # The library module must not import the memory store
        # at all: a passage is evidence, a memory is a belief.
        # (Docstring mentions of the memory modules are fine —
        # the check is on imports, not on words.)
        import tools.document_library as mod

        source = Path(mod.__file__).read_text(encoding="utf-8")
        self.assertNotIn("from tools import forever_memory", source)
        self.assertNotIn("from tools import memory_sqlite", source)
        self.assertNotIn("import forever_memory", source)
        self.assertNotIn("import memory_sqlite", source)
        self.assertNotIn("memories.json", source)
        self.assertNotIn("memories.db", source)
        self._seed_library()
        before = sorted(p.name for p in self.root.iterdir())
        lib.ask(self.db, "who pays for roof repairs",
                config=self.config, embedder=_fake_embedder())
        after = sorted(p.name for p in self.root.iterdir())
        self.assertEqual(before, after)

    def test_sentences_keep_decimals_whole(self):
        sentences = lib._sentences(
            "The savings rate is 4.1 percent. The fence posts "
            "are 1.8 metres tall.")
        self.assertEqual(len(sentences), 2)
        self.assertIn("4.1 percent", sentences[0])
        self.assertIn("1.8 metres", sentences[1])

    def test_disagreement_needs_two_files(self):
        # One file quoting a per-litre price AND a total is
        # not two files disagreeing — it is one file with two
        # numbers in it.
        _write(self.libdir, "paint-order.txt",
               "Paint order: 5 litres of white paint.\n"
               "The paint costs $32 per litre, $160 in total.\n")
        self._scan()
        result = lib.ask(self.db, "how much does the paint cost",
                         config=self.config)
        self.assertIsNone(result["disagreement"])

    def test_mmr_keeps_both_versions_in_top_hits(self):
        # The MMR relevance term is normalised: the second
        # version of a quote must survive into the top hits
        # instead of being demoted for resembling the first.
        _write(self.libdir, "quote-march.md",
               "# Quote\n\nAcme Ltd quoted $400 for timber in March.\n")
        _write(self.libdir, "quote-april.md",
               "# Quote\n\nAcme Ltd quoted $450 for timber in April.\n")
        self._scan()
        found = lib.search(self.db, "what did Acme quote for timber",
                           top_k=5, embedder=_fake_embedder())
        files = [h["file_name"] for h in found["hits"]]
        self.assertIn("quote-march.md", files)
        self.assertIn("quote-april.md", files)

    def test_stem_keeps_house_and_houses_apart(self):
        # "house" and "houses" must not fold together, or a
        # question about the house matches a sentence about
        # hens in houses.
        self.assertEqual(lib._stem("house"), "house")
        self.assertNotEqual(lib._stem("houses"),
                            lib._stem("house"))
        self.assertEqual(lib._stem("shed"), "shed")
        self.assertEqual(lib._stem("quoted"), lib._stem("quote"))

    def test_switch_defaults_off_and_config_round_trip(self):
        self.assertFalse(lib.ask_my_files_enabled(
            switches_path=self.root / "no-such-switches.json"))
        lib.save_config(self.config, path=self.config_path)
        config = lib.load_config(path=self.config_path)
        self.assertIn(str(self.libdir), config["folders"])
        ok, _msg = lib.add_folder(str(self.root / "more"),
                                  path=self.config_path)
        self.assertTrue(ok)
        config = lib.load_config(path=self.config_path)
        self.assertIn(str(self.root / "more"), config["folders"])
        ok, _msg = lib.remove_folder(str(self.root / "more"),
                                     path=self.config_path)
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()


class TestPdfViaPypdfAutoInstall(unittest.TestCase):
    """V36 (Nov 18): a PDF question installs pypdf on first use
    and verifies it imports; a failed install falls back to the
    other readers (None, []) instead of crashing."""

    def test_install_failure_falls_back(self):
        import tools.venv_pip as vp

        orig = vp.ensure_packages
        vp.ensure_packages = lambda *a, **k: (
            False, "Could not install pypdf")
        try:
            self.assertEqual(lib._pdf_via_pypdf("x.pdf"), (None, []))
        finally:
            vp.ensure_packages = orig

    def test_install_success_uses_pypdf(self):
        import sys
        import types

        import tools.venv_pip as vp

        class _Page:
            def extract_text(self):
                return "hello pdf"

        class _Reader:
            def __init__(self, path):
                self.pages = [_Page(), _Page()]

        fake = types.ModuleType("pypdf")
        fake.PdfReader = _Reader
        orig = vp.ensure_packages
        vp.ensure_packages = lambda *a, **k: (
            True, "Installed pypdf — verified by import.")
        sys.modules["pypdf"] = fake
        try:
            text, spans = lib._pdf_via_pypdf("x.pdf")
        finally:
            vp.ensure_packages = orig
            sys.modules.pop("pypdf", None)
        self.assertIn("hello pdf", text)
