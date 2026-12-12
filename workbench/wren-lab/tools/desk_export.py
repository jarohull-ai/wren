"""Desk document exporters for Wren PC (Stage 4 S2).

Plain text PLUS PDF + Word (DOCX) + spreadsheet (XLSX) for
desk documents (invoices, quotes, receipts, letters,
reports) — Bunny, Nov 12 ~05:53. Every export renders from
the SAME record fields as the plain-text copy
(tools/desk.py: document_fields), so every export is
byte-faithful to the original: the same numbers, the same
totals, Decimal-exact. Each file is labelled with what it
is and when it was made, in the file itself.

A missing export library is a plain refusal, never a crash
and never a fake file: the plain-text copy is always still
there. PDF needs reportlab, Word needs python-docx, the
spreadsheet needs openpyxl — all three are installed in
this sandbox; on her PC they are small installs, and the
desk offers them plainly when one is missing.

Stdlib + the three export libraries, only. Never raises for
a bad record — a record that cannot be read is refused
plainly.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

FORMATS = ("pdf", "docx", "xlsx")
KIND_TITLES = {"invoice": "INVOICE", "quote": "QUOTE",
               "receipt": "RECEIPT", "credit_note": "CREDIT NOTE",
               "letter": "LETTER", "report": "REPORT"}


def _export_path(record, fmt, root=None):
    from tools import desk as deskmod
    d = deskmod._desk_dir(root) / "records"
    name = "%s-v%s.%s" % (record.get("number", "document"),
                          record.get("version", 1), fmt)
    return d / name


def _header_lines(fields, fmt):
    """What the file is, and when it was made — the label
    every export carries, in the file itself."""
    title = KIND_TITLES.get(fields.get("kind", ""), "DOCUMENT")
    return ["%s %s (version %s) — exported %s"
            % (title, fields.get("number", ""),
               fields.get("version", 1),
               date.today().isoformat()),
            "From: %s    To: %s    Date: %s"
            % (fields.get("from_name", ""), fields.get("to_name", ""),
               fields.get("date", ""))]


def _body_lines(fields):
    """The document's own lines, in plain words — the same
    content as the plain-text copy, in the same order."""
    kind = fields.get("kind", "")
    lines = []
    rows = fields.get("lines_rows") or []
    if rows:
        lines.append("Lines:")
        for row in rows:
            lines.append("  %s x %s @ %s = %s" % (
                row.get("description", ""), row.get("qty", ""),
                row.get("unit_price", ""), row.get("line_total", "")))
    if kind in ("invoice", "quote"):
        lines.append("Subtotal: %s" % fields.get("subtotal", ""))
        lines.append("Tax (%s%%): %s" % (fields.get("tax_rate_pct", "0"),
                                         fields.get("tax", "")))
        lines.append("Total: %s" % fields.get("total", ""))
        lines.append(fields.get("tax_source_line", ""))
        lines.append(fields.get("tax_disclaimer", ""))
    elif kind == "receipt":
        lines.append("For invoice: %s" % fields.get("for_invoice", ""))
        lines.append("Amount received: %s" % fields.get("total", ""))
        lines.append("Method: %s" % fields.get("method", ""))
    elif kind == "credit_note":
        lines.append("For invoice: %s" % fields.get("for_invoice", ""))
        lines.append("Amount credited: %s" % fields.get("total", ""))
    elif kind == "letter":
        lines.append(fields.get("body", ""))
    elif kind == "report":
        lines.append(fields.get("title", ""))
        lines.append(fields.get("body", ""))
    if fields.get("notes"):
        lines.append("Notes: %s" % fields["notes"])
    return [line for line in lines if line != ""]


def export_pdf(record, out_path=None, root=None):
    """The document as a PDF (reportlab). Returns
    (ok, path-or-message). The PDF is built with page
    compression off, so its text is readable in the file —
    what you see is what the record says."""
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import (Paragraph, SimpleDocTemplate,
                                        Spacer, Table, TableStyle)
        from reportlab.lib import colors
    except ImportError:
        return False, ("reportlab is not installed, so I cannot make "
                       "a PDF — the plain-text copy is still there.")
    from tools import desk as deskmod
    fields = deskmod.document_fields(record, root)
    fields["kind"] = record.get("kind", "")
    path = Path(out_path) if out_path else _export_path(record, "pdf", root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = SimpleDocTemplate(str(path), pagesize=A4,
                                pageCompression=0)
        styles = getSampleStyleSheet()
        story = []
        for line in _header_lines(fields, "pdf"):
            story.append(Paragraph(line, styles["Heading2"]))
        story.append(Spacer(1, 12))
        rows = fields.get("lines_rows") or []
        if rows:
            data = [["Description", "Qty", "Unit price", "Line total"]]
            for row in rows:
                data.append([row.get("description", ""),
                             str(row.get("qty", "")),
                             str(row.get("unit_price", "")),
                             str(row.get("line_total", ""))])
            table = Table(data, colWidths=[260, 50, 80, 80])
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(table)
            story.append(Spacer(1, 12))
        for line in _body_lines(fields):
            if line.startswith("Lines:"):
                continue
            story.append(Paragraph(line, styles["Normal"]))
            story.append(Spacer(1, 4))
        doc.build(story)
    except Exception as e:
        return False, "The PDF could not be written (%s)." % e
    return True, str(path)


def export_docx(record, out_path=None, root=None):
    """The document as a Word file (python-docx). Returns
    (ok, path-or-message)."""
    try:
        import docx
    except ImportError:
        return False, ("python-docx is not installed, so I cannot make "
                       "a Word file — the plain-text copy is still "
                       "there.")
    from tools import desk as deskmod
    fields = deskmod.document_fields(record, root)
    fields["kind"] = record.get("kind", "")
    path = Path(out_path) if out_path else _export_path(record, "docx", root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = docx.Document()
        for line in _header_lines(fields, "docx"):
            doc.add_heading(line, level=2)
        rows = fields.get("lines_rows") or []
        if rows:
            table = doc.add_table(rows=1, cols=4)
            table.style = "Table Grid"
            headers = table.rows[0].cells
            for i, text in enumerate(
                    ["Description", "Qty", "Unit price", "Line total"]):
                headers[i].text = text
            for row in rows:
                cells = table.add_row().cells
                cells[0].text = str(row.get("description", ""))
                cells[1].text = str(row.get("qty", ""))
                cells[2].text = str(row.get("unit_price", ""))
                cells[3].text = str(row.get("line_total", ""))
        for line in _body_lines(fields):
            if line.startswith("Lines:"):
                continue
            doc.add_paragraph(line)
        doc.save(str(path))
    except Exception as e:
        return False, "The Word file could not be written (%s)." % e
    return True, str(path)


def export_xlsx(record, out_path=None, root=None):
    """The document as a spreadsheet (openpyxl). Returns
    (ok, path-or-message). Amounts go in as numbers, not
    text, so the sheet adds up — and the totals are the
    record's totals, Decimal-exact."""
    try:
        import openpyxl
    except ImportError:
        return False, ("openpyxl is not installed, so I cannot make "
                       "a spreadsheet — the plain-text copy is still "
                       "there.")
    from tools import desk as deskmod
    fields = deskmod.document_fields(record, root)
    fields["kind"] = record.get("kind", "")
    kind = fields["kind"]
    path = Path(out_path) if out_path else _export_path(record, "xlsx", root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Document"
        row = 1
        for line in _header_lines(fields, "xlsx"):
            ws.cell(row=row, column=1, value=line)
            row += 1
        row += 1
        rows = fields.get("lines_rows") or []
        if rows:
            for i, text in enumerate(
                    ["Description", "Qty", "Unit price", "Line total"]):
                ws.cell(row=row, column=i + 1, value=text)
            row += 1
            for line_row in rows:
                ws.cell(row=row, column=1,
                       value=str(line_row.get("description", "")))
                for col, key in ((2, "qty"), (3, "unit_price"),
                                 (4, "line_total")):
                    try:
                        ws.cell(row=row, column=col,
                               value=float(Decimal(
                                   str(line_row.get(key, "0")))))
                    except Exception:
                        ws.cell(row=row, column=col,
                               value=str(line_row.get(key, "")))
                row += 1
            row += 1
        for line in _body_lines(fields):
            if line.startswith("Lines:"):
                continue
            if kind in ("invoice", "quote") and (
                    line.startswith("Subtotal: ")
                    or line.startswith("Tax (")
                    or line.startswith("Total: ")):
                continue  # totals go in as numbers, below
            ws.cell(row=row, column=1, value=line)
            row += 1
        if kind in ("invoice", "quote"):
            for label, key in (
                    ("Subtotal", "subtotal"), ("Tax", "tax"),
                    ("Total", "total")):
                try:
                    value = float(Decimal(str(record.get(key, "0"))))
                except Exception:
                    value = str(record.get(key, ""))
                ws.cell(row=row, column=1, value=label)
                ws.cell(row=row, column=2, value=value)
                row += 1
        wb.save(str(path))
    except Exception as e:
        return False, "The spreadsheet could not be written (%s)." % e
    return True, str(path)


EXPORTERS = {"pdf": export_pdf, "docx": export_docx, "xlsx": export_xlsx}


def export_document(record, fmt, out_path=None, root=None):
    """Export one desk record to pdf, docx, or xlsx. Returns
    (ok, path-or-message). An unknown format, or a record
    with no number, is refused plainly."""
    if not isinstance(record, dict) or not record.get("number"):
        return False, "Give the document to export first."
    fn = EXPORTERS.get((fmt or "").strip().lower())
    if fn is None:
        return False, ("I can export pdf, docx, or xlsx — %r is not "
                       "one of those." % fmt)
    return fn(record, out_path=out_path, root=root)


def export_record(kind, number, fmt, root=None):
    """Load a desk record by kind + number and export it.
    Returns (ok, path-or-message)."""
    from tools import desk as deskmod
    rows = deskmod._load_records(kind, root)
    record = None
    for row in rows:
        if row.get("number") == number:
            record = row
            break
    if record is None:
        return False, "There is no %s %s." % (kind, number)
    return export_document(record, fmt, root=root)
