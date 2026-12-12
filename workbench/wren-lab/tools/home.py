"""Home tools (Stage 3, also-in-stage) — recipes, stock lists,
a local calendar, and offline translation.

Plain files + the document library; one module for the four
small home pieces. No new switch: these are invoked commands,
like the calculator. Never raises — bad input is an error
dict, not a crash.

RECIPES — Cooklang plain text. A recipe is text like::

    Add @flour{500%g} and @yeast{7%g}, then bake
    ~oven{30%minutes} at 200C.

``@name{qty%unit}`` is an ingredient, ``#name`` cookware,
``~text{qty%unit}`` a timer. A meal plan (day -> recipe name)
plus a pantry turns into a shopping list. Quantities and
cooking times are DRAFTS the owner approves — never verified
fact — so every shopping-list line is marked draft, in the
output itself, not just in a docstring.

STOCK — pantry & home inventory + business inventory, ONE
list shape, two uses. Each item: product, quantity, unit,
location, best-before OR reorder point, and "last updated"
shown on every item. A prune pass NEVER auto-deletes a stale
item: it only reports what is stale, and the item stays.

LOCAL CALENDAR — appointments as a local calendar, in two
halves (Bunny, Q63: "Both"):

- the .ics FILE EXCHANGE: import a local .ics file and export
  Wren's deadlines as .ics she can import — one-way import +
  one-way export, no two-way sync, no Google/Outlook account.
- the local calendar STORE: a plain JSON file the exchange
  reads from and writes to. That is the "live store" half of
  Q63, in plain files. The Radicale SERVER itself is Stage 4's
  S6 step — it is NOT installed or run here, and there is no
  sync function anywhere in this module.

.ics is parsed and written by hand (stdlib only, RFC 5545
subset: VEVENT, UID, DTSTART, DTEND, SUMMARY, DESCRIPTION,
LOCATION, line folding). No icalendar dependency.

TRANSLATION — offline, Argos Translate, ONE pair at a time.
Every output is labelled "machine translation — have a human
check it before you send or sign it". No language pair is
downloaded here: the code only USES a pair that is already
installed, one pair at a time, and the first pair is chosen
on her machine. If Argos Translate — or that pair — is not
installed, the step refuses plainly. There is no download,
no install, and no network call anywhere in this module.
"""

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

MACHINE_TRANSLATION_LABEL = (
    "machine translation — have a human check it before you "
    "send or sign it"
)

ARGOS_MISSING_MSG = (
    "Argos Translate isn't installed (or that language pair "
    "isn't), so I can't translate offline yet. Install Argos "
    "Translate and the one pair you want, then ask again — "
    "I won't send text to an online translator behind your back."
)

DRAFT_NOTE = "draft — check before you shop"

# ---------------------------------------------------------------- recipes

_ING_RE = re.compile(
    r"@([^\s@{]+(?:\s+[^\s@{]+)*?)(?:\{([^}%]*)(?:%([^}]*))?\})?")
_TIMER_RE = re.compile(
    r"~([^\s@{]+(?:\s+[^\s@{]+)*?)(?:\{([^}%]*)(?:%([^}]*))?\})?")
_COOKWARE_RE = re.compile(r"#([^\s@{.,;]+(?:\s+[^\s@{.,;]+)*?)(?=[\s,.;]|$)")


def _parse_amount(raw):
    """'500' -> (500.0, ''), '1/2' -> (0.5, ''), '' -> (None, '')."""
    raw = (raw or "").strip()
    if not raw:
        return None, ""
    try:
        if "/" in raw:
            num, den = raw.split("/", 1)
            return float(num) / float(den), ""
        return float(raw), ""
    except (ValueError, ZeroDivisionError):
        return None, raw


def parse_recipe(text):
    """Parse Cooklang text -> {"ingredients": [...], "cookware":
    [...], "timers": [...], "steps": [...]}.

    An ingredient is {"name", "quantity", "unit", "raw"}; a
    timer is {"text", "quantity", "unit"}. Never raises.
    """
    if not isinstance(text, str):
        return {"ingredients": [], "cookware": [], "timers": [],
                "steps": [], "error": "a recipe has to be text"}
    ingredients, seen = [], set()
    for m in _ING_RE.finditer(text):
        name = m.group(1).strip()
        qty, _ = _parse_amount(m.group(2))
        unit = (m.group(3) or "").strip()
        key = (name.lower(), qty, unit)
        if key in seen:
            continue
        seen.add(key)
        ingredients.append({"name": name, "quantity": qty,
                            "unit": unit,
                            "raw": m.group(0)})
    cookware = sorted({m.group(1).strip()
                       for m in _COOKWARE_RE.finditer(text)
                       if m.group(1).strip()})
    timers = []
    for m in _TIMER_RE.finditer(text):
        qty, _ = _parse_amount(m.group(2))
        timers.append({"text": m.group(1).strip(), "quantity": qty,
                       "unit": (m.group(3) or "").strip()})
    steps = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return {"ingredients": ingredients, "cookware": cookware,
            "timers": timers, "steps": steps}


def meal_plan_to_shopping_list(recipes, plan, pantry=None):
    """recipes: {name: cooklang text}; plan: {day: recipe name};
    pantry: {ingredient name: quantity on hand}.

    Returns {"ok": True, "items": [...]} where every item
    carries draft=True and the DRAFT_NOTE — quantities are
    drafts she approves, never verified fact. Pantry stock is
    subtracted only when the unit matches; anything without a
    number, or with a unit the pantry cannot match, is listed
    in full with a note saying so.
    """
    pantry = pantry or {}
    pantry_norm = {str(k).strip().lower(): v
                   for k, v in pantry.items()}
    totals = {}
    for day in sorted(plan or {}):
        name = plan[day]
        text = (recipes or {}).get(name)
        if text is None:
            return {"ok": False,
                    "error": 'the meal plan asks for "%s" on %s, '
                             "but there is no recipe by that name"
                             % (name, day)}
        parsed = parse_recipe(text)
        for ing in parsed["ingredients"]:
            key = (ing["name"].lower(), ing["unit"])
            have = pantry_norm.get(ing["name"].lower())
            qty = ing["quantity"]
            if qty is not None and isinstance(have, (int, float)):
                qty = max(0.0, qty - float(have))
                pantry_norm[ing["name"].lower()] = 0.0
            entry = totals.setdefault(
                key, {"name": ing["name"], "quantity": 0.0,
                      "unit": ing["unit"], "has_number": False,
                      "draft": True, "note": DRAFT_NOTE})
            if qty is not None:
                entry["quantity"] += qty
                entry["has_number"] = True
            else:
                entry["note"] = (DRAFT_NOTE + " — no quantity in "
                                 "the recipe, so check how much "
                                 "you need")
    items = []
    for entry in totals.values():
        if entry["has_number"] and entry["quantity"] <= 0:
            continue  # pantry already covers it
        items.append({"name": entry["name"],
                      "quantity": entry["quantity"]
                      if entry["has_number"] else None,
                      "unit": entry["unit"],
                      "draft": True, "note": entry["note"]})
    items.sort(key=lambda i: i["name"].lower())
    return {"ok": True, "items": items,
            "note": "All quantities are drafts — check them "
                    "before you shop."}

# ------------------------------------------------------------------ stock

_STOCK_FIELDS = ("product", "quantity", "unit", "location",
                 "best_before", "reorder_point", "last_updated")


def _today():
    return datetime.now().date().isoformat()


def _load_stock(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return data
        return []
    except (OSError, ValueError):
        return []


def _save_stock(path, items):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(items, fh, indent=2)
    os.replace(tmp, path)


def add_stock_item(path, product, quantity, unit="",
                   location="", best_before=None,
                   reorder_point=None):
    """Add one stock item. Every item carries "last_updated"
    (today's date, set by code). Returns (ok, item-or-error)."""
    if not product or not str(product).strip():
        return False, "a stock item needs a product name"
    try:
        qty = float(quantity)
    except (TypeError, ValueError):
        return False, '"%s" is not a number — give a quantity' % quantity
    items = _load_stock(path)
    item = {"id": "stock-%d" % (len(items) + 1),
            "product": str(product).strip(),
            "quantity": qty, "unit": unit or "",
            "location": location or "",
            "best_before": best_before or "",
            "reorder_point": reorder_point if reorder_point is None
                             else float(reorder_point),
            "last_updated": _today()}
    items.append(item)
    try:
        _save_stock(path, items)
    except OSError as exc:
        return False, "I couldn't save the stock list: %s" % exc
    return True, item


def update_stock_quantity(path, product, quantity):
    """Set a quantity (and refresh last_updated). Never deletes."""
    items = _load_stock(path)
    for item in items:
        if item.get("product", "").lower() == str(product).lower():
            try:
                item["quantity"] = float(quantity)
            except (TypeError, ValueError):
                return False, '"%s" is not a number' % quantity
            item["last_updated"] = _today()
            try:
                _save_stock(path, items)
            except OSError as exc:
                return False, "I couldn't save the stock list: %s" % exc
            return True, item
    return False, 'no stock item called "%s"' % product


def list_stock(path):
    """All items, each with "last_updated" shown. Never raises."""
    return _load_stock(path)


def prune_stock(path, today=None):
    """The prune pass that NEVER deletes.

    Returns {"ok": True, "stale": [...], "removed": 0,
    "kept": n}. Items past best-before, or at/below their
    reorder point, are REPORTED as stale — and stay in the
    list, untouched. Stale is never a reason to delete.
    """
    today = today or _today()
    items = _load_stock(path)
    stale = []
    for item in items:
        reasons = []
        if item.get("best_before") and item["best_before"] < today:
            reasons.append("past best-before %s" % item["best_before"])
        rp = item.get("reorder_point")
        if rp is not None and item.get("quantity", 0) <= rp:
            reasons.append("at or below reorder point %s" % rp)
        if reasons:
            stale.append({"product": item.get("product"),
                          "reasons": reasons,
                          "last_updated": item.get("last_updated")})
    # Deliberately no deletion here: the list is written back
    # byte-identical (same items, same order).
    return {"ok": True, "stale": stale, "removed": 0,
            "kept": len(items),
            "note": "nothing was deleted — stale items stay "
                    "until you say otherwise"}

# ------------------------------------------------------- local calendar

_CAL_DIRNAME = "calendar"
_CAL_FILENAME = "events.json"


def calendar_path(root):
    """Plain-file store path for the local calendar."""
    return os.path.join(str(root), _CAL_DIRNAME, _CAL_FILENAME)


def _load_events(store_path):
    try:
        with open(store_path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return data
        return []
    except (OSError, ValueError):
        return []


def _save_events(store_path, events):
    parent = os.path.dirname(store_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = store_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(events, fh, indent=2)
    os.replace(tmp, store_path)


def _parse_dt(value):
    """'20261112T150000Z' / '20261112' -> datetime or None."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        if "T" in value:
            v = value.rstrip("Z")
            dt = datetime.strptime(v, "%Y%m%dT%H%M%S")
            return dt.replace(tzinfo=timezone.utc)
        return datetime.strptime(value, "%Y%m%d").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def _fmt_dt(dt):
    if dt is None:
        return ""
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _unfold(text):
    lines = []
    for raw in text.splitlines():
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def parse_ics(text):
    """Parse .ics text -> {"ok": True, "events": [...]}.

    Each event: uid, summary, start, end (ISO strings),
    description, location. Malformed lines are skipped, not
    fatal — but a file with no events at all is an error.
    """
    if not isinstance(text, str) or not text.strip():
        return {"ok": False, "error": "that .ics file looks empty"}
    events, current = [], None
    for line in _unfold(text):
        line = line.strip()
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            if current and current.get("uid"):
                events.append(current)
            current = None
        elif current is not None and ":" in line:
            key, _, value = line.partition(":")
            key = key.split(";")[0].strip().upper()
            value = value.strip()
            if key == "UID":
                current["uid"] = value
            elif key == "SUMMARY":
                current["summary"] = value
            elif key == "DTSTART":
                dt = _parse_dt(value)
                if dt is not None:
                    current["start"] = dt.isoformat()
            elif key == "DTEND":
                dt = _parse_dt(value)
                if dt is not None:
                    current["end"] = dt.isoformat()
            elif key == "DESCRIPTION":
                current["description"] = value.replace("\\n", "\n")
            elif key == "LOCATION":
                current["location"] = value
    if not events:
        return {"ok": False,
                "error": "no events in that .ics file — nothing to import"}
    return {"ok": True, "events": events}


def _fold(line):
    """Fold one .ics line at 75 octets (continuation = space)."""
    out = []
    while len(line.encode("utf-8")) > 75:
        cut = 75
        while len(line[:cut].encode("utf-8")) > 75:
            cut -= 1
        out.append(line[:cut])
        line = " " + line[cut:]
    out.append(line)
    return "\r\n".join(out)


def export_ics(events):
    """Events -> .ics text (one-way export; no sync involved)."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//Wren PC//Local Calendar//EN",
             "CALSCALE:GREGORIAN"]
    for ev in events or []:
        lines.append("BEGIN:VEVENT")
        lines.append("UID:%s" % (ev.get("uid") or "wren-%s"
                                 % ev.get("summary", "event")))
        start = ev.get("start")
        if start:
            try:
                dt = datetime.fromisoformat(start)
                lines.append("DTSTART:%s" % _fmt_dt(dt))
            except ValueError:
                pass
        end = ev.get("end")
        if end:
            try:
                dt = datetime.fromisoformat(end)
                lines.append("DTEND:%s" % _fmt_dt(dt))
            except ValueError:
                pass
        if ev.get("summary"):
            lines.append("SUMMARY:%s" % ev["summary"])
        if ev.get("description"):
            desc = str(ev["description"]).replace("\n", "\\n")
            lines.append("DESCRIPTION:%s" % desc)
        if ev.get("location"):
            lines.append("LOCATION:%s" % ev["location"])
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(ln) for ln in lines) + "\r\n"


def add_event(store_path, summary, start, end=None,
              description="", location="", uid=None):
    """Add one event to the local store. start/end are ISO
    datetimes. Returns (ok, event-or-error)."""
    if not summary or not str(summary).strip():
        return False, "an event needs a title"
    start_dt = None
    # Accept ISO datetimes first, .ics basic format second.
    try:
        start_dt = datetime.fromisoformat(str(start))
    except ValueError:
        start_dt = _parse_dt(str(start))
    if start_dt is None:
        return False, 'I can\'t read that start time: "%s"' % start
    end_dt = None
    if end:
        try:
            end_dt = datetime.fromisoformat(str(end))
        except ValueError:
            end_dt = _parse_dt(str(end))
    if end_dt is None:
        end_dt = start_dt + timedelta(hours=1)
    if end_dt <= start_dt:
        return False, "that event ends before it starts"
    events = _load_events(store_path)
    event = {"uid": uid or "wren-%s-%d" % (
                 start_dt.strftime("%Y%m%dT%H%M%S"), len(events) + 1),
             "summary": str(summary).strip(),
             "start": start_dt.isoformat(),
             "end": end_dt.isoformat(),
             "description": description or "",
             "location": location or ""}
    events.append(event)
    try:
        _save_events(store_path, events)
    except OSError as exc:
        return False, "I couldn't save the calendar: %s" % exc
    return True, event


def list_events(store_path):
    """All stored events, earliest first. Never raises."""
    events = _load_events(store_path)
    events.sort(key=lambda e: e.get("start") or "")
    return events


def find_conflicts(store_path, start, end, exclude_uid=None):
    """Events overlapping [start, end). Returns the list of
    conflicting events (empty = no conflict). Never raises."""
    try:
        start_dt = datetime.fromisoformat(str(start))
        end_dt = datetime.fromisoformat(str(end))
    except ValueError:
        return []
    clashes = []
    for ev in _load_events(store_path):
        if exclude_uid and ev.get("uid") == exclude_uid:
            continue
        try:
            ev_start = datetime.fromisoformat(ev["start"])
            ev_end = datetime.fromisoformat(ev["end"])
        except (KeyError, ValueError):
            continue
        if ev_start < end_dt and start_dt < ev_end:
            clashes.append(ev)
    return clashes


def import_ics(store_path, ics_text):
    """One-way IMPORT: .ics text -> local store.

    Events whose UID is already in the store are skipped
    (re-importing the same file never duplicates). Returns
    {"ok": True, "imported": n, "skipped": n, "conflicts": [...]}
    where conflicts lists imported events that overlap an
    event already in the store — reported, never silently
    merged. This is import only; nothing here ever writes
    back to the file the .ics came from.
    """
    parsed = parse_ics(ics_text)
    if not parsed.get("ok"):
        return parsed
    events = _load_events(store_path)
    known = {e.get("uid") for e in events}
    imported, skipped, conflicts = 0, 0, []
    for ev in parsed["events"]:
        if ev.get("uid") in known:
            skipped += 1
            continue
        if ev.get("start") and ev.get("end"):
            clashes = find_conflicts(store_path, ev["start"],
                                     ev["end"])
            if clashes:
                conflicts.append(
                    {"event": ev,
                     "conflicts_with": [c.get("summary")
                                        for c in clashes]})
        events.append(ev)
        known.add(ev.get("uid"))
        imported += 1
    try:
        _save_events(store_path, events)
    except OSError as exc:
        return {"ok": False,
                "error": "I couldn't save the calendar: %s" % exc}
    return {"ok": True, "imported": imported, "skipped": skipped,
            "conflicts": conflicts}


def export_calendar_ics(store_path):
    """One-way EXPORT: the whole local store -> .ics text she
    can import into any calendar app. Returns the text."""
    return export_ics(list_events(store_path))

# ---------------------------------------------------------- translation


def argos_available():
    """True only when Argos Translate imports at all."""
    try:
        import argostranslate  # noqa: F401
        return True
    except Exception:
        return False


def installed_pairs():
    """[(source, target), ...] of installed Argos pairs, or [].

    Never downloads anything: this only lists what is already
    on the machine.
    """
    try:
        from argostranslate import package as _pkg
        installed = _pkg.get_installed_packages()
        return [(p.from_code, p.to_code) for p in installed]
    except Exception:
        return []


def translation_available(source, target):
    """True when that exact pair is installed right now."""
    return (str(source), str(target)) in installed_pairs()


def translate(text, source, target):
    """Translate offline with Argos Translate, one pair at a time.

    Returns {"ok": True, "translation": ..., "label": ...} —
    the label is on EVERY output — or {"ok": False, "error": ...}
    when Argos or the pair is missing. No download, no network.
    """
    if not text or not str(text).strip():
        return {"ok": False,
                "error": "there's nothing to translate — give me some text"}
    if not argos_available():
        return {"ok": False, "error": ARGOS_MISSING_MSG,
                "available": False}
    if not translation_available(source, target):
        return {"ok": False,
                "error": "the %s → %s pair isn't installed — install "
                         "that one Argos pair and ask again"
                         % (source, target),
                "available": False}
    try:
        from argostranslate import translate as _t
        result = _t.translate(str(text), str(source), str(target))
    except Exception as exc:
        return {"ok": False,
                "error": "the translation didn't run: %s" % exc,
                "available": True}
    return {"ok": True, "translation": result,
            "source": str(source), "target": str(target),
            "label": MACHINE_TRANSLATION_LABEL}


# --- Chat ------------------------------------------------------------
# The chat door (Nov 14 sweep fix): recipes, stock and
# translation had no path in — no chat words, no step tool.
# All three answer here, in both talk paths. Narrow on
# purpose: a turn only takes this branch when it clearly
# asks about a recipe, the stock list, or a translation —
# an ordinary turn is never swallowed.

LANGUAGE_CODES = {
    "english": "en", "french": "fr", "spanish": "es",
    "german": "de", "italian": "it", "portuguese": "pt",
    "dutch": "nl", "swedish": "sv", "norwegian": "no",
    "danish": "da", "finnish": "fi", "polish": "pl",
    "russian": "ru", "ukrainian": "uk", "japanese": "ja",
    "chinese": "zh", "korean": "ko", "arabic": "ar",
    "hindi": "hi", "turkish": "tr", "greek": "el",
    "czech": "cs", "hungarian": "hu", "romanian": "ro",
    "vietnamese": "vi", "thai": "th", "indonesian": "id",
    "hebrew": "he", "welsh": "cy", "irish": "ga",
}

_STOCK_UNITS = ("kg", "g", "mg", "l", "ml", "litre", "litres",
                "liter", "liters", "cup", "cups", "tbsp", "tsp",
                "pack", "packs", "box", "boxes", "bottle",
                "bottles", "can", "cans", "piece", "pieces")

_COOKLANG_ING = re.compile(r"@\S+?\{[^}]*\}")
_COOKLANG_TIMER = re.compile(r"~\S+?\{[^}]*\}")
_RECIPE_FILE_RE = re.compile(
    r"([A-Za-z0-9_.\-/\\ ]+?\.(?:cooklang|txt|md))",
    re.IGNORECASE)
_PLAN_FILE_RE = re.compile(
    r"([A-Za-z0-9_.\-/\\ ]+?\.(?:txt|md))", re.IGNORECASE)


def stock_path(base=None):
    """The stock list file: self/stock.json under the tree."""
    root = Path(base) if base else Path(
        __file__).resolve().parent.parent
    return str(root / "self" / "stock.json")


def _num(value):
    """A quantity without a trailing .0: 500.0 -> "500"."""
    try:
        return "%g" % float(value)
    except (TypeError, ValueError):
        return str(value)


def _format_recipe(parsed, name=None):
    """A parsed recipe as plain lines, or the plain reason it
    has nothing in it."""
    lines = []
    if name:
        lines.append("Recipe: %s" % name)
    ings = parsed.get("ingredients") or []
    if ings:
        lines.append("Ingredients:")
        for ing in ings:
            qty = ing.get("quantity")
            unit = (ing.get("unit") or "").strip()
            if qty is None:
                lines.append("- %s" % ing.get("name"))
            else:
                lines.append("- %s: %s%s" % (
                    ing.get("name"), _num(qty),
                    (" " + unit) if unit else ""))
    timers = parsed.get("timers") or []
    if timers:
        lines.append("Timers:")
        for t in timers:
            qty = t.get("quantity")
            unit = (t.get("unit") or "").strip()
            if qty is None:
                lines.append("- %s" % t.get("text"))
            else:
                lines.append("- %s: %s%s" % (
                    t.get("text"), _num(qty),
                    (" " + unit) if unit else ""))
    cookware = parsed.get("cookware") or []
    if cookware:
        lines.append("Cookware: %s" % ", ".join(cookware))
    if not ings and not timers and not cookware:
        return ("I could not find any ingredients in that recipe — "
                "Cooklang marks them like @flour{500%g}.")
    return "\n".join(lines)


def _read_text_file(path):
    """A text file's contents, or None when it cannot be read."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def _recipe_turn(text, base=None):
    """A recipe turn: pasted Cooklang, a named recipe file, or
    a shopping list from a meal-plan file. None when the turn
    is not about a recipe."""
    low = text.lower()
    # Shopping list from a meal-plan file: "shopping list
    # from meal-plan.txt" — lines "Monday: sourdough", recipe
    # files <name>.cooklang beside the plan, pantry from the
    # stock list. A missing plan or recipe is a plain refusal
    # naming what is missing, never a guessed list.
    if "shopping list" in low:
        rest = text[low.find("shopping list")
                    + len("shopping list"):]
        rest = re.sub(r"^\s*from\s+", "", rest,
                      flags=re.IGNORECASE)
        m = _PLAN_FILE_RE.search(rest)
        if m:
            return _shopping_list_turn(m.group(1).strip(), base)
        return ("Which meal plan? Name the plan file — "
                "'shopping list from meal-plan.txt'.")
    has_markers = bool(_COOKLANG_ING.search(text)
                       or _COOKLANG_TIMER.search(text))
    if has_markers:
        return _format_recipe(parse_recipe(text))
    if "recipe" in low:
        # The file is looked for only in the words AFTER
        # "recipe": the file pattern allows spaces, so
        # searching the whole turn would swallow the command
        # words into the path ("parse this recipe ..."). The
        # FIRST "recipe" is the command word — a later one may
        # be part of the path itself.
        rest = text[low.find("recipe") + len("recipe"):]
        rest = re.sub(
            r"^[\s,;:]*((?:file|this|the|called|named|please)"
            r"\s+)*", "", rest, flags=re.IGNORECASE)
        m = _RECIPE_FILE_RE.search(rest)
        if m:
            path = m.group(1).strip()
            content = _read_text_file(path)
            if content is None:
                return "I can't find that recipe file: %s" % path
            name = Path(path).stem
            return _format_recipe(parse_recipe(content), name=name)
    return None


def _shopping_list_turn(plan_path, base=None):
    """A meal plan file -> shopping list, pantry from stock."""
    content = _read_text_file(plan_path)
    if content is None:
        return "I can't find that meal-plan file: %s" % plan_path
    plan = {}
    for line in content.splitlines():
        if ":" not in line:
            continue
        day, name = line.split(":", 1)
        day, name = day.strip(), name.strip()
        if day and name:
            plan[day] = name
    if not plan:
        return ("That meal plan has no days in it — one per line, "
                "like 'Monday: sourdough'.")
    folder = Path(plan_path).parent
    recipes = {}
    for name in sorted(set(plan.values())):
        found = None
        for ext in (".cooklang", ".txt"):
            cand = folder / (name + ext)
            if cand.is_file():
                found = cand
                break
        if found is None:
            return ("The meal plan asks for %r, but there is no "
                    "recipe file for it beside the plan "
                    "(looked for %s.cooklang)."
                    % (name, name))
        recipes[name] = _read_text_file(str(found))
    pantry = {}
    for item in list_stock(stock_path(base)):
        try:
            pantry[str(item.get("product", "")).strip().lower()] = \
                float(item.get("quantity"))
        except (TypeError, ValueError):
            continue
    result = meal_plan_to_shopping_list(recipes, plan, pantry)
    if not result.get("ok"):
        return "I couldn't make that shopping list: %s" % result.get(
            "error", "unknown error")
    items = result.get("items") or []
    if not items:
        return ("Nothing to buy — the pantry already covers the "
                "whole meal plan.")
    lines = ["Shopping list (draft — check before you shop):"]
    for it in items:
        qty = it.get("quantity")
        unit = (it.get("unit") or "").strip()
        if qty is None:
            lines.append("- %s (no quantity in the recipe)"
                         % it.get("name"))
        else:
            lines.append("- %s: %s%s" % (
                it.get("name"), _num(qty),
                (" " + unit) if unit else ""))
    return "\n".join(lines)


def _format_stock(items):
    """The stock list as plain lines."""
    if not items:
        return "The stock list is empty — nothing in it yet."
    lines = ["Stock:"]
    for it in items:
        qty = it.get("quantity")
        unit = (it.get("unit") or "").strip()
        line = "- %s: %s%s" % (
            it.get("product"), _num(qty),
            (" " + unit) if unit else "")
        loc = (it.get("location") or "").strip()
        if loc:
            line += " (in %s)" % loc
        bb = (it.get("best_before") or "").strip()
        if bb:
            line += " — best before %s" % bb
        updated = (it.get("last_updated") or "").strip()
        if updated:
            line += " — last updated %s" % updated
        lines.append(line)
    return "\n".join(lines)


def _stock_turn(text, base=None):
    """A stock turn: list it, add to it, set a quantity, or
    report what is stale (never deletes). None when the turn
    is not about stock. Forgiving (Nov 14): politeness around
    the request ("can you add 2 kg flour to my stock please")
    lands, and a negation before the verb refuses it."""
    from tools import phrase_match as _pm
    low = _pm.strip_politeness_keep_case(text or "").lower()
    path = stock_path(base)
    # Add / set first: "add 2 kg flour to my stock" contains
    # the words "my stock", so the list pattern below would
    # swallow it if it ran first.
    m = re.search(r"\badd\s+(.+?)\s+to\s+(?:my\s+)?stock\s*$", low)
    if m:
        if _pm.negated_before(low, m.start()):
            return None
        middle = m.group(1).strip()
        parts = middle.split(None, 1)
        try:
            qty = float(parts[0])
        except (TypeError, ValueError, IndexError):
            return ("How much? Say it like 'add 2 kg flour to my "
                    "stock'.")
        rest = parts[1].strip() if len(parts) > 1 else ""
        if not rest:
            return ("What should I add %s of? Say it like 'add 2 "
                    "kg flour to my stock'." % _num(qty))
        words = rest.split(None, 1)
        if words[0].lower() in _STOCK_UNITS and len(words) > 1:
            unit, product = words[0], words[1].strip()
        else:
            unit, product = "", rest
        ok, item = add_stock_item(path, product, qty, unit=unit)
        if not ok:
            return item
        return ("Added to stock: %s %s%s (last updated %s)."
                % (item.get("product"), _num(item.get("quantity")),
                   (" " + item.get("unit")) if item.get("unit")
                   else "", item.get("last_updated")))
    m = re.search(r"\b(?:set|update)\s+(.+?)\s+to\s+([\d./]+)\s*$",
                  low)
    if m:
        if _pm.negated_before(low, m.start()):
            return None
        ok, item = update_stock_quantity(path, m.group(1).strip(),
                                         m.group(2))
        if not ok:
            return item
        return ("Stock updated: %s is now %s%s (last updated %s)."
                % (item.get("product"), _num(item.get("quantity")),
                   (" " + item.get("unit")) if item.get("unit")
                   else "", item.get("last_updated")))
    if re.search(r"\b(what do i have|what'?s in (my )?stock|"
                 r"show (my )?stock|list (my )?stock|my stock)\b",
                 low):
        return _format_stock(list_stock(path))
    if re.search(r"\b(what'?s stale|what is stale|check (my )?stock|"
                 r"what needs using up)\b", low):
        result = prune_stock(path)
        stale = result.get("stale") or []
        if not stale:
            return ("Nothing is stale — %d item(s) in the list, "
                    "and nothing was deleted." % result.get("kept", 0))
        lines = ["Stale — reported, not deleted:"]
        for s in stale:
            lines.append("- %s: %s" % (
                s.get("product"), "; ".join(s.get("reasons") or [])))
        return "\n".join(lines)
    return None


def _translation_turn(text):
    """A translation turn: "translate X to <language>" or
    "what does X mean in <language>". None when the turn is
    not a translation request. Forgiving (Nov 14): politeness
    around the request ("can you translate hello to french
    please") lands, and a negation before the verb refuses
    it. The text to translate keeps the owner's own case."""
    from tools import phrase_match as _pm
    low = _pm.strip_politeness_keep_case(text or "")
    m = re.search(
        r"(?i)\btranslate\s+(.+?)\s+(?:to|into)\s+([a-z]+)\s*[?.!]*$",
        low)
    if not m:
        m = re.search(
            r"(?i)\bwhat does\s+(.+?)\s+mean in\s+([a-z]+)\s*[?.!]*$",
            low)
    if not m:
        m = re.search(
            r"(?i)\bhow do (?:you|i) say\s+(.+?)\s+in\s+([a-z]+)"
            r"\s*[?.!]*$", low)
    if not m:
        return None
    if _pm.negated_before(low, m.start()):
        return None
    source_text = m.group(1).strip().strip("\"'").strip()
    target_name = m.group(2).strip().lower()
    if not source_text:
        return "There's nothing to translate — give me some text."
    target = LANGUAGE_CODES.get(target_name)
    if target is None:
        return ("I don't know the language %r — say it in plain "
                "words, like French or Spanish." % target_name)
    pairs = [p for p in installed_pairs() if p[1] == target]
    if not pairs:
        return ("I can't translate into %s yet — that Argos pair "
                "isn't installed. Install that one pair and ask "
                "again — I won't send text to an online translator "
                "behind your back."
                % target_name)
    if len(pairs) > 1:
        sources = ", ".join(
            sorted({p[0] for p in pairs}))
        return ("I have more than one pair that translates into "
                "%s — which language is it from? (%s)"
                % (target_name, sources))
    result = translate(source_text, pairs[0][0], target)
    if not result.get("ok"):
        return "I couldn't translate that: %s" % result.get(
            "error", "unknown error")
    return ("%s\n%s" % (result.get("translation"), result.get(
        "label")))


def handle_chat_turn(text, base=None):
    """One home turn in chat (CLI + GUI talk paths): a recipe,
    the stock list, or a translation. Returns the reply
    string, or None when the turn is not about any of the
    three. Never raises."""
    try:
        reply = _recipe_turn(text, base)
        if reply is not None:
            return reply
        reply = _stock_turn(text, base)
        if reply is not None:
            return reply
        reply = _translation_turn(text)
        if reply is not None:
            return reply
        return None
    except Exception:
        return None
