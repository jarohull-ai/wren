"""Window colour (theme): one setting, not a switch.

The whole window changes colour — the main window and every
tab — from a colour the owner picks. The choice lives in
``self/theme.json`` (the chosen colour plus the default), so
it travels with a manual backup like any other setting, and
it is loaded at startup before the window shows.

The text colour lives in the same file, the same shape: a
``text_color`` entry holding the owner's pick, or absent when
nothing is picked. With no pick, the text follows the window
— black on a light window, white on a dark one (``text_on``,
the same split the preset buttons already use) — so the
default text colour is whatever it is today on a light window
and readable on a dark one. A pick, once saved, is used as
picked whatever the window colour is. Reset clears the pick
and the text follows the window again.

A setting, not a switch: switches gate behaviour; this only
changes a colour, and the owner choosing a colour is the
control — no switch, no gate, nothing to earn.

Rules, same as everywhere else: never raises (an invalid or
missing stored colour falls back to the default plainly),
plain words, stdlib only. A colour that makes text hard to
read is the owner's call — the choice is applied as picked,
never second-guessed.
"""

import json
import re
from pathlib import Path

from tools import safe_io

BASE = Path(__file__).resolve().parent.parent
THEME_FILE = BASE / "self" / "theme.json"

# The stock grey the window ships with — the colour the
# "Reset to default" button returns to.
DEFAULT_COLOR = "#d9d9d9"

# Presets: the default first, so it is always one tap away,
# then a few plain choices. Names are plain words, not
# colour-theory terms.
PRESETS = [
    ("Default grey", "#d9d9d9"),
    ("Soft blue", "#dfe9f5"),
    ("Warm cream", "#f5efe0"),
    ("Sage green", "#dce8d8"),
    ("Lavender", "#e6dff2"),
    ("Dark slate", "#2b2f36"),
]

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def is_valid_color(value):
    """True when ``value`` is a #rrggbb hex colour string."""
    return isinstance(value, str) and bool(_HEX.match(value))


def preset_name(color):
    """The preset name for ``color``, or "Custom colour"."""
    for name, hex_value in PRESETS:
        if hex_value.lower() == str(color).lower():
            return name
    return "Custom colour"


def text_on(color):
    """Black or white text, whichever reads on ``color``.

    A rough luminance split (0.6): dark colours get white
    text, light colours get black. Only used for the preset
    buttons, which sit on their own colour.
    """
    if not is_valid_color(color):
        return "black"
    red = int(color[1:3], 16)
    green = int(color[3:5], 16)
    blue = int(color[5:7], 16)
    luminance = (0.299 * red + 0.587 * green + 0.114 * blue) / 255
    return "white" if luminance < 0.6 else "black"


def load_theme(theme_file=None):
    """Read the saved colour.

    Returns (colour, note). The colour is always a valid hex
    colour: a missing file, an unreadable file, or a stored
    value that is not a colour falls back to the default, and
    the note says so plainly. Never raises.
    """
    path = Path(theme_file) if theme_file is not None else THEME_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return DEFAULT_COLOR, "No colour saved yet — using the default."
    except Exception:
        return DEFAULT_COLOR, (
            "The saved colour file could not be read — using the "
            "default.")
    if not isinstance(data, dict):
        return DEFAULT_COLOR, (
            "The saved colour file was not a colour — using the "
            "default.")
    color = data.get("color")
    if not is_valid_color(color):
        return DEFAULT_COLOR, (
            "The saved colour (%r) was not a colour — using the "
            "default." % (color,))
    return color, "Using the saved colour %s." % color


def _read_theme_dict(theme_file=None):
    """The saved theme file as a dict, or {} when there is
    none / it cannot be read. Never raises. The window and
    text saves both merge into this dict, so neither wipes
    the other's key."""
    path = Path(theme_file) if theme_file is not None else THEME_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _write_theme_dict(data, theme_file=None):
    """Write the theme dict atomically. Returns (ok, error-or-None).
    Never raises."""
    path = Path(theme_file) if theme_file is not None else THEME_FILE
    try:
        safe_io.atomic_write_json(path, data)
    except Exception as e:
        return False, e.__class__.__name__
    return True, None


def save_theme(color, theme_file=None):
    """Save ``color`` as the window colour.

    Returns (ok, message). An invalid colour is refused
    plainly and nothing is written. The saved text colour, if
    any, is kept — saving the window never wipes the text
    pick. Never raises.
    """
    if not is_valid_color(color):
        return False, (
            "%r is not a colour — the window keeps its current "
            "colour." % (color,))
    data = _read_theme_dict(theme_file)
    data["color"] = color
    data["default"] = DEFAULT_COLOR
    ok, err = _write_theme_dict(data, theme_file)
    if not ok:
        return False, (
            "The colour could not be saved (%s) — the window "
            "keeps its current colour." % err)
    return True, "Window colour saved: %s (%s)." % (
        preset_name(color), color)


def reset_theme(theme_file=None):
    """Return the window colour to the default.

    Returns (ok, message). Never raises.
    """
    return save_theme(DEFAULT_COLOR, theme_file)


# --- Text colour ---------------------------------------------------
# The same file, the same shape: ``text_color`` holds the
# owner's pick (a hex colour) or is absent when nothing is
# picked. The default is not stored — it is computed from the
# window colour (black on light, white on dark), so it always
# follows the window the owner has now.


def default_text_color(window_color):
    """The text colour with no pick saved: black on a light
    window, white on a dark one. An invalid window colour
    reads as black. Never raises."""
    return text_on(window_color)


def load_text_color(theme_file=None):
    """Read the saved text-colour pick.

    Returns (pick, note): the pick is a valid hex colour, or
    None when nothing is picked (missing file, unreadable
    file, or a stored value that is not a colour) — None means
    "follow the window". Never raises.
    """
    data = _read_theme_dict(theme_file)
    if not data:
        return None, (
            "No text colour saved yet — the text follows the "
            "window colour.")
    pick = data.get("text_color")
    if pick is None:
        return None, (
            "No text colour saved yet — the text follows the "
            "window colour.")
    if not is_valid_color(pick):
        return None, (
            "The saved text colour (%r) was not a colour — the "
            "text follows the window colour." % (pick,))
    return pick, "Using the saved text colour %s." % pick


def save_text_color(color, theme_file=None):
    """Save ``color`` as the text colour.

    Returns (ok, message). An invalid colour is refused
    plainly and nothing is written. The saved window colour
    is kept — saving the text never wipes the window pick.
    Never raises.
    """
    if not is_valid_color(color):
        return False, (
            "%r is not a colour — the text keeps its current "
            "colour." % (color,))
    data = _read_theme_dict(theme_file)
    data["text_color"] = color
    ok, err = _write_theme_dict(data, theme_file)
    if not ok:
        return False, (
            "The text colour could not be saved (%s) — the text "
            "keeps its current colour." % err)
    return True, "Text colour saved: %s." % color


def reset_text_color(theme_file=None):
    """Clear the text-colour pick, so the text follows the
    window colour again (black on light, white on dark).

    Returns (ok, message). Never raises — when nothing was
    picked, there is nothing to clear and it still succeeds.
    """
    data = _read_theme_dict(theme_file)
    if "text_color" not in data:
        return True, (
            "Text colour reset — the text follows the window "
            "colour again.")
    del data["text_color"]
    ok, err = _write_theme_dict(data, theme_file)
    if not ok:
        return False, (
            "The text colour could not be reset (%s) — the text "
            "keeps its current colour." % err)
    return True, (
        "Text colour reset — the text follows the window "
        "colour again.")


def effective_text_color(window_color, theme_file=None):
    """The text colour to actually use: the saved pick when
    there is one, else the default for ``window_color``
    (black on light, white on dark). Never raises."""
    pick, _note = load_text_color(theme_file)
    if pick is not None:
        return pick
    return default_text_color(window_color)
