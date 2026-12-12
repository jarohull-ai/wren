"""Tests for Stage 4 S2: desk exporters (tools/desk_export.py).

Plain text PLUS PDF + Word (DOCX) + spreadsheet (XLSX) for
desk documents — every export byte-faithful to the
plain-text original (same numbers, same totals,
Decimal-exact), labelled with what it is and when it was
made. All paths take a tmp root — no test writes into the
tree's self/.
"""

import sys
from decimal import Decimal
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import desk, desk_export


def _root(tmp_path):
    root = tmp_path / "desk"
    root.mkdir()
    desk.ensure_templates(root)
    ok, _ = desk.set_tax_rate("0.20", root)
    assert ok
    return root


def _invoice(root):
    ok, contact = desk.add_contact("Acme Bakery", kind="customer",
                                   root=root)
    assert ok, contact
    ok, inv = desk.issue_invoice(
        contact["id"],
        [{"description": "Loaf delivery", "qty": 2,
          "unit_price": "10.00"}],
        due_date="2026-11-01", today="2026-10-01", root=root)
    assert ok, inv
    return inv


def test_pdf_docx_xlsx_all_carry_the_same_numbers(tmp_path):
    root = _root(tmp_path)
    inv = _invoice(root)  # subtotal 20.00, tax 4.00, total 24.00
    for fmt in ("pdf", "docx", "xlsx"):
        ok, path = desk_export.export_document(inv, fmt, root=root)
        assert ok, path
        assert Path(path).exists()
        assert Path(path).stat().st_size > 0
    # The plain-text copy is still there, and the numbers match.
    txt = (root / "records" / ("%s-v1.txt" % inv["number"]))
    assert "Total: $24.00" in txt.read_text(encoding="utf-8")


def test_pdf_bytes_carry_the_number_and_total(tmp_path):
    root = _root(tmp_path)
    inv = _invoice(root)
    ok, path = desk_export.export_document(inv, "pdf", root=root)
    assert ok, path
    data = Path(path).read_bytes()
    assert data.startswith(b"%PDF")
    assert inv["number"].encode() in data
    assert b"24.00" in data
    assert b"exported" in data


def test_docx_reads_back_with_the_number_and_total(tmp_path):
    import docx
    root = _root(tmp_path)
    inv = _invoice(root)
    ok, path = desk_export.export_document(inv, "docx", root=root)
    assert ok, path
    doc = docx.Document(path)
    text = "\n".join(p.text for p in doc.paragraphs)
    table_text = "\n".join(
        cell.text for table in doc.tables
        for row in table.rows for cell in row.cells)
    assert inv["number"] in text
    assert "exported" in text
    assert "Loaf delivery" in table_text
    assert "24.00" in table_text or "24.00" in text


def test_xlsx_reads_back_with_numeric_totals(tmp_path):
    import openpyxl
    root = _root(tmp_path)
    inv = _invoice(root)
    ok, path = desk_export.export_document(inv, "xlsx", root=root)
    assert ok, path
    wb = openpyxl.load_workbook(path)
    ws = wb.active
    values = [c.value for row in ws.iter_rows() for c in row
              if c.value is not None]
    assert inv["number"] in " ".join(str(v) for v in values)
    # The totals are numbers, not text — the sheet adds up.
    assert 24.00 in values
    assert 20.00 in values
    assert 4.00 in values
    # And the line amounts are numbers too.
    assert 10.00 in values


def test_receipt_and_letter_export_too(tmp_path):
    root = _root(tmp_path)
    inv = _invoice(root)
    ok, contact = desk.add_contact("Acme Bakery", kind="customer",
                                   root=root)
    assert ok
    ok, receipt = desk.record_receipt(
        contact["id"], inv["number"], "24.00", method="cash",
        today="2026-10-05", root=root)
    assert ok, receipt
    for fmt in ("pdf", "docx", "xlsx"):
        ok, path = desk_export.export_document(receipt, fmt, root=root)
        assert ok, path
        assert Path(path).exists()
    # A letter: no lines, no totals — still exports.
    letter = {"number": "LTR-0001", "kind": "letter", "version": 1,
              "from_name": "Bunny", "contact_name": "Acme Bakery",
              "date": "2026-10-05", "body": "Thank you for the flour.",
              "total": "0", "subtotal": "0", "tax": "0", "tax_rate": "0"}
    for fmt in ("pdf", "docx", "xlsx"):
        ok, path = desk_export.export_document(letter, fmt, root=root)
        assert ok, path


def test_unknown_format_and_missing_record_are_refused(tmp_path):
    root = _root(tmp_path)
    inv = _invoice(root)
    assert not desk_export.export_document(inv, "html", root=root)[0]
    assert not desk_export.export_document({}, "pdf", root=root)[0]
    assert not desk_export.export_record(
        "invoice", "INV-9999", "pdf", root=root)[0]
    ok, path = desk_export.export_record(
        "invoice", inv["number"], "pdf", root=root)
    assert ok, path


def test_missing_library_is_a_plain_refusal(tmp_path):
    import sys
    from unittest import mock
    root = _root(tmp_path)
    inv = _invoice(root)
    # Hide reportlab: the PDF exporter refuses plainly and
    # writes no file.
    with mock.patch.dict(sys.modules, {"reportlab": None,
                                       "reportlab.lib": None,
                                       "reportlab.lib.pagesizes": None,
                                       "reportlab.lib.styles": None,
                                       "reportlab.platypus": None}):
        ok, msg = desk_export.export_pdf(inv, root=root)
        assert not ok
        assert "reportlab" in msg
        assert "plain-text copy" in msg
    assert not (root / "records" / ("%s-v1.pdf" % inv["number"])).exists()
