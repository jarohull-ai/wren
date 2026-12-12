"""Tests for Stage 4 S2: the ledger (tools/ledger.py +
the desk wiring in tools/desk.py).

The money books: income, expenses, payments received
against invoices, credit notes, and reversals — SQLite,
Decimal throughout, reversals never deletion, ledger-first
(a ledger failure refuses the receipt or credit note).
Everything here uses tmp dirs: no test writes into the
tree's self/.
"""

import json
import sys
from decimal import Decimal
from pathlib import Path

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


def _invoice(root, contact, amount="10.00", qty=2, due="2026-11-01"):
    ok, inv = desk.issue_invoice(
        contact["id"],
        [{"description": "Loaf delivery", "qty": qty,
          "unit_price": amount}],
        due_date=due, today="2026-10-01", root=root)
    assert ok, inv
    return inv


def test_income_and_expense_are_decimal_exact(tmp_path):
    root = _root(tmp_path)
    ok, e1 = ledger.add_income("10.10", "Cash sale", root=root)
    assert ok, e1
    ok, e2 = ledger.add_income("20.20", "Cash sale", root=root)
    assert ok, e2
    ok, e3 = ledger.add_expense("5.05", "Flour", root=root)
    assert ok, e3
    # 10.10 + 20.20 - 5.05 = 25.25, exactly — no float dust.
    assert ledger.balance(root=root) == Decimal("25.25")
    assert Decimal(e1["amount"]) == Decimal("10.10")
    # The amount is stored as text, never a float.
    assert isinstance(e1["amount"], str)


def test_bad_amounts_and_kinds_are_refused(tmp_path):
    root = _root(tmp_path)
    assert not ledger.add_income("0", "Nothing", root=root)[0]
    assert not ledger.add_income("-5", "Backwards", root=root)[0]
    assert not ledger.add_expense("-5", "Backwards", root=root)[0]
    assert not ledger.add_income("not a number", "Huh", root=root)[0]
    assert not ledger.add_income("5", "", root=root)[0]
    assert not ledger.add_entry("gift", "5", "A gift", root=root)[0]


def test_receipt_writes_the_ledger_first(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact)  # 2 x $10.00, 20% tax: total $24.00
    ok, receipt = desk.record_receipt(
        contact["id"], inv["number"], "24.00", method="cash",
        today="2026-10-05", root=root)
    assert ok, receipt
    entries = ledger.list_entries(root=root)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["kind"] == "payment"
    assert Decimal(entry["amount"]) == Decimal("24.00")
    assert entry["invoice_number"] == inv["number"]
    assert entry["source"] == "receipt %s" % receipt["number"]
    assert ledger.balance(root=root) == Decimal("24.00")
    # The invoice closed as paid on the evidence, as before.
    assert desk.get_invoice(inv["number"], root)["status"] == "paid"


def test_ledger_failure_refuses_the_receipt(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact)
    # Break the ledger: a directory where the database file
    # should be, so SQLite cannot open it.
    path = root / "ledger.db"
    path.mkdir(parents=True, exist_ok=True)
    ok, msg = desk.record_receipt(
        contact["id"], inv["number"], "24.00", method="cash",
        today="2026-10-05", root=root)
    assert not ok
    assert "ledger" in msg.lower()
    # No receipt was saved, and the invoice is still open —
    # the books are consistent, not half-written.
    assert desk._load_records("receipt", root) == []
    assert desk.get_invoice(inv["number"], root)["status"] == "issued"
    # And no receipt number was consumed: the next receipt
    # would still be RCP-0001.
    assert desk.next_number("receipt", root) == "RCP-0001"


def test_credit_note_writes_the_ledger_and_keeps_the_original(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact)  # total $24.00
    ok, note = desk.credit_note(inv["number"], root=root,
                                today="2026-10-06")
    assert ok, note
    entries = ledger.list_entries(root=root)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["kind"] == "credit_note"
    assert Decimal(entry["amount"]) == Decimal("-24.00")
    assert entry["source"] == "credit note %s" % note["number"]
    assert ledger.balance(root=root) == Decimal("-24.00")
    # The original stays, marked credited — never deleted.
    assert desk.get_invoice(inv["number"], root)["status"] == "credited"
    assert ledger.verify(root=root) == []


def test_reverse_keeps_the_original_and_cannot_double(tmp_path):
    root = _root(tmp_path)
    ok, e1 = ledger.add_income("50.00", "Cash sale", root=root)
    assert ok
    ok, rev = ledger.reverse_entry(e1["id"], "Counted twice.", root=root)
    assert ok, rev
    assert rev["kind"] == "reversal"
    assert Decimal(rev["amount"]) == Decimal("-50.00")
    assert rev["reverses"] == e1["id"]
    assert ledger.balance(root=root) == Decimal("0")
    # The original stays, marked reversed.
    original = ledger.get_entry(e1["id"], root=root)
    assert original["reversed_by"] == rev["id"]
    assert original["amount"] == "50.00"
    # A second reversal is refused, and so is reversing the
    # reversal itself, and reversing with no reason.
    assert not ledger.reverse_entry(e1["id"], "Again.", root=root)[0]
    assert not ledger.reverse_entry(rev["id"], "Undo it.", root=root)[0]
    assert not ledger.reverse_entry(9999, "No such entry.", root=root)[0]
    ok, e2 = ledger.add_income("10.00", "Sale", root=root)
    assert not ledger.reverse_entry(e2["id"], "", root=root)[0]


def test_no_delete_function_anywhere(tmp_path):
    source = (BASE / "tools" / "ledger.py").read_text()
    assert "def delete" not in source
    assert "DELETE FROM" not in source
    assert "DROP TABLE" not in source


def test_month_summary_is_decimal_exact_and_labels_tax(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact)  # total $24.00, issued 2026-10-01
    desk.record_receipt(contact["id"], inv["number"], "24.00",
                        method="cash", today="2026-10-05", root=root)
    ledger.add_income("100.00", "Cash sale", date="2026-10-10", root=root)
    ledger.add_expense("30.00", "Flour", date="2026-10-12", root=root)
    summary = ledger.month_summary(2026, 10, root=root)
    assert summary["ok"]
    assert Decimal(summary["income"]) == Decimal("100.00")
    assert Decimal(summary["payments"]) == Decimal("24.00")
    assert Decimal(summary["expenses"]) == Decimal("30.00")
    assert Decimal(summary["net"]) == Decimal("94.00")
    # Tax estimate at the stored 20% on money in (124.00):
    # 24.80 — labelled an estimate, with the rate shown.
    assert Decimal(summary["tax_rate"]) == Decimal("0.20")
    assert Decimal(summary["tax_estimate"]) == Decimal("24.80")
    assert "estimate" in summary["tax_note"].lower()
    # The issued invoice is paid now, so no open invoices.
    assert summary["open_invoices"] == 0
    text = ledger.format_month_summary(summary)
    assert "Net: 94.00" in text
    assert "Tax estimate (at 20%)" in text
    # An empty month is zeroes, not a crash.
    empty = ledger.month_summary(2026, 11, root=root)
    assert empty["ok"] and Decimal(empty["net"]) == Decimal("0")


def test_export_text_lists_every_entry_then_the_summary(tmp_path):
    root = _root(tmp_path)
    ledger.add_income("100.00", "Cash sale", date="2026-10-10", root=root)
    ledger.add_expense("30.00", "Flour", date="2026-10-12", root=root)
    text = ledger.export_text(2026, 10, root=root)
    assert "MONTH STATEMENT — 2026-10" in text
    assert "Cash sale" in text and "Flour" in text
    assert "100.00" in text and "30.00" in text
    assert "Net: 70.00" in text
    assert "Made: " in text


def test_verify_catches_a_receipt_with_no_ledger_entry(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact)
    # Plant a receipt record straight into the desk, the way
    # a half-written write would leave it — verify must catch it.
    desk._save_records("receipt", [{
        "number": "RCP-0001", "kind": "receipt",
        "contact_id": contact["id"], "for_invoice": inv["number"],
        "total": "24.00"}], root)
    problems = ledger.verify(root=root)
    assert any("RCP-0001" in p and "no ledger entry" in p
               for p in problems)
    # And a payment naming an invoice that is not on the desk.
    ledger.add_entry("payment", "5.00", "Payment", invoice_number="INV-9999",
                     source="receipt RCP-0002", root=root)
    problems = ledger.verify(root=root)
    assert any("INV-9999" in p for p in problems)
    # A clean book verifies clean.
    root2 = tmp_path / "desk2"
    root2.mkdir()
    desk.ensure_templates(root2)
    desk.set_tax_rate("0.20", root2)
    assert ledger.verify(root=root2) == []


def test_issued_invoice_is_not_ledger_income(tmp_path):
    # An invoice is money owed, not money in: issuing one
    # writes no ledger entry at all.
    root = _root(tmp_path)
    contact = _contact(root)
    _invoice(root, contact)
    assert ledger.list_entries(root=root) == []
    assert ledger.balance(root=root) == Decimal("0")
    summary = ledger.month_summary(2026, 10, root=root)
    assert summary["open_invoices"] == 1
    assert Decimal(summary["open_total"]) == Decimal("24.00")
