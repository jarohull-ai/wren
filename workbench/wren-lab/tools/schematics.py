"""Schematics, blueprints, wiring diagrams and bills of materials.

Generates REAL files, stdlib only, no new dependencies:

- Circuit schematics: a KiCad-compatible ``.kicad_sch`` file (KiCad 9
  s-expression format, version 20250114, per the KiCad developer docs
  at dev-docs.kicad.org/en/file-formats/sexpr-schematic/) plus an SVG
  rendering of the same circuit.
- Mechanical blueprints: dimensioned SVG drawings (front / top /
  side views with measurements).
- Wiring / PCB diagrams: an SVG plus a plain-text netlist.
- A bill of materials text file (and a CSV in KiCad's BOM column
  order: Reference, Qty, Value, Footprint, Datasheet, Description)
  for each output.

Deterministic and testable without a brain: generation never depends
on a model being loaded. When a brain IS available and the caller
asks for it (``use_brain=True``), the brain may refine the title and
notes only — the geometry, parts and files never depend on it.

Honest limits, stated wherever they matter:
- The ``.kicad_sch`` files follow the published s-expression format
  and are checked here for balanced parentheses and the required
  headers, but KiCad itself is not installed on this machine, so no
  file has been opened in KiCad here. Open the file in KiCad and run
  ERC before ordering anything.
- V4 schematics are series-loop drafts of two-terminal parts
  (resistor, capacitor, LED, battery, switch, and friends). A part
  that needs more than two terminals is drawn as a two-terminal
  module and the output says so plainly — the rest of its wiring is
  NOT drawn and must be added by hand in KiCad.
- Dimensions come from the description; when none are given the
  blueprint uses a stated default size, never a hidden guess.
- No live prices anywhere: costs in a BOM are left blank for the
  owner to fill in from a supplier.

Genderless language throughout.
"""

import math
import re
import uuid
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROJECTS_DIR = BASE / "projects"

KICAD_VERSION = 20250114
GENERATOR = "wren-schematics"
GENERATOR_VERSION = "4.0"

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8,
}


def slugify(text, max_len=48):
    """Plain file-safe slug from a description."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return (slug or "drawing")[:max_len].strip("_") or "drawing"


def _today():
    return date.today().isoformat()


def _uuid5(tag):
    """Deterministic UUID: the same description always makes the
    same file, so regenerating does not churn diffs."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "wren-schematic:" + tag))


def _sexpr_escape(text):
    return str(text).replace("\\", "\\\\").replace('"', '\\"')


def _fmt_num(value):
    """KiCad coordinates in mm, trimmed (101.6 not 101.6000000001)."""
    return ("%.4f" % float(value)).rstrip("0").rstrip(".")


def check_sexpr_balanced(text):
    """Check an s-expression file for balanced parentheses.

    Strings are honoured (a paren inside quotes does not count) and
    ``;`` starts a comment to end of line. Returns
    ``{"balanced": bool, "depth": int, "error": str or None}``.
    """
    depth = 0
    in_string = False
    escaped = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == ";":
            # Comment to end of line: skip it whole.
            nl = text.find("\n", i)
            i = len(text) if nl == -1 else nl + 1
            continue
        if ch == '"':
            in_string = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return {"balanced": False, "depth": depth,
                        "error": "closing paren with nothing open at "
                                 "character %d" % i}
        i += 1
    if in_string:
        return {"balanced": False, "depth": depth,
                "error": "unterminated string"}
    if depth != 0:
        return {"balanced": False, "depth": depth,
                "error": "%d unclosed paren(s)" % depth}
    return {"balanced": True, "depth": 0, "error": None}


def check_kicad(text):
    """Validate a generated .kicad_sch file.

    Checks balanced s-expressions plus the required headers:
    ``(kicad_sch``, ``(version 20250114)``, a ``(generator`` line,
    ``(lib_symbols`` and at least one ``(symbol`` instance.
    Returns ``{"ok": bool, "problems": [...]}``.
    """
    problems = []
    bal = check_sexpr_balanced(text)
    if not bal["balanced"]:
        problems.append("unbalanced s-expressions: %s" % bal["error"])
    for token in ("(kicad_sch", "(version %d)" % KICAD_VERSION,
                  "(generator ", "(lib_symbols", "(paper "):
        if token not in text:
            problems.append("missing required header %r" % token)
    if "(symbol" not in text:
        problems.append("no placed symbol instances")
    if "(wire" not in text:
        problems.append("no wires")
    return {"ok": not problems, "problems": problems,
            "balanced": bal["balanced"]}


# ---------------------------------------------------------------------------
# Component catalogue — two-terminal parts only (see module docstring)
# ---------------------------------------------------------------------------

# key -> catalogue entry. "shape" picks the SVG glyph. "pins" are the
# two terminal names as printed on the drawing.
CATALOG = {
    "resistor": {
        "keywords": ["resistor"],
        "lib_id": "Device:R", "prefix": "R",
        "default_value": "10k",
        "footprint": "Resistor_SMD:R_0805_2012Metric",
        "description": "Resistor, thick film, 0805",
        "shape": "resistor", "pins": ("1", "2"),
    },
    "potentiometer": {
        "keywords": ["potentiometer", "pot", "variable resistor", "trimmer"],
        "lib_id": "Device:R_POT", "prefix": "RV",
        "default_value": "10k",
        "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.3mm_P7.62mm_Horizontal",
        "description": "Potentiometer, linear",
        "shape": "resistor", "pins": ("1", "2"),
    },
    "capacitor": {
        "keywords": ["capacitor", "cap"],
        "lib_id": "Device:C", "prefix": "C",
        "default_value": "100nF",
        "footprint": "Capacitor_SMD:C_0805_2012Metric",
        "description": "Capacitor, ceramic, 0805",
        "shape": "capacitor", "pins": ("1", "2"),
    },
    "inductor": {
        "keywords": ["inductor", "coil", "choke"],
        "lib_id": "Device:L", "prefix": "L",
        "default_value": "10uH",
        "footprint": "Inductor_SMD:L_0805_2012Metric",
        "description": "Inductor, 0805",
        "shape": "inductor", "pins": ("1", "2"),
    },
    "led": {
        "keywords": ["led", "light emitting diode"],
        "lib_id": "Device:LED", "prefix": "D",
        "default_value": "red",
        "footprint": "LED_SMD:LED_0805_2012Metric",
        "description": "LED, 0805",
        "shape": "led", "pins": ("A", "K"),
    },
    "diode": {
        "keywords": ["diode"],
        "lib_id": "Device:D", "prefix": "D",
        "default_value": "1N4148",
        "footprint": "Diode_SMD:D_0805_2012Metric",
        "description": "Diode, small signal",
        "shape": "diode", "pins": ("A", "K"),
    },
    "battery": {
        "keywords": ["battery", "cell"],
        "lib_id": "Device:Battery", "prefix": "BT",
        "default_value": "9V",
        "footprint": "",
        "description": "Battery, holder not specified — pick one to match",
        "shape": "battery", "pins": ("+", "-"),
    },
    "switch": {
        "keywords": ["switch", "push button", "pushbutton", "button"],
        "lib_id": "Device:SW_Push", "prefix": "SW",
        "default_value": "push button",
        "footprint": "Button_Switch_THT:SW_PUSH_6mm",
        "description": "Push-button switch, 6 mm",
        "shape": "switch", "pins": ("1", "2"),
    },
    "fuse": {
        "keywords": ["fuse"],
        "lib_id": "Device:Fuse", "prefix": "F",
        "default_value": "1A",
        "footprint": "Fuse:Fuse_1206_3216Metric",
        "description": "Fuse, 1206, fast acting",
        "shape": "fuse", "pins": ("1", "2"),
    },
    "buzzer": {
        "keywords": ["buzzer", "beeper"],
        "lib_id": "Device:Buzzer", "prefix": "BZ",
        "default_value": "5V",
        "footprint": "",
        "description": "Buzzer, 5 V",
        "shape": "buzzer", "pins": ("+", "-"),
    },
    "motor": {
        "keywords": ["motor", "dc motor"],
        "lib_id": "Device:Motor_DC", "prefix": "M",
        "default_value": "DC 6V",
        "footprint": "",
        "description": "DC motor",
        "shape": "motor", "pins": ("+", "-"),
    },
    "speaker": {
        "keywords": ["speaker"],
        "lib_id": "Device:Speaker", "prefix": "LS",
        "default_value": "8 ohm",
        "footprint": "",
        "description": "Loudspeaker, 8 ohm",
        "shape": "speaker", "pins": ("+", "-"),
    },
    "sensor": {
        "keywords": ["sensor", "thermistor", "photoresistor", "ldr"],
        "lib_id": "Device:R", "prefix": "RT",
        "default_value": "10k",
        "footprint": "Resistor_SMD:R_0805_2012Metric",
        "description": "Sensor, resistive type — check the datasheet",
        "shape": "resistor", "pins": ("1", "2"),
    },
    "module": {
        "keywords": ["microcontroller", "arduino", "esp32", "raspberry pi",
                     "controller", "board", "module"],
        "lib_id": "Device:Module", "prefix": "U",
        "default_value": "module",
        "footprint": "",
        "description": "Module — drawn as a two-terminal block; "
                       "the rest of its pins are NOT drawn, add them "
                       "by hand in KiCad",
        "shape": "module", "pins": ("VCC", "GND"),
    },
}

# Value token right before a part keyword, e.g. "10k resistor",
# "100nF capacitor", "9V battery", "red LED".
_VALUE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(uF|nF|pF|mF|uH|mH|kohm|Mohm|ohm|ohms|k|M|G|m|u|n|p|"
    r"R|V|A|F|H|Ω)?\b", re.IGNORECASE)
_LED_COLOURS = ("red", "green", "blue", "yellow", "white", "amber",
                "orange", "warm white", "cool white")


def _value_before(text, start, kind):
    """Value token (or LED colour) right before a keyword.

    The value must sit immediately before the keyword (only
    whitespace between it and the keyword) — otherwise a value
    belonging to an earlier part ("9V battery, switch") would be
    stolen by the later one.
    """
    window = text[max(0, start - 18):start].strip()
    if kind == "led":
        for colour in _LED_COLOURS:
            if window.lower().endswith(colour):
                return colour
        return None
    matches = list(_VALUE_RE.finditer(window))
    if not matches:
        return None
    m = matches[-1]
    if window[m.end():].strip():
        return None
    number, unit = m.group(1), (m.group(2) or "")
    if kind == "battery":
        return number + "V"
    if kind == "capacitor":
        return number + (unit or "")
    if kind == "resistor" or kind == "potentiometer" or kind == "sensor":
        if unit.lower() in ("k", "m", "r"):
            return number + unit
        if unit:
            return number + " " + unit
        return number + " ohm"
    if kind == "inductor":
        return number + (unit or "")
    if kind == "fuse":
        return number + "A"
    return number + (unit or "")


def _count_before(text, start):
    """'two resistors' / '3 LEDs' / 'two 10k resistors' -> count, else 1.

    A value token between the count and the keyword ("two 10k
    resistors") is stripped first — but only when it carries a unit,
    so a bare count ("3 LEDs") is never eaten as a value.
    """
    window = text[max(0, start - 12):start].strip()
    window = re.sub(r"\d+(?:\.\d+)?\s*(k|M|G|m|u|n|p|R|V|A|ohm|ohms|Ω|"
                    r"uF|nF|pF|mF|F|uH|mH|H|kohm|Mohm)\s*$",
                    "", window, flags=re.IGNORECASE).strip()
    m = re.search(r"(\d+)\s*$", window)
    if m:
        return max(1, min(8, int(m.group(1))))
    low = window.lower()
    for word, num in _NUMBER_WORDS.items():
        if low.endswith(word):
            return num
    return 1


# Part nouns this tool does NOT draw yet. Naming one is not an
# error — but dropping it silently is: the 555 timer vanished
# from a drawing completely (2026-11-09, "9V battery, 555
# timer, speaker" drew a battery wired straight to a speaker,
# no warning anywhere). These words are NOT a catalog: nothing
# here is drawn, given a footprint, or put in the BOM. They
# exist only so the parser can warn that a named part was left
# out. (Teaching a part — drawing it — is a separate decision.)
_UNKNOWN_PART_WORDS = frozenset((
    "timer", "transistor", "relay", "transformer", "crystal",
    "oscillator", "display", "lcd", "ic", "chip", "microchip",
    "opamp", "op-amp", "regulator", "mosfet", "triac",
    "thyristor", "connector", "jack", "socket", "antenna",
    "microphone", "zener", "solenoid", "servo", "photodiode",
    "thermocouple", "encoder", "driver", "amplifier", "lamp",
    "bulb", "fan",
))

# Words that may sit between a value and its part ("330 ohm
# resistor", "9V battery", "3 LEDs"): a digit token followed
# only by these (or nothing) before a matched part is a value
# or a count, not a part number.
_VALUE_UNIT_WORDS = frozenset((
    "v", "volt", "volts", "ohm", "ohms", "k", "m", "meg",
    "uf", "nf", "pf", "mf", "f", "uh", "mh", "h", "a", "ma",
    "w", "r", "hz", "khz", "mhz",
))

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _unknown_part_mentions(low, used_spans):
    """Phrases in the description that name a part this tool
    does not draw: a part-number-like token ("555", "2n2222")
    or a word from _UNKNOWN_PART_WORDS ("timer", "relay"),
    outside every matched keyword span. Value and count tokens
    ("9V" before "battery", "330 ohm" before "resistor", "3"
    before "LEDs", "10k" after "resistor") are not mentions.
    Adjacent flagged tokens join into one mention ("555
    timer"). Returns mention strings in description order, at
    most three."""
    spans = sorted(used_spans)
    flagged = []
    for m in _TOKEN_RE.finditer(low):
        word, start, end = m.group(0), m.start(), m.end()
        if any(s <= start < e or s < end <= e for s, e in spans):
            continue  # inside a matched keyword
        if word in _UNKNOWN_PART_WORDS:
            flagged.append((word, start, end))
            continue
        if word and word[0].isdigit():
            # A value for the part just before it ("resistor
            # 10k") or just after it ("9V battery", "330 ohm
            # resistor", "3 LEDs") is not a part number.
            prev_end = max((e for _s, e in spans if e <= start),
                           default=None)
            if prev_end is not None and not low[prev_end:start].strip():
                continue
            nxt = next((s for s, _e in spans if s >= end), None)
            if nxt is not None:
                gap_words = low[end:nxt].strip().split()
                if all(w in _VALUE_UNIT_WORDS for w in gap_words):
                    continue
            flagged.append((word, start, end))
    mentions = []  # [text, end position of last token]
    for word, start, end in flagged:
        if mentions and not low[mentions[-1][1]:start].strip():
            mentions[-1][0] += " " + word
            mentions[-1][1] = end
        else:
            mentions.append([word, end])
    return [text for text, _end in mentions[:3]]


def parse_circuit(description):
    """Pick the parts out of a plain-language description.

    Returns ``{"components": [...], "notes": [...], "title": str}``.
    Each component: {"key", "reference", "value", "lib_id",
    "footprint", "description"}. Empty component list means the
    description named no part this tool knows — the caller says so
    plainly instead of inventing a circuit.
    """
    text = str(description or "").strip()
    low = text.lower()
    notes = []
    # Longest keyword first so "light emitting diode" beats "diode"
    # and "variable resistor" beats "resistor".
    flat = []
    for key, entry in CATALOG.items():
        for kw in entry["keywords"]:
            flat.append((len(kw), kw, key))
    flat.sort(reverse=True)
    # (span start, key, count, value) per match, then sorted by span
    # start so parts come out in description order.
    found = []
    used_spans = []
    for _ln, kw, key in flat:
        for m in re.finditer(r"\b" + re.escape(kw) + r"s?\b", low):
            start, end = m.start(), m.end()
            if any(s <= start < e or s < end <= e for s, e in used_spans):
                continue
            used_spans.append((start, end))
            entry = CATALOG[key]
            found.append((start, key,
                          _count_before(low, start),
                          _value_before(text, start, key)
                          or entry["default_value"]))
    found.sort(key=lambda t: t[0])
    components = []
    counters = {}
    for _start, key, count, value in found:
        entry = CATALOG[key]
        for _i in range(count):
            counters[key] = counters.get(key, 0) + 1
            components.append({
                "key": key,
                "reference": "%s%d" % (entry["prefix"], counters[key]),
                "value": value,
                "lib_id": entry["lib_id"],
                "footprint": entry["footprint"],
                "description": entry["description"],
                "shape": entry["shape"],
                "pins": entry["pins"],
            })
    keys = {c["key"] for c in components}
    title = text[:80].strip() or "Circuit"
    if not components:
        # Nothing recognised: no auto-added parts. The caller says
        # plainly that no parts were found instead of inventing a
        # circuit out of a battery and a resistor.
        return {"components": [], "notes": notes, "title": title}
    # Warn-and-draw: a named part this tool does not know is left
    # out, but said plainly — never dropped silently. The note
    # reaches the result, the SVG notes box, the BOM text, and
    # the netlist (all read spec["notes"]).
    for mention in _unknown_part_mentions(low, used_spans):
        notes.append("I do not know the %s yet, so it was left out "
                     "of the drawing — the rest is drawn as named."
                     % mention)
    if "led" in keys and "resistor" not in keys and "potentiometer" not in keys:
        components.insert(
            1 if components and components[0]["key"] == "battery" else 0,
            {"key": "resistor", "reference": "R%d" % (counters.get("resistor", 0) + 1),
             "value": "330 ohm", "lib_id": CATALOG["resistor"]["lib_id"],
             "footprint": CATALOG["resistor"]["footprint"],
             "description": CATALOG["resistor"]["description"],
             "shape": "resistor", "pins": ("1", "2")})
        # Renumber resistors after the insert.
        n = 0
        for c in components:
            if c["key"] == "resistor":
                n += 1
                c["reference"] = "R%d" % n
        notes.append("No resistor was named, so a 330 ohm current-limiting "
                     "resistor was added — an LED wired straight across a "
                     "battery burns out.")
    if "battery" not in keys:
        components.insert(0, {
            "key": "battery", "reference": "BT1", "value": "9V",
            "lib_id": CATALOG["battery"]["lib_id"],
            "footprint": "", "description": CATALOG["battery"]["description"],
            "shape": "battery", "pins": ("+", "-")})
        notes.append("No power source was named, so a 9V battery was added "
                     "as the supply — swap it for the real supply.")
    if "module" in keys:
        notes.append("A module is drawn as a two-terminal block (power pins "
                     "only). Its other pins are NOT drawn — add them by hand "
                     "in KiCad.")
    return {"components": components, "notes": notes, "title": title}


# ---------------------------------------------------------------------------
# KiCad .kicad_sch generation
# ---------------------------------------------------------------------------

# Sheet layout, mm. All coordinates sit on the 1.27 mm grid.
_SHEET_Y = 101.6
_SHEET_X0 = 50.8
_PITCH = 25.4          # centre-to-centre spacing between parts
_HALF_BODY = 5.08
_PIN_OFF = 7.62        # pin connection point from part centre
_RETURN_DROP = 25.4    # how far below the row the return rail runs


def _lib_symbol_def(lib_id, entry, title):
    """Minimal cached symbol definition for lib_symbols.

    A rectangle body with two pins. Pin coordinates are relative
    to the symbol origin (+Y up in the library, per the KiCad docs);
    the rectangle is symmetric so the flip does not matter.
    """
    pin1, pin2 = entry["pins"]
    desc = entry["description"]
    lines = [
        '\t(symbol "%s"' % _sexpr_escape(lib_id),
        "\t\t(pin_names (offset 0))",
        "\t\t(pin_numbers (hide no))",
        "\t\t(exclude_from_sim no)",
        "\t\t(in_bom yes)",
        "\t\t(on_board yes)",
        '\t\t(property "Reference" "%s" (id 0) (at 0 3.81 0)'
        % _sexpr_escape(entry["prefix"]),
        "\t\t\t(effects (font (size 1.27 1.27))))",
        '\t\t(property "Value" "%s" (id 1) (at 0 -3.81 0)'
        % _sexpr_escape(entry["default_value"]),
        "\t\t\t(effects (font (size 1.27 1.27))))",
        '\t\t(property "Footprint" "" (id 2) (at 0 0 0)'
        "\n\t\t\t(effects (font (size 1.27 1.27)) hide))",
        '\t\t(property "Datasheet" "" (id 3) (at 0 0 0)'
        "\n\t\t\t(effects (font (size 1.27 1.27)) hide))",
        '\t\t(property "Description" "%s" (id 4) (at 0 0 0)'
        % _sexpr_escape(desc),
        "\t\t\t(effects (font (size 1.27 1.27)) hide))",
        '\t\t(symbol "%s_0_1"' % _sexpr_escape(entry["prefix"]),
        "\t\t\t(rectangle (start -5.08 -2.54) (end 5.08 2.54)",
        "\t\t\t\t(stroke (width 0.254) (type default))",
        "\t\t\t\t(fill (type none)))",
        '\t\t\t(pin passive line (at -7.62 0 180) (length 2.54)',
        '\t\t\t\t(name "%s" (effects (font (size 1.27 1.27))))'
        % _sexpr_escape(pin1),
        '\t\t\t\t(number "%s" (effects (font (size 1.27 1.27)))))'
        % _sexpr_escape(pin1),
        '\t\t\t(pin passive line (at 7.62 0 0) (length 2.54)',
        '\t\t\t\t(name "%s" (effects (font (size 1.27 1.27))))'
        % _sexpr_escape(pin2),
        '\t\t\t\t(number "%s" (effects (font (size 1.27 1.27)))))'
        % _sexpr_escape(pin2),
        "\t\t)",
        "\t)",
    ]
    return "\n".join(lines)


def _placed_symbol(comp, cx, cy, root_uuid, project):
    """One placed (symbol ...) instance block."""
    sym_uuid = _uuid5("symbol:%s:%s" % (project, comp["reference"]))
    pin_uuids = [_uuid5("pin:%s:%s:%s" % (project, comp["reference"], p))
                 for p in comp["pins"]]
    ref = comp["reference"]
    lines = [
        "\t(symbol",
        '\t\t(lib_id "%s")' % _sexpr_escape(comp["lib_id"]),
        "\t\t(at %s %s 0)" % (_fmt_num(cx), _fmt_num(cy)),
        "\t\t(unit 1)",
        "\t\t(exclude_from_sim no)",
        "\t\t(in_bom yes)",
        "\t\t(on_board yes)",
        '\t\t(uuid "%s")' % sym_uuid,
        '\t\t(property "Reference" "%s" (id 0) (at %s %s 0)'
        % (_sexpr_escape(ref), _fmt_num(cx), _fmt_num(cy + 5.08)),
        "\t\t\t(effects (font (size 1.27 1.27)) (justify left)))",
        '\t\t(property "Value" "%s" (id 1) (at %s %s 0)'
        % (_sexpr_escape(comp["value"]), _fmt_num(cx), _fmt_num(cy - 5.08)),
        "\t\t\t(effects (font (size 1.27 1.27)) (justify left)))",
        '\t\t(property "Footprint" "%s" (id 2) (at %s %s 0)'
        % (_sexpr_escape(comp["footprint"]), _fmt_num(cx), _fmt_num(cy)),
        "\t\t\t(effects (font (size 1.27 1.27)) hide))",
        '\t\t(property "Datasheet" "" (id 3) (at %s %s 0)'
        % (_fmt_num(cx), _fmt_num(cy)),
        "\t\t\t(effects (font (size 1.27 1.27)) hide))",
        '\t\t(property "Description" "%s" (id 4) (at %s %s 0)'
        % (_sexpr_escape(comp["description"]), _fmt_num(cx), _fmt_num(cy)),
        "\t\t\t(effects (font (size 1.27 1.27)) hide))",
    ]
    for pin, pu in zip(comp["pins"], pin_uuids):
        lines.append('\t\t(pin "%s" (uuid "%s"))'
                     % (_sexpr_escape(pin), pu))
    lines += [
        "\t\t(instances",
        '\t\t\t(project "%s"' % _sexpr_escape(project),
        '\t\t\t\t(path "/%s/%s"' % (root_uuid, sym_uuid),
        '\t\t\t\t\t(reference "%s") (unit 1)' % _sexpr_escape(ref),
        "\t\t\t\t)",
        "\t\t\t)",
        "\t\t)",
        "\t)",
    ]
    return "\n".join(lines), sym_uuid


def _wire(x1, y1, x2, y2, tag):
    return ("\t(wire\n"
            "\t\t(pts (xy %s %s) (xy %s %s))\n"
            "\t\t(stroke (width 0) (type default))\n"
            '\t\t(uuid "%s")\n'
            "\t)" % (_fmt_num(x1), _fmt_num(y1), _fmt_num(x2), _fmt_num(y2),
                     _uuid5("wire:" + tag)))


def _global_label(text, x, y, shape="input"):
    return ("\t(global_label\n"
            '\t\t"%s"\n'
            "\t\t(shape %s)\n"
            "\t\t(at %s %s 0)\n"
            "\t\t(effects (font (size 1.27 1.27)))\n"
            '\t\t(uuid "%s")\n'
            "\t)" % (_sexpr_escape(text), shape, _fmt_num(x), _fmt_num(y),
                     _uuid5("label:" + text)))


def _label(text, x, y):
    return ("\t(label\n"
            '\t\t"%s"\n'
            "\t\t(at %s %s 0)\n"
            "\t\t(effects (font (size 1.27 1.27)))\n"
            '\t\t(uuid "%s")\n'
            "\t)" % (_sexpr_escape(text), _fmt_num(x), _fmt_num(y),
                     _uuid5("locallabel:" + text)))


def circuit_to_kicad(spec, project="wren"):
    """Render a parsed circuit spec as .kicad_sch text (KiCad 9).

    Parts sit in a row on the 1.27 mm grid; wires join neighbours
    in a series loop, with a return rail underneath. Net names:
    VCC at the supply, N1.. between parts, GND on the return rail.
    """
    comps = spec["components"]
    title = spec["title"]
    root_uuid = _uuid5("root:" + title)
    n = len(comps)
    centres = [_SHEET_X0 + i * _PITCH for i in range(n)]
    y = _SHEET_Y
    return_y = y + _RETURN_DROP

    # One cached definition per distinct lib_id used.
    seen = {}
    for c in comps:
        seen.setdefault(c["lib_id"], CATALOG[c["key"]])
    lib_defs = "\n".join(_lib_symbol_def(lib_id, entry, title)
                         for lib_id, entry in seen.items())

    placed = []
    for comp, cx in zip(comps, centres):
        text, _uid = _placed_symbol(comp, cx, y, root_uuid, project)
        placed.append(text)

    wires = []
    labels = []
    # Wires between neighbours: right pin of part i to left pin of i+1.
    for i in range(n - 1):
        x1 = centres[i] + _PIN_OFF
        x2 = centres[i + 1] - _PIN_OFF
        wires.append(_wire(x1, y, x2, y, "series-%d" % i))
        labels.append(_label("N%d" % (i + 1), (x1 + x2) / 2, y - 3.81))
    # Return rail: last right pin down, across, up to first left pin.
    x_first = centres[0] - _PIN_OFF
    x_last = centres[-1] + _PIN_OFF
    wires.append(_wire(x_last, y, x_last, return_y, "return-down"))
    wires.append(_wire(x_last, return_y, x_first, return_y, "return-across"))
    wires.append(_wire(x_first, return_y, x_first, y, "return-up"))
    labels.append(_label("GND", (x_first + x_last) / 2, return_y + 3.81))
    globals_ = [_global_label("VCC", x_first, y - 7.62, "input"),
                _global_label("GND", (x_first + x_last) / 2, return_y, "output")]

    parts = [
        "(kicad_sch",
        "\t(version %d)" % KICAD_VERSION,
        '\t(generator "%s")' % GENERATOR,
        '\t(generator_version "%s")' % GENERATOR_VERSION,
        '\t(uuid "%s")' % root_uuid,
        '\t(paper "A4")',
        "\t(title_block",
        '\t\t(title "%s")' % _sexpr_escape(title[:60]),
        '\t\t(date "%s")' % _today(),
        '\t\t(rev "1")',
        "\t)",
        "\t(lib_symbols",
        lib_defs,
        "\t)",
    ]
    parts.extend(wires)
    parts.extend(labels)
    parts.extend(globals_)
    parts.extend(placed)
    parts += [
        "\t(sheet_instances",
        '\t\t(path "/" (page "1"))',
        "\t)",
        "\t(embedded_fonts no)",
        ")",
    ]
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# SVG rendering (stdlib xml only)
# ---------------------------------------------------------------------------

_SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", _SVG_NS)

# mm on the sheet -> px on the drawing.
_PX_PER_MM = 4.0


def _svg_root(width, height, title):
    root = ET.Element("{%s}svg" % _SVG_NS, {
        "width": str(width), "height": str(height),
        "viewBox": "0 0 %d %d" % (width, height),
    })
    ET.SubElement(root, "title").text = title
    return root


def _svg_text(parent, x, y, text, size=13, anchor="middle", bold=False,
              fill="#111111"):
    el = ET.SubElement(parent, "text", {
        "x": "%.1f" % x, "y": "%.1f" % y,
        "font-family": "sans-serif", "font-size": str(size),
        "text-anchor": anchor, "fill": fill,
    })
    if bold:
        el.set("font-weight", "bold")
    el.text = text
    return el


def _svg_line(parent, x1, y1, x2, y2, width=2, colour="#111111"):
    return ET.SubElement(parent, "line", {
        "x1": "%.1f" % x1, "y1": "%.1f" % y1,
        "x2": "%.1f" % x2, "y2": "%.1f" % y2,
        "stroke": colour, "stroke-width": str(width),
    })


def _svg_rect(parent, x, y, w, h, fill="none", stroke="#111111", width=2):
    return ET.SubElement(parent, "rect", {
        "x": "%.1f" % x, "y": "%.1f" % y,
        "width": "%.1f" % w, "height": "%.1f" % h,
        "fill": fill, "stroke": stroke, "stroke-width": str(width),
    })


def _title_block(parent, x, y, width, lines):
    """Plain title block: a box with one line per entry."""
    _svg_rect(parent, x, y, width, 22 * len(lines) + 8, width=1)
    for i, line in enumerate(lines):
        _svg_text(parent, x + 8, y + 20 + 22 * i, line, size=12,
                  anchor="start")


def _component_glyph(parent, cx, cy, comp):
    """Draw one two-terminal part glyph at (cx, cy), 64 px wide."""
    shape = comp["shape"]
    x0, x1 = cx - 32, cx + 32
    # Terminal stubs.
    _svg_line(parent, x0 - 14, cy, x0, cy)
    _svg_line(parent, x1, cy, x1 + 14, cy)
    ET.SubElement(parent, "circle", {
        "cx": "%.1f" % (x0 - 14), "cy": "%.1f" % cy, "r": "3",
        "fill": "#111111"})
    ET.SubElement(parent, "circle", {
        "cx": "%.1f" % (x1 + 14), "cy": "%.1f" % cy, "r": "3",
        "fill": "#111111"})
    if shape == "resistor":
        pts = []
        for i in range(7):
            px = x0 + (x1 - x0) * i / 6
            py = cy + (-10 if i % 2 == 1 else 10 if i % 2 == 0 and 0 < i < 6 else 0)
            pts.append("%.1f,%.1f" % (px, py))
        ET.SubElement(parent, "polyline", {
            "points": " ".join(pts), "fill": "none",
            "stroke": "#111111", "stroke-width": "2"})
    elif shape == "capacitor":
        _svg_line(parent, cx - 4, cy - 16, cx - 4, cy + 16)
        _svg_line(parent, cx + 4, cy - 16, cx + 4, cy + 16)
        _svg_line(parent, x0, cy, cx - 4, cy)
        _svg_line(parent, cx + 4, cy, x1, cy)
    elif shape == "inductor":
        for i in range(4):
            px = x0 + 8 + i * 16
            ET.SubElement(parent, "path", {
                "d": "M %.1f %.1f A 8 8 0 0 1 %.1f %.1f" % (px, cy, px + 16, cy),
                "fill": "none", "stroke": "#111111", "stroke-width": "2"})
    elif shape in ("led", "diode"):
        ET.SubElement(parent, "polygon", {
            "points": "%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (x0 + 8, cy - 14, x0 + 8, cy + 14, x0 + 32, cy),
            "fill": "none", "stroke": "#111111", "stroke-width": "2"})
        _svg_line(parent, x0 + 32, cy - 14, x0 + 32, cy + 14)
        _svg_line(parent, x0 + 8, cy, x0 + 32, cy)
        if shape == "led":
            for dx, dy in ((-6, -22), (2, -26)):
                _svg_line(parent, cx + dx, cy + dy, cx + dx + 8, cy + dy - 8,
                          width=1)
                ET.SubElement(parent, "polygon", {
                    "points": "%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (
                        cx + dx + 8, cy + dy - 8, cx + dx + 4, cy + dy - 8,
                        cx + dx + 8, cy + dy - 4),
                    "fill": "#111111"})
    elif shape == "battery":
        _svg_line(parent, cx - 6, cy - 18, cx - 6, cy + 18, width=4)
        _svg_line(parent, cx + 6, cy - 12, cx + 6, cy + 12, width=2)
        _svg_line(parent, x0, cy, cx - 6, cy)
        _svg_line(parent, cx + 6, cy, x1, cy)
        _svg_text(parent, cx - 6, cy - 24, "+", size=14, bold=True)
        _svg_text(parent, cx + 6, cy - 18, "-", size=14, bold=True)
    elif shape == "switch":
        _svg_line(parent, x0, cy, cx - 8, cy)
        _svg_line(parent, cx - 8, cy, cx + 10, cy - 14)
        ET.SubElement(parent, "circle", {
            "cx": "%.1f" % (cx - 8), "cy": "%.1f" % cy, "r": "3",
            "fill": "none", "stroke": "#111111", "stroke-width": "2"})
        ET.SubElement(parent, "circle", {
            "cx": "%.1f" % (cx + 10), "cy": "%.1f" % cy, "r": "3",
            "fill": "none", "stroke": "#111111", "stroke-width": "2"})
        _svg_line(parent, cx + 10, cy, x1, cy)
    elif shape == "fuse":
        _svg_rect(parent, cx - 16, cy - 6, 32, 12)
        _svg_line(parent, x0, cy, cx - 16, cy)
        _svg_line(parent, cx + 16, cy, x1, cy)
    elif shape in ("buzzer", "motor", "speaker", "module"):
        _svg_rect(parent, x0, cy - 18, x1 - x0, 36)
        label = {"buzzer": "BZ", "motor": "M",
                 "speaker": "SPK", "module": "MOD"}[shape]
        _svg_text(parent, cx, cy + 5, label, size=14, bold=True)
        if shape == "motor":
            ET.SubElement(parent, "circle", {
                "cx": "%.1f" % cx, "cy": "%.1f" % cy, "r": "10",
                "fill": "none", "stroke": "#111111", "stroke-width": "2"})
            _svg_text(parent, cx, cy + 5, "M", size=13, bold=True)
    else:
        _svg_rect(parent, x0, cy - 14, x1 - x0, 28)
    _svg_text(parent, cx, cy - 26, comp["reference"], size=13, bold=True)
    _svg_text(parent, cx, cy + 34, comp["value"], size=12)


def circuit_to_svg(spec):
    """SVG rendering of the same series-loop circuit as the KiCad file."""
    comps = spec["components"]
    title = spec["title"]
    n = len(comps)
    pitch = 110
    margin = 70
    width = max(560, margin * 2 + n * pitch)
    height = 380
    cy = 150
    root = _svg_root(width, height, title)
    _svg_rect(root, 8, 8, width - 16, height - 16, width=1)
    _svg_text(root, width / 2, 40, title, size=17, bold=True)
    _svg_text(root, width / 2, 62, "Series loop — VCC on the left, "
              "GND on the return rail below", size=12)
    centres = [margin + pitch / 2 + i * pitch for i in range(n)]
    # Top wires between neighbours.
    for i in range(n - 1):
        _svg_line(root, centres[i] + 46, cy, centres[i + 1] - 46, cy)
        _svg_text(root, (centres[i] + centres[i + 1]) / 2, cy - 14,
                  "N%d" % (i + 1), size=12)
    # Return rail.
    ry = cy + 90
    x_first = centres[0] - 46
    x_last = centres[-1] + 46
    _svg_line(root, x_last, cy, x_last, ry)
    _svg_line(root, x_last, ry, x_first, ry)
    _svg_line(root, x_first, ry, x_first, cy)
    _svg_text(root, (x_first + x_last) / 2, ry + 22, "GND", size=12, bold=True)
    _svg_text(root, x_first, cy - 44, "VCC", size=12, bold=True)
    for comp, cx in zip(comps, centres):
        _component_glyph(root, cx, cy, comp)
    notes = spec.get("notes") or []
    block_y = height - 30 - 20 * max(len(notes), 1)
    _title_block(root, 20, block_y, width - 40,
                 ["Notes:"] + notes if notes else
                 ["Notes: open the matching .kicad_sch in KiCad; run ERC "
                  "before ordering parts."])
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


# ---------------------------------------------------------------------------
# Bill of materials + netlist (shared by schematic and wiring outputs)
# ---------------------------------------------------------------------------

def bom_rows(spec):
    """Group components by (value, footprint): one row per part type."""
    groups = {}
    order = []
    for c in spec["components"]:
        key = (c["value"], c["footprint"], c["description"])
        if key not in groups:
            groups[key] = {"references": [], "value": c["value"],
                           "footprint": c["footprint"],
                           "description": c["description"]}
            order.append(key)
        groups[key]["references"].append(c["reference"])
    rows = []
    for key in order:
        g = groups[key]
        rows.append({"references": ", ".join(g["references"]),
                     "qty": len(g["references"]),
                     "value": g["value"], "footprint": g["footprint"],
                     "description": g["description"]})
    return rows


def bom_text(spec):
    """Human-readable bill of materials (plain text)."""
    lines = ["Bill of materials — %s" % spec["title"],
             "Generated %s. No live prices were checked — fill in "
             "costs from a supplier." % _today(),
             ""]
    lines.append("%-14s %-4s %-12s %-52s %s" % (
        "Reference", "Qty", "Value", "Footprint", "Description"))
    lines.append("-" * 110)
    for r in bom_rows(spec):
        lines.append("%-14s %-4d %-12s %-52s %s" % (
            r["references"], r["qty"], r["value"],
            r["footprint"] or "(none)", r["description"]))
    lines.append("")
    lines.append("Total parts: %d" % len(spec["components"]))
    for note in spec.get("notes") or []:
        lines.append("Note: " + note)
    return "\n".join(lines) + "\n"


def bom_csv(spec):
    """BOM as CSV in KiCad's default column order."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Reference", "Qty", "Value", "Footprint", "Datasheet",
                "Description"])
    for r in bom_rows(spec):
        w.writerow([r["references"], r["qty"], r["value"],
                    r["footprint"], "", r["description"]])
    return buf.getvalue()


def netlist_text(spec):
    """Plain-text netlist: one NET line per net, pins per net."""
    comps = spec["components"]
    nets = []
    nets.append(("VCC", ["%s-%s" % (comps[0]["reference"],
                                    comps[0]["pins"][0])]))
    for i in range(len(comps) - 1):
        nets.append(("N%d" % (i + 1),
                     ["%s-%s" % (comps[i]["reference"], comps[i]["pins"][1]),
                      "%s-%s" % (comps[i + 1]["reference"],
                                 comps[i + 1]["pins"][0])]))
    nets.append(("GND", ["%s-%s" % (comps[-1]["reference"],
                                    comps[-1]["pins"][1]),
                         "%s-%s" % (comps[0]["reference"],
                                    comps[0]["pins"][0])]))
    lines = ["# Netlist — %s" % spec["title"],
             "# Generated %s. Plain-text net list for the series loop; "
             "the matching SVG shows the routing." % _today(),
             "# Format: NET <name>: <ref>-<pin>, <ref>-<pin>, ...",
             ""]
    for name, pins in nets:
        lines.append("NET %s: %s" % (name, ", ".join(pins)))
    lines.append("")
    lines.append("# Parts:")
    for c in comps:
        lines.append("#   %s  %s  (%s)" % (c["reference"], c["value"],
                                           c["description"]))
    for note in spec.get("notes") or []:
        lines.append("# Note: " + note)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Mechanical blueprints
# ---------------------------------------------------------------------------

_DIM_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(mm|cm|metres?|meters?|m)\b", re.IGNORECASE)

# Numbers joined by x / × / by sharing ONE trailing unit
# ("5000 by 4000 mm", "5 x 4 m"): the unit belongs to every
# number in the group, not just the last one — the old
# _DIM_RE-only pass dropped every number but the last
# ("5000 by 4000 mm" came out 4000 x 60 x 40).
_GROUP_DIM_RE = re.compile(
    r"(\d+(?:\.\d+)?(?:\s*(?:x|×|by)\s*\d+(?:\.\d+)?)+)"
    r"\s*(mm|cm|metres?|meters?|m)\b", re.IGNORECASE)


def _to_mm(value, unit):
    """A dimension number + its unit, in millimetres."""
    unit = (unit or "").lower()
    if unit == "cm":
        value *= 10
    elif unit in ("m", "metre", "metres", "meter", "meters"):
        value *= 1000
    return round(value, 2)
_MATERIALS = ("wood", "steel", "aluminium", "aluminum", "plastic",
              "acrylic", "brass", "copper", "plywood", "mdf", "cardboard",
              "sheet metal", "foam")
_SHAPES = ("box", "enclosure", "case", "plate", "bracket", "panel",
           "shelf", "table", "stand", "frame", "housing")


def parse_blueprint(description):
    """Pull overall dimensions + material + shape out of a description.

    Dimensions: up to three numbers with mm/cm/m/metre/metres/meter/
    meters, taken in order as width x depth x height. Numbers joined
    by x / by share one trailing unit ("5000 by 4000 mm" is two
    numbers, not one). Missing dims fall back to a STATED default
    (100 x 60 x 40 mm) — the drawing says so, it never pretends the
    size came from the description. Returns parsed_count (how many
    of the three came from the description) and dimension_note (the
    honest note: "" when all three were given).
    """
    text = str(description or "").strip()
    low = text.lower()
    dims = []
    group_values = []
    # Group pass first: numbers sharing one trailing unit.
    for m in _GROUP_DIM_RE.finditer(low):
        for num in re.findall(r"\d+(?:\.\d+)?", m.group(1)):
            if len(dims) == 3:
                break
            value = _to_mm(float(num), m.group(2))
            group_values.append(value)
            dims.append(value)
        if len(dims) == 3:
            break
    # Then single numbers with their own unit, skipping values
    # the group pass already took (a repeated value from _DIM_RE
    # itself still counts — "cube 500mm x 500mm x 500mm" is three
    # real dimensions, not one).
    if len(dims) < 3:
        for m in _DIM_RE.finditer(low):
            value = _to_mm(float(m.group(1)), m.group(2))
            if value in group_values:
                continue
            dims.append(value)
            if len(dims) == 3:
                break
    parsed_count = len(dims)
    parsed = [i < parsed_count for i in range(3)]
    defaults = (100.0, 60.0, 40.0)
    while len(dims) < 3:
        dims.append(defaults[len(dims)])
    defaulted = parsed_count < 3
    names = ("width", "depth", "height")
    if parsed_count == 3:
        dimension_note = ""
    elif parsed_count == 0:
        dimension_note = ("No dimensions were given, so the default "
                          "size 100 x 60 x 40 mm was used.")
    else:
        given = ", ".join("%s %.0f mm" % (names[i], dims[i])
                          for i in range(3) if parsed[i])
        missing = [names[i] for i in range(3) if not parsed[i]]
        missing_defaults = ", ".join("%.0f mm" % defaults[i]
                                     for i in range(3) if not parsed[i])
        dimension_note = (
            "Only %d of 3 dimensions %s given (%s); %s used the "
            "default (%s)." % (
                parsed_count,
                "was" if parsed_count == 1 else "were",
                given, " and ".join(missing), missing_defaults))
    material = next((m for m in _MATERIALS if m in low), "unspecified")
    shape = next((s for s in _SHAPES if s in low), "part")
    return {"title": text[:80].strip() or "Part",
            "width_mm": dims[0], "depth_mm": dims[1],
            "height_mm": dims[2], "material": material,
            "shape": shape, "defaulted": defaulted,
            "parsed_count": parsed_count,
            "dimension_note": dimension_note}


def _dim_line(parent, x1, y1, x2, y2, label, vertical=False):
    """A dimension line with end ticks and a centred label."""
    _svg_line(parent, x1, y1, x2, y2, width=1)
    if vertical:
        for y in (y1, y2):
            _svg_line(parent, x1 - 5, y, x1 + 5, y, width=1)
        mx, my = x1 - 8, (y1 + y2) / 2
        el = ET.SubElement(parent, "text", {
            "x": "%.1f" % mx, "y": "%.1f" % my,
            "font-family": "sans-serif", "font-size": "12",
            "text-anchor": "middle", "fill": "#111111",
            "transform": "rotate(-90 %.1f %.1f)" % (mx, my),
        })
        el.text = label
    else:
        for x in (x1, x2):
            _svg_line(parent, x, y1 - 5, x, y1 + 5, width=1)
        _svg_text(parent, (x1 + x2) / 2, y1 - 6, label, size=12)


def _view(parent, x, y, w, h, label, dims):
    """One orthographic view: rectangle + dimension lines."""
    _svg_rect(parent, x, y, w, h)
    _svg_text(parent, x + w / 2, y - 28, label, size=13, bold=True)
    _dim_line(parent, x, y + h + 18, x + w, y + h + 18, dims[0])
    _dim_line(parent, x - 18, y, x - 18, y + h, dims[1], vertical=True)


def _blueprint_layout(spec):
    """Page layout for a blueprint, computed from the real view sizes.

    A view's footprint is its label (28 px above the rectangle), the
    rectangle itself, and its bottom dimension line (18 px below).
    The old code placed the views at FIXED y positions while their
    sizes scaled with the part, so for any part taller than ~190 px
    the TOP view's rectangle and label landed on top of the FRONT
    view, and the title block landed on top of the SIDE view's
    dimension line — text on top of text. Every position here is
    derived from the view above it, so nothing can overlap, and
    the page grows to fit the content instead of clipping it.
    Returns (width, height, front, top, side, block) where each
    view/block is (x, y, w, h) of its rectangle.
    """
    w_mm, d_mm, h_mm = spec["width_mm"], spec["depth_mm"], spec["height_mm"]
    longest = max(w_mm, d_mm, h_mm, 1.0)
    scale = 260.0 / longest  # px per mm, longest side = 260 px
    fw, fh = w_mm * scale, h_mm * scale
    tw, th = w_mm * scale, d_mm * scale
    sw, sh = d_mm * scale, h_mm * scale
    width = 860
    front = (60.0, 110.0, fw, fh)
    # TOP sits below FRONT's bottom dimension line, with room for
    # its own label in the gap.
    top = (60.0, 110.0 + fh + 64.0, tw, th)
    side = (480.0, 110.0, sw, sh)
    block_lines = 4
    block_h = 22.0 * block_lines + 8.0
    # Title block sits below SIDE's bottom dimension line.
    block = (480.0, 110.0 + sh + 30.0, 340.0, block_h)
    bottom = max(top[1] + th + 18.0, block[1] + block_h)
    height = int(bottom + 24.0)
    return width, height, front, top, side, block


def blueprint_to_svg(spec):
    """Dimensioned SVG: front / top / side views with measurements."""
    w_mm, d_mm, h_mm = spec["width_mm"], spec["depth_mm"], spec["height_mm"]
    width, height, front, top, side, block = _blueprint_layout(spec)
    root = _svg_root(width, height, spec["title"])
    _svg_rect(root, 8, 8, width - 16, height - 16, width=1)
    _svg_text(root, width / 2, 40, spec["title"], size=17, bold=True)
    _svg_text(root, width / 2, 62,
              "Dimensions in mm — %s, %s" % (
                  spec["shape"],
                  (spec["dimension_note"][0].lower()
                   + spec["dimension_note"][1:])
                  if spec["defaulted"] else
                  "sizes taken from the description"),
              size=12)
    _view(root, front[0], front[1], front[2], front[3], "FRONT",
          ["%.0f mm" % w_mm, "%.0f mm" % h_mm])
    _view(root, top[0], top[1], top[2], top[3], "TOP",
          ["%.0f mm" % w_mm, "%.0f mm" % d_mm])
    _view(root, side[0], side[1], side[2], side[3], "SIDE",
          ["%.0f mm" % d_mm, "%.0f mm" % h_mm])
    _title_block(root, block[0], block[1], block[2], [
        "Material: %s" % spec["material"],
        "Overall: %.0f x %.0f x %.0f mm (W x D x H)"
        % (w_mm, d_mm, h_mm),
        "Scale: fit to page — use the dimensions, not the drawing",
        "Date: %s" % _today(),
    ])
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def blueprint_materials_text(spec):
    """Materials list for a blueprint (plain text)."""
    lines = ["Materials — %s" % spec["title"],
             "Generated %s." % _today(),
             "",
             "Part: %s" % spec["shape"],
             "Overall size: %.0f x %.0f x %.0f mm (W x D x H)"
             % (spec["width_mm"], spec["depth_mm"], spec["height_mm"]),
             "Material: %s" % spec["material"],
             "Stock: cut from stock larger than %.0f x %.0f mm in plan, "
             "%.0f mm thick or thicker"
             % (spec["width_mm"], spec["depth_mm"], spec["height_mm"]),
             ""]
    if spec["defaulted"]:
        lines.append("Note: %s Measure the real part and re-run with "
                     "its sizes." % spec["dimension_note"])
    lines.append("Note: no live prices were checked — cost the stock "
                 "from a supplier.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Wiring / PCB diagram (SVG + netlist)
# ---------------------------------------------------------------------------

def wiring_to_svg(spec):
    """Wiring diagram SVG: parts as blocks, pads, routed traces."""
    comps = spec["components"]
    title = spec["title"] + " — wiring"
    n = len(comps)
    pitch = 130
    margin = 80
    width = max(560, margin * 2 + n * pitch)
    height = 360
    cy = 160
    root = _svg_root(width, height, title)
    _svg_rect(root, 8, 8, width - 16, height - 16, width=1)
    _svg_text(root, width / 2, 40, title, size=17, bold=True)
    _svg_text(root, width / 2, 62, "Traces in order: VCC -> parts -> "
              "GND return along the bottom", size=12)
    centres = [margin + pitch / 2 + i * pitch for i in range(n)]
    for i in range(n - 1):
        _svg_line(root, centres[i] + 45, cy, centres[i + 1] - 45, cy,
                  width=3)
        _svg_text(root, (centres[i] + centres[i + 1]) / 2, cy - 34,
                  "N%d" % (i + 1), size=12)
    ry = cy + 90
    x_first = centres[0] - 45
    x_last = centres[-1] + 45
    _svg_line(root, x_last, cy, x_last, ry, width=3)
    _svg_line(root, x_last, ry, x_first, ry, width=3)
    _svg_line(root, x_first, ry, x_first, cy, width=3)
    _svg_text(root, (x_first + x_last) / 2, ry + 22, "GND", size=12,
              bold=True)
    for comp, cx in zip(comps, centres):
        _svg_rect(root, cx - 45, cy - 26, 90, 52, fill="#eeeeee")
        for px in (cx - 45, cx + 45):
            ET.SubElement(root, "circle", {
                "cx": "%.1f" % px, "cy": "%.1f" % cy, "r": "6",
                "fill": "#111111"})
        _svg_text(root, cx, cy - 4, comp["reference"], size=13, bold=True)
        _svg_text(root, cx, cy + 14, comp["value"], size=12)
        _svg_text(root, cx, cy - 34, comp["pins"][0] + "  " + comp["pins"][1],
                  size=11)
    _title_block(root, 20, height - 64, width - 40,
                 ["Read with the matching _netlist.txt — trace order "
                  "follows the net list.",
                  "No PCB layout file is made here: place footprints "
                  "from the BOM in KiCad to lay out a board."])
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


# ---------------------------------------------------------------------------
# Brain refinement (optional, never required)
# ---------------------------------------------------------------------------

def brain_refined_title(description):
    """Ask the brain for a cleaner title, when one is loaded.

    Returns the refined title, or None when no brain is loaded or
    the call fails. Generation NEVER depends on this — callers use
    the plain description as the title when it returns None, and
    say so in their result.
    """
    try:
        from tools import brain
        route = brain.route("design")
        if not route.get("model"):
            return None
        out = brain.generate(
            "design",
            "Give a short plain title (under 8 words, no quotes) for "
            "this project description: %s" % description,
            max_tokens=40)
        if not out.get("ok"):
            return None
        title = (out.get("text") or "").strip().strip('"').split("\n")[0]
        return title[:80] if title else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Top-level generators — write real files under projects/
# ---------------------------------------------------------------------------

def _write_files(out_dir, files):
    """Write {filename: text} into out_dir. Returns [paths]."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in files.items():
        path = out_dir / name
        path.write_text(text, encoding="utf-8")
        written.append(str(path))
    return written


def generate_schematic(description, out_dir=None, name=None,
                       use_brain=False):
    """Make a schematic set from a description.

    Writes ``<slug>.kicad_sch``, ``<slug>.svg``, ``<slug>_bom.txt``,
    ``<slug>_bom.csv`` and ``<slug>_netlist.txt`` under
    ``projects/<slug>/`` (or ``out_dir``). Returns a result dict
    with ``ok``, ``files``, ``components``, ``notes`` and
    ``brain_used``. ``ok`` is False (with a plain error, no files)
    when the description names no part this tool knows.
    """
    spec = parse_circuit(description)
    if not spec["components"]:
        return {"ok": False, "files": [], "components": [],
                "error": ("I could not pick out any parts from %r. Name "
                          "parts like 'resistor', 'capacitor', 'LED', "
                          "'battery', 'switch', 'motor' — for example "
                          "'9V battery, 330 ohm resistor and a red LED'."
                          % str(description)[:80]),
                "notes": [], "brain_used": False}
    slug = name or slugify(description)
    refined = brain_refined_title(description) if use_brain else None
    if refined:
        spec["title"] = refined
    kicad = circuit_to_kicad(spec)
    check = check_kicad(kicad)
    if not check["ok"]:
        return {"ok": False, "files": [], "components": spec["components"],
                "error": "The schematic failed its own checks: %s"
                         % "; ".join(check["problems"]),
                "notes": spec["notes"], "brain_used": bool(refined)}
    files = {
        "%s.kicad_sch" % slug: kicad,
        "%s.svg" % slug: circuit_to_svg(spec),
        "%s_bom.txt" % slug: bom_text(spec),
        "%s_bom.csv" % slug: bom_csv(spec),
        "%s_netlist.txt" % slug: netlist_text(spec),
    }
    out = Path(out_dir) if out_dir else PROJECTS_DIR / slug
    written = _write_files(out, files)
    return {"ok": True, "files": written, "slug": slug,
            "title": spec["title"],
            "components": ["%s %s" % (c["reference"], c["value"])
                           for c in spec["components"]],
            "notes": spec["notes"], "brain_used": bool(refined),
            "kicad_check": check}


def generate_blueprint(description, out_dir=None, name=None,
                       use_brain=False):
    """Make a dimensioned blueprint SVG + materials list."""
    spec = parse_blueprint(description)
    slug = name or slugify(description)
    refined = brain_refined_title(description) if use_brain else None
    if refined:
        spec["title"] = refined
    files = {
        "%s_blueprint.svg" % slug: blueprint_to_svg(spec),
        "%s_blueprint_materials.txt" % slug: blueprint_materials_text(spec),
    }
    out = Path(out_dir) if out_dir else PROJECTS_DIR / slug
    written = _write_files(out, files)
    return {"ok": True, "files": written, "slug": slug,
            "title": spec["title"],
            "dimensions_mm": [spec["width_mm"], spec["depth_mm"],
                              spec["height_mm"]],
            "material": spec["material"], "defaulted": spec["defaulted"],
            "notes": ([spec["dimension_note"]] if spec["defaulted"]
                      else []),
            "brain_used": bool(refined)}


def generate_wiring(description, out_dir=None, name=None,
                    use_brain=False):
    """Make a wiring diagram SVG + netlist + BOM from a description."""
    spec = parse_circuit(description)
    if not spec["components"]:
        return {"ok": False, "files": [], "components": [],
                "error": ("I could not pick out any parts from %r. Name "
                          "parts like 'resistor', 'capacitor', 'LED', "
                          "'battery', 'switch', 'motor'." % str(description)[:80]),
                "notes": [], "brain_used": False}
    slug = name or slugify(description)
    refined = brain_refined_title(description) if use_brain else None
    if refined:
        spec["title"] = refined
    files = {
        "%s_wiring.svg" % slug: wiring_to_svg(spec),
        "%s_netlist.txt" % slug: netlist_text(spec),
        "%s_bom.txt" % slug: bom_text(spec),
        "%s_bom.csv" % slug: bom_csv(spec),
    }
    out = Path(out_dir) if out_dir else PROJECTS_DIR / slug
    written = _write_files(out, files)
    return {"ok": True, "files": written, "slug": slug,
            "title": spec["title"],
            "components": ["%s %s" % (c["reference"], c["value"])
                           for c in spec["components"]],
            "notes": spec["notes"], "brain_used": bool(refined)}
