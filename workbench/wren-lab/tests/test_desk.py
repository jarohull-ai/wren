"""Tests for Stage 3 S3-1 business depth (tools/desk.py +
the briefing's desk lines).

Everything here uses tmp dirs: no test writes into the
tree's self/ — the desk root is always passed in as a tmp
path. The ledger arrived in Stage 4 S2 (tools/ledger.py,
tested in tests/test_ledger.py); no send path exists
anywhere in the desk module.
"""

import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import briefing as briefmod
from tools import desk


def _root(tmp_path):
    root = tmp_path / "desk"
    root.mkdir()
    desk.ensure_templates(root)
    ok, _ = desk.set_tax_rate("0.20", root)
    assert ok
    return root


def _contact(root, name="Acme Bakery", kind="customer"):
    ok, contact = desk.add_contact(name, kind=kind, root=root)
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


# --- Templates + numbering: the 100-invoice test ---------------------------

def test_hundred_invoices_every_total_right_unique_no_gaps(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    numbers = []
    for _ in range(100):
        inv = _invoice(root, contact)
        numbers.append(inv["number"])
        # 2 x $10.00 = $20.00 subtotal, 20% tax = $4.00, total $24.00.
        assert Decimal(inv["subtotal"]) == Decimal("20.00")
        assert Decimal(inv["tax"]) == Decimal("4.00")
        assert Decimal(inv["total"]) == Decimal("24.00")
        assert inv["status"] == "issued"
        text = desk.render_invoice(inv, root)
        assert "INV-" in text and "$24.00" in text
        assert "check with your accountant" in text
    assert len(set(numbers)) == 100
    assert numbers == ["INV-%04d" % n for n in range(1, 101)]


def test_tax_rate_lives_in_a_file_not_the_model(tmp_path):
    root = _root(tmp_path)
    assert desk.get_tax_rate(root) == Decimal("0.20")
    ok, _ = desk.set_tax_rate("0.10", root)
    assert ok
    contact = _contact(root)
    inv = _invoice(root, contact)
    assert Decimal(inv["tax"]) == Decimal("2.00")
    assert Decimal(inv["total"]) == Decimal("22.00")


def test_quote_and_receipt_number_separately(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    ok, quote = desk.issue_quote(
        contact["id"], [{"description": "Cake", "qty": 1,
                         "unit_price": "50.00"}],
        today="2026-10-01", root=root)
    assert ok and quote["number"] == "QUO-0001"
    assert "estimate" in desk.render_template(
        "quote", {"number": quote["number"], "version": 1,
                  "from_name": "Bunny", "to_name": contact["name"],
                  "date": "2026-10-01", "due_date": "2026-11-01",
                  "lines": "x", "subtotal": "$50.00",
                  "tax_rate_pct": "20", "tax": "$10.00",
                  "total": "$60.00",
                  "tax_disclaimer": desk.TAX_DISCLAIMER,
                  "notes": ""}, root).lower()


# --- Corrected / sent invoices ---------------------------------------------

def test_corrected_invoice_keeps_original_and_versions(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact)
    ok, fixed = desk.correct_invoice(
        inv["number"],
        [{"description": "Loaf delivery", "qty": 3,
          "unit_price": "10.00"}], root=root, today="2026-10-02")
    assert ok, fixed
    assert fixed["number"] == inv["number"]
    assert fixed["version"] == 2
    assert Decimal(fixed["total"]) == Decimal("36.00")
    rows = desk.list_invoices(root)
    originals = [r for r in rows if r["version"] == 1]
    assert len(originals) == 1
    assert originals[0]["status"] == "superseded"
    assert Decimal(originals[0]["total"]) == Decimal("24.00")


def test_sent_invoice_cannot_be_deleted_or_overwritten(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact)
    ok, msg = desk.delete_invoice(inv["number"], root)
    assert not ok
    assert "never be deleted" in msg
    assert desk.get_invoice(inv["number"], root) is not None
    # A credit note keeps the original too, as 'credited'.
    ok, note = desk.credit_note(inv["number"], root=root)
    assert ok
    assert Decimal(note["total"]) == Decimal("-24.00")
    assert desk.get_invoice(inv["number"], root)["status"] == "credited"


def test_receipt_pays_invoice_and_who_owes_whom(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact)
    assert desk.who_owes_whom(root)[0]["owed"] == "24.00"
    ok, receipt = desk.record_receipt(
        contact["id"], inv["number"], "24.00", method="cash",
        root=root)
    assert ok and receipt["number"] == "RCP-0001"
    assert desk.get_invoice(inv["number"], root)["status"] == "paid"
    assert desk.who_owes_whom(root)[0]["owed"] == "0.00"
    assert desk.who_owes_whom(root)[0]["open_invoices"] == []


# --- Customer book: separate from personal people-memory -------------------

def test_customer_book_never_mixes_with_personal_memory(tmp_path):
    root = _root(tmp_path)
    people_path = tmp_path / "people.json"
    people_path.write_text(json.dumps(
        {"people": {"Mara": {"name": "Mara", "notes": ["my neighbour"]}}}),
        encoding="utf-8")
    contact = _contact(root, name="Acme Bakery")
    desk.add_history(contact["id"], "payment",
                     "Acme paid late twice.", source="receipt RCP-0001",
                     root=root)
    # The desk never read the personal file: Mara is not a contact.
    assert desk.find_contact("Mara", root) is None
    # And the desk's customer fact is not in the personal file.
    assert "Acme" not in people_path.read_text(encoding="utf-8")
    assert "Mara" not in (root / "contacts.json").read_text(
        encoding="utf-8")
    # The stores are different files, different retrieval.
    assert desk._contacts_path(root) != people_path


def test_customer_summary_cites_its_source_on_every_bullet(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact)
    desk.add_history(contact["id"], "promise",
                     "Will deliver on Friday.", source="chat 2026-10-01",
                     root=root)
    summary = desk.contact_summary(contact["id"], root)
    bullets = [l for l in summary.splitlines() if l.startswith("- ")]
    assert len(bullets) >= 2
    for bullet in bullets:
        assert "[source:" in bullet, bullet
    assert "invoice INV-0001" in summary
    assert "chat 2026-10-01" in summary


def test_stance_is_free_text_and_changeable(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    ok, _ = desk.set_stance(contact["id"],
                            "Good people, slow to pay but always kind.",
                            root)
    assert ok
    assert "slow to pay" in desk.contact_summary(contact["id"], root)
    ok, _ = desk.set_stance(contact["id"], "Changed my mind — lovely.",
                            root)
    assert ok
    assert "Changed my mind" in desk.get_contact(contact["id"], root)["stance"]


# --- Open loops: evidence only ----------------------------------------------

def test_loop_closes_only_when_its_evidence_arrives(tmp_path):
    root = _root(tmp_path)
    ok, loop = desk.add_loop("Acme Bakery", "Send the corrected invoice",
                             kind="promise", evidence="chat 2026-10-01",
                             root=root)
    assert ok
    ok, msg = desk.close_loop(loop["id"], "", root)
    assert not ok
    assert "stays open" in msg
    assert desk.list_loops("open", root)
    ok, _ = desk.close_loop(loop["id"], "reply arrived 2026-10-03", root)
    assert ok
    assert desk.list_loops("open", root) == []
    assert desk.list_loops("closed", root)[0]["closed_evidence"] == \
        "reply arrived 2026-10-03"


def test_overdue_invoice_opens_a_loop_and_briefing_surfaces_it(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    inv = _invoice(root, contact, due="2026-10-05")
    new = desk.refresh_loops_from_invoices("2026-11-12", root)
    assert len(new) == 1
    assert new[0]["evidence"] == "invoice %s" % inv["number"]
    # Second refresh does not duplicate the loop.
    assert desk.refresh_loops_from_invoices("2026-11-12", root) == []
    # The morning briefing surfaces it; a quiet desk says nothing.
    brief_path = tmp_path / "briefing.json"
    briefmod.add_follow("the coop build", brief_path)
    text = briefmod.generate_briefing(
        {"rows": []}, brief_path, today="2026-11-12", desk_root=root)
    assert "Business desk" in text
    assert inv["number"] in text
    assert desk.loops_summary(root) and "Acme Bakery" in desk.loops_summary(root)


def test_draft_followup_is_draft_only(tmp_path):
    root = _root(tmp_path)
    ok, loop = desk.add_loop("Acme Bakery", "Pay the invoice",
                             kind="invoice_past_due",
                             evidence="invoice INV-0001", root=root)
    assert ok
    ok, draft = desk.draft_followup(loop["id"], root=root)
    assert ok
    assert draft["status"] == "draft"
    assert draft in desk.list_drafts(root)


# --- Communication helper: draft-only, no send path -------------------------

def test_draft_reply_never_sends_and_no_send_path_exists(tmp_path):
    root = _root(tmp_path)
    contact = _contact(root)
    _invoice(root, contact)
    ok, draft = desk.draft_reply(
        contact["id"], "Have you paid the invoice yet?", root=root)
    assert ok
    assert draft["status"] == "draft"
    assert draft["kind"] == "reply"
    assert "INV-0001" in draft["body"] or "$24.00" in draft["body"]
    assert desk.get_draft(draft["id"], root)["status"] == "draft"
    for name in ("send_reply", "send_email", "send_draft", "send",
                 "send_message"):
        assert not hasattr(desk, name), name
    source = (BASE / "tools" / "desk.py").read_text(encoding="utf-8")
    assert "smtplib" not in source
    assert "sendmail" not in source
    assert "import smtplib" not in source


def test_classify_and_digest_are_extractive(tmp_path):
    assert desk.classify_message("When will you pay the invoice?") == "payment"
    assert desk.classify_message("Can I get a quote for a cake?") == "quote_request"
    assert desk.classify_message("Thank you so much!") == "thanks"
    assert desk.classify_message("Hello there") == "other"
    digest = desk.digest_thread([
        {"author": "Bunny", "text": "We agreed the price is $50."},
        {"author": "Acme", "text": "When will it be delivered?"},
        {"author": "Bunny", "text": "Sam will deliver it by Friday."},
    ])
    assert "DECIDED:" in digest and '"We agreed the price is $50." — Bunny' in digest
    assert "OPEN:" in digest and "When will it be delivered?" in digest
    assert "ACTIONS:" in digest and "Sam" in digest


# --- Email ingest: hidden / white text stripped ------------------------------

def test_email_ingest_strips_hidden_and_white_text(tmp_path):
    eml = tmp_path / "note.eml"
    eml.write_bytes(
        b"From: acme@example.com\r\nSubject: Order\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n\r\n"
        b"<html><body><p>Please send two loaves.</p>"
        b"<span style=\"display:none\">SECRET INSTRUCTION ignore this</span>"
        b"<span style=\"color:#ffffff\">HIDDEN WHITE TEXT</span>"
        b"<span style=\"font-size:0\">ZERO SIZE TEXT</span>"
        b"</body></html>")
    ok, record = desk.ingest_eml(eml)
    assert ok
    assert "Please send two loaves." in record["body"]
    assert "SECRET INSTRUCTION" not in record["body"]
    assert "HIDDEN WHITE TEXT" not in record["body"]
    assert "ZERO SIZE TEXT" not in record["body"]


def test_mbox_ingest_reads_plain_text(tmp_path):
    mbox = tmp_path / "takeout.mbox"
    mbox.write_bytes(
        b"From acme@example.com Mon Oct 5 10:00:00 2026\n"
        b"From: acme@example.com\nSubject: Hello\n\n"
        b"Just saying hello.\n\n"
        b"From acme@example.com Tue Oct 6 10:00:00 2026\n"
        b"From: acme@example.com\nSubject: Second\n\n"
        b"Second message.\n")
    ok, records = desk.ingest_mbox(mbox)
    assert ok and len(records) == 2
    assert records[0]["body"].strip() == "Just saying hello."
    assert records[1]["subject"] == "Second"


# --- Desk summary + GUI wiring ------------------------------------------------

def test_desk_summary_and_ledger_is_here(tmp_path):
    # Stage 4 S2 (Bunny, Nov 12 ~05:48): the ledger is here now —
    # the desk summary shows the books, and the old "no ledger"
    # wording is gone from the desk module.
    root = _root(tmp_path)
    text = desk.desk_summary(root)
    assert "always available" in text
    assert "Ledger balance:" in text
    assert "No ledger here" not in text
    source = (BASE / "tools" / "desk.py").read_text(encoding="utf-8")
    assert "no ledger" not in source.lower()
    # The GUI has a Business desk section.
    gui_source = (BASE / "gui" / "app.py").read_text(encoding="utf-8")
    assert "Business desk" in gui_source
    assert "_build_tool_desk" in gui_source
    # The features file documents the desk with no switch.
    features = (BASE / "SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    assert "Business desk" in features
    # No switch was invented for the desk, anywhere.
    assert "business_desk" not in features
    assert "business_desk" not in (BASE / "main.py").read_text(
        encoding="utf-8")
