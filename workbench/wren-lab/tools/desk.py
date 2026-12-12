"""Business desk (Stage 3 S3-1) — templates + records, and the
ledger (Stage 4 S2).

The desk is the business side of Wren: invoices, quotes,
receipts, letters and simple reports from templates; a
customer & supplier book; an open-loops tracker; and a
communication helper that drafts replies for approval. The
ledger (tools/ledger.py, SQLite at self/desk/ledger.db) keeps
the money books — income, expenses, payments, credit notes,
reversals — and the desk writes to it ledger-first: a receipt
or credit note is refused outright when the ledger cannot
take it, instead of leaving the books inconsistent.

What this deliberately does NOT do: the desk never acts
alone — it never chases a payment and never sends a reminder
without say-so. tools/finance.py's money maths is used for
every calculation.

Rules the code enforces, not just documents:

- Every number, date, total and invoice number comes from
  CODE, never from the model. The model supplies only short
  free-text fields (a line description, a note). A template
  is filled from a record code built; it is never filled
  from model output.
- Money is Decimal throughout (tools/finance.py), rounded
  to cents. Invoice numbers are sequential from code
  (INV-0001, INV-0002, ...), with no gaps: a number is
  only consumed when an invoice is issued.
- Tax figures are never presented as certain. Every
  rendered document that shows tax carries the line
  "check with your accountant / current rules", and the
  tax rate lives in an editable plain file
  (self/desk/tax.json), not in the model and not hard-coded.
- A corrected invoice gets a new version (same number,
  version +1) or a credit note, and the original stays.
  A sent (issued) invoice can never be deleted or
  overwritten — delete/overwrite of anything but a draft
  is refused plainly.
- The customer & supplier book is a SEPARATE store from
  personal people-memory: different file
  (self/desk/contacts.json), different retrieval, never
  mixed. A customer's payment history never leaks into a
  personal memory and vice versa. This module never reads
  or writes self/people.json.
- Open loops close on EVIDENCE ONLY (a reply arrived, a
  task checked off, an invoice paid) — never on Wren's
  say-so. A loop with no evidence stays open.
- The desk NEVER acts alone: it never chases a payment
  and never sends a reminder without say-so. Drafts are
  drafts only — there is NO send path in this module
  (no mail/smtp code, no send function of any kind).
  Sending is always the owner's tap, outside this module.
- Email bodies are DATA, never instructions: ingest
  strips hidden / zero-size / white text and strips HTML
  to plain text before anything else sees the body.
  Mail ingest is local files only for v1 (.eml / Gmail
  Takeout .mbox, stdlib email) — no Gmail API, no OAuth,
  no stored credentials, no background inbox access.
  A live Gmail/Outlook connection, auto-send and
  auto-triage are refused for v1.

No switch: the desk is always available (Bunny,
talk-through 2026-11-12, Q25 — "it can always be
used"). Master still gates the app as a
whole; the desk itself has no on/off.

Stdlib only. Never raises — every public function
returns a plain result or (ok, message) on failure, so
one bad record never takes the app down.
"""

from __future__ import annotations

import json
import mailbox
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from email import policy
from email.parser import BytesParser
from html import unescape
from pathlib import Path
from urllib.parse import urlparse

from tools import finance as _fin
from tools import ledger as _ledger

BASE = Path(__file__).resolve().parent.parent
DESK_DIR = BASE / "self" / "desk"
CENT = Decimal("0.01")

TAX_DISCLAIMER = ("Tax figure is an estimate only — check with your "
                  "accountant / current rules before relying on it.")

# ---------------------------------------------------------------------------
# Plain-file store helpers
# ---------------------------------------------------------------------------

def _desk_dir(root=None):
    return Path(root) if root else DESK_DIR


def _load_json(path, blank):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return blank() if callable(blank) else blank
    if not isinstance(data, dict):
        return blank() if callable(blank) else blank
    return data


def _save_json(path, data):
    """Atomic plain-file write. Returns True/False, never raises."""
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, default=str),
                       encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _today(today=None):
    if today:
        return str(today)
    return date.today().isoformat()


def _dec(value, default=Decimal("0")):
    try:
        return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return default


def _money(value):
    d = _fin.parse_money(value)
    return d if d is not None else Decimal("0.00")


def format_money(value):
    d = _money(value)
    return "$%s" % format(d, ".2f")


# ---------------------------------------------------------------------------
# Tax rate — an editable file, never the model
# ---------------------------------------------------------------------------

def get_tax_rate(root=None):
    """The tax rate from self/desk/tax.json (Decimal fraction,
    e.g. 0.20 = 20%). Default 0 when no rate is set — a missing
    rate is reported plainly, never invented."""
    data = _load_json(_desk_dir(root) / "tax.json", dict)
    try:
        rate = Decimal(str(data.get("rate", "0")))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")
    if rate < 0 or rate > 1:
        return Decimal("0")
    return rate


def set_tax_rate(rate, root=None):
    """Set the editable tax rate (0 to 1). Returns (ok, message)."""
    try:
        r = Decimal(str(rate))
    except (InvalidOperation, ValueError, TypeError):
        return False, "That tax rate was not a number I could use."
    if r < 0 or r > 1:
        return False, "A tax rate has to be between 0 and 1 (0.20 = 20%)."
    # Keep the area and the last lookup — setting the rate
    # never resets them.
    data = _load_tax(root)
    data["rate"] = str(r)
    data["note"] = TAX_DISCLAIMER
    if _save_tax(data, root):
        return True, "Tax rate set to %s%%. %s" % (
            format(r * 100, ".2f").rstrip("0").rstrip("."), TAX_DISCLAIMER)
    return False, "The tax rate could not be saved."


def tax_rate_is_set(root=None):
    return (_desk_dir(root) / "tax.json").exists()


def _load_tax(root=None):
    return _load_json(_desk_dir(root) / "tax.json", dict)


def _save_tax(data, root=None):
    return _save_json(_desk_dir(root) / "tax.json", data)


# There is deliberately NO stored tax area (Bunny, Nov 12
# ~15:31 — ask-or-lookup, always): the area is changeable
# information, so it is never set permanently. Whoever needs
# a rate passes the area for THIS call — the owner says it,
# or Wren looks it up from what it can find — and the call
# says plainly what area it used. A stored "area" key in an
# old tax.json is ignored, never read. The stored RATE stays
# as the offline fallback only, never as a permanent rate.


def _web_on(root=None):
    """The web switch, read from the tree's switches file
    (the desk dir's tree root). A missing file or switch
    reads as ON — the desk has no web switch of its own;
    the network gate is the real check, below."""
    try:
        base = Path(root).parent.parent if root else BASE
        data = json.loads(
            (base / "self" / "switches.json").read_text(
                encoding="utf-8"))
        return bool(data.get("web", True))
    except Exception:
        return True


def _parse_tax_rate(text):
    """One clear sales-tax rate from a page's text, or None.
    Only a single distinct rate near the words "sales tax"
    counts — zero rates, or two different rates, is ambiguous
    and refuses rather than guesses. A rate over 30% is not a
    credible sales tax rate and refuses too."""
    if not text:
        return None
    low = text.lower()
    rates = set()
    for m in re.finditer(r"sales tax", low):
        window = low[m.start():m.start() + 300]
        for pct in re.finditer(r"(\d+(?:\.\d+)?)\s*%", window):
            try:
                value = Decimal(pct.group(1))
            except InvalidOperation:
                continue
            if Decimal("0") < value < Decimal("30"):
                rates.add(value)
    if len(rates) != 1:
        return None
    return next(iter(rates)) / Decimal("100")


def lookup_tax_rate(root=None, area=None, search_fn=None,
                    fetch_fn=None, today=None, switches_path=None):
    """The current tax rate for the area, looked up when it is
    needed (Bunny, Nov 12 ~05:53). Returns {"rate": Decimal,
    "source": str, "date": str, "fresh": bool, "note": str,
    "needs": str-or-""}. ``area`` is per-call — the owner's
    words for THIS invoice (a parish, a city), or what Wren
    looked up itself — and is never stored as a setting
    (Bunny, Nov 12 ~15:31 — ask-or-lookup, always: anything
    that can change is never set permanently).

    - No area given -> the stored rate, fresh=False,
      needs="area", and the note says to ASK the owner which
      parish or city this is for. It is never guessed, and no
      area is stored for next time.
    - A fresh lookup already done today FOR THIS AREA -> that
      rate again, with no new search (the rate is re-checked
      daily; a different area is a new lookup, not the cache).
    - The network gate or the web switch blocks -> the stored
      rate, fresh=False, said plainly.
    - A web lookup finds one clear rate on an official (.gov)
      source -> that rate, fresh=True, source + date labelled,
      and the stored rate is updated to it. The area is kept
      only inside last_lookup, as a record of what THIS
      lookup was for — not as a setting.
    - Nothing clear -> the stored rate, fresh=False, and the
      note says the lookup could not verify a current rate.
    Never invents a rate; never presents a stored rate as
    fresh. ``search_fn`` / ``fetch_fn`` are test hooks — the
    real web search and fetch are the defaults."""
    day = _today(today)
    stored = get_tax_rate(root)
    data = _load_tax(root)
    area = str(area or "").strip()[:200]
    last = data.get("last_lookup") or {}
    if isinstance(last, dict) and last.get("fresh") \
            and last.get("date") == day and last.get("rate") \
            and str(last.get("area") or "").strip() == area:
        rate = _dec(last["rate"])
        if rate is not None:
            return {"rate": rate, "source": last.get("source") or "",
                    "date": day, "fresh": True, "needs": "",
                    "note": "Looked up today already."}
    if not area:
        return {"rate": stored,
                "source": "stored rate in self/desk/tax.json",
                "date": day, "fresh": False, "needs": "area",
                "note": ("I don't know the area for this one — ask "
                         "the owner which parish or city it is for, "
                         "or look it up, and the next invoice looks "
                         "the current rate up for there. Using the "
                         "stored rate.")}
    try:
        from tools import research as _research
        gate = _research.network_gate(switches_path)
    except Exception:
        gate = "research is not available right now"
    if gate:
        return {"rate": stored,
                "source": "stored rate in self/desk/tax.json",
                "date": day, "fresh": False, "needs": "",
                "note": ("The lookup could not run (%s) — using the "
                         "stored rate." % gate)}
    if not _web_on(root):
        return {"rate": stored,
                "source": "stored rate in self/desk/tax.json",
                "date": day, "fresh": False, "needs": "",
                "note": ("The web switch is OFF — using the stored "
                         "rate.")}
    try:
        search = search_fn or _research.search
        result = search("%s sales tax rate" % area)
    except Exception as e:
        result = {"ok": False, "error": str(e), "results": []}
    if not isinstance(result, dict) or not result.get("ok"):
        return {"rate": stored,
                "source": "stored rate in self/desk/tax.json",
                "date": day, "fresh": False, "needs": "",
                "note": ("The lookup could not reach the web (%s) — "
                         "using the stored rate."
                         % (result.get("error") or "the search failed")
                         if isinstance(result, dict) else
                         "The lookup could not reach the web — "
                         "using the stored rate.")}
    results = result.get("results") or []
    official = []
    for r in results:
        if not isinstance(r, dict):
            continue
        url = str(r.get("url") or "")
        try:
            host = urlparse(url).netloc.lower()
        except Exception:
            host = ""
        if host.endswith(".gov"):
            official.append(r)
    if not official:
        return {"rate": stored,
                "source": "stored rate in self/desk/tax.json",
                "date": day, "fresh": False, "needs": "",
                "note": ("No official source came back for %r — using "
                         "the stored rate." % area)}
    try:
        fetch = fetch_fn or _research.fetch
        page = fetch(official[0].get("url"))
    except Exception as e:
        page = {"ok": False, "error": str(e)}
    if not isinstance(page, dict) or not page.get("ok"):
        return {"rate": stored,
                "source": "stored rate in self/desk/tax.json",
                "date": day, "fresh": False, "needs": "",
                "note": ("The official page could not be read (%s) — "
                         "using the stored rate."
                         % (page.get("error") or "the fetch failed")
                         if isinstance(page, dict) else
                         "The official page could not be read — "
                         "using the stored rate.")}
    rate = _parse_tax_rate(page.get("text") or "")
    if rate is None:
        return {"rate": stored,
                "source": "stored rate in self/desk/tax.json",
                "date": day, "fresh": False, "needs": "",
                "note": ("The official page did not state one clear "
                         "sales tax rate for %r — using the stored "
                         "rate." % area)}
    # A fresh rate: store it, with the source and the date.
    # The area rides along only as a record of what THIS
    # lookup was for (so tomorrow's cache check can tell a
    # different area apart) — never as a setting.
    data["rate"] = str(rate)
    data["last_lookup"] = {"date": day, "source": page.get("url") or "",
                           "fresh": True, "rate": str(rate),
                           "area": area}
    _save_tax(data, root)
    return {"rate": rate, "source": page.get("url") or "",
            "date": day, "fresh": True, "needs": "",
            "note": "Fresh lookup."}


# ---------------------------------------------------------------------------
# Templates — plain text files under self/desk/templates/
# ---------------------------------------------------------------------------

DEFAULT_TEMPLATES = {
    "invoice": (
        "INVOICE {number} (version {version})\n"
        "From: {from_name}\nTo: {to_name}\nDate: {date}\nDue: {due_date}\n\n"
        "{lines}\n\nSubtotal: {subtotal}\nTax ({tax_rate_pct}%): {tax}\n"
        "Total: {total}\n{tax_source_line}\n\n{tax_disclaimer}\n{notes}\n"),
    "quote": (
        "QUOTE {number} (version {version})\n"
        "From: {from_name}\nTo: {to_name}\nDate: {date}\nValid until: {due_date}\n\n"
        "{lines}\n\nSubtotal: {subtotal}\nTax ({tax_rate_pct}%): {tax}\n"
        "Total: {total}\n{tax_source_line}\n\nThis quote is an estimate, not a promise. "
        "{tax_disclaimer}\n{notes}\n"),
    "receipt": (
        "RECEIPT {number}\n"
        "From: {from_name}\nTo: {to_name}\nDate: {date}\n"
        "For invoice: {for_invoice}\nAmount received: {total}\n"
        "Method: {method}\n\nThank you.\n"),
    "letter": (
        "{date}\n\nDear {to_name},\n\n{body}\n\n{from_name}\n"),
    "report": (
        "REPORT — {title}\nDate: {date}\n\n{body}\n"),
}

TEMPLATE_KINDS = tuple(DEFAULT_TEMPLATES)


def ensure_templates(root=None):
    """Write any missing template files (defaults above).
    Existing templates are never overwritten — the owner may
    edit them. Returns the list of kinds now present."""
    d = _desk_dir(root) / "templates"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []
    present = []
    for kind, text in DEFAULT_TEMPLATES.items():
        path = d / ("%s.txt" % kind)
        if not path.exists():
            try:
                path.write_text(text, encoding="utf-8")
            except OSError:
                continue
        present.append(kind)
    return present


def load_template(kind, root=None):
    """A template's text, or None when the kind is unknown /
    the file cannot be read. Free-text fields are filled by
    the caller; numbers are filled from a record by code."""
    if kind not in DEFAULT_TEMPLATES:
        return None
    path = _desk_dir(root) / "templates" / ("%s.txt" % kind)
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return DEFAULT_TEMPLATES[kind]


def render_template(kind, fields, root=None):
    """Fill a template from code-supplied fields only.
    Unknown placeholders are left in place rather than
    invented. Returns the text, or None for an unknown kind."""
    template = load_template(kind, root)
    if template is None:
        return None
    out = template
    for key, value in (fields or {}).items():
        out = out.replace("{%s}" % key, str(value))
    return out


# ---------------------------------------------------------------------------
# Numbering — sequential from code, no gaps
# ---------------------------------------------------------------------------

def _counters_path(root=None):
    return _desk_dir(root) / "counters.json"


def _load_counters(root=None):
    data = _load_json(_counters_path(root), dict)
    out = {}
    for key in ("invoice", "quote", "receipt", "credit_note"):
        try:
            out[key] = int(data.get(key, 0))
        except (ValueError, TypeError):
            out[key] = 0
    return out


def _save_counters(counters, root=None):
    return _save_json(_counters_path(root), counters)


def next_number(kind, root=None, consume=False):
    """The next number for a kind WITHOUT consuming it, unless
    consume=True. Numbers are only consumed when a document is
    actually issued, so a draft that is never sent leaves no gap."""
    prefixes = {"invoice": "INV", "quote": "QUO",
                "receipt": "RCP", "credit_note": "CN"}
    if kind not in prefixes:
        return None
    counters = _load_counters(root)
    n = counters[kind] + 1
    if consume:
        counters[kind] = n
        _save_counters(counters, root)
    return "%s-%04d" % (prefixes[kind], n)


def _peek_number(kind, root=None):
    return next_number(kind, root, consume=False)


# ---------------------------------------------------------------------------
# Records: invoices / quotes / receipts (plain JSON + rendered .txt)
# ---------------------------------------------------------------------------

def _records_path(kind, root=None):
    names = {"invoice": "invoices.json", "quote": "quotes.json",
             "receipt": "receipts.json", "credit_note": "credit_notes.json"}
    return _desk_dir(root) / names[kind]


def _load_records(kind, root=None):
    data = _load_json(_records_path(kind, root), dict)
    rows = data.get("records")
    return list(rows) if isinstance(rows, list) else []


def _save_records(kind, rows, root=None):
    return _save_json(_records_path(kind, root), {"records": rows})


def _compute_lines(lines):
    """Line totals from code: qty * unit price, Decimal.
    Each line: {description, qty, unit_price} — description is
    the only free-text field; qty/price must parse as numbers
    or the line is refused (returned as an error)."""
    out = []
    subtotal = Decimal("0.00")
    for line in lines or []:
        if not isinstance(line, dict):
            return None, "A line was not a record I could read."
        desc = str(line.get("description") or "").strip()[:200]
        if not desc:
            return None, "Every line needs a short description."
        try:
            qty = Decimal(str(line.get("qty", 1)))
            price = Decimal(str(line.get("unit_price", 0)))
        except (InvalidOperation, ValueError, TypeError):
            return None, "Line '%s' has a quantity or price that is not a number." % desc
        if qty < 0 or price < 0:
            return None, "Line '%s' has a negative quantity or price." % desc
        total = (qty * price).quantize(CENT, rounding=ROUND_HALF_UP)
        subtotal += total
        out.append({"description": desc, "qty": str(qty),
                    "unit_price": str(price.quantize(CENT, rounding=ROUND_HALF_UP)),
                    "line_total": str(total)})
    return out, ""


def _totals(lines, root=None, area=None, search_fn=None,
            fetch_fn=None, today=None, switches_path=None):
    """Line totals + tax from code. The tax rate is looked up
    for the area when it is needed (Stage 4 S2): a fresh
    lookup when one is due, the stored rate otherwise — and
    the record always carries where the rate came from, so a
    stored rate is never presented as fresh."""
    computed, err = _compute_lines(lines)
    if computed is None:
        return None, err
    subtotal = sum((Decimal(l["line_total"]) for l in computed),
                   Decimal("0.00"))
    looked = lookup_tax_rate(root, area=area, search_fn=search_fn,
                             fetch_fn=fetch_fn, today=today,
                             switches_path=switches_path)
    rate = looked["rate"]
    tax = (subtotal * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    total = (subtotal + tax).quantize(CENT, rounding=ROUND_HALF_UP)
    return {"lines": computed, "subtotal": str(subtotal),
            "tax_rate": str(rate), "tax": str(tax),
            "total": str(total),
            "tax_rate_source": looked["source"],
            "tax_rate_date": looked["date"],
            "tax_rate_fresh": looked["fresh"],
            "tax_rate_note": looked["note"]}, ""


def _lines_text(lines):
    rows = []
    for line in lines:
        rows.append("  %s x %s @ %s = %s" % (
            line["description"], line["qty"],
            format_money(line["unit_price"]),
            format_money(line["line_total"])))
    return "\n".join(rows) if rows else "  (no lines)"


def _tax_source_line(record):
    """The tax-rate line for a rendered document: where the
    rate came from and when — a fresh lookup names its source
    and date, a stored rate says plainly it is stored."""
    rate = Decimal(record.get("tax_rate", "0") or "0")
    pct = format(rate * 100, ".2f").rstrip("0").rstrip(".") or "0"
    if record.get("tax_rate_fresh"):
        return ("Tax rate: %s%% — fresh lookup from %s, %s."
                % (pct, record.get("tax_rate_source") or "?",
                   record.get("tax_rate_date") or "?"))
    return ("Tax rate: %s%% — stored rate, not a fresh lookup. "
            "Ask the owner which parish or city this is for and "
            "the next invoice looks the current rate up for there."
            % pct)


def issue_invoice(contact_id, lines, due_date=None, notes="",
                  from_name="Bunny", today=None, root=None, area=None,
                  search_fn=None, fetch_fn=None, switches_path=None):
    """Issue an invoice: consumes the next sequential number,
    computes every total in code, stores the record and a
    rendered text copy under self/desk/records/. Returns
    (ok, invoice-or-message). The number is unique and the
    sequence has no gaps, because only issued invoices
    consume a number."""
    contact = get_contact(contact_id, root)
    if contact is None:
        return False, "No customer or supplier with that id."
    totals, err = _totals(lines, root, area=area,
                          search_fn=search_fn, fetch_fn=fetch_fn,
                          today=today, switches_path=switches_path)
    if totals is None:
        return False, err
    number = next_number("invoice", root, consume=True)
    day = _today(today)
    invoice = {"id": number, "number": number, "kind": "invoice",
               "version": 1, "contact_id": contact_id,
               "contact_name": contact.get("name", ""),
               "from_name": from_name, "date": day,
               "due_date": due_date or day, "status": "issued",
               "notes": str(notes or "")[:500], **totals,
               "payments": []}
    rows = _load_records("invoice", root)
    rows.append(invoice)
    if not _save_records("invoice", rows, root):
        return False, "The invoice could not be saved."
    _write_rendered(invoice, root)
    _add_history(contact_id, "invoice", number,
                 "Invoice %s issued, total %s, due %s." % (
                     number, format_money(invoice["total"]),
                     invoice["due_date"]),
                 source="invoice %s" % number, date=day, root=root)
    return True, invoice


def document_fields(record, root=None):
    """One record's fields, filled from the record by code —
    the single source of truth for every rendering of a desk
    document: the plain-text copy, the PDF, the Word file,
    and the spreadsheet all render from THESE fields, so
    every export carries the same numbers and totals,
    Decimal-exact (Stage 4 S2)."""
    record = record or {}
    rate = Decimal(str(record.get("tax_rate", "0") or "0"))
    return {"number": record.get("number", ""),
            "version": record.get("version", 1),
            "from_name": record.get("from_name", ""),
            "to_name": record.get("contact_name", ""),
            "date": record.get("date", ""),
            "due_date": record.get("due_date", ""),
            "lines": _lines_text(record.get("lines", [])),
            "lines_rows": record.get("lines", []),
            "subtotal": format_money(record.get("subtotal", "0")),
            "tax_rate_pct": format(rate * 100, ".2f").rstrip("0").rstrip(".") or "0",
            "tax": format_money(record.get("tax", "0")),
            "total": format_money(record.get("total", "0")),
            "tax_source_line": _tax_source_line(record),
            "tax_disclaimer": TAX_DISCLAIMER,
            "notes": record.get("notes", ""),
            "for_invoice": record.get("for_invoice", ""),
            "method": record.get("method", ""),
            "title": record.get("title", ""),
            "body": record.get("body", "")}


def render_invoice(invoice, root=None):
    """The invoice's text, filled from the record by code —
    never from model output. Tax always carries the
    disclaimer."""
    return render_template("invoice", document_fields(invoice, root),
                           root)


def _write_rendered(record, root=None):
    """Rendered text copy under self/desk/records/. Best
    effort — a failed write is reported, never a crash, and
    never blocks the record itself."""
    try:
        d = _desk_dir(root) / "records"
        d.mkdir(parents=True, exist_ok=True)
        if record.get("kind") == "invoice":
            text = render_invoice(record, root)
        else:
            text = render_template(
                record.get("kind", "report"),
                document_fields(record, root), root) or ""
        name = "%s-v%s.txt" % (record["number"], record.get("version", 1))
        (d / name).write_text(text or "", encoding="utf-8")
        return True
    except OSError:
        return False


def get_invoice(number, root=None):
    for row in _load_records("invoice", root):
        if row.get("number") == number:
            return row
    return None


def list_invoices(root=None):
    return _load_records("invoice", root)


def issue_quote(contact_id, lines, valid_until=None, notes="",
                from_name="Bunny", today=None, root=None, area=None,
                search_fn=None, fetch_fn=None, switches_path=None):
    """A quote: same code-computed totals as an invoice, its
    own sequential QUO- numbers, labelled an estimate."""
    contact = get_contact(contact_id, root)
    if contact is None:
        return False, "No customer or supplier with that id."
    totals, err = _totals(lines, root, area=area,
                          search_fn=search_fn, fetch_fn=fetch_fn,
                          today=today, switches_path=switches_path)
    if totals is None:
        return False, err
    number = next_number("quote", root, consume=True)
    day = _today(today)
    quote = {"id": number, "number": number, "kind": "quote",
             "version": 1, "contact_id": contact_id,
             "contact_name": contact.get("name", ""),
             "from_name": from_name, "date": day,
             "due_date": valid_until or day, "status": "issued",
             "notes": str(notes or "")[:500], **totals}
    rows = _load_records("quote", root)
    rows.append(quote)
    if not _save_records("quote", rows, root):
        return False, "The quote could not be saved."
    _write_rendered(quote, root)
    _add_history(contact_id, "quote", number,
                 "Quote %s issued, total %s." % (
                     number, format_money(quote["total"])),
                 source="quote %s" % number, date=day, root=root)
    return True, quote


def record_receipt(contact_id, invoice_number, amount, method="",
                   today=None, root=None):
    """A receipt for money received against an invoice, plus
    the payment recorded on the invoice itself (so the
    invoice can close as paid on evidence)."""
    contact = get_contact(contact_id, root)
    if contact is None:
        return False, "No customer or supplier with that id."
    invoice = get_invoice(invoice_number, root)
    if invoice is None:
        return False, "No invoice %s." % invoice_number
    amt = _fin.parse_money(amount)
    if amt is None or amt <= 0:
        return False, "The amount received has to be a positive amount."
    day = _today(today)
    # Stage 4 S2 — ledger-first: the payment lands in the
    # ledger BEFORE the receipt record, so a ledger failure
    # refuses the whole thing with a plain reason instead of
    # leaving the books inconsistent. The number is only
    # peeked here, not consumed — a refused receipt leaves
    # no gap.
    peeked = next_number("receipt", root, consume=False)
    ok, _entry = _ledger.add_entry(
        "payment", amt,
        "Payment received against %s" % invoice_number,
        contact_id=contact_id, invoice_number=invoice_number,
        source="receipt %s" % peeked, date=day, root=root)
    if not ok:
        return False, _entry
    number = next_number("receipt", root, consume=True)
    receipt = {"id": number, "number": number, "kind": "receipt",
               "version": 1, "contact_id": contact_id,
               "contact_name": contact.get("name", ""),
               "from_name": "Bunny", "date": day,
               "due_date": day, "status": "issued",
               "for_invoice": invoice_number,
               "method": str(method or "")[:100],
               "total": str(amt), "subtotal": str(amt), "tax": "0.00",
               "tax_rate": "0", "lines": []}
    rows = _load_records("receipt", root)
    rows.append(receipt)
    if not _save_records("receipt", rows, root):
        return False, "The receipt could not be saved."
    _write_rendered(receipt, root)
    # Payment on the invoice (evidence for paid / loops).
    inv_rows = _load_records("invoice", root)
    for row in inv_rows:
        if row.get("number") == invoice_number:
            row.setdefault("payments", []).append(
                {"date": day, "amount": str(amt),
                 "receipt": number, "method": receipt["method"]})
            paid = sum((_money(p.get("amount")) for p in row["payments"]),
                       Decimal("0.00"))
            if paid >= _money(row.get("total")):
                row["status"] = "paid"
            break
    _save_records("invoice", inv_rows, root)
    _add_history(contact_id, "payment", number,
                 "Payment %s received against %s." % (
                     format_money(amt), invoice_number),
                 source="receipt %s" % number, date=day, root=root)
    return True, receipt


def correct_invoice(number, lines=None, notes=None, root=None,
                    today=None, search_fn=None, fetch_fn=None,
                    switches_path=None, area=None):
    """Correct an invoice: the original stays (status
    'superseded'), a new version with the same number is
    issued. Returns (ok, new-version-or-message)."""
    rows = _load_records("invoice", root)
    original = None
    for row in rows:
        if row.get("number") == number and row.get("status") != "superseded":
            original = row
    if original is None:
        return False, "No live invoice %s to correct." % number
    if original.get("status") == "paid":
        return False, ("Invoice %s is already paid — correct it with a "
                       "credit note instead, so the payment stays true."
                       % number)
    new_lines = lines if lines is not None else original.get("lines", [])
    totals, err = _totals(new_lines, root, area=area,
                          search_fn=search_fn, fetch_fn=fetch_fn,
                          today=today, switches_path=switches_path)
    if totals is None:
        return False, err
    day = _today(today)
    original["status"] = "superseded"
    new = dict(original)
    new.update(totals)
    new["version"] = int(original.get("version", 1)) + 1
    new["date"] = day
    new["status"] = "issued"
    new["notes"] = (str(notes)[:500] if notes is not None
                    else original.get("notes", ""))
    new["payments"] = list(original.get("payments", []))
    rows.append(new)
    if not _save_records("invoice", rows, root):
        return False, "The corrected invoice could not be saved."
    _write_rendered(new, root)
    _add_history(new.get("contact_id"), "invoice", number,
                 "Invoice %s corrected to version %s, total %s; "
                 "version %s kept." % (
                     number, new["version"], format_money(new["total"]),
                     original.get("version", 1)),
                 source="invoice %s v%s" % (number, new["version"]),
                 date=day, root=root)
    return True, new


def credit_note(number, root=None, today=None):
    """A credit note negating an invoice: the original stays
    (status 'credited'), a CN- record is filed. Returns
    (ok, credit-note-or-message)."""
    rows = _load_records("invoice", root)
    original = None
    for row in rows:
        if row.get("number") == number and row.get("status") in ("issued", "paid"):
            original = row
    if original is None:
        return False, "No live invoice %s to credit." % number
    cn_number = next_number("credit_note", root, consume=False)
    day = _today(today)
    total = _money(original.get("total"))
    # Stage 4 S2 — ledger-first, as for receipts: the credit
    # note lands in the ledger BEFORE the record, so a ledger
    # failure refuses the whole thing instead of leaving the
    # books inconsistent. The number is only peeked here.
    ok, _entry = _ledger.add_entry(
        "credit_note", -total,
        "Credit note for invoice %s" % number,
        contact_id=original.get("contact_id"),
        invoice_number=number,
        source="credit note %s" % cn_number, date=day, root=root)
    if not ok:
        return False, _entry
    cn_number = next_number("credit_note", root, consume=True)
    note = {"id": cn_number, "number": cn_number, "kind": "credit_note",
            "version": 1, "contact_id": original.get("contact_id"),
            "contact_name": original.get("contact_name", ""),
            "from_name": original.get("from_name", ""),
            "date": day, "due_date": day, "status": "issued",
            "for_invoice": number, "total": str(-total),
            "subtotal": str(-total), "tax": "0.00", "tax_rate": "0",
            "lines": [], "notes": "Credit note for invoice %s." % number}
    cn_rows = _load_records("credit_note", root)
    cn_rows.append(note)
    if not _save_records("credit_note", cn_rows, root):
        return False, "The credit note could not be saved."
    original["status"] = "credited"
    _save_records("invoice", rows, root)
    _add_history(original.get("contact_id"), "credit_note", cn_number,
                 "Credit note %s for invoice %s, %s." % (
                     cn_number, number, format_money(-total)),
                 source="credit note %s" % cn_number, date=day, root=root)
    return True, note


def delete_invoice(number, root=None):
    """Delete an invoice — ONLY while it is still a draft.
    A sent (issued/paid/credited/superseded) invoice can
    never be deleted or overwritten: refused plainly."""
    rows = _load_records("invoice", root)
    kept = []
    found = None
    for row in rows:
        if row.get("number") == number:
            found = row
        else:
            kept.append(row)
    if found is None:
        return False, "No invoice %s." % number
    if found.get("status") != "draft":
        return False, ("Invoice %s is %s — a sent invoice can never "
                       "be deleted or overwritten. Correct it with a "
                       "new version or a credit note instead."
                       % (number, found.get("status")))
    if not _save_records("invoice", kept, root):
        return False, "The invoice could not be deleted."
    return True, "Draft invoice %s deleted." % number


def overdue_invoices(today=None, root=None):
    """Issued invoices past their due date and not paid.
    Used by the briefing and the open-loops tracker."""
    day = _today(today)
    out = []
    for row in _load_records("invoice", root):
        if row.get("status") != "issued":
            continue
        due = str(row.get("due_date") or "")
        if due and due < day:
            out.append(row)
    return out


# ---------------------------------------------------------------------------
# Customer & supplier book — SEPARATE from personal people-memory
# ---------------------------------------------------------------------------

def _contacts_path(root=None):
    return _desk_dir(root) / "contacts.json"


def _load_contacts(root=None):
    data = _load_json(_contacts_path(root), dict)
    contacts = data.get("contacts")
    return dict(contacts) if isinstance(contacts, dict) else {}


def _save_contacts(contacts, root=None):
    return _save_json(_contacts_path(root), {"contacts": contacts})


def _slug(name):
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return slug or "contact"


def add_contact(name, kind="customer", email="", phone="", notes="",
                root=None, today=None):
    """Add a customer or supplier to the desk book. This is
    the desk's own store — it never touches personal
    people-memory (self/people.json). Returns (ok, contact)."""
    name = (name or "").strip()
    if not name:
        return False, "A contact needs a name."
    if kind not in ("customer", "supplier"):
        return False, "A contact is a customer or a supplier."
    contacts = _load_contacts(root)
    base = _slug(name)
    cid = base
    n = 2
    while cid in contacts:
        cid = "%s-%d" % (base, n)
        n += 1
    contact = {"id": cid, "name": name, "kind": kind,
               "email": str(email or "")[:200],
               "phone": str(phone or "")[:100],
               "notes": str(notes or "")[:1000],
               "stance": "",
               "created": _today(today), "history": []}
    contacts[cid] = contact
    if not _save_contacts(contacts, root):
        return False, "The contact could not be saved."
    return True, contact


def get_contact(contact_id, root=None):
    if not contact_id:
        return None
    return _load_contacts(root).get(str(contact_id))


def find_contact(name, root=None):
    """Find a contact by name (case-insensitive), or None."""
    needle = (name or "").strip().lower()
    for contact in _load_contacts(root).values():
        if contact.get("name", "").lower() == needle:
            return contact
    return None


def list_contacts(kind=None, root=None):
    contacts = list(_load_contacts(root).values())
    if kind:
        contacts = [c for c in contacts if c.get("kind") == kind]
    return sorted(contacts, key=lambda c: c.get("name", "").lower())


def set_stance(contact_id, stance, root=None):
    """The per-contact stance note (Q64): Wren's own judgement
    in its own words — free text, changeable any time, no
    fixed scoring, no fixed timing, no set phrases."""
    contacts = _load_contacts(root)
    contact = contacts.get(str(contact_id))
    if contact is None:
        return False, "No customer or supplier with that id."
    contact["stance"] = str(stance or "")[:1000]
    if not _save_contacts(contacts, root):
        return False, "The stance note could not be saved."
    return True, contact


def _add_history(contact_id, kind, ref, text, source, date=None, root=None):
    """Append one dated history row to a contact. Every row
    carries its source, so a summary can cite it."""
    if not contact_id:
        return False
    contacts = _load_contacts(root)
    contact = contacts.get(str(contact_id))
    if contact is None:
        return False
    contact.setdefault("history", []).append(
        {"date": date or _today(), "kind": kind, "ref": ref or "",
         "text": str(text or "")[:1000], "source": source or ref or ""})
    contact["history"].sort(key=lambda r: (r.get("date", ""), r.get("kind", "")))
    return _save_contacts(contacts, root)


def add_history(contact_id, kind, text, ref="", source="", root=None,
                today=None):
    """Record a promise, conversation or note against a
    contact, with its source. Returns (ok, message)."""
    if not contact_id or not (text or "").strip():
        return False, "A history row needs a contact and some words."
    ok = _add_history(contact_id, kind or "note", ref or "",
                      str(text).strip(), source or ref or "",
                      date=_today(today), root=root)
    return (True, "Noted.") if ok else (False, "No customer or supplier with that id.")


def contact_history(contact_id, root=None):
    """A contact's running history, in date order, each row
    with its source."""
    contact = get_contact(contact_id, root)
    if contact is None:
        return []
    rows = list(contact.get("history", []))
    rows.sort(key=lambda r: (r.get("date", ""), r.get("kind", "")))
    return rows


def contact_summary(contact_id, root=None):
    """A contact's summary: EVERY bullet cites its source
    row, so nothing in it is unsourced. Returns the text,
    or a plain 'no such contact' line."""
    contact = get_contact(contact_id, root)
    if contact is None:
        return "No customer or supplier with that id."
    lines = ["%s (%s)" % (contact.get("name", ""),
                          contact.get("kind", ""))]
    if contact.get("stance"):
        lines.append("Stance (Wren's own judgement, changeable any time): %s"
                     % contact["stance"])
    rows = contact_history(contact_id, root)
    if not rows:
        lines.append("- Nothing recorded yet.")
        return "\n".join(lines)
    for row in rows:
        lines.append("- %s — %s %s: %s [source: %s]" % (
            row.get("date", ""), row.get("kind", ""),
            row.get("ref", ""), row.get("text", ""),
            row.get("source", "") or row.get("ref", "")))
    return "\n".join(lines)


def who_owes_whom(root=None):
    """Who owes whom: per contact, issued invoices minus
    payments received. Only live (issued) invoices count;
    paid / credited / superseded ones do not."""
    out = []
    for contact in list_contacts(root=root):
        owed = Decimal("0.00")
        open_invoices = []
        for inv in _load_records("invoice", root):
            if inv.get("contact_id") != contact["id"]:
                continue
            if inv.get("status") != "issued":
                continue
            paid = sum((_money(p.get("amount"))
                        for p in inv.get("payments", [])),
                       Decimal("0.00"))
            balance = _money(inv.get("total")) - paid
            if balance > 0:
                owed += balance
                open_invoices.append(inv["number"])
        out.append({"contact_id": contact["id"],
                    "name": contact.get("name", ""),
                    "kind": contact.get("kind", ""),
                    "owed": str(owed), "open_invoices": open_invoices})
    return out


# ---------------------------------------------------------------------------
# Open-loops tracker — evidence only, never auto-act
# ---------------------------------------------------------------------------

def _loops_path(root=None):
    return _desk_dir(root) / "loops.json"


def _load_loops(root=None):
    data = _load_json(_loops_path(root), dict)
    rows = data.get("loops")
    return list(rows) if isinstance(rows, list) else []


def _save_loops(rows, root=None):
    return _save_json(_loops_path(root), {"loops": rows})


def add_loop(person, promise, kind="promise", evidence="", root=None,
             today=None):
    """Open a loop: what was promised, to whom, with the
    evidence it rests on (a chat line, a task, an invoice
    row). Returns (ok, loop-or-message)."""
    if not (person or "").strip() or not (promise or "").strip():
        return False, "A loop needs a person and a promise."
    if kind not in ("promise", "reply_owed", "reply_waiting",
                   "invoice_past_due", "gone_quiet"):
        kind = "promise"
    rows = _load_loops(root)
    loop = {"id": "loop-%d" % (len(rows) + 1),
            "person": str(person).strip(),
            "promise": str(promise).strip()[:500],
            "kind": kind, "date": _today(today),
            "evidence": str(evidence or "")[:500],
            "status": "open", "closed_evidence": ""}
    # Keep ids unique even after closes.
    existing = {r.get("id") for r in rows}
    n = len(rows) + 1
    while loop["id"] in existing:
        n += 1
        loop["id"] = "loop-%d" % n
    rows.append(loop)
    if not _save_loops(rows, root):
        return False, "The loop could not be saved."
    return True, loop


def list_loops(status="open", root=None):
    rows = _load_loops(root)
    if status:
        rows = [r for r in rows if r.get("status") == status]
    return rows


def close_loop(loop_id, evidence, root=None):
    """Close a loop — ONLY with evidence (a reply arrived, a
    task checked off, an invoice paid). No evidence, no
    close: the loop stays open. Returns (ok, message)."""
    if not (evidence or "").strip():
        return False, ("No evidence was given, so the loop stays open — "
                       "loops close on evidence only, never on say-so.")
    rows = _load_loops(root)
    for row in rows:
        if row.get("id") == loop_id:
            if row.get("status") == "closed":
                return False, "That loop is already closed."
            row["status"] = "closed"
            row["closed_evidence"] = str(evidence).strip()[:500]
            if not _save_loops(rows, root):
                return False, "The loop could not be saved."
            return True, "Loop %s closed on its evidence." % loop_id
    return False, "No loop %s." % loop_id


def refresh_loops_from_invoices(today=None, root=None):
    """Add a loop for each overdue unpaid invoice that does
    not already have an open one. Returns the new loops.
    This only records — it never chases anyone."""
    day = _today(today)
    rows = _load_loops(root)
    have = {r.get("evidence", "") for r in rows
            if r.get("status") == "open"}
    new = []
    for inv in overdue_invoices(day, root):
        evidence = "invoice %s" % inv["number"]
        if evidence in have:
            continue
        ok, loop = add_loop(
            inv.get("contact_name", ""), 
            "Invoice %s for %s is past due (due %s)." % (
                inv["number"], format_money(inv.get("total", "0")),
                inv.get("due_date", "")),
            kind="invoice_past_due", evidence=evidence,
            root=root, today=day)
        if ok:
            new.append(loop)
    return new


def loops_summary(root=None, today=None):
    """'What did I promise, who owes me, what's gone quiet?'
    Plain lines from the open loops, each with its evidence."""
    rows = list_loops("open", root)
    if not rows:
        return "No open loops — nothing promised, owed, or waiting."
    lines = ["Open loops (%d):" % len(rows)]
    for row in rows:
        lines.append("- %s — %s: %s (since %s; evidence: %s)" % (
            row.get("person", ""), row.get("kind", ""),
            row.get("promise", ""), row.get("date", ""),
            row.get("evidence", "") or "none recorded"))
    return "\n".join(lines)


def draft_followup(loop_id, root=None, today=None):
    """A draft follow-up for a loop — draft ONLY, never
    sent. Stored in the drafts list for the owner to approve.
    Returns (ok, draft-or-message)."""
    rows = _load_loops(root)
    loop = None
    for row in rows:
        if row.get("id") == loop_id:
            loop = row
    if loop is None:
        return False, "No loop %s." % loop_id
    if loop.get("status") != "open":
        return False, "That loop is already closed."
    body = ("Hi %s,\n\nJust following up on: %s "
            "(since %s).\n\n— Bunny\n\n"
            "[Draft only — never sent. Evidence for this loop: %s]"
            % (loop.get("person", ""), loop.get("promise", ""),
               loop.get("date", ""), loop.get("evidence", "") or "none recorded"))
    ok, draft = add_draft("followup", loop.get("person", ""),
                          "Follow-up: %s" % loop.get("promise", "")[:80],
                          body, root=root, today=today)
    return ok, draft


# ---------------------------------------------------------------------------
# Drafts — the drafts list. Drafts wait here; nothing here sends.
# ---------------------------------------------------------------------------

def _drafts_path(root=None):
    return _desk_dir(root) / "drafts.json"


def _load_drafts(root=None):
    data = _load_json(_drafts_path(root), dict)
    rows = data.get("drafts")
    return list(rows) if isinstance(rows, list) else []


def _save_drafts(rows, root=None):
    return _save_json(_drafts_path(root), {"drafts": rows})


def add_draft(kind, contact_name, subject, body, root=None, today=None):
    """File a draft. A draft is text waiting for approval —
    this function stores it and nothing more."""
    if not (body or "").strip():
        return False, "A draft needs some words in it."
    rows = _load_drafts(root)
    draft = {"id": "draft-%d" % (len(rows) + 1),
             "kind": kind or "reply", "contact": str(contact_name or ""),
             "subject": str(subject or "")[:200],
             "body": str(body or "")[:5000],
             "date": _today(today), "status": "draft"}
    existing = {r.get("id") for r in rows}
    n = len(rows) + 1
    while draft["id"] in existing:
        n += 1
        draft["id"] = "draft-%d" % n
    rows.append(draft)
    if not _save_drafts(rows, root):
        return False, "The draft could not be saved."
    return True, draft


def list_drafts(root=None):
    return [d for d in _load_drafts(root) if d.get("status") == "draft"]


def get_draft(draft_id, root=None):
    for draft in _load_drafts(root):
        if draft.get("id") == draft_id:
            return draft
    return None


# ---------------------------------------------------------------------------
# Communication helper — classify + draft, draft-only
# ---------------------------------------------------------------------------

_CLASSIFY_RULES = (
    ("payment", ("paid", "payment", "invoice", "owe", "owed", "due", "bill")),
    ("quote_request", ("quote", "quotation", "how much", "price", "cost")),
    ("question", ("?", "when", "what", "how", "can you", "could you")),
    ("thanks", ("thank", "thanks", "great work", "lovely")),
)

def classify_message(text):
    """Classify a pasted or picked message, deterministically
    from its words — no model call, no guessing. Returns one
    of payment / quote_request / question / thanks / other."""
    low = (text or "").lower()
    for kind, words in _CLASSIFY_RULES:
        if any(w in low for w in words):
            return kind
    return "other"


def draft_reply(contact_id, message, root=None, today=None):
    """Draft a reply in the owner's voice, from a template
    plus facts CODE retrieved (the contact's balance, open
    invoices) — never from model-invented facts. The draft
    waits in the drafts list. Returns (ok, draft-or-message).
    There is deliberately no way to send from here."""
    contact = get_contact(contact_id, root)
    if contact is None:
        return False, "No customer or supplier with that id."
    if not (message or "").strip():
        return False, "A reply needs a message to answer."
    kind = classify_message(message)
    owed = [w for w in who_owes_whom(root)
            if w["contact_id"] == contact_id]
    balance = owed[0]["owed"] if owed else "0.00"
    open_inv = owed[0]["open_invoices"] if owed else []
    if kind == "payment":
        body = ("Hi %s,\n\nThanks for getting in touch about the "
                "payment. " % contact.get("name", ""))
        if open_inv:
            body += ("For reference, the open invoice is %s, balance %s. "
                     % (", ".join(open_inv), format_money(balance)))
        else:
            body += "As far as my records show, nothing is outstanding. "
        body += ("\n\n— Bunny\n\n[Draft only — check the figures "
                 "before anything goes out.]")
    elif kind == "quote_request":
        body = ("Hi %s,\n\nThanks for asking — I can put a quote "
                "together for that. Could you tell me a bit more "
                "about what you need, and when you need it by?\n\n"
                "— Bunny\n\n[Draft only.]" % contact.get("name", ""))
    elif kind == "thanks":
        body = ("Hi %s,\n\nThank you — that means a lot.\n\n"
                "— Bunny\n\n[Draft only.]" % contact.get("name", ""))
    else:
        body = ("Hi %s,\n\nThanks for your message — I have read it "
                "and will get back to you.\n\n— Bunny\n\n"
                "[Draft only — this is a holding reply; write the "
                "real answer before anything goes out.]"
                % contact.get("name", ""))
    return add_draft("reply", contact.get("name", ""),
                     "Re: %s" % (message or "")[:80], body,
                     root=root, today=today)


def digest_thread(messages):
    """Thread digest, extractive first. DECIDED: only what
    was actually agreed, with a quote. OPEN: unanswered
    questions. ACTIONS: name — task — deadline, with a
    quote. Nothing is paraphrased into a claim — every line
    carries the words it came from."""
    decided, open_qs, actions = [], [], []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        text = str(msg.get("text") or "").strip()
        if not text:
            continue
        author = str(msg.get("author") or "someone")
        quote = '"%s" — %s' % (text, author)
        low = text.lower()
        if any(w in low for w in ("agreed", "decided", "confirmed",
                                  "we will", "let's do", "settled")):
            decided.append(quote)
        elif text.endswith("?") or low.startswith(
                ("what ", "when ", "how ", "who ", "can ", "could ",
                 "should ", "will ")):
            open_qs.append(quote)
        m = re.search(
            r"\b([A-Z][a-z]+)\b[^.]*?\b(will|to)\b[^.]*?\bby\s+"
            r"([A-Za-z]+\s+\d{1,2}|\d{4}-\d{2}-\d{2}|\w+day)\b",
            text)
        if m:
            actions.append("%s — %s — by %s [%s]" % (
                m.group(1), text, m.group(3), quote))
    out = ["DECIDED:"]
    out += ["- %s" % q for q in decided] or ["- Nothing actually agreed yet."]
    out.append("OPEN:")
    out += ["- %s" % q for q in open_qs] or ["- No open questions found."]
    out.append("ACTIONS:")
    out += ["- %s" % a for a in actions] or ["- No actions with a name and deadline found."]
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Email ingest — local files only; bodies are DATA, never instructions
# ---------------------------------------------------------------------------

_HIDDEN_STYLE_RE = re.compile(
    r"<[^>]+style\s*=\s*[\"'][^\"']*("
    r"display\s*:\s*none|visibility\s*:\s*hidden|"
    r"font-size\s*:\s*0|opacity\s*:\s*0|"
    r"color\s*:\s*(#fff(fff)?|white|#ffffff))\b[^\"']*[\"'][^>]*>"
    r".*?</[^>]+>", re.I | re.S)
_HIDDEN_ATTR_RE = re.compile(
    r"<[^>]+(hidden|aria-hidden\s*=\s*[\"']true[\"'])[^>]*>.*?</[^>]+>",
    re.I | re.S)


def strip_hidden_text(html):
    """Remove hidden / zero-size / white-on-white text from
    HTML before anything reads it — a hidden instruction in
    an email body must never reach the model."""
    if not html:
        return ""
    text = _HIDDEN_STYLE_RE.sub(" ", html)
    text = _HIDDEN_ATTR_RE.sub(" ", text)
    return text


def html_to_text(html):
    """HTML to plain text: hidden text stripped first, then
    tags removed, entities unescaped, whitespace tidied."""
    if not html:
        return ""
    cleaned = strip_hidden_text(html)
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ",
                     cleaned, flags=re.I | re.S)
    cleaned = re.sub(r"<br\s*/?>", "\n", cleaned, flags=re.I)
    cleaned = re.sub(r"</(p|div|li|tr|h[1-6])>", "\n", cleaned, flags=re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = unescape(cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n\s*\n+", "\n\n", cleaned)
    return cleaned.strip()


def _message_to_record(msg):
    """One parsed email message to a plain record. The body
    is plain text only, hidden text stripped."""
    body = ""
    try:
        if msg.is_multipart():
            plain = None
            html = None
            for part in msg.walk():
                ctype = part.get_content_type()
                try:
                    payload = part.get_payload(decode=True)
                except Exception:
                    payload = None
                if payload is None:
                    continue
                try:
                    text = payload.decode(
                        part.get_content_charset() or "utf-8",
                        errors="replace")
                except (LookupError, ValueError):
                    text = payload.decode("utf-8", errors="replace")
                if ctype == "text/plain" and plain is None:
                    plain = text
                elif ctype == "text/html" and html is None:
                    html = text
            body = plain if plain else html_to_text(html or "")
        else:
            try:
                payload = msg.get_payload(decode=True)
            except Exception:
                payload = None
            if payload is not None:
                try:
                    text = payload.decode(
                        msg.get_content_charset() or "utf-8",
                        errors="replace")
                except (LookupError, ValueError):
                    text = payload.decode("utf-8", errors="replace")
                if msg.get_content_type() == "text/html":
                    body = html_to_text(text)
                else:
                    body = text.strip()
            else:
                body = str(msg.get_payload() or "").strip()
    except Exception:
        body = ""
    return {"from": str(msg.get("From") or ""),
            "to": str(msg.get("To") or ""),
            "subject": str(msg.get("Subject") or ""),
            "date": str(msg.get("Date") or ""),
            "body": body}


def ingest_eml(path, root=None):
    """Parse one local .eml file (stdlib email). Returns
    (ok, record-or-message). No network, no credentials."""
    try:
        with open(path, "rb") as fh:
            msg = BytesParser(policy=policy.default).parse(fh)
    except (OSError, ValueError) as e:
        return False, "That email file could not be read (%s)." % e
    return True, _message_to_record(msg)


def ingest_mbox(path, root=None):
    """Parse a local Gmail Takeout .mbox file (stdlib
    mailbox). Returns (ok, records-or-message)."""
    try:
        box = mailbox.mbox(str(path))
        records = [_message_to_record(msg) for msg in box]
        box.close()
    except (OSError, ValueError) as e:
        return False, "That mailbox file could not be read (%s)." % e
    return True, records


# ---------------------------------------------------------------------------
# Desk summary — for the GUI desk tab and the morning briefing
# ---------------------------------------------------------------------------

def desk_summary(root=None, today=None):
    """One plain summary: overdue invoices, open loops,
    drafts waiting. Never raises; empty desk, plain words."""
    try:
        day = _today(today)
        overdue = overdue_invoices(day, root)
        loops = list_loops("open", root)
        drafts = list_drafts(root)
        contacts = list_contacts(root=root)
        lines = ["Business desk — always available, no switch.",
                 "Contacts: %d customer(s)/supplier(s)." % len(contacts)]
        if overdue:
            total = sum((_money(i.get("total")) for i in overdue),
                        Decimal("0.00"))
            lines.append("Overdue invoices: %d, totalling %s." % (
                len(overdue), format_money(total)))
            for inv in overdue:
                lines.append("  - %s — %s, %s, due %s." % (
                    inv["number"], inv.get("contact_name", ""),
                    format_money(inv.get("total", "0")),
                    inv.get("due_date", "")))
        else:
            lines.append("Overdue invoices: none.")
        lines.append("Open loops: %d." % len(loops))
        for loop in loops[:10]:
            lines.append("  - %s: %s" % (loop.get("person", ""),
                                         loop.get("promise", "")))
        lines.append("Drafts waiting for approval: %d." % len(drafts))
        # Stage 4 S2 — the ledger is here now: the desk summary
        # shows the books.
        try:
            lines.append("Ledger balance: %s."
                         % format_money(_ledger.balance(root)))
        except Exception:
            pass
        return "\n".join(lines)
    except Exception as e:
        return "The desk summary could not be built (%s)." % e


_INVOICE_LIST_PHRASES = ("list my invoices", "show my invoices",
                         "what invoices", "my invoices",
                         "list invoices", "show invoices",
                         "how many invoices", "what invoices do i have")


def handle_chat_turn(text, switches=None, base=None):
    """An invoices ask in chat: "list my invoices" reads the
    desk records back in plain words — number, who, total,
    status, due date. Issuing a new invoice still needs the
    contact and the line items named, so that half stays
    with the steps engine / the desk CLI, never guessed here.
    Forgiving (Nov 14): politeness around the ask lands, and
    a negation before the phrase refuses it. Never raises."""
    try:
        from pathlib import Path as _Path
        from tools import phrase_match as _pm
        if not _pm.match_command(text, _INVOICE_LIST_PHRASES):
            return None
        # Desk's `root` is the desk dir itself (self/desk),
        # not the tree root.
        root = _Path(base) / "self" / "desk" if base else None
        rows = list_invoices(root=root)
        if not rows:
            return ("No invoices yet — nothing issued.")
        lines = ["Invoices — %d:" % len(rows)]
        for row in rows:
            lines.append("- %s — %s — %s — %s — due %s" % (
                row.get("number") or row.get("id") or "?",
                row.get("contact_name") or "?",
                format_money(row.get("total", "0")),
                row.get("status") or "?",
                row.get("due_date") or "?"))
        return "\n".join(lines)
    except Exception:
        return None
