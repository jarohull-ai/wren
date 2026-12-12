"""Tests for Stage 4 S2: the desk tax lookup (tools/desk.py),
as corrected in Stage 5 S0 (Bunny, Nov 12 ~15:31 — ask-or-
lookup, always).

The desk ALWAYS looks up the current tax rate for the area
when it needs one (Bunny, Nov 12 ~05:53) — a web lookup at
invoice time, source + date labelled on the invoice — and
falls back to the stored rate, said plainly, when it cannot.
Never invents a rate; never presents a stored rate as fresh.

The AREA is never a stored setting: whoever needs a rate
passes the area for THIS call — the owner says it, or Wren
looks it up from what it can find — and a call with no area
says plainly to ask the owner. Changeable information is
never set permanently. All lookups here use fake search/fetch
functions and a tmp switches file (the real tree's network
switch is OFF, so the real gate would block) — no test
touches the network.
"""

import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import desk

GOV_URL = "https://revenue.louisiana.gov/tax-rates"
GOV_TEXT = ("The Louisiana Department of Revenue sets the state "
            "sales tax rate. The combined sales tax rate for "
            "Jefferson Parish is 9.45%. Parish and local rates "
            "are included in that figure.")


def _root(tmp_path):
    root = tmp_path / "desk"
    root.mkdir()
    desk.ensure_templates(root)
    ok, _ = desk.set_tax_rate("0.20", root)
    assert ok
    return root


def _switches(tmp_path, network=True):
    path = tmp_path / "switches.json"
    path.write_text(json.dumps(
        {"master": True, "network": network}),
        encoding="utf-8")
    return str(path)


def _search_ok(results=None):
    calls = []

    def search(query):
        calls.append(query)
        return {"ok": True, "query": query,
                "results": results if results is not None else [
                    {"title": "Tax rates", "url": GOV_URL,
                     "snippet": "sales tax rate 9.45%"}]}
    search.calls = calls
    return search


def _fetch_ok(text=GOV_TEXT):
    calls = []

    def fetch(url):
        calls.append(url)
        return {"ok": True, "title": "Tax rates", "url": url,
                "text": text, "fetched_date": "2026-11-12",
                "source": "revenue.louisiana.gov", "truncated": False}
    fetch.calls = calls
    return fetch


def test_no_area_means_ask_the_owner(tmp_path):
    # No area given: the stored rate, said plainly, and the
    # call says what it needs — the owner to be asked which
    # parish or city this is for. Nothing is stored for next
    # time; the next call asks again.
    root = _root(tmp_path)
    out = desk.lookup_tax_rate(root, switches_path=_switches(tmp_path))
    assert out["rate"] == Decimal("0.20")
    assert out["fresh"] is False
    assert out["needs"] == "area"
    assert "ask the owner" in out["note"]
    assert desk._load_tax(root).get("area") is None


def test_fresh_lookup_from_an_official_source(tmp_path):
    root = _root(tmp_path)
    search = _search_ok()
    fetch = _fetch_ok()
    out = desk.lookup_tax_rate(
        root, area="Jefferson Parish", search_fn=search,
        fetch_fn=fetch, switches_path=_switches(tmp_path))
    assert out["fresh"] is True
    assert out["rate"] == Decimal("0.0945")
    assert out["source"] == GOV_URL
    # The lookup stamps TODAY's date — the day it ran, not a
    # fixed day (a hard-coded date here broke the suite the
    # first time it ran past midnight).
    assert out["date"] == date.today().isoformat()
    assert "Jefferson Parish sales tax rate" in search.calls[0]
    assert fetch.calls == [GOV_URL]
    # The stored rate is updated to the fresh one.
    assert desk.get_tax_rate(root) == Decimal("0.0945")
    # And the second lookup today FOR THE SAME AREA reuses it
    # without a new search.
    out2 = desk.lookup_tax_rate(
        root, area="Jefferson Parish", search_fn=search,
        fetch_fn=fetch, switches_path=_switches(tmp_path))
    assert out2["fresh"] is True
    assert len(search.calls) == 1


def test_invoice_carries_the_source_and_renders_it(tmp_path):
    root = _root(tmp_path)
    ok, contact = desk.add_contact("Acme Bakery", kind="customer",
                                   root=root)
    assert ok
    ok, inv = desk.issue_invoice(
        contact["id"],
        [{"description": "Loaf delivery", "qty": 2,
          "unit_price": "10.00"}],
        due_date="2026-11-01", today="2026-11-12", root=root,
        area="Jefferson Parish",
        search_fn=_search_ok(), fetch_fn=_fetch_ok(),
        switches_path=_switches(tmp_path))
    assert ok, inv
    # 2 x $10.00 = $20.00, 9.45% tax = $1.89, total $21.89.
    assert Decimal(inv["subtotal"]) == Decimal("20.00")
    assert Decimal(inv["tax"]) == Decimal("1.89")
    assert Decimal(inv["total"]) == Decimal("21.89")
    assert inv["tax_rate_fresh"] is True
    assert inv["tax_rate_source"] == GOV_URL
    assert inv["tax_rate_date"] == "2026-11-12"
    text = desk.render_invoice(inv, root)
    assert "fresh lookup from %s, 2026-11-12" % GOV_URL in text
    assert "Tax (9.45%): $1.89" in text


def test_invoice_without_an_area_uses_the_stored_rate_plainly(tmp_path):
    root = _root(tmp_path)
    ok, contact = desk.add_contact("Acme Bakery", kind="customer",
                                   root=root)
    assert ok
    ok, inv = desk.issue_invoice(
        contact["id"],
        [{"description": "Loaf delivery", "qty": 2,
          "unit_price": "10.00"}],
        due_date="2026-11-01", today="2026-11-12", root=root)
    assert ok, inv
    assert Decimal(inv["tax"]) == Decimal("4.00")  # stored 20%
    assert inv["tax_rate_fresh"] is False
    text = desk.render_invoice(inv, root)
    assert "stored rate, not a fresh lookup" in text


def test_no_official_source_or_ambiguous_rate_falls_back(tmp_path):
    root = _root(tmp_path)
    # No .gov result at all.
    search = _search_ok(results=[
        {"title": "Rates", "url": "https://example.com/rates",
         "snippet": "9.45%"}])
    out = desk.lookup_tax_rate(
        root, area="Jefferson Parish", search_fn=search,
        fetch_fn=_fetch_ok(), switches_path=_switches(tmp_path))
    assert out["fresh"] is False
    assert out["rate"] == Decimal("0.20")
    assert "No official source" in out["note"]
    # Two different rates on the official page: ambiguous.
    search = _search_ok()
    fetch = _fetch_ok(
        "The sales tax rate is 9.45% in one parish and the sales "
        "tax rate is 8.45% in another parish.")
    out = desk.lookup_tax_rate(
        root, area="Jefferson Parish", search_fn=search,
        fetch_fn=fetch, switches_path=_switches(tmp_path))
    assert out["fresh"] is False
    assert out["rate"] == Decimal("0.20")
    assert "did not state one clear" in out["note"]
    # A failed search: stored, plainly.
    out = desk.lookup_tax_rate(
        root, area="Jefferson Parish",
        search_fn=lambda q: {"ok": False, "error": "offline",
                             "results": []},
        fetch_fn=_fetch_ok(), switches_path=_switches(tmp_path))
    assert out["fresh"] is False
    assert "could not reach the web" in out["note"]


def test_network_gate_blocks_the_lookup(tmp_path):
    root = _root(tmp_path)
    search = _search_ok()
    out = desk.lookup_tax_rate(
        root, area="Jefferson Parish", search_fn=search,
        fetch_fn=_fetch_ok(),
        switches_path=_switches(tmp_path, network=False))
    assert out["fresh"] is False
    assert out["rate"] == Decimal("0.20")
    assert search.calls == []  # never searched at all


def test_parse_tax_rate_rules():
    assert desk._parse_tax_rate(
        "The sales tax rate is 9.45%.") == Decimal("0.0945")
    assert desk._parse_tax_rate(
        "The sales tax rate is 9.45% and the sales tax rate is "
        "8.45%.") is None
    assert desk._parse_tax_rate(
        "The rate is 9.45% (no sales tax words nearby).") is None
    assert desk._parse_tax_rate(
        "The sales tax rate is 45%.") is None  # not credible
    assert desk._parse_tax_rate("") is None
    assert desk._parse_tax_rate(None) is None


def test_area_is_never_stored(tmp_path):
    # A fresh lookup for one area stores the RATE, and the
    # area only inside last_lookup as a record of what that
    # lookup was for — never as a setting. A lookup for a
    # DIFFERENT area is a new lookup, not the cache; and the
    # stored rate survives across areas.
    root = _root(tmp_path)
    search = _search_ok()
    desk.lookup_tax_rate(root, area="Jefferson Parish",
                         search_fn=search, fetch_fn=_fetch_ok(),
                         switches_path=_switches(tmp_path))
    assert desk.get_tax_rate(root) == Decimal("0.0945")
    assert desk._load_tax(root).get("area") is None
    assert desk._load_tax(root)["last_lookup"]["area"] \
        == "Jefferson Parish"
    # A different area searches again — the cache is per-area.
    out = desk.lookup_tax_rate(
        root, area="Orleans Parish", search_fn=search,
        fetch_fn=_fetch_ok(), switches_path=_switches(tmp_path))
    assert out["fresh"] is True
    assert len(search.calls) == 2
    assert "Orleans Parish sales tax rate" in search.calls[1]
    assert desk._load_tax(root).get("area") is None
    # And a call with no area at all still asks, even after
    # two fresh lookups — nothing was ever set.
    out = desk.lookup_tax_rate(root, switches_path=_switches(tmp_path))
    assert out["fresh"] is False
    assert out["needs"] == "area"


def test_quote_renders_the_real_tax_percent(tmp_path):
    # A rendered quote used to say "Tax (0%)" whatever the rate
    # was; the record's own rate is rendered now.
    root = _root(tmp_path)
    ok, contact = desk.add_contact("Acme Bakery", kind="customer",
                                   root=root)
    assert ok
    ok, quote = desk.issue_quote(
        contact["id"],
        [{"description": "Loaf delivery", "qty": 2,
          "unit_price": "10.00"}],
        valid_until="2026-12-01", today="2026-11-12", root=root)
    assert ok, quote
    rendered = (root / "records" / ("%s-v1.txt" % quote["number"]))
    text = rendered.read_text(encoding="utf-8")
    assert "Tax (20%): $4.00" in text
    assert "stored rate, not a fresh lookup" in text
