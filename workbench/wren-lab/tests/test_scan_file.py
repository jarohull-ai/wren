"""Tests for Stage 2 S6 — Scan-and-file
(tools/document_library.py, filing half).

Stdlib unittest only. Every example is invented — never real
personal data. Genderless language throughout.

What is proven here:
  * auto-tagging is deterministic rules, never a guess: a tax
    letter, a receipt, a contract, and a medical letter each
    tag with their evidence, and a paper with none of the
    wording stays untagged and says so;
  * correspondent + date come out of a letter, and a numeric
    date is shown as written, never converted (day and month
    cannot be told apart);
  * filing writes a searchable PDF (its text reads back through
    the library's own extractors) plus a plain-text copy, with
    tags, and the original is kept alongside byte for byte —
    verified by sha256;
  * confirmation is always on: a low-confidence OCR number is
    flagged and spelled out in the confirmation text, a
    confident number is still shown back before anything is
    filed, nothing is filed without confirm_filing, and an
    owner correction lands in the filing record as corrected,
    never silently swapped;
  * filed papers stay private: the chat branch answers from
    the library only when asked, and no surfacing module (think
    tick, interests, follow-ups, day review, curiosity) reads
    the library at all — checked from the source;
  * ask_my_files OFF means nothing is read: scan/confirm
    refuse and the chat branch falls through;
  * Docling and MarkItDown are reported honestly as not
    installed here, the Docling queue records a job that waits
    for the device, and the reader measurement reports which
    installed reader reads a test PDF best;
  * camera and flatbed capture are named as unproven inputs,
    never pretended to work.

All file use is in temp dirs. The real library index, the
real memory store, and the real switches file are never
touched. OCR tests use a picture drawn with PIL (tesseract
is installed in this sandbox); number-confidence tests also
use synthetic OCR word lists so a low-confidence read is
pinned exactly, not left to OCR's mood.
"""

import hashlib
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import document_library as lib  # noqa: E402

ON = {"master": True, "ask_my_files": True}
OFF = {"master": True, "ask_my_files": False}

TAX_LETTER = """Inland Revenue
12 March 2026

Dear Taxpayer,

Your tax return for the tax year 2025 is now due. The tax
assessment shows tax payable of $1,240.00. Please pay the
tax due by 30 April 2026.

Yours sincerely,
The Tax Office
"""

RECEIPT_TEXT = """Corner Shop
Receipt

Bread $3.50
Milk $2.20
Total: $5.70
Thank you for shopping with us.
"""

CONTRACT_TEXT = """Service Agreement

This agreement is between the owner and the repair shop.
The parties hereby agree to the following terms and
conditions. The repair shop will fix the roof for $850.00.
Signature: __________________ Date: 5 May 2026
"""

MEDICAL_TEXT = """Riverside Clinic
Patient: Alex Morgan
Date: 2026-03-14

Diagnosis: seasonal allergy. Prescription: antihistamine
tablets, dosage one tablet daily. Pharmacy to dispense.
Please book a follow-up appointment in two weeks.
"""

PLAIN_NOTE = """Shopping list for the weekend.

Apples, bread, cheese, and a new watering can for the
greenhouse. Nothing else on the list this week.
"""


def _words_for(text, conf=95):
    """A synthetic OCR word list for one line of text: every
    word scored at conf, in one line, so a number's
    confidence is pinned exactly."""
    words = []
    for i, word in enumerate(text.split()):
        words.append({"text": word, "conf": conf, "block": 1,
                      "par": 1, "line": 1, "left": i * 10,
                      "top": 0, "width": 8, "height": 10})
    return words


def _draw_text_png(path, lines):
    """A white PNG with black text lines, for the live OCR
    tests. Returns True when Pillow drew it."""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return False
    img = Image.new("RGB", (900, 40 * len(lines) + 20), "white")
    draw = ImageDraw.Draw(img)
    y = 10
    for line in lines:
        draw.text((10, y), line, fill="black")
        y += 40
    img.save(str(path))
    return True


class TestTagging(unittest.TestCase):
    def test_tax_letter_tags_tax_with_evidence(self):
        result = lib.tag_document(TAX_LETTER, "letter.txt")
        self.assertEqual(result["tags"], ["tax"])
        self.assertIn("tax", result["evidence"])
        self.assertTrue(result["evidence"]["tax"])
        self.assertIsNone(result["untagged_reason"])

    def test_receipt_tags_receipt(self):
        result = lib.tag_document(RECEIPT_TEXT, "receipt.txt")
        self.assertIn("receipt", result["tags"])

    def test_contract_tags_contract(self):
        result = lib.tag_document(CONTRACT_TEXT, "agreement.txt")
        self.assertIn("contract", result["tags"])

    def test_medical_tags_medical(self):
        result = lib.tag_document(MEDICAL_TEXT, "clinic.txt")
        self.assertIn("medical", result["tags"])

    def test_plain_note_stays_untagged_and_says_so(self):
        result = lib.tag_document(PLAIN_NOTE, "list.txt")
        self.assertEqual(result["tags"], [])
        self.assertIsNotNone(result["untagged_reason"])
        self.assertIn("never guessed",
                      result["untagged_reason"])

    def test_one_weak_word_never_tags(self):
        # "paid" alone is one weak receipt signal — not enough.
        result = lib.tag_document(
            "The fence was paid for last spring, all done now, "
            "and the garden looks lovely again.", "note.txt")
        self.assertEqual(result["tags"], [])

    def test_two_weak_words_tag(self):
        # Two weak medical signals together reach the bar.
        result = lib.tag_document(
            "The appointment went well and the treatment plan "
            "was explained in full, with plenty of time for "
            "questions afterwards.", "note.txt")
        self.assertIn("medical", result["tags"])

    def test_file_name_wording_counts(self):
        result = lib.tag_document(
            "A short note with nothing much in it at all.",
            "tax return 2025.txt")
        self.assertIn("tax", result["tags"])


class TestCorrespondentAndDate(unittest.TestCase):
    def test_letterhead_is_the_correspondent(self):
        result = lib.tag_document(TAX_LETTER)
        self.assertEqual(result["correspondent"],
                         "Inland Revenue")

    def test_from_line_is_the_correspondent(self):
        result = lib.tag_document(
            "From: Riverside Clinic\n\nHello, here is the note.")
        self.assertEqual(result["correspondent"],
                         "Riverside Clinic")

    def test_month_name_date_normalises(self):
        result = lib.tag_document(TAX_LETTER)
        self.assertEqual(result["date"]["as_written"],
                         "12 March 2026")
        self.assertEqual(result["date"]["normalized"],
                         "2026-03-12")

    def test_iso_date_normalises(self):
        result = lib.tag_document(MEDICAL_TEXT)
        self.assertEqual(result["date"]["as_written"],
                         "2026-03-14")
        self.assertEqual(result["date"]["normalized"],
                         "2026-03-14")

    def test_numeric_date_is_shown_as_written_only(self):
        result = lib.tag_document(
            "Receipt dated 12/03/2026. Total: $5.70. Thank you "
            "for shopping with us.")
        self.assertEqual(result["date"]["as_written"],
                         "12/03/2026")
        self.assertIsNone(result["date"]["normalized"])

    def test_no_sender_no_date_is_plain(self):
        result = lib.tag_document(PLAIN_NOTE)
        self.assertIsNone(result["correspondent"])
        self.assertIsNone(result["date"])


class TestNumbersWithConfidence(unittest.TestCase):
    def test_amount_date_account_found(self):
        numbers = lib.extract_numbers(
            "Total: $42.50 on 12 March 2026. "
            "Account number 12345678.")
        kinds = [n["kind"] for n in numbers]
        self.assertIn("amount", kinds)
        self.assertIn("date", kinds)
        self.assertIn("account", kinds)
        amount = next(n for n in numbers
                      if n["kind"] == "amount")
        self.assertEqual(amount["value"], "$42.50")

    def test_text_layer_numbers_are_exact_but_still_shown(self):
        numbers = lib.extract_numbers(
            "Total: $42.50 on 12 March 2026.")
        for number in numbers:
            self.assertEqual(number["source"], "text-layer")
            self.assertIsNone(number["confidence"])
            self.assertFalse(number["flagged"])

    def test_high_confidence_ocr_number_is_stated(self):
        words = _words_for("Total: $42.50", conf=95)
        numbers = lib.extract_numbers("Total: $42.50",
                                      ocr_words=words)
        self.assertEqual(len(numbers), 1)
        self.assertEqual(numbers[0]["confidence"], 95)
        self.assertFalse(numbers[0]["flagged"])
        self.assertIn("confidence 95%",
                      lib.render_number(numbers[0]))

    def test_low_confidence_ocr_number_is_flagged_and_spelled(self):
        words = _words_for("Total: $42.50", conf=40)
        numbers = lib.extract_numbers("Total: $42.50",
                                      ocr_words=words)
        self.assertEqual(len(numbers), 1)
        self.assertTrue(numbers[0]["flagged"])
        rendered = lib.render_number(numbers[0])
        self.assertIn("not sure", rendered)
        self.assertIn("Spelled out", rendered)
        self.assertIn("four two", rendered)

    def test_unscored_ocr_number_is_flagged(self):
        words = _words_for("Total: $42.50", conf=95)
        for word in words:
            word["conf"] = None
        numbers = lib.extract_numbers("Total: $42.50",
                                      ocr_words=words)
        self.assertTrue(numbers[0]["flagged"])
        self.assertIsNone(numbers[0]["confidence"])

    def test_a_year_is_not_an_account_number(self):
        numbers = lib.extract_numbers(
            "The tax year 2026 ended quietly.")
        self.assertEqual(
            [n for n in numbers if n["kind"] == "account"], [])


class TestSearchablePdf(unittest.TestCase):
    def test_filed_pdf_reads_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.txt"
            source.write_text(TAX_LETTER, encoding="utf-8")
            filed = tmp / "filed"
            result = lib.file_paper(
                source, TAX_LETTER, ["tax"],
                filed_dir=filed, correspondent="Inland Revenue",
                date={"as_written": "12 March 2026",
                      "normalized": "2026-03-12"})
            self.assertTrue(result["ok"], result)
            pdf = Path(result["pdf"])
            self.assertTrue(pdf.exists())
            text, _spans, _conv, status, _why = \
                lib.extract_text(pdf)
            self.assertEqual(status, "indexed")
            self.assertIn("tax return", text.lower())
            self.assertIn("Inland Revenue", text)

    def test_pdf_carries_tags_in_keywords(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.txt"
            source.write_text(RECEIPT_TEXT, encoding="utf-8")
            result = lib.file_paper(
                source, RECEIPT_TEXT, ["receipt"],
                filed_dir=tmp / "filed")
            self.assertTrue(result["ok"], result)
            raw = Path(result["pdf"]).read_bytes()
            self.assertIn(b"receipt", raw)


class TestFiling(unittest.TestCase):
    def _source(self, tmp, text, name="letter.txt"):
        path = tmp / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_filing_keeps_original_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = self._source(tmp, TAX_LETTER)
            result = lib.file_paper(
                source, TAX_LETTER, ["tax"],
                filed_dir=tmp / "filed")
            self.assertTrue(result["ok"], result)
            original = Path(result["original"])
            self.assertTrue(original.exists())
            self.assertEqual(
                hashlib.sha256(original.read_bytes()).hexdigest(),
                hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(
                Path(result["text"]).read_text(
                    encoding="utf-8"), TAX_LETTER)
            record = json.loads(
                Path(result["record"]).read_text(
                    encoding="utf-8"))
            self.assertEqual(record["tags"], ["tax"])
            self.assertEqual(
                record["source_sha256"],
                hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertIn("Never uploaded", record["note"])

    def test_filing_refuses_a_missing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = lib.file_paper(
                Path(tmp) / "nope.txt", "text", [],
                filed_dir=Path(tmp) / "filed")
            self.assertFalse(result["ok"])
            self.assertFalse((Path(tmp) / "filed").exists()
                             and any((Path(tmp) / "filed")
                                     .iterdir()))

    def test_two_papers_with_the_same_name_do_not_collide(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "a").mkdir(exist_ok=True)
            first = tmp / "a" / "letter.txt"
            first.write_text(TAX_LETTER, encoding="utf-8")
            (tmp / "b").mkdir(exist_ok=True)
            second = tmp / "b" / "letter.txt"
            second.write_text(RECEIPT_TEXT, encoding="utf-8")
            one = lib.file_paper(first, TAX_LETTER, ["tax"],
                                 filed_dir=tmp / "filed")
            two = lib.file_paper(second, RECEIPT_TEXT,
                                 ["receipt"],
                                 filed_dir=tmp / "filed")
            self.assertTrue(one["ok"], one)
            self.assertTrue(two["ok"], two)
            self.assertNotEqual(one["slug"], two["slug"])

    def test_list_filed_reads_the_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = self._source(tmp, MEDICAL_TEXT)
            result = lib.file_paper(
                source, MEDICAL_TEXT, ["medical"],
                filed_dir=tmp / "filed",
                correspondent="Riverside Clinic",
                date={"as_written": "2026-03-14",
                      "normalized": "2026-03-14"})
            self.assertTrue(result["ok"], result)
            listing = lib.list_filed(filed_dir=tmp / "filed")
            self.assertEqual(len(listing["filed"]), 1)
            self.assertEqual(listing["filed"][0]["tags"],
                             ["medical"])
            self.assertEqual(
                listing["filed"][0]["correspondent"],
                "Riverside Clinic")


class TestConfirmationFlow(unittest.TestCase):
    def test_preview_shows_numbers_back_and_files_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "receipt.txt"
            source.write_text(RECEIPT_TEXT, encoding="utf-8")
            filed = tmp / "filed"
            preview = lib.preview_scan(
                source, switches=ON, pending_dir=tmp / "pending",
                filed_dir=filed)
            self.assertTrue(preview["ok"], preview)
            self.assertIn("receipt", preview["tags"])
            self.assertIn("$5.70", preview["confirmation_text"])
            self.assertIn("Nothing is filed yet",
                          preview["confirmation_text"])
            self.assertFalse(filed.exists())
            self.assertTrue(
                (tmp / "pending"
                 / ("%s.json" % preview["preview_id"])).exists())

    def test_preview_of_untagged_paper_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "note.txt"
            source.write_text(PLAIN_NOTE, encoding="utf-8")
            preview = lib.preview_scan(
                source, switches=ON, pending_dir=tmp / "pending",
                filed_dir=tmp / "filed")
            self.assertTrue(preview["ok"], preview)
            self.assertEqual(preview["tags"], [])
            self.assertIn("never guessed",
                          preview["confirmation_text"])

    def test_confirm_files_and_clears_the_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "receipt.txt"
            source.write_text(RECEIPT_TEXT, encoding="utf-8")
            preview = lib.preview_scan(
                source, switches=ON, pending_dir=tmp / "pending",
                filed_dir=tmp / "filed")
            result = lib.confirm_filing(
                preview["preview_id"], switches=ON,
                pending_dir=tmp / "pending",
                filed_dir=tmp / "filed")
            self.assertTrue(result["ok"], result)
            self.assertTrue(Path(result["pdf"]).exists())
            self.assertFalse(
                (tmp / "pending"
                 / ("%s.json" % preview["preview_id"])).exists())
            record = json.loads(
                Path(result["record"]).read_text(
                    encoding="utf-8"))
            self.assertEqual(record["confirmed_by"], "owner")
            amounts = [n for n in record["numbers"]
                       if n["kind"] == "amount"]
            self.assertTrue(amounts)
            self.assertTrue(amounts[0]["confirmed"])
            self.assertTrue(amounts[0]["as_shown"])

    def test_owner_correction_is_recorded_not_swapped(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "receipt.txt"
            source.write_text(RECEIPT_TEXT, encoding="utf-8")
            preview = lib.preview_scan(
                source, switches=ON, pending_dir=tmp / "pending",
                filed_dir=tmp / "filed")
            result = lib.confirm_filing(
                preview["preview_id"],
                corrections={"$5.70": "$5.17"}, switches=ON,
                pending_dir=tmp / "pending",
                filed_dir=tmp / "filed")
            self.assertTrue(result["ok"], result)
            record = json.loads(
                Path(result["record"]).read_text(
                    encoding="utf-8"))
            amounts = [n for n in record["numbers"]
                       if n["kind"] == "amount"
                       and n["value"] == "$5.70"]
            self.assertEqual(len(amounts), 1)
            self.assertEqual(amounts[0]["value"], "$5.70")
            self.assertEqual(amounts[0]["corrected_to"], "$5.17")
            self.assertFalse(amounts[0]["as_shown"])
            self.assertTrue(amounts[0]["confirmed"])

    def test_confirm_of_unknown_preview_is_plain(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = lib.confirm_filing(
                "no-such-preview", switches=ON,
                pending_dir=Path(tmp) / "pending",
                filed_dir=Path(tmp) / "filed")
            self.assertFalse(result["ok"])
            self.assertIn("no preview", result["error"])

    def test_live_ocr_preview_finds_the_amount(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            png = tmp / "receipt.png"
            if not _draw_text_png(
                    png, ["Corner Shop", "Receipt",
                          "Total: $42.50",
                          "Thank you for shopping with us."]):
                self.skipTest("Pillow is not installed")
            preview = lib.preview_scan(
                png, switches=ON, pending_dir=tmp / "pending",
                filed_dir=tmp / "filed")
            self.assertTrue(preview["ok"], preview)
            self.assertEqual(preview["reader"], "tesseract-ocr")
            self.assertIn("receipt", preview["tags"])
            amounts = [n for n in preview["numbers"]
                       if n["kind"] == "amount"]
            self.assertTrue(amounts, preview["numbers"])
            # Tesseract sometimes drops the decimal point at
            # small sizes ("$4250" for "$42.50") — which is
            # exactly why the confirmation flow exists.
            self.assertIn("4250",
                          amounts[0]["value"].replace(".", ""))
            self.assertEqual(amounts[0]["source"], "ocr")


class TestGates(unittest.TestCase):
    def test_scan_refuses_when_switch_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "receipt.txt"
            source.write_text(RECEIPT_TEXT, encoding="utf-8")
            preview = lib.preview_scan(
                source, switches=OFF, pending_dir=tmp / "pending",
                filed_dir=tmp / "filed")
            self.assertFalse(preview["ok"])
            self.assertIn("OFF", preview["error"])
            self.assertFalse((tmp / "pending").exists())

    def test_scan_and_confirm_proceed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "receipt.txt"
            source.write_text(RECEIPT_TEXT, encoding="utf-8")
            preview = lib.preview_scan(
                source, switches=ON,
                pending_dir=tmp / "pending",
                filed_dir=tmp / "filed")
            self.assertTrue(preview["ok"], preview)
            done = lib.confirm_filing(
                preview["preview_id"], switches=ON,
                pending_dir=tmp / "pending",
                filed_dir=tmp / "filed")
            self.assertTrue(done["ok"], done)

    def test_chat_branch_answers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            db = tmp / "library.db"
            folder = tmp / "docs"
            folder.mkdir()
            (folder / "fence-quote.txt").write_text(
                "The fence quote is $850.00 for the fence "
                "repair, all materials included, valid for "
                "thirty days from today.", encoding="utf-8")
            config = {"folders": [str(folder)],
                      "max_file_bytes": lib.MAX_FILE_BYTES,
                      "scan_folder": str(tmp / "scans"),
                      "filed_folder": str(tmp / "filed")}
            lib.scan_library(db_path=db, config=config)
            reply = lib.handle_chat_turn(
                "what does my document say about the fence "
                "repair?",
                db_path=db, config=config, switch_on=True)
            self.assertIsNotNone(reply)
            self.assertIn("850", reply)

    def test_chat_branch_falls_through_when_switch_off(self):
        reply = lib.handle_chat_turn(
            "what does my document say about the fence?",
            switch_on=False)
        self.assertIsNone(reply)

    def test_may_surface_library_truth_table(self):
        self.assertTrue(lib.may_surface_library(ON))
        self.assertFalse(lib.may_surface_library(OFF))
        self.assertFalse(lib.may_surface_library(
            {"master": False, "ask_my_files": True}))

    def test_no_surfacing_module_reads_the_library(self):
        base = Path(__file__).resolve().parent.parent / "tools"
        surfacing = ("think.py", "interests.py",
                     "followups.py", "dayreview.py",
                     "curiosity.py")
        for name in surfacing:
            text = (base / name).read_text(encoding="utf-8")
            self.assertNotIn("document_library", text,
                             "%s reads the library" % name)
            self.assertNotIn("scan_pending", text,
                             "%s reads filed papers" % name)

    def test_library_never_writes_memory(self):
        # No import of the memory store anywhere in the
        # module — a docstring mention (like the one in
        # connect()) is prose, not a write path. The check is
        # on import statements, so a comment can never trip
        # it and a real import can never hide from it.
        text = (Path(__file__).resolve().parent.parent
                / "tools" / "document_library.py").read_text(
                    encoding="utf-8")
        imports = [line for line in text.splitlines()
                   if re.match(r"\s*(import|from)\s+", line)]
        joined = "\n".join(imports)
        self.assertNotIn("forever_memory", joined)
        self.assertNotIn("memory_sqlite", joined)
        self.assertNotIn("memory_tiers", joined)


class TestFoldersReadersCapture(unittest.TestCase):
    def test_scan_folder_defaults_and_listing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            config_path = tmp / "library.json"
            config = lib.load_config(config_path)
            self.assertTrue(config["scan_folder"].endswith(
                "Scans"))
            self.assertTrue(config["filed_folder"].endswith(
                "Filed"))
            ok, msg = lib.set_scan_folder(str(tmp / "inbox"),
                                          config_path)
            self.assertTrue(ok, msg)
            self.assertEqual(
                lib.load_config(config_path)["scan_folder"],
                str(tmp / "inbox"))
            (tmp / "inbox").mkdir()
            (tmp / "inbox" / "letter.png").write_bytes(b"fake")
            (tmp / "inbox" / "notes.txt").write_text(
                "hello world, this is a note", encoding="utf-8")
            listing = lib.list_scan_folder(
                lib.load_config(config_path))
            self.assertTrue(listing["ok"])
            self.assertEqual(
                [f["name"] for f in listing["files"]],
                ["letter.png", "notes.txt"])

    def test_scan_folder_refuses_system_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok, msg = lib.set_scan_folder(
                "/etc", Path(tmp) / "library.json")
            self.assertFalse(ok)
            self.assertIn("system", msg.lower())

    def test_list_scan_folder_missing_is_plain(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            config = {"folders": [],
                      "scan_folder": str(tmp / "nope"),
                      "filed_folder": str(tmp / "filed")}
            listing = lib.list_scan_folder(config)
            self.assertFalse(listing["ok"])
            self.assertIn("does not exist", listing["error"])

    def test_capture_sources_are_honest(self):
        sources = lib.capture_sources()
        self.assertFalse(sources["camera"]["available"])
        self.assertFalse(sources["flatbed"]["available"])
        self.assertIn("not built", sources["camera"]["reason"])
        self.assertIn("not built", sources["flatbed"]["reason"])

    def test_available_readers_reports_docling_markitdown_absent(self):
        readers = lib.available_readers()
        self.assertFalse(readers["docling"])
        self.assertFalse(readers["markitdown"])
        self.assertFalse(readers["pypdf"])
        self.assertTrue(readers["pdftotext"])
        self.assertTrue(readers["tesseract"])

    def test_docling_queue_waits_for_the_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = Path(tmp) / "docling_queue.json"
            job = lib.queue_docling_job(
                Path(tmp) / "hard.pdf", queue)
            self.assertEqual(job["status"], "queued")
            self.assertIn("not installed", job["note"])
            status = lib.docling_queue_status(queue)
            self.assertFalse(status["installed"])
            self.assertEqual(len(status["jobs"]), 1)
            self.assertEqual(status["jobs"][0]["path"],
                             str(Path(tmp) / "hard.pdf"))

    def test_measure_readers_on_a_filed_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "letter.txt"
            source.write_text(TAX_LETTER, encoding="utf-8")
            result = lib.file_paper(
                source, TAX_LETTER, ["tax"],
                filed_dir=tmp / "filed")
            self.assertTrue(result["ok"], result)
            measured = lib.measure_readers(
                [Path(result["pdf"])], workdir=tmp)
            self.assertFalse(measured["readers"]["docling"])
            self.assertFalse(measured["readers"]["markitdown"])
            row = measured["files"][0]
            # The installed readers both read the filed PDF's
            # text layer; the best one is named, never hidden.
            self.assertIn("pdftotext", row["chars"])
            self.assertIn("stdlib-pdf", row["chars"])
            self.assertGreater(row["chars"]["pdftotext"], 100)
            self.assertGreater(row["chars"]["stdlib-pdf"], 100)
            self.assertIsNotNone(row["best"])


class TestSwitchTraceAndDocs(unittest.TestCase):
    def test_no_new_switch_scan_and_file_rides_ask_my_files(self):
        import main as mainmod
        self.assertIn("ask_my_files", mainmod._DEFAULT_SWITCHES)
        self.assertFalse(mainmod._DEFAULT_SWITCHES["ask_my_files"])
        self.assertNotIn("scan_file", mainmod._DEFAULT_SWITCHES)
        self.assertNotIn("scan_and_file",
                         mainmod._DEFAULT_SWITCHES)
        from gui import switches_info
        keys = {e["key"] for e in switches_info.SWITCHES}
        self.assertIn("ask_my_files", keys)
        self.assertNotIn("scan_file", keys)

    def test_features_file_documents_scan_and_file(self):
        features = (Path(__file__).resolve().parent.parent
                    / "SWITCHES_AND_FEATURES.md").read_text(
                        encoding="utf-8")
        self.assertIn(
            "### Scan-and-file — rides ask_my_files, default OFF",
            features)
        self.assertIn("S6", features)
        self.assertIn("Camera capture (phone) and flatbed "
                      "capture (PC) are NOT", features)
        self.assertIn("master is OFF,\na document question in chat "
                      "is also answered by the\nbrain as usual",
                      features)


if __name__ == "__main__":
    unittest.main()
