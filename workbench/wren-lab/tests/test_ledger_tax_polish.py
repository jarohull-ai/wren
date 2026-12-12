"""Tests for Stage 5 S3 tax polish (tools/ledger.py): the
Schedule C year summary, the four thin-record flags, and
receipt attachment on expense rows.

The definition of "thin" is Noor's call (Nov 12
talk-through): missing amount, missing date, missing
counterparty, missing receipt (expenses only). A thin
record is a nudge, not an error — the books still balance
with it in them.

Everything here uses tmp dirs: no test writes into the
tree's self/. Every example is invented.
"""

import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import desk, ledger


def _root(tmp_path):
    root = tmp_path / "desk"
    root.mkdir()
    desk.ensure_templates(root)
    ok, _ = desk.set_tax_rate("0.20", root)
    assert ok
    return root


def _contact(root, name="Acme Bakery"):
    ok, contact = desk.add_contact(name, kind="customer", root=root)
    assert ok, contact
    return contact


def test_year_summary_is_schedule_c_and_decimal_exact(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    ok, _ = ledger.add_income("100.00", "Cash sale",
                              contact_id=contact["id"],
                              date="2026-01-10", root=root)
    assert ok
    ok, _ = ledger.add_entry("payment", "50.00",
                             "Payment for invoice",
                             contact_id=contact["id"],
                             date="2026-02-05", root=root)
    assert ok
    ok, _ = ledger.add_expense("30.00", "Flour",
                               contact_id=contact["id"],
                               date="2026-03-02", root=root)
    assert ok
    summary = ledger.year_summary(2026, root=root)
    assert summary["ok"] is True
    assert summary["gross_receipts"] == "150.00"
    assert summary["income"] == "100.00"
    assert summary["payments"] == "50.00"
    assert summary["expenses"] == "30.00"
    assert summary["net_profit"] == "120.00"
    assert summary["tax_rate"] == "0.20"
    assert summary["tax_estimate"] == "30.00"
    assert "estimate" in summary["tax_note"].lower()
    months = {m["month"]: m for m in summary["months"]}
    assert months[1]["income"] == "100.00"
    assert months[2]["payments"] == "50.00"
    assert months[3]["expenses"] == "30.00"
    assert months[3]["net"] == "-30.00"
    assert months[4]["entries"] == 0
    text = ledger.format_year_summary(summary)
    assert "Line 1" in text and "150.00" in text
    assert "Line 28" in text and "30.00" in text
    assert "Line 31" in text and "120.00" in text


def test_year_summary_empty_year_is_zeroes(tmp_path):
    root = _root(tmp_path)
    summary = ledger.year_summary(2026, root=root)
    assert summary["ok"] is True
    assert summary["gross_receipts"] == "0"
    assert summary["net_profit"] == "0"
    assert summary["entries"] == 0
    assert ledger.year_summary("not-a-year", root=root)["ok"] is False


def test_list_entries_year_only(tmp_path):
    root = _root(tmp_path)
    ledger.add_income("10.00", "Sale 2025", date="2025-06-01",
                      root=root)
    ledger.add_income("20.00", "Sale 2026", date="2026-06-01",
                      root=root)
    rows = ledger.list_entries(year=2026, root=root)
    assert [r["description"] for r in rows] == ["Sale 2026"]
    assert ledger.list_entries(year="junk", root=root) == []


def test_thin_flags_name_what_is_missing(tmp_path):
    root = _root(tmp_path)
    # An expense with nobody named and no receipt: thin
    # twice over.
    ok, expense = ledger.add_expense("12.00", "Flour",
                                     date="2026-03-02", root=root)
    assert ok
    flags = ledger.thin_flags(expense)
    assert "missing counterparty" in flags
    assert "missing receipt" in flags
    assert "missing amount" not in flags
    assert "missing date" not in flags
    # An income row with a contact named: not thin.
    contact = _contact(root)
    ok, income = ledger.add_income("10.00", "Cash sale",
                                   contact_id=contact["id"],
                                   date="2026-03-03", root=root)
    assert ok
    assert ledger.thin_flags(income) == []
    # A corrupt row (a legacy import, say) flags all four.
    corrupt = {"id": 99, "date": "", "kind": "expense",
               "amount": "not-a-number", "contact_id": None,
               "invoice_number": None, "description": "??",
               "receipt": None}
    assert ledger.thin_flags(corrupt) == [
        "missing amount", "missing date", "missing counterparty",
        "missing receipt"]


def test_thin_records_lists_only_the_thin(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    ledger.add_expense("12.00", "Flour", date="2026-03-02",
                       root=root)
    ledger.add_income("10.00", "Cash sale",
                      contact_id=contact["id"], date="2026-03-03",
                      root=root)
    thin = ledger.thin_records(year=2026, root=root)
    assert len(thin) == 1
    assert thin[0]["description"] == "Flour"
    assert thin[0]["flags"] == ["missing counterparty",
                                "missing receipt"]
    assert ledger.thin_records(year=2025, root=root) == []


def test_attach_receipt_copies_and_records(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    ok, expense = ledger.add_expense("12.00", "Flour",
                                     contact_id=contact["id"],
                                     date="2026-03-02", root=root)
    assert ok
    paper = tmp_path / "flour-receipt.pdf"
    paper.write_bytes(b"%PDF-1.4 fake receipt")
    ok, entry = ledger.attach_receipt(expense["id"], paper,
                                      root=root)
    assert ok, entry
    assert entry["receipt"] == "receipts/%d.pdf" % expense["id"]
    stored = root / "receipts" / ("%d.pdf" % expense["id"])
    assert stored.read_bytes() == b"%PDF-1.4 fake receipt"
    assert paper.exists()  # the owner's file stays put
    # The row is no longer thin on receipts.
    assert "missing receipt" not in \
        ledger.thin_flags(ledger.get_entry(expense["id"],
                                           root=root))
    # A second receipt is refused — the first one stays.
    ok, message = ledger.attach_receipt(expense["id"], paper,
                                        root=root)
    assert ok is False
    assert "already has a receipt" in message


def test_attach_receipt_refuses_plainly(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    ok, income = ledger.add_income("10.00", "Cash sale",
                                   contact_id=contact["id"],
                                   date="2026-03-03", root=root)
    assert ok
    paper = tmp_path / "receipt.pdf"
    paper.write_bytes(b"x")
    ok, message = ledger.attach_receipt(income["id"], paper,
                                        root=root)
    assert ok is False
    assert "expense rows" in message
    ok, message = ledger.attach_receipt(999, paper, root=root)
    assert ok is False
    assert "no ledger entry" in message
    ok, expense = ledger.add_expense("12.00", "Flour",
                                     date="2026-03-02", root=root)
    assert ok
    ok, message = ledger.attach_receipt(
        expense["id"], tmp_path / "no-such-file.pdf", root=root)
    assert ok is False
    assert "no file" in message
