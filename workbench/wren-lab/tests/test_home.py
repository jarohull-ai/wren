"""Tests for Stage 3 also-in-stage: recipes / stock / local
calendar / translation (tools/home.py).

Everything here uses tmp dirs: no test writes into the tree's
self/. The calendar store is a plain JSON file; .ics is parsed
and written by hand (stdlib only).
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import home

BREAD = """Mix @flour{500%g} with @yeast{7%g} and @salt{10%g}
in a #bowl. Knead, then rest ~rise{60%minutes}.
Bake ~bake{30%minutes} at 200C."""

SOUP = """Simmer @carrots{3} and @onions{2} in a #pot
with @stock{1%litre}. Cook ~simmer{25%minutes}."""


# --- recipes: shopping list, quantities marked draft -----------------------

def test_recipe_parses_cooklang():
    parsed = home.parse_recipe(BREAD)
    names = [i["name"] for i in parsed["ingredients"]]
    assert names == ["flour", "yeast", "salt"]
    flour = parsed["ingredients"][0]
    assert flour["quantity"] == 500.0 and flour["unit"] == "g"
    assert "bowl" in parsed["cookware"]
    assert any(t["text"] == "bake" for t in parsed["timers"])


def test_meal_plan_to_shopping_list_marks_draft():
    result = home.meal_plan_to_shopping_list(
        {"Bread": BREAD, "Soup": SOUP},
        {"Monday": "Bread", "Tuesday": "Soup"})
    assert result["ok"], result
    assert result["items"]
    for item in result["items"]:
        assert item["draft"] is True
        assert "draft" in item["note"].lower()
    flour = next(i for i in result["items"] if i["name"] == "flour")
    assert flour["quantity"] == 500.0
    assert flour["unit"] == "g"


def test_pantry_subtracted_only_when_it_covers():
    result = home.meal_plan_to_shopping_list(
        {"Bread": BREAD}, {"Monday": "Bread"},
        pantry={"flour": 500.0, "salt": 2.0})
    assert result["ok"], result
    names = [i["name"] for i in result["items"]]
    assert "flour" not in names  # pantry covers it exactly
    salt = next(i for i in result["items"] if i["name"] == "salt")
    assert salt["quantity"] == 8.0  # 10g needed, 2g on hand


def test_unknown_recipe_in_plan_is_plain_error():
    result = home.meal_plan_to_shopping_list(
        {"Bread": BREAD}, {"Monday": "No Such Recipe"})
    assert not result["ok"]
    assert "no recipe" in result["error"]


def test_ingredient_without_quantity_listed_in_full():
    result = home.meal_plan_to_shopping_list(
        {"Plain": "Add @flour and stir."}, {"Monday": "Plain"})
    assert result["ok"], result
    flour = result["items"][0]
    assert flour["quantity"] is None
    assert "no quantity" in flour["note"]


# --- stock: one list shape, never auto-deletes -----------------------------

def test_stock_item_shows_last_updated(tmp_path):
    path = str(tmp_path / "stock.json")
    ok, item = home.add_stock_item(
        path, "Flour", 2, unit="kg", location="pantry",
        best_before="2026-12-01")
    assert ok, item
    assert item["last_updated"]  # every item shows it
    assert item["product"] == "Flour"
    assert item["location"] == "pantry"
    listed = home.list_stock(path)
    assert len(listed) == 1
    assert listed[0]["last_updated"] == item["last_updated"]


def test_prune_never_auto_deletes(tmp_path):
    path = str(tmp_path / "stock.json")
    home.add_stock_item(path, "Old Flour", 1, unit="kg",
                        location="pantry", best_before="2020-01-01")
    home.add_stock_item(path, "Low Sugar", 0.5, unit="kg",
                        location="pantry", reorder_point=1.0)
    home.add_stock_item(path, "Fresh Rice", 5, unit="kg",
                        location="pantry", best_before="2027-01-01")
    report = home.prune_stock(path, today="2026-11-12")
    assert report["ok"]
    assert report["removed"] == 0
    stale_names = [s["product"] for s in report["stale"]]
    assert "Old Flour" in stale_names
    assert "Low Sugar" in stale_names
    assert "Fresh Rice" not in stale_names
    # The stale items are STILL THERE after the prune pass.
    still_there = [i["product"] for i in home.list_stock(path)]
    assert "Old Flour" in still_there
    assert "Low Sugar" in still_there
    assert len(still_there) == 3


def test_stock_update_refreshes_last_updated(tmp_path):
    path = str(tmp_path / "stock.json")
    home.add_stock_item(path, "Flour", 2, unit="kg")
    ok, item = home.update_stock_quantity(path, "Flour", 1)
    assert ok, item
    assert item["quantity"] == 1.0
    assert item["last_updated"]


# --- local calendar: store + .ics import / conflict / export ---------------

ICS_SAMPLE = """BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//Test//EN\r
BEGIN:VEVENT\r
UID:evt-1@example\r
DTSTART:20261112T150000Z\r
DTEND:20261112T160000Z\r
SUMMARY:Dentist\r
LOCATION:Clinic\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:evt-2@example\r
DTSTART:20261113T090000Z\r
DTEND:20261113T100000Z\r
SUMMARY:Call with supplier\r
END:VEVENT\r
END:VCALENDAR\r
"""


def test_ics_import_conflict_export_round_trip(tmp_path):
    store = home.calendar_path(tmp_path)
    result = home.import_ics(store, ICS_SAMPLE)
    assert result["ok"], result
    assert result["imported"] == 2
    assert result["skipped"] == 0

    # Re-importing the same file never duplicates (UID dedupe).
    again = home.import_ics(store, ICS_SAMPLE)
    assert again["ok"], again
    assert again["imported"] == 0
    assert again["skipped"] == 2
    assert len(home.list_events(store)) == 2

    # Conflict check: overlapping the dentist appointment.
    clashes = home.find_conflicts(
        store, "2026-11-12T15:30:00+00:00", "2026-11-12T16:30:00+00:00")
    assert len(clashes) == 1
    assert clashes[0]["summary"] == "Dentist"
    # And a free slot has no conflict.
    assert home.find_conflicts(
        store, "2026-11-12T17:00:00+00:00",
        "2026-11-12T18:00:00+00:00") == []

    # Export round-trips: the exported .ics parses back to the
    # same two events.
    exported = home.export_calendar_ics(store)
    assert "BEGIN:VCALENDAR" in exported
    assert "Dentist" in exported
    reparsed = home.parse_ics(exported)
    assert reparsed["ok"], reparsed
    assert len(reparsed["events"]) == 2
    summaries = sorted(e["summary"] for e in reparsed["events"])
    assert summaries == ["Call with supplier", "Dentist"]


def test_import_reports_conflicts_without_merging(tmp_path):
    store = home.calendar_path(tmp_path)
    home.import_ics(store, ICS_SAMPLE)
    overlapping = ICS_SAMPLE.replace("evt-1@example", "evt-3@example")
    result = home.import_ics(store, overlapping)
    assert result["ok"], result
    assert result["imported"] == 1  # evt-3 is new; evt-2 skipped
    assert len(result["conflicts"]) == 1
    assert result["conflicts"][0]["event"]["summary"] == "Dentist"
    assert "Dentist" in result["conflicts"][0]["conflicts_with"]


def test_add_event_validates_times(tmp_path):
    store = home.calendar_path(tmp_path)
    ok, err = home.add_event(store, "Backwards",
                             "2026-11-12T16:00:00+00:00",
                             "2026-11-12T15:00:00+00:00")
    assert not ok
    assert "ends before it starts" in err
    ok, event = home.add_event(store, "Lunch",
                               "2026-11-12T12:00:00+00:00")
    assert ok, event
    assert event["end"] == "2026-11-12T13:00:00+00:00"  # default 1h


def test_no_two_way_sync_exists():
    # One-way import + one-way export only. There must be no
    # sync function to call by mistake.
    assert not hasattr(home, "sync_calendar")
    assert not hasattr(home, "sync")
    assert hasattr(home, "import_ics")
    assert hasattr(home, "export_calendar_ics")


def test_empty_ics_is_plain_error(tmp_path):
    store = home.calendar_path(tmp_path)
    result = home.import_ics(store, "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
    assert not result["ok"]
    assert "no events" in result["error"]


# --- translation: labelled, or a plain refusal ------------------------------

def test_translation_labelled_or_refused():
    result = home.translate("Hello, how are you?", "en", "fr")
    if result["ok"]:
        # Argos + the pair are actually installed: the label
        # must still be on the output.
        assert result["label"] == home.MACHINE_TRANSLATION_LABEL
        assert "machine translation" in result["label"]
    else:
        # The expected sandbox state: Argos/pair absent.
        assert "isn't installed" in result["error"]


def test_translation_refuses_plainly_without_argos(monkeypatch):
    monkeypatch.setattr(home, "argos_available", lambda: False)
    result = home.translate("Hello", "en", "fr")
    assert not result["ok"]
    assert "Argos Translate isn't installed" in result["error"]
    assert "online translator" in result["error"]


def test_translation_refuses_missing_pair(monkeypatch):
    monkeypatch.setattr(home, "argos_available", lambda: True)
    monkeypatch.setattr(home, "installed_pairs", lambda: [])
    result = home.translate("Hello", "en", "fr")
    assert not result["ok"]
    assert "isn't installed" in result["error"]


def test_no_pair_downloaded_here():
    # The module must never download a pair: the only
    # argostranslate.package call is the read-only list of
    # what is already installed, and no install call exists.
    src = Path(home.__file__).read_text(encoding="utf-8")
    assert "install_package" not in src
    assert "get_installed_packages" in src
    assert src.count("argostranslate") <= 4
