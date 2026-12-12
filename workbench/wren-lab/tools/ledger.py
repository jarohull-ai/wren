"""The ledger — the money books — for Wren PC (Stage 4 S2).

Bunny, Nov 12 ~05:48: "You can add it if you want." The desk
keeps the money books now: income, expenses, payments received
against invoices, credit notes, and reversals. The end-of-month
business close pack stands on it.

Rules (the desk's rules, kept):
- SQLite store at self/desk/ledger.db (decision 20, Noor's
  call — money lives in SQLite, an exception to the plain-file
  house style, because a money book needs queries and sums
  that plain files do by hand; the plain-text exports below
  are the readable face of it).
- Decimal throughout, stored as text — never float, never
  a rounded guess. Amounts are signed by kind: income and
  payments positive (money in), expenses positive (money out
  — the summary subtracts them), credit notes negative, a
  reversal negative of the entry it reverses.
- Reversals, never deletion: there is NO delete function in
  this module. A wrong entry is reversed — the reversal
  entry names the original, the original is marked reversed,
  and the original stays. A sent invoice is never deleted or
  overwritten (the desk's rule); a receipt or credit note is
  never deleted either — reversed.
- Ledger-first: the desk writes the ledger entry BEFORE the
  receipt or credit note record, so a ledger failure refuses
  the whole thing with a plain reason instead of leaving the
  books inconsistent.
- An issued invoice is NOT a ledger entry — it is money owed,
  not money in. The month summary shows open invoices from
  the desk, and income lands in the ledger only when the
  money is actually received (a receipt) or recorded by hand.
- Tax is always an estimate: the month summary shows the tax
  estimate at the stored rate from self/desk/tax.json, labelled
  plainly as an estimate, with the rate shown. The desk's
  lookup (tools/desk.py) fetches the current rate when it
  can; the ledger never invents one.
- Wren is a companion first, who CAN do business stuff — the
  ledger is one capability among many, never what Wren is.

Tax time + polish (Stage 5 S3): a year summary by Schedule C
lines (line 1 gross receipts, line 28 total expenses, line 31
net profit), the four thin-record flags (missing amount, missing
date, missing counterparty, missing receipt — the definition is
Noor's call), and receipt attachment on expense rows (decision
24: a receipts folder in the desk area, the file copied in,
never moved, never deleted — a row that already has a receipt
keeps it). Tax is always an estimate, labelled plainly.

Stdlib only (sqlite3). Never raises for a missing or corrupt
store — a corrupt ledger refuses plainly, never silently.
"""

import sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

SCHEMA_VERSION = 1
KINDS = ("income", "expense", "payment", "credit_note", "reversal")
CENT = Decimal("0.01")


def _ledger_path(root=None):
    """The ledger file. ``root`` is the DESK directory (None
    = the real self/desk/) — the same convention as
    tools/desk.py, whose functions pass their own root
    through."""
    base = Path(root) if root else BASE / "self" / "desk"
    return base / "ledger.db"


def _tax_path(root=None):
    base = Path(root) if root else BASE / "self" / "desk"
    return base / "tax.json"


def _connect(root=None):
    """Open the ledger (creating it, with its schema, when it
    does not exist yet). Returns the connection, or None when
    the store cannot be opened at all."""
    path = _ledger_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS entries ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "date TEXT NOT NULL, kind TEXT NOT NULL,"
            "amount TEXT NOT NULL, contact_id TEXT,"
            "invoice_number TEXT, description TEXT,"
            "source TEXT, created TEXT NOT NULL,"
            "reverses INTEGER, reversed_by INTEGER)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS meta ("
            "key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR IGNORE INTO meta (key, value) VALUES "
            "('schema_version', ?)", (str(SCHEMA_VERSION),))
        # Stage 5 S3: a receipt attachment on an expense row
        # (decision 24 — a receipts folder in the desk area).
        # The ALTER is idempotent: a store that already has
        # the column raises "duplicate column", which is
        # ignored. Older rows read receipt as None.
        try:
            conn.execute(
                "ALTER TABLE entries ADD COLUMN receipt TEXT")
        except sqlite3.Error:
            pass
        conn.commit()
        return conn
    except sqlite3.Error:
        return None


def _dec(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _row_to_entry(row):
    return {"id": row[0], "date": row[1], "kind": row[2],
            "amount": row[3], "contact_id": row[4],
            "invoice_number": row[5], "description": row[6],
            "source": row[7], "created": row[8],
            "reverses": row[9], "reversed_by": row[10],
            "receipt": row[11] if len(row) > 11 else None}


def add_entry(kind, amount, description, contact_id=None,
              invoice_number=None, source="", date=None,
              reverses=None, root=None):
    """Add one ledger entry. Returns (ok, entry-or-message).
    The amount is a signed Decimal by kind (see the module
    docstring); a zero amount, an unknown kind, or a bad
    number is refused plainly."""
    if kind not in KINDS:
        return False, ("The ledger has no kind %r — income, "
                       "expense, payment, credit_note, or "
                       "reversal." % kind)
    amt = _dec(amount)
    if amt is None:
        return False, "That amount was not a number I could use."
    if amt == 0:
        return False, "A ledger entry of zero is not an entry — nothing was written."
    text = " ".join(str(description or "").split())
    if not text:
        return False, "Give the entry a short description first."
    day = date or datetime.now().date().isoformat()
    conn = _connect(root)
    if conn is None:
        return False, "The ledger could not be opened — nothing was written."
    try:
        cur = conn.execute(
            "INSERT INTO entries (date, kind, amount, contact_id,"
            " invoice_number, description, source, created,"
            " reverses, reversed_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (day, kind, str(amt), contact_id, invoice_number,
             text, str(source or "")[:200],
             datetime.now().isoformat(timespec="seconds"),
             reverses, None))
        conn.commit()
        entry_id = cur.lastrowid
    except sqlite3.Error as e:
        return False, "The ledger entry could not be saved (%s)." % e
    finally:
        conn.close()
    return True, get_entry(entry_id, root=root)


def get_entry(entry_id, root=None):
    """One entry by id, or None."""
    conn = _connect(root)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return _row_to_entry(row) if row else None


def add_income(amount, description, contact_id=None,
               invoice_number=None, source="", date=None, root=None):
    """Money in, not tied to an invoice (a cash sale, a tip).
    The amount must be positive."""
    amt = _dec(amount)
    if amt is not None and amt < 0:
        return False, "Income is money in — give a positive amount."
    return add_entry("income", amount, description,
                     contact_id=contact_id,
                     invoice_number=invoice_number, source=source,
                     date=date, root=root)


def add_expense(amount, description, contact_id=None,
                invoice_number=None, source="", date=None, root=None):
    """Money out (supplies, rent). The amount must be
    positive — the summary subtracts it."""
    amt = _dec(amount)
    if amt is not None and amt < 0:
        return False, "An expense is money out — give a positive amount."
    return add_entry("expense", amount, description,
                     contact_id=contact_id,
                     invoice_number=invoice_number, source=source,
                     date=date, root=root)


def reverse_entry(entry_id, reason, root=None):
    """Reverse an entry: a reversal entry for the negative of
    the original's amount is filed, and the original is marked
    reversed — the original stays, always. Returns
    (ok, reversal-or-message). An entry that is already
    reversed, or that is itself a reversal, is refused
    plainly."""
    original = get_entry(entry_id, root=root)
    if original is None:
        return False, "There is no ledger entry #%s." % entry_id
    if original.get("kind") == "reversal":
        return False, ("Entry #%s is itself a reversal — reverse the "
                       "original entry instead." % entry_id)
    if original.get("reversed_by") is not None:
        return False, ("Entry #%s was already reversed by entry #%s — "
                       "a reversal is filed once." % (
                           entry_id, original["reversed_by"]))
    text = " ".join(str(reason or "").split())
    if not text:
        return False, "Say why it is being reversed, in a few words."
    amt = _dec(original.get("amount"))
    ok, reversal = add_entry(
        "reversal", -amt,
        "Reversal of entry #%s: %s" % (entry_id, text),
        contact_id=original.get("contact_id"),
        invoice_number=original.get("invoice_number"),
        source="reversal of #%s" % entry_id,
        date=datetime.now().date().isoformat(),
        reverses=entry_id, root=root)
    if not ok:
        return False, reversal
    conn = _connect(root)
    if conn is None:
        return False, ("The reversal was filed, but the original "
                       "could not be marked — check the ledger.")
    try:
        conn.execute("UPDATE entries SET reversed_by = ? WHERE id = ?",
                     (reversal["id"], entry_id))
        conn.commit()
    except sqlite3.Error as e:
        return False, ("The reversal was filed, but the original "
                       "could not be marked (%s)." % e)
    finally:
        conn.close()
    return True, reversal


def list_entries(year=None, month=None, kind=None, root=None):
    """Every entry, oldest first — optionally for one month
    and/or one kind. A bad month is an empty list, never a
    crash."""
    conn = _connect(root)
    if conn is None:
        return []
    query = "SELECT * FROM entries"
    where = []
    params = []
    if year is not None and month is not None:
        try:
            y, m = int(year), int(month)
            if not 1 <= m <= 12:
                return []
        except (TypeError, ValueError):
            return []
        where.append("substr(date, 1, 7) = ?")
        params.append("%04d-%02d" % (y, m))
    elif year is not None:
        # Stage 5 S3: a whole year, for the year summary.
        try:
            y = int(year)
        except (TypeError, ValueError):
            return []
        where.append("substr(date, 1, 4) = ?")
        params.append("%04d" % y)
    if kind is not None:
        if kind not in KINDS:
            return []
        where.append("kind = ?")
        params.append(kind)
    if where:
        query += " WHERE " + " AND ".join(where)
    query += " ORDER BY date, id"
    try:
        rows = conn.execute(query, params).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [_row_to_entry(r) for r in rows]


def _sum(entries, kind):
    total = Decimal("0")
    for e in entries:
        if e.get("kind") == kind:
            amt = _dec(e.get("amount"))
            if amt is not None:
                total += amt
    return total


def balance(root=None):
    """What the books say, all time: income + payments -
    expenses + credit notes + reversals (credit notes and
    reversals are stored negative, so they reduce it)."""
    entries = list_entries(root=root)
    return (_sum(entries, "income") + _sum(entries, "payment")
            - _sum(entries, "expense")
            + _sum(entries, "credit_note")
            + _sum(entries, "reversal"))


def _tax_rate(root=None):
    """The stored rate from self/desk/tax.json (Decimal
    fraction). 0 when no rate is set — never invented."""
    try:
        import json
        data = json.loads(_tax_path(root).read_text(encoding="utf-8"))
        rate = Decimal(str(data.get("rate", "0")))
    except Exception:
        return Decimal("0")
    if rate < 0 or rate > 1:
        return Decimal("0")
    return rate


def month_summary(year, month, root=None):
    """One month, in plain numbers: income, payments,
    expenses, credit notes, reversals, net, the tax estimate
    (labelled estimate, at the stored rate), and the desk's
    open invoices (what is still owed). All amounts are
    Decimal strings. Never raises — a month with no entries
    is a month of zeroes."""
    try:
        y, m = int(year), int(month)
        if not 1 <= m <= 12:
            return {"ok": False, "message": "That is not a month."}
    except (TypeError, ValueError):
        return {"ok": False, "message": "That is not a month."}
    entries = list_entries(year=y, month=m, root=root)
    income = _sum(entries, "income")
    payments = _sum(entries, "payment")
    expenses = _sum(entries, "expense")
    credit_notes = _sum(entries, "credit_note")
    reversals = _sum(entries, "reversal")
    net = income + payments - expenses + credit_notes + reversals
    rate = _tax_rate(root)
    tax_estimate = ((income + payments) * rate).quantize(
        CENT)
    # Open invoices live on the desk, not in the ledger.
    open_invoices = []
    try:
        from tools import desk as deskmod
        for inv in deskmod.list_invoices(root):
            if inv.get("status") == "issued":
                open_invoices.append(inv)
    except Exception:
        open_invoices = []
    open_total = sum((Decimal(str(i.get("total", "0")))
                      for i in open_invoices), Decimal("0"))
    return {"ok": True, "year": y, "month": m,
            "income": str(income), "payments": str(payments),
            "expenses": str(expenses),
            "credit_notes": str(credit_notes),
            "reversals": str(reversals), "net": str(net),
            "tax_rate": str(rate),
            "tax_estimate": str(tax_estimate),
            "tax_note": ("Tax figure is an estimate only — check with "
                         "your accountant / current rules before "
                         "relying on it."),
            "open_invoices": len(open_invoices),
            "open_total": str(open_total),
            "entries": len(entries)}


def format_month_summary(summary):
    """A month summary in plain words, for the CLI / GUI /
    the close pack."""
    if not isinstance(summary, dict) or not summary.get("ok"):
        return (summary or {}).get("message") or "That month could not be read."
    lines = ["Month: %04d-%02d" % (summary["year"], summary["month"]),
             "Income: %s" % summary["income"],
             "Payments received: %s" % summary["payments"],
             "Expenses: %s" % summary["expenses"],
             "Credit notes: %s" % summary["credit_notes"],
             "Reversals: %s" % summary["reversals"],
             "Net: %s" % summary["net"],
             "Tax estimate (at %s%%): %s — %s"
             % (format(Decimal(summary["tax_rate"]) * 100, ".2f")
                .rstrip("0").rstrip(".") or "0",
                summary["tax_estimate"], summary["tax_note"]),
             "Open invoices: %d, totalling %s"
             % (summary["open_invoices"], summary["open_total"]),
             "Ledger entries this month: %d" % summary["entries"]]
    return "\n".join(lines)


def export_text(year, month, root=None):
    """The month statement as plain text — every entry, in
    order, then the summary. The plain-text export the desk
    already renders .txt from; the PDF / Word / spreadsheet
    exporters render the same numbers from the same summary
    (tools/desk_export.py)."""
    summary = month_summary(year, month, root=root)
    if not summary.get("ok"):
        return summary.get("message") or "That month could not be read."
    entries = list_entries(year=summary["year"],
                           month=summary["month"], root=root)
    lines = ["MONTH STATEMENT — %04d-%02d"
             % (summary["year"], summary["month"]),
             "Made: %s" % datetime.now().date().isoformat(), ""]
    if not entries:
        lines.append("(no ledger entries this month)")
    for e in entries:
        lines.append("%s  %-11s  %12s  %s%s" % (
            e.get("date") or "", e.get("kind") or "",
            e.get("amount") or "",
            e.get("description") or "",
            ("  (reverses #%s)" % e["reverses"])
            if e.get("reverses") is not None else ""))
    lines.append("")
    lines.append(format_month_summary(summary))
    return "\n".join(lines)


def verify(root=None):
    """Check the books for inconsistencies, in plain words.
    Empty means clean. Checks: every entry's amount parses
    and is non-zero; every payment names an invoice that
    exists on the desk; every receipt and credit note on the
    desk has a ledger entry; every reversal names an original
    that exists and is marked reversed by it. Never raises."""
    problems = []
    entries = list_entries(root=root)
    by_id = {e["id"]: e for e in entries}
    for e in entries:
        amt = _dec(e.get("amount"))
        if amt is None:
            problems.append("Entry #%s has an amount I cannot read: %r."
                            % (e["id"], e.get("amount")))
        elif amt == 0:
            problems.append("Entry #%s is zero." % e["id"])
        if e.get("kind") == "reversal":
            original = by_id.get(e.get("reverses"))
            if original is None:
                problems.append(
                    "Reversal #%s names entry #%s, which is not there."
                    % (e["id"], e.get("reverses")))
            elif original.get("reversed_by") != e["id"]:
                problems.append(
                    "Reversal #%s names entry #%s, but that entry "
                    "is not marked reversed by it."
                    % (e["id"], e.get("reverses")))
    # Desk <-> ledger correspondence (lazy import: the desk
    # imports this module).
    try:
        from tools import desk as deskmod
        desk_receipts = {r.get("number")
                         for r in deskmod._load_records("receipt", root)}
        desk_cns = {r.get("number")
                    for r in deskmod._load_records("credit_note", root)}
        desk_invoices = {r.get("number")
                         for r in deskmod._load_records("invoice", root)}
    except Exception:
        desk_receipts, desk_cns, desk_invoices = set(), set(), set()
    ledger_receipts = set()
    ledger_cns = set()
    for e in entries:
        src = (e.get("source") or "")
        if e.get("kind") == "payment" and src.startswith("receipt "):
            ledger_receipts.add(src[len("receipt "):].strip())
            if e.get("invoice_number") not in desk_invoices:
                problems.append(
                    "Payment #%s names invoice %s, which is not on "
                    "the desk." % (e["id"], e.get("invoice_number")))
        if e.get("kind") == "credit_note" and src.startswith("credit note "):
            ledger_cns.add(src[len("credit note "):].strip())
    for number in sorted(desk_receipts - ledger_receipts):
        problems.append("Receipt %s is on the desk but has no ledger entry."
                        % number)
    for number in sorted(desk_cns - ledger_cns):
        problems.append("Credit note %s is on the desk but has no ledger entry."
                        % number)
    return problems


# ---------------------------------------------------------------------------
# Tax time + polish (Stage 5 S3)
# ---------------------------------------------------------------------------

def _receipts_dir(root=None):
    """The receipts folder in the desk area (decision 24)."""
    base = Path(root) if root else BASE / "self" / "desk"
    return base / "receipts"


def attach_receipt(entry_id, path, root=None):
    """Attach a receipt file to an expense row. The file is
    COPIED into self/desk/receipts/<id>.<ext> — the owner's
    file stays where it is — and the copy's path is recorded
    on the row. Receipts attach to expense rows only (a
    receipt for money in is the desk's own receipt record,
    not an attachment). A row that already has a receipt
    keeps it: attach a correction as a new entry instead of
    overwriting (the ledger never deletes). Returns (ok,
    entry-or-message). Never raises."""
    try:
        entry_id = int(entry_id)
    except (TypeError, ValueError):
        return False, "The entry has to be a number."
    entry = get_entry(entry_id, root=root)
    if entry is None:
        return False, "There is no ledger entry #%s." % entry_id
    if entry.get("kind") != "expense":
        return False, ("Receipts attach to expense rows — entry "
                       "#%s is %s, not an expense."
                       % (entry_id, entry.get("kind")))
    if entry.get("receipt"):
        return False, ("Entry #%s already has a receipt attached "
                       "(%s) — it stays. Attach a correction as a "
                       "new entry instead."
                       % (entry_id, entry.get("receipt")))
    src = Path(path or "")
    if not src.is_file():
        return False, "There is no file at %s." % (path or "")
    ext = "".join(c for c in src.suffix.lstrip(".").lower()
                  if c.isalnum())[:10] or "receipt"
    dest_dir = _receipts_dir(root)
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / ("%d.%s" % (entry_id, ext))
        import shutil
        shutil.copyfile(str(src), str(dest))
    except OSError as e:
        return False, ("The receipt could not be filed (%s) — "
                       "nothing was changed." % e)
    conn = _connect(root)
    if conn is None:
        try:
            dest.unlink()
        except OSError:
            pass
        return False, "The ledger could not be opened — nothing was written."
    try:
        conn.execute("UPDATE entries SET receipt = ? WHERE id = ?",
                     ("receipts/%d.%s" % (entry_id, ext), entry_id))
        conn.commit()
    except sqlite3.Error as e:
        return False, ("The receipt could not be recorded (%s) — "
                       "nothing was changed." % e)
    finally:
        conn.close()
    return True, get_entry(entry_id, root=root)


def thin_flags(entry):
    """The four thin-record flags for one entry (Stage 5 S3;
    the definition is Noor's call, per the Nov 12 talk-through
    — 'thin records = Noor decides'). A thin record is a nudge,
    not an error: the books still balance with it in them.
      * missing amount — the amount cannot be read, or is zero;
      * missing date — no date on the row;
      * missing counterparty — nobody is named (no contact
        and no invoice);
      * missing receipt — an expense row with no receipt
        attached."""
    flags = []
    amt = _dec((entry or {}).get("amount"))
    if amt is None or amt == 0:
        flags.append("missing amount")
    if not (entry or {}).get("date"):
        flags.append("missing date")
    if not (entry or {}).get("contact_id") \
            and not (entry or {}).get("invoice_number"):
        flags.append("missing counterparty")
    if (entry or {}).get("kind") == "expense" \
            and not (entry or {}).get("receipt"):
        flags.append("missing receipt")
    return flags


def thin_records(year=None, root=None):
    """Every thin entry — oldest first — each with its flags.
    ``year`` narrows to one year; None is all time. Never
    raises."""
    entries = list_entries(year=year, root=root) if year else \
        list_entries(root=root)
    thin = []
    for e in entries:
        flags = thin_flags(e)
        if flags:
            thin.append({"id": e["id"], "date": e.get("date"),
                         "kind": e.get("kind"),
                         "amount": e.get("amount"),
                         "description": e.get("description"),
                         "flags": flags})
    return thin


def year_summary(year, root=None):
    """One year, by Schedule C lines: line 1 gross receipts
    (income + payments — money actually received), line 28
    total expenses, line 31 net profit, with a per-month
    breakdown and the thin-record count. The tax figure is an
    estimate at the stored rate, labelled plainly as one —
    check with an accountant / current rules before relying
    on it. Never raises — a year with no entries is a year of
    zeroes."""
    try:
        y = int(year)
    except (TypeError, ValueError):
        return {"ok": False, "message": "That is not a year."}
    entries = list_entries(year=y, root=root)
    income = _sum(entries, "income")
    payments = _sum(entries, "payment")
    expenses = _sum(entries, "expense")
    credit_notes = _sum(entries, "credit_note")
    reversals = _sum(entries, "reversal")
    gross = income + payments
    net = gross - expenses + credit_notes + reversals
    rate = _tax_rate(root)
    tax_estimate = (gross * rate).quantize(CENT)
    months = []
    for m in range(1, 13):
        month_entries = [e for e in entries
                         if (e.get("date") or "")[:7]
                         == "%04d-%02d" % (y, m)]
        mi = _sum(month_entries, "income")
        mp = _sum(month_entries, "payment")
        me = _sum(month_entries, "expense")
        mcn = _sum(month_entries, "credit_note")
        mr = _sum(month_entries, "reversal")
        months.append({"month": m, "income": str(mi),
                       "payments": str(mp), "expenses": str(me),
                       "net": str(mi + mp - me + mcn + mr),
                       "entries": len(month_entries)})
    open_invoices = []
    try:
        from tools import desk as deskmod
        for inv in deskmod.list_invoices(root):
            if inv.get("status") == "issued":
                open_invoices.append(inv)
    except Exception:
        open_invoices = []
    open_total = sum((Decimal(str(i.get("total", "0")))
                      for i in open_invoices), Decimal("0"))
    return {"ok": True, "year": y,
            "gross_receipts": str(gross),
            "income": str(income), "payments": str(payments),
            "expenses": str(expenses),
            "credit_notes": str(credit_notes),
            "reversals": str(reversals),
            "net_profit": str(net),
            "tax_rate": str(rate),
            "tax_estimate": str(tax_estimate),
            "tax_note": ("Tax figure is an estimate only — check with "
                         "your accountant / current rules before "
                         "relying on it."),
            "months": months,
            "thin_records": len(thin_records(year=y, root=root)),
            "open_invoices": len(open_invoices),
            "open_total": str(open_total),
            "entries": len(entries)}


def format_year_summary(summary):
    """A year summary in plain words, for the CLI / GUI /
    the end-of-year close. Schedule C lines are named so the
    owner (or her accountant) can match them to the form."""
    if not isinstance(summary, dict) or not summary.get("ok"):
        return (summary or {}).get("message") or \
            "That year could not be read."
    lines = ["Year: %d (Schedule C)" % summary["year"],
             "Line 1 — gross receipts: %s"
             % summary["gross_receipts"],
             "  (income %s + payments received %s)"
             % (summary["income"], summary["payments"]),
             "Line 28 — total expenses: %s" % summary["expenses"],
             "Credit notes: %s" % summary["credit_notes"],
             "Reversals: %s" % summary["reversals"],
             "Line 31 — net profit: %s" % summary["net_profit"],
             "Tax estimate (at %s%%): %s — %s"
             % (format(Decimal(summary["tax_rate"]) * 100, ".2f")
                .rstrip("0").rstrip(".") or "0",
                summary["tax_estimate"], summary["tax_note"]),
             "Thin records (missing amount, date, counterparty, "
             "or receipt): %d" % summary["thin_records"],
             "Open invoices now: %d, totalling %s"
             % (summary["open_invoices"], summary["open_total"]),
             "Ledger entries this year: %d" % summary["entries"],
             "",
             "By month:"]
    for m in summary["months"]:
        lines.append("  %02d: income %s, payments %s, expenses %s, "
                     "net %s (%d entries)"
                     % (m["month"], m["income"], m["payments"],
                        m["expenses"], m["net"], m["entries"]))
    return "\n".join(lines)
